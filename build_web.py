# -*- coding: utf-8 -*-
"""生成自包含交互地图 web/index.html（全离线、零 CDN 依赖）。

    python3 build_web.py
    # 输出 web/index.html —— 浏览器直接打开

嵌入内容（均 gzip+base64，浏览器 DecompressionStream 解包）：
  payload  —— 精简航班表（机场用下标、日期用相对天数、日期段压缩成 [起,止] 整数对）
  geo      —— 省级行政区多边形（来自上游 fm.html 的 map-boundaries，adcode 映射省名）
  pinyin   —— 省/市/别名/全拼/首字母 索引（Python 侧用 pypinyin 预生成）

配色说明（勿随手改）：四个产品的类目色经过 CVD 全对校验
（validate_palette --mode dark --surface #131c38 --pairs all，全部 PASS）：
  666 #e85058 / 2666 #8f7bff / 66666 #a56a00 / 499 #0d9488
亮度阶梯是色障安全的兜底通道，改任一色都要重跑校验。
"""

import base64
import gzip
import io
import json
import re
import string as _string
import sys
from datetime import datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
WEB = BASE / "web"
sys.path.insert(0, str(BASE))
import hna_geo  # noqa: E402

ADCODE2PROV = {
    "110000": "北京", "120000": "天津", "130000": "河北", "140000": "山西", "150000": "内蒙古",
    "210000": "辽宁", "220000": "吉林", "230000": "黑龙江",
    "310000": "上海", "320000": "江苏", "330000": "浙江", "340000": "安徽", "350000": "福建",
    "360000": "江西", "370000": "山东",
    "410000": "河南", "420000": "湖北", "430000": "湖南",
    "440000": "广东", "450000": "广西", "460000": "海南",
    "500000": "重庆", "510000": "四川", "520000": "贵州", "530000": "云南", "540000": "西藏",
    "610000": "陕西", "620000": "甘肃", "630000": "青海", "640000": "宁夏", "650000": "新疆",
    "710000": "台湾", "810000": "香港", "820000": "澳门",
}

PRODUCTS = [
    ("HNA666", "666", "#e85058"),
    ("HNA2666", "2666", "#8f7bff"),
    ("HNA66666", "66666", "#a56a00"),
    ("GJ499", "499", "#0d9488"),
]


def gb64(obj):
    return base64.b64encode(gzip.compress(
        json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 9)).decode()


# 思源宋体（Noto Serif CJK SC）：按「页面 UI + 数据」实际用到的字符集做子集内嵌，
# 单文件保持全离线。找不到系统字体或 fonttools 时优雅降级到系统宋体栈。
SERIF_FACES = [
    ("/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc", 400),
    ("/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc", 700),
]


def embed_serif_faces(template, payload):
    """返回 {weight: base64(woff2)}；失败返回 None。"""
    try:
        from fontTools.ttLib import TTCollection, TTFont
        from fontTools import subset as ftsubset
    except ImportError:
        print("⚠ fonttools 未安装，跳过字体内嵌（pip3 install fonttools brotli）")
        return None
    charset = set(template) | set(json.dumps(payload, ensure_ascii=False)) | set(_string.printable)
    charset |= set("，。、；：！？（）《》「」『』—～…·×°↑↓")
    text = "".join(sorted(charset))
    out = {}
    for path, weight in SERIF_FACES:
        if not Path(path).exists():
            print(f"⚠ 未找到 {path}，跳过字体内嵌")
            return None
        coll = TTCollection(path, lazy=True)
        idx = None
        for i, f in enumerate(coll.fonts):
            if (f["name"].getDebugName(1) or "") == "Noto Serif CJK SC":
                idx = i
                break
        if idx is None:
            print(f"⚠ {path} 中没有 Noto Serif CJK SC，跳过字体内嵌")
            return None
        font = TTFont(path, fontNumber=idx, lazy=True)
        opts = ftsubset.Options()
        opts.flavor = "woff2"
        opts.ignore_missing_glyphs = True
        opts.desubroutinize = True          # CFF 去 subroutine，子集更小
        opts.layout_features = ["kern", "liga", "calt"]
        ss = ftsubset.Subsetter(options=opts)
        ss.populate(text=text)
        ss.subset(font)
        font.flavor = "woff2"
        buf = io.BytesIO()
        font.save(buf)
        out[weight] = base64.b64encode(buf.getvalue()).decode()
        print(f"  字体子集 w{weight}: {len(out[weight]) * 3 // 4 // 1024} KB · {len(charset)} 字符")
    return out


def r3(v):
    return round(v, 3)


def main():
    d = json.loads((DATA / "flights_norm.json").read_text(encoding="utf-8"))
    aps = json.loads((DATA / "airports_full.json").read_text(encoding="utf-8"))
    min_date = d["min_date"]
    from datetime import date as _date
    base_day = _date.fromisoformat(min_date).toordinal()

    # —— 机场表 ——
    airports = [[a["name"], a["city"], a["province"], r3(a["coords"][0]), r3(a["coords"][1])]
                for a in aps]
    ap_idx = {a["name"]: k for k, a in enumerate(aps)}

    # —— 航班 / span ——
    flights, f_idx = [], {}
    spans = []
    airlines = {}
    for f in d["flights"]:
        key = f["no"] + "|" + ",".join(f["route"])  # 同号不同路线视为不同航班（如 HU6295 两套路线）
        if key not in f_idx:
            f_idx[key] = len(flights)
            ai = airlines.setdefault(f["airline"], len(airlines))
            flights.append([f["no"], ai, f["ac"], [ap_idx[r] for r in f["route"]]])
        fi = f_idx[key]
        for sp in f["spans"]:
            runs = []
            for pname, rr in sp["products"].items():
                pi = next(k for k, (n, _, _) in enumerate(PRODUCTS) if n == pname)
                flat = []
                for a, b in rr:
                    da = _date.fromisoformat(a).toordinal() - base_day
                    db = _date.fromisoformat(b).toordinal() - base_day
                    flat += [da, db]
                runs.append([pi, flat])
            spans.append([fi, ap_idx[sp["from"]], ap_idx[sp["to"]], sp["dep"], sp["arr"], runs])

    # —— 省界 ——
    fm = (DATA / "fm.html").read_text(encoding="utf-8")
    mb = re.search(r'<script[^>]*id="map-boundaries"[^>]*>(.*?)</script>', fm, re.S)
    bounds_raw = json.loads(gzip.decompress(base64.b64decode(mb.group(1).strip())))
    feats = bounds_raw["CHINA_PROVINCE_BOUNDARIES"]["features"]
    prov_geo = []
    for f in feats:
        adcode = str(f["properties"].get("adcode", ""))
        name = ADCODE2PROV.get(adcode, adcode)
        geom = f["geometry"]
        polys = []
        if geom["type"] == "MultiPolygon":
            for poly in geom["coordinates"]:
                ring = []
                for pt in poly[0]:
                    ring.append([r3(pt[0]), r3(pt[1])])
                polys.append(ring)
        elif geom["type"] == "Polygon":
            ring = [[r3(pt[0]), r3(pt[1])] for pt in geom["coordinates"][0]]
            polys.append(ring)
        prov_geo.append({"name": name, "rings": polys})

    # —— 拼音/别名索引 ——
    entries = []
    provs = sorted(set(hna_geo.CITY_PROVINCE.values()))
    routed_cities = {a["city"] for a in aps}

    def pin(text):
        try:
            from pypinyin import lazy_pinyin, Style
            full = "".join(lazy_pinyin(text))
            ini = "".join(lazy_pinyin(text, style=Style.FIRST_LETTER))
            return full, ini
        except ImportError:
            return "", ""

    for p in provs:
        full, ini = pin(p)
        entries.append(["p", p, "", full, ini])
    for alias, v in hna_geo.PROVINCE_ALIASES.items():
        full, ini = pin(alias)
        entries.append(["p", v, alias, full, ini])
    for c in sorted(routed_cities):
        full, ini = pin(c)
        entries.append(["c", c, "", full, ini])
    for alias, v in hna_geo.ALIASES.items():
        if v in routed_cities:
            full, ini = pin(alias)
            entries.append(["c", v, alias, full, ini])

    payload = {
        "min_date": d["min_date"], "max_date": d["max_date"],
        "blackouts": d["blackouts"], "generated": d["generated"],
        "products": [[n, lb, c] for n, lb, c in PRODUCTS],
        "airports": airports,
        "airlines": list(airlines.keys()),
        "flights": flights,
        "spans": spans,
        "pinyin": entries,
    }

    geo_pack = {"provinces": prov_geo}

    PAYLOAD = gb64(payload)
    GEODATA = gb64(geo_pack)
    fonts = embed_serif_faces(TEMPLATE, payload)
    FONT_R = fonts[400] if fonts else ""
    FONT_B = fonts[700] if fonts else ""

    html = TEMPLATE
    for token, val in [
        ("__PAYLOAD__", PAYLOAD), ("__GEO__", GEODATA),
        ("__FONT_R__", FONT_R), ("__FONT_B__", FONT_B),
        ("__MINDATE__", d["min_date"]), ("__MAXDATE__", d["max_date"]),
        ("__GENERATED__", d["generated"]),
        ("__N_SPAN__", str(len(spans))), ("__N_FLIGHT__", str(len(flights))),
    ]:
        html = html.replace(token, val)

    WEB.mkdir(exist_ok=True)
    out = WEB / "index.html"
    out.write_text(html, encoding="utf-8")
    print(f"✅ {out}  ({out.stat().st_size // 1024} KB)  "
          f"航班 {len(flights)}  可售段 {len(spans)}  机场 {len(airports)}  省界 {len(prov_geo)}")


TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, viewport-fit=cover">
<title>飞飞乐航线星图 · 海航随心飞票源</title>
<style>
/* 内嵌思源宋体子集（构建时生成；空则回退系统宋体栈） */
@font-face{font-family:"FFL Serif";
  src:url(data:font/woff2;base64,__FONT_R__) format("woff2");
  font-weight:400;font-display:swap}
@font-face{font-family:"FFL Serif";
  src:url(data:font/woff2;base64,__FONT_B__) format("woff2");
  font-weight:700;font-display:swap}
:root{
  color-scheme: dark;
  /* 表面与墨水（深色优先，地图面 #131c38 校准） */
  --bg:#0a0f1e;
  --panel:rgba(15,23,46,.78);
  --panel2:rgba(23,33,64,.85);
  --line:rgba(148,170,255,.13);
  --hair:#1d2a4e;
  --ink:#eef2ff; --ink2:#a6b2d8; --ink3:#67729c;
  --ac:#4e8ee9; --ac2:#8f7bff;
  --bar:#4e8ee9;
  --track:#1a2547;
  --p666:#e85058; --p2666:#8f7bff; --p66666:#a56a00; --p499:#0d9488;
  --r-lg:18px; --r-md:12px; --r-sm:9px;
}
*{box-sizing:border-box;margin:0;padding:0}
html,body{height:100%}
body{
  background:var(--bg); color:var(--ink);
  font:14px/1.6 "FFL Serif","Songti SC","STSong","SimSun","Noto Serif CJK SC","Source Han Serif SC",serif;
  letter-spacing:.2px;
  overflow:hidden; -webkit-font-smoothing:antialiased;
}
button{font:inherit;color:inherit}
:focus-visible{outline:2px solid var(--ac);outline-offset:2px;border-radius:6px}

/* ── 深空背景 ── */
#space{position:fixed;inset:0;z-index:0;pointer-events:none;
  background:
    radial-gradient(1100px 640px at 78% -10%, rgba(64,98,193,.20), transparent 62%),
    radial-gradient(900px 600px at -12% 108%, rgba(13,148,136,.12), transparent 60%),
    radial-gradient(700px 460px at 45% 45%, rgba(143,123,255,.06), transparent 65%),
    var(--bg);}
#space::before{content:"";position:absolute;inset:0;opacity:.5;
  background-image:
    radial-gradient(1.2px 1.2px at 12% 22%, #cfe0ff 50%, transparent 51%),
    radial-gradient(1px 1px at 32% 68%, #9fb6e8 50%, transparent 51%),
    radial-gradient(1.4px 1.4px at 55% 15%, #e6ecff 50%, transparent 51%),
    radial-gradient(1px 1px at 71% 48%, #8fa8d8 50%, transparent 51%),
    radial-gradient(1.2px 1.2px at 86% 78%, #cfe0ff 50%, transparent 51%),
    radial-gradient(1px 1px at 22% 88%, #9fb6e8 50%, transparent 51%),
    radial-gradient(1px 1px at 64% 84%, #b8c8ee 50%, transparent 51%),
    radial-gradient(1.3px 1.3px at 44% 38%, #dfe9ff 50%, transparent 51%),
    radial-gradient(1px 1px at 92% 28%, #a8bcE8 50%, transparent 51%),
    radial-gradient(1px 1px at 6% 55%, #b8c8ee 50%, transparent 51%);
  background-size:100% 100%;}

/* ── 顶栏 ── */
#topbar{position:fixed;left:0;right:0;top:0;height:58px;z-index:20;display:flex;align-items:center;
  gap:14px;padding:0 16px;background:linear-gradient(180deg,rgba(10,15,30,.88),rgba(10,15,30,.35) 75%,transparent);
  pointer-events:none}
#topbar>*{pointer-events:auto}
#logo{width:34px;height:34px;border-radius:10px;flex:none;display:grid;place-items:center;font-size:17px;
  background:linear-gradient(135deg,#3b74e0,#8f7bff);box-shadow:0 4px 18px rgba(78,142,233,.35),inset 0 1px 0 rgba(255,255,255,.25)}
#title h1{font-size:17.5px;font-weight:700;letter-spacing:3px;line-height:1.2;
  background:linear-gradient(90deg,#9cc4ff,#c4b2ff 55%,#f0b6c8);-webkit-background-clip:text;background-clip:text;color:transparent}
#title .sub{font-size:11px;color:var(--ink3);margin-top:1px;display:flex;gap:8px;align-items:center;flex-wrap:wrap}
#title .sub b{color:var(--ink2);font-weight:600}
.bo{font-size:10.5px;color:#d8a24a;background:rgba(165,106,0,.18);border:1px solid rgba(165,106,0,.4);
  padding:1px 8px;border-radius:999px;white-space:nowrap}
#kpi{margin-left:auto;display:flex;gap:8px}
.ktile{background:var(--panel);backdrop-filter:blur(14px);border:1px solid var(--line);border-radius:var(--r-md);
  padding:6px 14px;text-align:center;min-width:86px}
.ktile .kl{font-size:10.5px;color:var(--ink3);letter-spacing:1px}
.ktile .kv{font-size:18px;font-weight:700;line-height:1.25;letter-spacing:.5px}

/* ── 左侧悬浮面板 ── */
#panel{position:absolute;left:14px;top:70px;bottom:14px;width:392px;z-index:15;display:flex;flex-direction:column;
  background:var(--panel);backdrop-filter:blur(18px);-webkit-backdrop-filter:blur(18px);
  border:1px solid var(--line);border-radius:var(--r-lg);
  box-shadow:0 18px 50px rgba(3,8,24,.55), inset 0 1px 0 rgba(255,255,255,.06);
  transition:transform .32s cubic-bezier(.4,0,.2,1),opacity .32s}
body.collapsed #panel{transform:translateX(-118%);opacity:0;pointer-events:none}
#backdrop{position:fixed;inset:0;background:rgba(4,8,20,.5);z-index:14;display:none}
body.panel-open #backdrop{display:block}

/* 面板：搜索区 */
#ctrl{padding:14px 14px 12px;display:flex;flex-direction:column;gap:10px;border-bottom:1px solid var(--hair)}
.row{display:flex;gap:8px;align-items:stretch}
.fld{position:relative;flex:1;min-width:0}
.fld label{position:absolute;left:11px;top:-8px;font-size:10px;color:var(--ink3);background:#111a35;
  padding:0 6px;border-radius:5px;z-index:2;letter-spacing:.5px}
.fld input{width:100%;background:var(--panel2);border:1px solid var(--line);border-radius:11px;
  color:var(--ink);padding:9px 11px;font-size:14px;outline:none;transition:border-color .15s, box-shadow .15s}
.fld input::placeholder{color:var(--ink3)}
.fld input:focus{border-color:var(--ac);box-shadow:0 0 0 3px rgba(78,142,233,.18)}
.fld.shake input{animation:shake .35s}
@keyframes shake{25%{transform:translateX(-4px)}50%{transform:translateX(4px)}75%{transform:translateX(-2px)}}
#swap{background:var(--panel2);border:1px solid var(--line);color:var(--ink2);border-radius:11px;
  width:38px;flex:none;cursor:pointer;font-size:16px;transition:.18s;align-self:center;height:38px}
#swap:hover{color:var(--ink);border-color:var(--ac);box-shadow:0 0 0 3px rgba(78,142,233,.15)}
#swap.spin{transform:rotate(180deg)}
#swap i{display:block;font-style:normal;transition:transform .3s}
#sugg{position:absolute;left:0;right:0;top:calc(100% + 6px);background:rgba(18,27,54,.96);backdrop-filter:blur(16px);
  border:1px solid var(--line);border-radius:var(--r-md);overflow:auto;display:none;z-index:40;
  box-shadow:0 14px 40px rgba(3,8,24,.6);max-height:262px}
#sugg .sg{padding:8px 12px;cursor:pointer;font-size:13.5px;display:flex;align-items:center;gap:8px}
#sugg .sg:hover,#sugg .sg.on{background:rgba(78,142,233,.16)}
#sugg .tag{font-size:10px;padding:1px 6px;border-radius:5px;flex:none;letter-spacing:1px}
#sugg .tag.p{color:#9cc4ff;background:rgba(78,142,233,.16);border:1px solid rgba(78,142,233,.35)}
#sugg .tag.c{color:#9fe6cf;background:rgba(13,148,136,.16);border:1px solid rgba(13,148,136,.4)}
#sugg .k{color:var(--ink3);font-size:11px;margin-left:auto}
/* 产品 chips */
.chips{display:flex;gap:7px;flex-wrap:wrap}
.chip{display:inline-flex;align-items:center;gap:6px;background:var(--panel2);border:1px solid var(--line);
  border-radius:999px;padding:4.5px 12px;font-size:12.5px;cursor:pointer;user-select:none;color:var(--ink2);transition:.15s}
.chip .dot{width:9px;height:9px;border-radius:50%;box-shadow:0 0 6px currentColor}
.chip.on{color:var(--ink);background:rgba(78,142,233,.14)}
.chip:hover{border-color:rgba(148,170,255,.3)}
/* 行控件 */
.orow{display:flex;align-items:center;gap:8px;flex-wrap:wrap;font-size:12.5px;color:var(--ink2)}
.tog{display:inline-flex;align-items:center;gap:7px;cursor:pointer;user-select:none}
.tog input[type=date]{background:var(--panel2);border:1px solid var(--line);border-radius:8px;color:var(--ink);
  padding:4px 8px;font-size:12px;outline:none}
.tog input[type=date]:focus{border-color:var(--ac)}
.sw{position:relative;width:34px;height:19px;flex:none}
.sw input{position:absolute;opacity:0;inset:0;cursor:pointer;margin:0}
.sw i{position:absolute;inset:0;border-radius:999px;background:var(--track);transition:.2s;border:1px solid var(--line)}
.sw i::after{content:"";position:absolute;left:2px;top:2px;width:13px;height:13px;border-radius:50%;
  background:#8b98c4;transition:.2s}
.sw input:checked+i{background:rgba(78,142,233,.45);border-color:var(--ac)}
.sw input:checked+i::after{transform:translateX(15px);background:#fff}
.qd{display:flex;gap:6px;flex-wrap:wrap}
.qd button{background:var(--panel2);border:1px solid var(--line);color:var(--ink2);border-radius:999px;
  padding:3px 11px;font-size:11.5px;cursor:pointer;transition:.15s}
.qd button:hover{color:var(--ink);border-color:var(--ac)}
.qd button.on{color:#fff;background:rgba(78,142,233,.3);border-color:var(--ac)}
.linkbtn{background:rgba(78,142,233,.14);border:1px solid rgba(78,142,233,.4);color:#9cc4ff;
  border-radius:999px;padding:6px 16px;font-size:12px;cursor:pointer;transition:.15s;margin-top:4px}
.linkbtn:hover{background:rgba(78,142,233,.26);color:#fff}
/* 筛选条件栏：可单独移除的标签 + 清空全部 */
#fbar{display:none;flex-wrap:wrap;gap:6px;align-items:center;padding:9px 14px 2px;
  border-bottom:1px solid var(--hair)}
.ftag{display:inline-flex;align-items:center;gap:6px;background:rgba(78,142,233,.14);
  border:1px solid rgba(78,142,233,.42);color:#c9dcff;border-radius:999px;padding:3px 7px 3px 11px;
  font-size:11.5px;cursor:pointer;transition:.15s;user-select:none}
.ftag i{font-style:normal;width:15px;height:15px;border-radius:50%;background:rgba(255,255,255,.1);
  display:grid;place-items:center;font-size:9.5px;color:var(--ink2);transition:.15s}
.ftag:hover{background:rgba(232,80,88,.16);border-color:var(--p666);color:#ffd9db}
.ftag:hover i{background:var(--p666);color:#fff}
.fclear{background:transparent;border:1px dashed var(--line);color:var(--ink3);border-radius:999px;
  padding:3.5px 12px;font-size:11.5px;cursor:pointer;transition:.15s;margin-left:2px}
.fclear:hover{color:#ffd9db;border-color:var(--p666)}

/* 面板：结果列表 */
#res{flex:1;overflow-y:auto;padding:10px 12px 16px;scrollbar-width:thin;scrollbar-color:#2a3a68 transparent}
#res::-webkit-scrollbar{width:8px}
#res::-webkit-scrollbar-thumb{background:#2a3a68;border-radius:4px}
#empty{padding:28px 18px;text-align:center;color:var(--ink3);font-size:12.5px;line-height:2}
#empty .big{font-size:34px;opacity:.6;display:block;margin-bottom:4px}
.grp{position:sticky;top:-10px;z-index:3;margin:8px -4px 4px;padding:6px 8px;font-size:13px;color:#9cc4ff;
  font-weight:700;letter-spacing:1px;display:flex;align-items:baseline;gap:7px;
  background:linear-gradient(180deg,rgba(15,23,46,.97) 80%,transparent)}
.grp .cnt{font-weight:400;color:var(--ink3);font-size:11px}
.it{padding:8px 10px;border-radius:var(--r-sm);cursor:pointer;display:flex;flex-wrap:wrap;gap:3px 10px;
  align-items:baseline;transition:background .12s;border:1px solid transparent}
.it:hover{background:rgba(78,142,233,.09);border-color:rgba(78,142,233,.22)}
.it .no{font-weight:700;color:#d5e2ff;min-width:66px;font-size:13.5px}
.it .al{color:var(--ink3);font-size:11px;font-weight:400;margin-left:5px}
.it .tm{color:var(--ink2);font-size:12.5px;font-variant-numeric:tabular-nums}
.it .rt{font-size:12px;color:#8fa3d6}
.it .rt i{font-style:normal;color:var(--ink3)}
.it .tags{display:flex;gap:5px;flex-wrap:wrap}
.pd{display:inline-flex;align-items:center;gap:5px;font-size:11px;padding:1.5px 8px;border-radius:999px;
  background:rgba(255,255,255,.045);border:1px solid var(--hair);color:var(--ink2)}
.pd .dot{width:7px;height:7px;border-radius:50%}
.wd{font-size:11px;padding:1.5px 8px;border-radius:999px;background:rgba(255,255,255,.045);
  border:1px solid var(--hair);color:var(--ink3)}
.it .rr{width:100%;font-size:10.8px;color:#66719b;font-variant-numeric:tabular-nums}

/* 面板：统计条 */
#stat{border-top:1px solid var(--hair);padding:10px 14px 12px}
#stat .sr{font-size:12px;color:var(--ink2)}
#stat .sr b{color:var(--ink);font-weight:700}
.bt{font-size:11px;color:var(--ink3);margin:8px 0 5px;letter-spacing:1px}
.brow{display:flex;align-items:center;gap:8px;margin:4px 0}
.brow .bl{width:108px;flex:none;font-size:11.5px;color:var(--ink2);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.brow .btrack{flex:1;height:10px;background:var(--track);border-radius:0 4px 4px 0;overflow:hidden;position:relative}
.brow .btrack i{display:block;height:100%;background:var(--bar);border-radius:0 4px 4px 0;
  transition:width .5s cubic-bezier(.4,0,.2,1)}
.brow .bv{width:30px;flex:none;text-align:right;font-size:11.5px;color:var(--ink2);font-variant-numeric:tabular-nums}

/* ── 地图 ── */
#mapwrap{position:fixed;inset:0;z-index:1}
svg#map{width:100%;height:100%;display:block;cursor:grab;touch-action:none}
svg#map.drag{cursor:grabbing}
.grat{stroke:#1a2547;stroke-width:.7;opacity:.55}
.prov{stroke:#2a3a66;stroke-width:.55;transition:filter .18s;cursor:pointer}
.prov:hover{filter:brightness(1.35)}
.prov.selF{stroke:#4e8ee9;stroke-width:1.4}
.prov.selT{stroke:#8f7bff;stroke-width:1.4}
.arc{fill:none;opacity:.30;pointer-events:stroke;cursor:pointer;transition:opacity .15s}
.arc:hover{opacity:.95}
.arc.sel{opacity:.95;stroke-dasharray:7 8;animation:dashflow 1.1s linear infinite}
@keyframes dashflow{to{stroke-dashoffset:-15}}
#hl{fill:none;stroke:#fff;stroke-width:2.4;opacity:.9}
.apc{fill:#9fb6e8;stroke:#0d1428;stroke-width:1.2;cursor:pointer;transition:fill .15s}
.apc:hover,.apc.end{fill:#fff}
.halo{fill:none;stroke:#9cc4ff;stroke-width:1.6;transform-box:fill-box;transform-origin:center;
  animation:pulse 2.2s ease-out infinite;pointer-events:none}
@keyframes pulse{0%{transform:scale(1);opacity:.65}75%{transform:scale(3.2);opacity:0}100%{opacity:0}}
.apl{fill:#93a0c8;font-size:10.5px;letter-spacing:.5px;
  font-family:"FFL Serif","Songti SC","STSong","SimSun","Noto Serif CJK SC",serif;
  paint-order:stroke;stroke:#0a0f1e;stroke-width:2.6px;pointer-events:none}
.plane{fill:#fff;opacity:.95;filter:drop-shadow(0 0 4px rgba(255,255,255,.6))}

/* 工具栏 */
#tools{position:absolute;right:14px;top:70px;z-index:16;display:flex;flex-direction:column;gap:8px}
#tools button{width:40px;height:40px;border-radius:12px;background:var(--panel);backdrop-filter:blur(14px);
  border:1px solid var(--line);color:var(--ink2);cursor:pointer;font-size:16px;display:grid;place-items:center;
  transition:.15s;box-shadow:0 6px 20px rgba(3,8,24,.4)}
#tools button:hover{color:var(--ink);border-color:var(--ac)}
#tools button.wide{width:auto;padding:0 13px;font-size:12.5px;gap:6px;display:flex;align-items:center}

/* 图例 */
#legend{position:absolute;right:14px;bottom:14px;z-index:16;background:rgba(15,23,46,.82);backdrop-filter:blur(14px);
  border:1px solid var(--line);border-radius:var(--r-md);padding:11px 14px;font-size:11.5px;color:var(--ink2);
  box-shadow:0 8px 26px rgba(3,8,24,.45)}
#legend .lt{font-size:10.5px;color:var(--ink3);letter-spacing:1px;margin-bottom:5px}
#legend .l{display:flex;align-items:center;gap:7px;margin:3px 0}
#legend .d{width:15px;height:3px;border-radius:2px}
#legend .sep{height:1px;background:var(--hair);margin:7px 0}
#legend .pr{display:flex;align-items:center;gap:4px}
#legend .pr i{width:13px;height:9px;border-radius:2px;display:inline-block}
#legend .note{color:var(--ink3);font-size:10.5px;margin-top:5px}
#credit{position:absolute;left:16px;bottom:12px;z-index:5;color:#4d5983;font-size:10.5px;pointer-events:none}
#zoomtip{position:absolute;left:50%;transform:translateX(-50%);bottom:16px;color:var(--ink2);font-size:11.5px;
  background:rgba(15,23,46,.85);border:1px solid var(--line);padding:6px 16px;border-radius:999px;z-index:16;
  backdrop-filter:blur(10px);transition:opacity .5s;white-space:nowrap}
#zoomtip.off{opacity:0;pointer-events:none}

/* 提示浮层 */
#tip{position:fixed;background:rgba(18,27,54,.96);backdrop-filter:blur(12px);border:1px solid var(--line);
  border-radius:var(--r-md);padding:9px 13px;font-size:12.5px;pointer-events:none;display:none;z-index:60;
  box-shadow:0 14px 40px rgba(3,8,24,.6);max-width:360px}
#tip .t{font-weight:700;margin-bottom:3px;font-size:13px}
#tip .s{color:var(--ink2)}
#tip .m{margin-top:3px}
#menu{position:fixed;background:rgba(18,27,54,.97);border:1px solid var(--line);border-radius:var(--r-md);
  overflow:hidden;display:none;z-index:60;box-shadow:0 14px 40px rgba(3,8,24,.6);min-width:168px}
#menu div{padding:9px 15px;cursor:pointer;font-size:13px}
#menu div:hover{background:rgba(78,142,233,.16)}
#toast{position:fixed;left:50%;bottom:58px;transform:translate(-50%,16px);background:rgba(18,27,54,.95);
  border:1px solid var(--line);border-radius:999px;padding:8px 20px;font-size:13px;z-index:70;opacity:0;
  pointer-events:none;transition:.28s;box-shadow:0 10px 30px rgba(3,8,24,.5)}
#toast.on{opacity:1;transform:translate(-50%,0)}

/* 启动加载 */
#boot{position:fixed;inset:0;z-index:100;background:var(--bg);display:grid;place-items:center;transition:opacity .45s}
#boot.off{opacity:0;pointer-events:none}
#boot .bx{text-align:center}
.spin{width:44px;height:44px;margin:0 auto 16px;border-radius:50%;border:3px solid #1e2c56;
  border-top-color:var(--ac);animation:rot 1s linear infinite}
@keyframes rot{to{transform:rotate(360deg)}}
#boot .t1{font-size:15px;color:var(--ink2);letter-spacing:2px}
#boot .t2{font-size:11px;color:var(--ink3);margin-top:6px}

/* 响应式 */
@media (max-width:900px){
  #kpi{display:none}
}
@media (max-width:760px){
  #panel{left:10px;right:10px;top:auto;bottom:10px;width:auto;max-height:62vh;transform:translateY(115%)}
  body.panel-open #panel{transform:translateY(0)}
  body.collapsed #panel{transform:translateY(115%)}
  #tools{top:64px}
  #legend{display:none}
  #zoomtip{display:none}
  #credit{display:none}
}
</style>
</head>
<body>
<div id="space"></div>

<div id="topbar">
  <div id="logo">✈</div>
  <div id="title">
    <h1>飞飞乐航线星图</h1>
    <div class="sub">海航随心飞 <b>666 / 2666 / 66666</b> · 长龙 <b>499</b>
      ｜ 可售窗口 <b id="win"></b> <span id="bobox"></span></div>
  </div>
  <div id="kpi">
    <div class="ktile"><div class="kl">航班</div><div class="kv" id="kF" data-n="0">0</div></div>
    <div class="ktile"><div class="kl">可售段</div><div class="kv" id="kS" data-n="0">0</div></div>
    <div class="ktile"><div class="kl">机场</div><div class="kv" id="kA" data-n="0">0</div></div>
    <div class="ktile"><div class="kl">可售天数</div><div class="kv" id="kD" data-n="0">0</div></div>
  </div>
</div>

<div id="backdrop"></div>

<div id="panel">
  <div id="ctrl">
    <div class="row">
      <div class="fld"><label>出发 · 省 / 市 / 别名 / 拼音</label>
        <input id="from" autocomplete="off" placeholder="广东 · 潮汕 · banna">
        <div id="suggF" class="sugg" role="listbox"></div></div>
      <button id="swap" title="交换出发 / 到达"><i>⇅</i></button>
      <div class="fld"><label>到达 · 省 / 市 / 别名 / 拼音</label>
        <input id="to" autocomplete="off" placeholder="云南 · bj">
        <div id="suggT" class="sugg" role="listbox"></div></div>
    </div>
    <div class="chips" id="prods"></div>
    <div class="orow">
      <label class="tog">📅 <input type="date" id="date" min="__MINDATE__" max="__MAXDATE__"></label>
      <div class="qd" id="qdates"></div>
      <label class="tog" style="margin-left:auto">只看直飞
        <span class="sw"><input type="checkbox" id="direct"><i></i></span></label>
    </div>
  </div>
  <div id="fbar"></div>
  <div id="res">
    <div id="empty"><span class="big">🛫</span>
      在上方选出发 / 到达，或直接<br>
      <b style="color:var(--ink2)">点地图上的省份 / 机场 / 航线</b><br><br>
      <span style="font-size:11.5px">底表口径：可售 span（经停自动拆段）<br>
      666 / 2666 已扣除春运黑出日期</span></div>
  </div>
  <div id="stat"></div>
</div>

<div id="mapwrap">
  <svg id="map">
    <defs>
      <filter id="glow" x="-40%" y="-40%" width="180%" height="180%">
        <feGaussianBlur stdDeviation="2.4" result="b"/>
        <feMerge><feMergeNode in="b"/><feMergeNode in="SourceGraphic"/></feMerge>
      </filter>
    </defs>
    <g id="gGrat"></g><g id="gProv"></g><g id="gArc"></g><g id="gAp"></g>
    <path id="hl" d="" filter="url(#glow)"/><g id="gPlane"></g>
  </svg>
</div>

<div id="tools">
  <button id="collapse" title="收起 / 展开面板">☰</button>
  <button id="lucky" title="随机挑一条航线" class="wide">🎲 手气不错</button>
  <button id="zin" title="放大">＋</button>
  <button id="zout" title="缩小">－</button>
  <button id="zhome" title="复位视图">⌂</button>
</div>

<div id="legend"></div>
<div id="credit">底表 __GENERATED__ · 数据源 HNA666-flight-map · 全离线可查</div>
<div id="zoomtip">滚轮缩放 · 拖动平移 · 双击放大 · 点省份 / 机场设出发到达 · 点航线看班次</div>

<div id="tip"></div>
<div id="menu"></div>
<div id="toast"></div>

<div id="boot"><div class="bx">
  <div class="spin"></div>
  <div class="t1">展开航线底表 …</div>
  <div class="t2">全部数据内嵌本页 · 离线运行</div>
</div></div>

<script id="pay" type="application/gzip+base64">__PAYLOAD__</script>
<script id="geo" type="application/gzip+base64">__GEO__</script>
<script>
"use strict";
const $ = s => document.querySelector(s);
const NS = "http://www.w3.org/2000/svg";
async function unpack(id){
  const b = Uint8Array.from(atob(document.getElementById(id).textContent.trim()), c => c.charCodeAt(0));
  const st = new Blob([b]).stream().pipeThrough(new DecompressionStream('gzip'));
  return await new Response(st).json();
}
const hexRGB = h => [parseInt(h.slice(1,3),16), parseInt(h.slice(3,5),16), parseInt(h.slice(5,7),16)];
const hexA = (h,a) => `rgba(${hexRGB(h).join(",")},${a})`;

/* ── 状态 ── */
let D, GEO, AIRP;
let S = {fk:null,fv:null,tk:null,tv:null,prods:new Set(),date:null,direct:false};
let VB, VB0, PROVCITY = {}, ARC_AGG = new Map(), SEL_ARC = null, introDone = false;
let twRaf = 0;

/* ── 工具 ── */
function toast(msg, ms=1900){
  const t=$("#toast"); t.textContent=msg; t.classList.add("on");
  clearTimeout(t._h); t._h=setTimeout(()=>t.classList.remove("on"), ms);
}
function resolve(t){
  t = t.trim().toLowerCase(); if(!t) return null;
  const hits = [];
  for(const [k,v,alias,full,ini] of D.pinyin){
    if(t===v.toLowerCase()||t===alias||t===full||(ini&&t===ini)) return {k,v};
    if(v.toLowerCase().includes(t)||full.includes(t)||alias.includes(t)) hits.push([k,v]);
  }
  if(hits.length===1) return {k:hits[0][0],v:hits[0][1]};
  if(hits.length>1) return {k:"multi",v:hits.map(h=>h[1]).slice(0,8)};
  return null;
}
function suggest(t){
  t = t.trim().toLowerCase(); if(!t) return [];
  const out=[];
  for(const [k,v,alias,full,ini] of D.pinyin){
    if(t===v.toLowerCase()||t===alias) continue;
    if(v.toLowerCase().includes(t)||full.startsWith(t)||alias.startsWith(t)) out.push([k,v,alias||full]);
    if(out.length>=9) break;
  }
  return out;
}
function citiesOf(kind,val){
  if(kind==="p"){ const s=new Set(); for(const a of AIRP) if(a[2]===val) s.add(a[1]); return s; }
  if(kind==="c") return new Set([val]);
  return new Set();
}
function inRuns(flat, day){
  for(let i=0;i<flat.length;i+=2){ if(day>=flat[i] && day<=flat[i+1]) return true; }
  return false;
}
function daysToRuns(flat){ const rs=[]; for(let i=0;i<flat.length;i+=2) rs.push([flat[i],flat[i+1]]); return rs; }
function weekdayText(flat){
  const wd = new Set(); let cnt = 0;
  for(let i=0;i<flat.length;i+=2){
    for(let dd=flat[i]; dd<=flat[i+1] && cnt<200; dd++,cnt++){
      wd.add((new Date(D.min_date+"T00:00:00").getDay()+dd)%7);
    }
  }
  const nm="日一二三四五六";
  if(wd.size>=6) return "每日";
  return "周"+[...wd].sort((a,b)=>(a===0?7:a)-(b===0?7:b)).map(x=>nm[x]).join("");
}
function matchSpans(){
  const out=[];
  const fc = S.fv? citiesOf(S.fk,S.fv):null, tc = S.tv? citiesOf(S.tk,S.tv):null;
  const want = [...S.prods];
  const day = S.date? Math.round((new Date(S.date+"T00:00:00")-new Date(D.min_date+"T00:00:00"))/86400000) : null;
  for(const [fi,fa,ta,dep,arr,runs] of D.spans){
    const route = D.flights[fi][3];
    if(S.direct && !(fa===route[0] && ta===route[route.length-1] && route.length===2)) continue;
    if(fc && !fc.has(AIRP[fa][1])) continue;
    if(tc && !tc.has(AIRP[ta][1])) continue;
    let rr = runs.filter(([pi])=>want.length===0||want.includes(pi));
    if(!rr.length) continue;
    if(day!==null){
      rr = rr.map(([pi,flat])=>[pi,flat]).filter(([pi,flat])=>inRuns(flat,day));
      if(!rr.length) continue;
    }
    out.push([fi,fa,ta,dep,arr,rr]);
  }
  return out;
}

/* ── 投影 ── */
let SC=1, OX=0, OY=0;
const mercX = lon => lon*Math.PI/180;
const mercY = lat => -Math.log(Math.tan(Math.PI/4 + lat*Math.PI/360));
function fitProj(){
  let x0=1e9,y0=1e9,x1=-1e9,y1=-1e9;
  for(const g of GEO) for(const ring of g.rings) for(const p of ring){
    const x=mercX(p[0]), y=mercY(p[1]);
    if(x<x0)x0=x; if(x>x1)x1=x; if(y<y0)y0=y; if(y>y1)y1=y;
  }
  SC = 980/(x1-x0); OX = -x0*SC + 10; OY = -y0*SC + 10;
  VB = {x:0,y:0,w:1000,h:(y1-y0)*SC+20};
  VB0 = {...VB};
  centerHome();
}
function centerHome(){
  const svg=$("#map"), pw = document.body.classList.contains("collapsed")?0:392+28;
  const avail = Math.max(200, svg.clientWidth - pw);
  const k = avail/svg.clientWidth;
  VB.x -= VB.w*k*0.5; VB.w += VB.w*k;
  VB0 = {...VB};
}
const px = (lon,lat)=>[mercX(lon)*SC+OX, mercY(lat)*SC+OY];
function ringPath(ring){
  let d="";
  for(let i=0;i<ring.length;i++){
    const [x,y]=px(ring[i][0],ring[i][1]);
    d += (i?"L":"M")+x.toFixed(1)+" "+y.toFixed(1);
  }
  return d+"Z";
}
function arcPath(x1,y1,x2,y2){
  const dx=x2-x1, dy=y2-y1, dist=Math.hypot(dx,dy);
  const mx=(x1+x2)/2 - dy/dist*dist*0.15, my=(y1+y2)/2 + dx/dist*dist*0.15;
  return `M${x1.toFixed(1)} ${y1.toFixed(1)} Q${mx.toFixed(1)} ${my.toFixed(1)} ${x2.toFixed(1)} ${y2.toFixed(1)}`;
}

/* viewBox 补间 */
function tweenVB(t, ms=480){
  cancelAnimationFrame(twRaf);
  const f={...VB}, st=performance.now();
  const ease=u=>u<.5?4*u*u*u:1-Math.pow(-2*u+2,3)/2;
  (function step(now){
    const u=Math.min(1,(now-st)/ms), e=ease(u);
    VB={x:f.x+(t.x-f.x)*e, y:f.y+(t.y-f.y)*e, w:f.w+(t.w-f.w)*e, h:f.h+(t.h-f.h)*e};
    $("#map").setAttribute("viewBox",`${VB.x} ${VB.y} ${VB.w} ${VB.h}`);
    if(u<1) twRaf=requestAnimationFrame(step);
  })(st);
}
function focusPts(pts, pad=110){
  if(!pts.length) return;
  let x0=1e9,y0=1e9,x1=-1e9,y1=-1e9;
  for(const [x,y] of pts){ if(x<x0)x0=x; if(x>x1)x1=x; if(y<y0)y0=y; if(y>y1)y1=y; }
  let w=Math.max(x1-x0+pad*2, 260), h=w*VB.h/VB.w;
  const cx=(x0+x1)/2, cy=(y0+y1)/2;
  tweenVB({x:cx-w/2, y:cy-h/2, w, h}, 560);
}
function zoomAt(fx, fy, k){
  const svg=$("#map");
  const mx=VB.x+fx/svg.clientWidth*VB.w, my=VB.y+fy/svg.clientHeight*VB.h;
  const nw=Math.min(Math.max(VB.w*k, 90), VB0.w*3.2);
  const r=nw/VB.w;
  tweenVB({x:mx-(mx-VB.x)*r, y:my-(my-VB.y)*r, w:nw, h:VB.h*r}, 260);
}

/* ── 地图渲染 ── */
const RAMP = ["#18355c","#1d4170","#235089","#2a62a8"]; // 省 choropleth：通航机场数 1 / 3 / 6 / 10+
function provBin(n){ return n>=10?3 : n>=6?2 : n>=3?1 : n>=1?0 : -1; }
function drawMap(){
  const svg=$("#map");
  svg.setAttribute("viewBox",`${VB.x} ${VB.y} ${VB.w} ${VB.h}`);
  // 经纬网
  const gg=$("#gGrat");
  if(!gg.hasChildNodes()){
    for(let lon=80; lon<=130; lon+=10){
      const l=document.createElementNS(NS,"line");
      const [xa,ya]=px(lon,16), [xb,yb]=px(lon,56);
      l.setAttribute("x1",xa.toFixed(0)); l.setAttribute("y1",ya.toFixed(0));
      l.setAttribute("x2",xb.toFixed(0)); l.setAttribute("y2",yb.toFixed(0));
      l.setAttribute("class","grat"); gg.appendChild(l);
    }
    for(let lat=20; lat<=50; lat+=10){
      const l=document.createElementNS(NS,"line");
      const [xa,ya]=px(72,lat), [xb,yb]=px(136,lat);
      l.setAttribute("x1",xa.toFixed(0)); l.setAttribute("y1",ya.toFixed(0));
      l.setAttribute("x2",xb.toFixed(0)); l.setAttribute("y2",yb.toFixed(0));
      l.setAttribute("class","grat"); gg.appendChild(l);
    }
  }
  const gp=$("#gProv");
  if(!gp.hasChildNodes()){
    for(const g of GEO){
      const cities = PROVCITY[g.name]||[];
      const p=document.createElementNS(NS,"path");
      p.setAttribute("d", g.rings.map(ringPath).join(" "));
      const b=provBin(cities.length);
      p.style.fill = b>=0? RAMP[b] : "#101828";   // inline style，避免被 .prov 类样式覆盖
      p.setAttribute("class","prov"+(cities.length?"":" none"));
      p.dataset.name=g.name;
      p.addEventListener("click",e=>{e.stopPropagation();provMenu(e,g.name,cities.length>0);});
      p.addEventListener("mousemove",e=>{
        const list=cities.slice(0,6).join(" · ")+(cities.length>6?" …":"");
        showTip(e,`<div class="t">${g.name}</div><div class="s">${cities.length?
          cities.length+" 个通航城市<br>"+list:"无通航机场"}</div>
          <div class="s m">点击 → 设出发 / 到达</div>`);});
      p.addEventListener("mouseleave",hideTip);
      gp.appendChild(p);
    }
    const gap=$("#gAp");
    for(let k=0;k<AIRP.length;k++){
      const [name,city,prov,lat,lon]=AIRP[k];
      const [x,y]=px(lon,lat);
      const c=document.createElementNS(NS,"circle");
      c.setAttribute("cx",x.toFixed(1)); c.setAttribute("cy",y.toFixed(1)); c.setAttribute("r",2.4);
      c.setAttribute("class","apc"); c.dataset.k=k; c.dataset.city=city;
      c.addEventListener("click",e=>{e.stopPropagation();provMenu(e,city,true);});
      c.addEventListener("mousemove",e=>showTip(e,`<div class="t">${city} · ${prov}</div>
        <div class="s">${name}</div><div class="s m">点击 → 设出发 / 到达</div>`));
      c.addEventListener("mouseleave",hideTip);
      gap.appendChild(c);
      if(!gap.querySelector(`[data-c="${city}"]`)){
        const t=document.createElementNS(NS,"text");
        t.setAttribute("x",x+5); t.setAttribute("y",y-4);
        t.setAttribute("class","apl"); t.dataset.c=city;
        t.textContent = city.length>4? city.slice(0,4):city;
        gap.appendChild(t);
      }
    }
  }
  drawArcs();
  markSel();
}
function drawArcs(){
  const ga=$("#gArc"); ga.innerHTML="";
  $("#gPlane").innerHTML="";
  document.querySelectorAll(".halo").forEach(h=>h.remove());
  ARC_AGG = new Map();
  const agg = {};
  for(const [fi,fa,ta,dep,arr,rr] of matchSpans()){
    const key=fa+"→"+ta;
    (agg[key]=agg[key]||{fa:+fa,ta:+ta,n:0,pc:{}}).n++;
    for(const [pi] of rr) agg[key].pc[pi]=(agg[key].pc[pi]||0)+1;
  }
  const keys=Object.keys(agg);
  let selKey=null, selN=0;
  keys.forEach((key,i)=>{
    const a=agg[key];
    const p1=px(AIRP[a.fa][4],AIRP[a.fa][3]), p2=px(AIRP[a.ta][4],AIRP[a.ta][3]);
    const dom=+Object.keys(a.pc).sort((x,y)=>a.pc[y]-a.pc[x])[0];
    const col=D.products[dom][2];
    const p=document.createElementNS(NS,"path");
    p.setAttribute("d",arcPath(p1[0],p1[1],p2[0],p2[1]));
    p.setAttribute("stroke",col);
    p.setAttribute("stroke-width",Math.min(3.4,1.15+Math.log2(a.n)*.42).toFixed(2));
    p.setAttribute("stroke-linecap","round");
    p.setAttribute("class","arc");
    p.setAttribute("id","ar"+i);
    p.addEventListener("click",e=>{e.stopPropagation();
      setField("from",AIRP[a.fa][1]); setField("to",AIRP[a.ta][1]); apply({focus:true});});
    p.addEventListener("mousemove",e=>{
      p.style.opacity=.95;
      showTip(e,`<div class="t">${AIRP[a.fa][0].split("/")[0]} → ${AIRP[a.ta][0].split("/")[0]}</div>
       <div class="s">${a.n} 个可售段</div>
       <div class="s m">${Object.keys(a.pc).map(pi=>
         `<span class="pd"><span class="dot" style="background:${D.products[pi][2]}"></span>${D.products[pi][1]} × ${a.pc[pi]}</span>`).join(" ")}</div>
       <div class="s m">点击 → 按此航线筛选</div>`);});
    p.addEventListener("mouseleave",()=>{p.style.opacity="";hideTip();});
    ga.appendChild(p);
    if(a.n>selN){selN=a.n;selKey=key;}
    ARC_AGG.set(key,a);
  });
  // 首次入场：弧线生长动画
  if(!introDone && keys.length){
    const arcs=ga.children;
    for(let i=0;i<arcs.length;i++){
      const p=arcs[i];
      p.setAttribute("pathLength","1");
      p.style.strokeDasharray="1"; p.style.strokeDashoffset="1";
    }
    requestAnimationFrame(()=>requestAnimationFrame(()=>{
      for(let i=0;i<arcs.length;i++){
        const p=arcs[i];
        p.style.transition=`stroke-dashoffset .8s ease ${Math.min(i*2.2,900)}ms`;
        p.style.strokeDashoffset="0";
      }
    }));
    setTimeout(()=>{
      for(const p of arcs){
        p.style.transition=""; p.style.strokeDasharray=""; p.style.strokeDashoffset="";
        p.removeAttribute("pathLength");
      }
      introDone=true; apply();
    },1900);
  }
  // 选中航线：流光虚线 + 小飞机
  SEL_ARC=null;
  if(S.fv&&S.tv&&selKey){
    const a=agg[selKey];
    const el=document.getElementById("ar"+keys.indexOf(selKey));
    if(el){ el.classList.add("sel"); el.setAttribute("filter","url(#glow)"); SEL_ARC=el; setPlane(el,a); }
  }
  // 选中端点机场：脉冲光环
  if(S.fv||S.tv){
    const want=new Set();
    if(S.fv) for(const c of citiesOf(S.fk,S.fv)) want.add(c);
    if(S.tv) for(const c of citiesOf(S.tk,S.tv)) want.add(c);
    const gap=$("#gAp");
    gap.querySelectorAll(".apc").forEach(c=>{
      if(want.has(c.dataset.city)){
        c.classList.add("end");
        const h=document.createElementNS(NS,"circle");
        h.setAttribute("cx",c.getAttribute("cx")); h.setAttribute("cy",c.getAttribute("cy"));
        h.setAttribute("r",4); h.setAttribute("class","halo");
        gap.insertBefore(h,c);
      }
    });
  }
}
function setPlane(el,a){
  const old=$("#plane"); if(old) old.remove();
  if(!el) return;
  const col=a? D.products[+Object.keys(a.pc).sort((x,y)=>a.pc[y]-a.pc[x])[0]][2] : "#fff";
  const pl=document.createElementNS(NS,"path");
  pl.setAttribute("id","plane");
  pl.setAttribute("d","M -3.5 -2.6 L 8.5 0 L -3.5 2.6 L -1 0 Z");
  pl.setAttribute("fill","#fff");
  pl.setAttribute("class","plane");
  pl.style.filter=`drop-shadow(0 0 5px ${hexA(col,.9)})`;
  const am=document.createElementNS(NS,"animateMotion");
  am.setAttribute("dur","4.2s"); am.setAttribute("repeatCount","indefinite");
  am.setAttribute("rotate","auto"); am.setAttribute("keyPoints","0;1"); am.setAttribute("keyTimes","0;1");
  const mp=document.createElementNS(NS,"mpath");
  mp.setAttribute("href","#"+el.id);
  mp.setAttributeNS("http://www.w3.org/1999/xlink","xlink:href","#"+el.id);
  am.appendChild(mp); pl.appendChild(am);
  $("#gPlane").appendChild(pl);
}
function markSel(){
  document.querySelectorAll(".prov").forEach(p=>{
    p.classList.toggle("selF", S.fk==="p"&&S.fv===p.dataset.name);
    p.classList.toggle("selT", S.tk==="p"&&S.tv===p.dataset.name);
  });
}

/* ── 结果列表 ── */
const WDN="日一二三四五六";
function fmtRuns(flat){
  const rs=daysToRuns(flat);
  const f=d=>{const t=new Date(new Date(D.min_date+"T00:00:00").getTime()+d*86400000);
    return (t.getMonth()+1)+"/"+t.getDate();};
  const spans=rs.map(([a,b])=> a===b? f(a) : f(a)+"-"+f(b));
  if(spans.length>4) return spans.slice(0,4).join("  ")+` …共${spans.length}段`;
  return spans.join("  ");
}
function render(spans){
  const el=$("#res");
  const hasSel = !!(S.fv||S.tv);
  // 城市对统计（列表渲染与否都算，供底部 Top 条形图）
  const pair={};
  for(const s of spans){ const k=AIRP[s[1]][1]+"→"+AIRP[s[2]][1]; pair[k]=(pair[k]||0)+1; }
  const top=Object.entries(pair).sort((a,b)=>b[1]-a[1]).slice(0,5);
  const mx=top[0]?top[0][1]:1;
  const statHTML=`<div class="sr">命中 <b>${spans.length.toLocaleString("en-US")}</b> 个可售段 · <b>${Object.keys(pair).length.toLocaleString("en-US")}</b> 个城市对</div>`+
    (top.length>1?"<div class='bt'>热门城市对 TOP "+top.length+"</div>"+top.map(([k,n])=>
      `<div class="brow"><span class="bl">${k}</span><span class="btrack"><i style="width:${(n/mx*100).toFixed(1)}%"></i></span><span class="bv">${n}</span></div>`).join(""):"");
  if(!spans.length){
    el.innerHTML='<div id="empty"><span class="big">🌫️</span>没有命中——<br>放宽产品 / 日期，或换出发到达</div>';
    $("#stat").innerHTML=""; return;
  }
  // 未选出发/到达：不铺全量列表（万级行太重），给引导页
  if(!hasSel && !S.showAll){
    el.innerHTML=`<div id="empty"><span class="big">🛫</span>
      <b style="color:var(--ink2)">全国 ${spans.length.toLocaleString("en-US")} 个可售段都在地图上</b><br>
      搜索框选出发 / 到达，或点地图上的<br>省份 / 机场 / 航线开始筛选<br><br>
      <button class="linkbtn" id="browseAll">↓ 展开全部航班列表</button></div>`;
    $("#stat").innerHTML=statHTML;
    const ba=$("#browseAll");
    if(ba) ba.addEventListener("click",()=>{S.showAll=true;render(matchSpans());});
    return;
  }
  const byCity={};
  for(const s of spans){
    const c=AIRP[s[1]][1];
    (byCity[c]=byCity[c]||[]).push(s);
  }
  const provOf={}; for(const a of AIRP) provOf[a[1]]=a[2];
  let html="", total=0;
  const MAXR=800; let truncated=false;
  outer:
  for(const c of Object.keys(byCity).sort()){
    const seen=new Set(); let gcnt=0;
    let body="";
    for(const [fi,fa,ta,dep,arr,rr] of byCity[c]){
      const f=D.flights[fi], key=f[0]+fa+ta;
      if(seen.has(key)) continue; seen.add(key);
      if(total>=MAXR){ truncated=true; break outer; }
      gcnt++; total++;
      const route=f[3];
      let type="直飞";
      if(!(route[0]===+fa&&route[route.length-1]===+ta&&route.length===2))
        type=route.length===2?"单段":"经停 "+route.slice(1,-1).map(i=>AIRP[i][1]).join("·");
      let allflat=[]; for(const [,flat] of rr) allflat=allflat.concat(flat);
      const wd=weekdayText(allflat);
      const pdots=[...new Set(rr.map(r=>r[0]))].map(pi=>
        `<span class="pd"><span class="dot" style="background:${D.products[pi][2]}"></span>${D.products[pi][1]}</span>`).join("");
      body+=`<div class="it" data-arc="${fa}|${ta}">
        <span class="no">${f[0]}<span class="al">${D.airlines[f[1]]} · ${f[2]}</span></span>
        <span class="tm">${dep}–${arr}</span>
        <span class="rt">${AIRP[fa][0].split("/")[0]} → ${AIRP[ta][0].split("/")[0]} <i>· ${type}</i></span>
        <span class="tags">${pdots}<span class="wd">${wd}</span></span>
        <span class="rr">${fmtRuns(allflat)}</span>
      </div>`;
    }
    html+=`<div class="grp">▸ ${c}<span style="color:var(--ink3);font-weight:400;font-size:11px">${provOf[c]||""}</span>
      <span class="cnt">${gcnt} 班</span></div>`+body;
    if(truncated) break;
  }
  if(truncated) html+=`<div id="empty" style="padding:14px 10px">已显示前 ${total} 段——请用出发 / 到达 / 产品缩小范围</div>`;
  el.innerHTML=html;
  el.querySelectorAll(".it").forEach(it=>{
    it.addEventListener("mouseenter",()=>{
      const [fa,ta]=it.dataset.arc.split("|").map(Number);
      const p1=px(AIRP[fa][4],AIRP[fa][3]), p2=px(AIRP[ta][4],AIRP[ta][3]);
      $("#hl").setAttribute("d",arcPath(p1[0],p1[1],p2[0],p2[1]));
    });
    it.addEventListener("mouseleave",()=>$("#hl").setAttribute("d",""));
  });
  $("#stat").innerHTML=statHTML;
}

function apply(opts={}){
  drawArcs(); render(matchSpans()); markSel();
  if(opts.focus){
    const pts=[...ARC_AGG.values()].flatMap(a=>{
      const p1=px(AIRP[a.fa][4],AIRP[a.fa][3]), p2=px(AIRP[a.ta][4],AIRP[a.ta][3]);
      return [p1,p2];
    });
    if(pts.length) focusPts(pts,140);
  }
}

/* ── 搜索框 ── */
function setField(which, text){
  $(which==="from"?"#from":"#to").value = text;
}
function pickSugg(which,k,v){
  S[which==="from"?"fk":"tk"]=k; S[which==="from"?"fv":"tv"]=v;
  setField(which,v); hideSugg(which); apply();
}
function hideSugg(which){ $(which==="from"?"#suggF":"#suggT").style.display="none"; }
function bindSearch(which){
  const inp = $(which==="from"?"#from":"#to");
  const box = $(which==="from"?"#suggF":"#suggT");
  let idx=-1;
  const renderSg=sg=>{
    box.innerHTML=sg.map(([k,v,note])=>`<div class="sg" role="option" data-k="${k}" data-v="${v}">
      <span class="tag ${k}">${k==="p"?"省":"市"}</span>${v}
      <span class="k">${note||""}</span></div>`).join("");
    box.style.display="block"; idx=-1;
    box.querySelectorAll(".sg").forEach(d=>d.addEventListener("mousedown",e=>{
      e.preventDefault(); pickSugg(which,d.dataset.k,d.dataset.v);
    }));
  };
  inp.addEventListener("input",()=>{
    const t=inp.value.trim();
    if(!t){ box.style.display="none"; return; }
    const sg=suggest(t);
    if(!sg.length){ box.style.display="none"; return; }
    renderSg(sg);
  });
  inp.addEventListener("blur",()=>setTimeout(()=>box.style.display="none",150));
  inp.addEventListener("keydown",e=>{
    const sgs=[...box.querySelectorAll(".sg")];
    if(box.style.display==="block"&&sgs.length){
      if(e.key==="ArrowDown"||e.key==="ArrowUp"){
        e.preventDefault();
        idx=(idx+(e.key==="ArrowDown"?1:-1)+sgs.length)%sgs.length;
        sgs.forEach((d,i)=>d.classList.toggle("on",i===idx));
        return;
      }
      if(e.key==="Enter"&&idx>=0){
        e.preventDefault();
        const d=sgs[idx]; pickSugg(which,d.dataset.k,d.dataset.v); return;
      }
    }
    if(e.key==="Enter"){
      const r=resolve(inp.value);
      const fld=inp.closest(".fld");
      if(!r){ fld.classList.remove("shake"); void fld.offsetWidth; fld.classList.add("shake");
        toast("没找到「"+inp.value+"」——试试拼音或别名"); return; }
      if(r.k==="multi"){
        const sg=suggest(inp.value);
        if(sg.length){ renderSg(sg); return; }
      }
      pickSugg(which, r.k==="multi"?"c":r.k, r.k==="multi"?r.v[0]:r.v);
      if(r.k==="multi") toast("多个匹配，选了第一个："+r.v.join("、"));
    }
    if(e.key==="Escape"){ box.style.display="none"; inp.blur(); }
  });
}

/* ── 地图交互 ── */
function provMenu(e,name,has){
  hideTip();
  if(!has){ hideMenu(); return; }
  const m=$("#menu");
  m.innerHTML=`<div data-a="from">✈ 设为出发：${name}</div><div data-a="to">◉ 设为到达：${name}</div>`;
  m.style.display="block"; m.style.left=Math.min(e.clientX,innerWidth-180)+"px";
  m.style.top=Math.min(e.clientY,innerHeight-100)+"px";
  m.querySelectorAll("div").forEach(d=>d.addEventListener("click",()=>{
    const w=d.dataset.a;
    S[w==="from"?"fk":"tk"]="p"; S[w==="from"?"fv":"tv"]=name;
    setField(w,name); hideMenu(); apply();
  }));
}
function hideMenu(){ $("#menu").style.display="none"; }
function showTip(e,html){ const t=$("#tip"); t.innerHTML=html; t.style.display="block";
  t.style.left=Math.min(e.clientX+14,innerWidth-370)+"px";
  t.style.top=Math.min(e.clientY+14,innerHeight-140)+"px"; }
function hideTip(){ $("#tip").style.display="none"; }

function bindMap(){
  const svg=$("#map");
  svg.addEventListener("click",()=>hideMenu());
  const ptrs=new Map(); let pinch=null, moved=false, lastX=0,lastY=0;
  svg.addEventListener("pointerdown",e=>{
    ptrs.set(e.pointerId,e);
    hideMenu();
    if(ptrs.size===1){ moved=false; lastX=e.clientX; lastY=e.clientY;
      svg.classList.add("drag"); svg.setPointerCapture(e.pointerId); }
    else if(ptrs.size===2){
      const [a,b]=[...ptrs.values()];
      pinch={d:Math.hypot(a.clientX-b.clientX,a.clientY-b.clientY), vb:{...VB}};
    }
    $("#zoomtip").classList.add("off");
  });
  svg.addEventListener("pointermove",e=>{
    if(!ptrs.has(e.pointerId)) return;
    ptrs.set(e.pointerId,e);
    if(pinch&&ptrs.size===2){
      const [a,b]=[...ptrs.values()];
      const d=Math.hypot(a.clientX-b.clientX,a.clientY-b.clientY);
      const k=Math.min(Math.max(pinch.vb.w*(pinch.d/d),90),VB0.w*3.2)/pinch.vb.w;
      const mx=pinch.vb.x+pinch.vb.w/2, my=pinch.vb.y+pinch.vb.h/2;
      VB={x:mx-pinch.vb.w*k/2, y:my-pinch.vb.h*k/2, w:pinch.vb.w*k, h:pinch.vb.h*k};
      svg.setAttribute("viewBox",`${VB.x} ${VB.y} ${VB.w} ${VB.h}`);
      return;
    }
    if(ptrs.size===1){
      const kx=VB.w/svg.clientWidth, ky=VB.h/svg.clientHeight;
      const dx=e.clientX-lastX, dy=e.clientY-lastY;
      if(Math.abs(dx)+Math.abs(dy)>2) moved=true;
      VB.x-=dx*kx; VB.y-=dy*ky;
      lastX=e.clientX; lastY=e.clientY;
      cancelAnimationFrame(twRaf);
      svg.setAttribute("viewBox",`${VB.x} ${VB.y} ${VB.w} ${VB.h}`);
    }
  });
  const up=e=>{ ptrs.delete(e.pointerId); if(ptrs.size<2) pinch=null;
    if(!ptrs.size) svg.classList.remove("drag"); };
  svg.addEventListener("pointerup",up); svg.addEventListener("pointercancel",up);
  svg.addEventListener("wheel",e=>{
    e.preventDefault();
    $("#zoomtip").classList.add("off");
    const k=e.deltaY>0?1.16:1/1.16;
    const r=svg.getBoundingClientRect();
    zoomAt(e.clientX-r.left, e.clientY-r.top, k);
  },{passive:false});
  svg.addEventListener("dblclick",e=>{ e.preventDefault();
    const r=svg.getBoundingClientRect();
    zoomAt(e.clientX-r.left, e.clientY-r.top, 1/1.9); });
}

/* ── 控件 ── */
function lucky(){
  const pairs=[...ARC_AGG.values()];
  const pool = pairs.length? pairs : (()=>{
    const agg={};
    for(const [fi,fa,ta] of D.spans){ const k=fa+"→"+ta; (agg[k]=agg[k]||{fa:+fa,ta:+ta,n:0}).n++; }
    return Object.values(agg);
  })();
  const a=pool[Math.floor(Math.random()*pool.length)];
  S.fk="c"; S.tk="c"; S.fv=AIRP[a.fa][1]; S.tv=AIRP[a.ta][1];
  $("#from").value=S.fv; $("#to").value=S.tv;
  apply({focus:true});
  toast("🎲 "+S.fv+" ⇄ "+S.tv);
}
function bindCtrl(){
  bindSearch("from"); bindSearch("to");
  $("#swap").addEventListener("click",e=>{
    const i=e.currentTarget.querySelector("i");
    i.style.transform="rotate(180deg)";
    setTimeout(()=>i.style.transform="",320);
    [S.fk,S.tk]=[S.tk,S.fk]; [S.fv,S.tv]=[S.tv,S.fv];
    $("#from").value=S.fv||""; $("#to").value=S.tv||""; apply();
  });
  const pc=$("#prods");
  for(let i=0;i<D.products.length;i++){
    const [name,label,col]=D.products[i];
    const c=document.createElement("span");
    c.className="chip"; c.style.color=col;
    c.innerHTML=`<span class="dot" style="background:${col}"></span><span style="color:var(--ink)">${label}</span>`;
    c.title=name;
    c.addEventListener("click",()=>{
      if(S.prods.has(i)){S.prods.delete(i);c.classList.remove("on");}
      else{S.prods.add(i);c.classList.add("on");}
      apply();
    });
    pc.appendChild(c);
  }
  // 快捷日期
  const qd=$("#qdates");
  const lo=new Date(D.min_date+"T00:00:00"), hi=new Date(D.max_date+"T00:00:00");
  const iso=d=>d.getFullYear()+"-"+String(d.getMonth()+1).padStart(2,"0")+"-"+String(d.getDate()).padStart(2,"0");
  const cand=[];
  const today=new Date(); today.setHours(0,0,0,0);
  for(const [lab,off] of [["今天",0],["明天",1]]){
    const d=new Date(today.getTime()+off*86400000);
    if(d>=lo&&d<=hi) cand.push([lab,iso(d)]);
  }
  const sat=new Date(today.getTime()); sat.setDate(sat.getDate()+((6-sat.getDay()+7)%7||7));
  if(sat>=lo&&sat<=hi) cand.push(["周六",iso(sat)]);
  for(const [lab,val] of cand){
    const b=document.createElement("button");
    b.textContent=lab; b.dataset.d=val;
    b.addEventListener("click",()=>{
      if($("#date").value===val&&b.classList.contains("on")){ $("#date").value=""; }
      else $("#date").value=val;
      $("#date").dispatchEvent(new Event("change"));
    });
    qd.appendChild(b);
  }
  $("#date").addEventListener("change",e=>{
    S.date=e.target.value||null;
    qd.querySelectorAll("button").forEach(b=>b.classList.toggle("on",b.dataset.d===S.date));
    apply();
  });
  $("#direct").addEventListener("change",e=>{S.direct=e.target.checked;apply();});
  $("#zin").addEventListener("click",()=>{const s=$("#map");zoomAt(s.clientWidth/2,s.clientHeight/2,1/1.45);});
  $("#zout").addEventListener("click",()=>{const s=$("#map");zoomAt(s.clientWidth/2,s.clientHeight/2,1.45);});
  $("#zhome").addEventListener("click",()=>tweenVB({...VB0},520));
  $("#lucky").addEventListener("click",lucky);
  const resetAll=()=>{
    S={fk:null,fv:null,tk:null,tv:null,prods:new Set(),date:null,direct:false};
    $("#from").value="";$("#to").value="";$("#date").value="";$("#direct").checked=false;
    document.querySelectorAll("#prods .chip").forEach(c=>c.classList.remove("on"));
    qd.querySelectorAll("button").forEach(b=>b.classList.remove("on"));
    $("#hl").setAttribute("d",""); $("#gPlane").innerHTML="";
    tweenVB({...VB0},520); drawArcs(); render(matchSpans()); markSel();
  };
  $("#collapse").addEventListener("click",()=>{
    if(matchMedia("(max-width:760px)").matches) document.body.classList.toggle("panel-open");
    else document.body.classList.toggle("collapsed");
  });
  $("#backdrop").addEventListener("click",()=>document.body.classList.remove("panel-open"));
  addEventListener("keydown",e=>{
    if(e.key==="Escape"){ hideMenu(); hideTip(); document.body.classList.remove("panel-open"); }
  });
}

/* ── KPI 数字滚动 ── */
function countUp(el,n,ms=850){
  const st=performance.now();
  (function step(now){
    const u=Math.min(1,(now-st)/ms), e=1-Math.pow(1-u,3);
    el.textContent=Math.round(n*e).toLocaleString("en-US");
    if(u<1) requestAnimationFrame(step);
  })(st);
}

/* ── 启动 ── */
(async function(){
  D = window.__PRE_D__ || await unpack("pay");
  GEO = (window.__PRE_GEO__ ? window.__PRE_GEO__.provinces : (await unpack("geo")).provinces);
  AIRP = D.airports;
  for(const a of AIRP){
    (PROVCITY[a[2]]=PROVCITY[a[2]]||[]).push(a[1]);
  }
  $("#win").textContent = D.min_date+" ~ "+D.max_date;
  // 黑出只显示与可售窗口重叠的段
  const boAll=D.blackouts.filter(b=>b[1]>=D.min_date && b[0]<=D.max_date);
  $("#bobox").innerHTML=boAll.length?`<span class="bo">黑出 ${boAll.map(b=>{
    const f=x=>x.slice(5).replace("-","/");
    return f(b[0])+"~"+f(b[1]);
  }).join("、")}</span>`:"";
  $("#legend").innerHTML=`<div class="lt">产品</div>`+
    D.products.map((p,i)=>`<div class="l"><span class="d" style="background:${p[2]}"></span>${
      p[0]==="HNA666"?"海航666":p[0]==="HNA2666"?"海航2666":p[0]==="HNA66666"?"海航66666":"长龙499"
    }</div>`).join("")+
    `<div class="sep"></div><div class="lt">省份 · 通航机场数</div>
     <div class="pr">${RAMP.map((c,i)=>`<i style="background:${c}"></i>`).join("")}
     <span style="color:var(--ink3);margin-left:4px">1 · 3 · 6 · 10+</span></div>
     <div class="note">弧线颜色 = 主导产品 · 粗细 = 可售段数</div>`;
  countUp($("#kF"),D.flights.length);
  countUp($("#kS"),D.spans.length);
  countUp($("#kA"),AIRP.length);
  countUp($("#kD"),Math.round((new Date(D.max_date+"T00:00:00")-new Date(D.min_date+"T00:00:00"))/86400000)+1);
  fitProj(); bindMap(); bindCtrl(); drawMap();
  // URL 参数直达：?q=广东>云南&date=2027-01-10&prods=666,499&direct=1
  const qp=new URLSearchParams(location.search);
  const q=qp.get("q");
  if(q){
    const parts=q.split(/[>→~,,]/).filter(Boolean);
    if(parts[0]){ const r=resolve(parts[0]); if(r&&r.k!=="multi"){S.fk=r.k;S.fv=r.v;} }
    if(parts[1]){ const r=resolve(parts[1]); if(r&&r.k!=="multi"){S.tk=r.k;S.tv=r.v;} }
    $("#from").value=S.fv||""; $("#to").value=S.tv||"";
  }
  if(qp.get("date")&&qp.get("date")>=D.min_date&&qp.get("date")<=D.max_date){
    S.date=qp.get("date"); $("#date").value=S.date;
    document.querySelectorAll("#qdates button").forEach(b=>b.classList.toggle("on",b.dataset.d===S.date));
  }
  if(qp.get("prods")){
    const want=qp.get("prods").split(",");
    D.products.forEach((p,i)=>{
      if(want.includes(p[1])||want.includes(p[0])){
        S.prods.add(i);
        document.querySelectorAll("#prods .chip")[i].classList.add("on");
      }
    });
  }
  if(qp.get("direct")==="1"){ S.direct=true; $("#direct").checked=true; }
  render(matchSpans());
  if(q||S.date) apply({focus:true});
  $("#boot").classList.add("off");
  setTimeout(()=>$("#boot").remove(),500);
  setTimeout(()=>$("#zoomtip").classList.add("off"),7000);
})();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    main()
