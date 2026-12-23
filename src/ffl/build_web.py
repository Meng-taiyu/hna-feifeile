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

from .paths import PROJECT_ROOT as BASE
DATA = BASE / "data"
WEB = BASE / "web"
from . import hna_geo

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


TS_URL = "https://shannon.tailf05def.ts.net"  # Tailscale 入口（ffl-tailscaled serve → 本机 8000，手机/外网可达）


def lan_url():
    """构建机局域网地址（构建脚本与服务器同机部署时，页面报错面板可给出直达链接）。"""
    import socket
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("223.5.5.5", 80))
        return f"http://{s.getsockname()[0]}:8000"
    except Exception:
        return ""
    finally:
        s.close()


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
        ("__LANURL__", lan_url()), ("__TSURL__", TS_URL),
        ("__BUILD__", datetime.now().strftime("%m-%d %H:%M")),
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
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1, viewport-fit=cover, interactive-widget=resizes-content">
<meta name="theme-color" content="#0a0f1e">
<title>随心航图 · 海航飞飞乐票源</title>
<script>
/* 主题在渲染前就位，避免闪色；?theme= 直达（dark/radar/synth/brutal/crt）；默认琥珀终端 */
(function(){
  var T=["dark","radar","synth","brutal","crt"];
  var p=new URLSearchParams(location.search).get("theme");
  var s=localStorage.getItem("ffl-theme-v2");
  var t=T.includes(p)?p:(T.includes(s)?s:"crt");
  document.documentElement.dataset.theme=t;
  document.documentElement.setAttribute("data-theme",t);
})();
/* 手机端判定（渲染前就位）：视口宽度为主；UA / 短边兜底——
   部分 App 内置浏览器无视 viewport meta（按 980px 排版），媒体查询会失灵 */
(function(){
  var mq=matchMedia("(max-width:760px)");
  var ua=/Mobi|Android|iPhone|iPod|MicroMessenger|MQQBrowser|HeyTapBrowser|HuaweiBrowser/i.test(navigator.userAgent)
        || Math.min(screen.width||9e9, screen.height||9e9)<=500;
  function apply(){ document.documentElement.classList.toggle("mob", mq.matches||ua); }
  apply();
  try{ mq.addEventListener("change",apply); }catch(e){ if(mq.addListener) mq.addListener(apply); }
})();
</script>
<style>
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
  /* 主题化部件（深色） */
  --pop:rgba(18,27,54,.95);
  --gradtop:linear-gradient(180deg,rgba(10,15,30,.88),rgba(10,15,30,.35) 75%,transparent);
  --gradgrp:linear-gradient(180deg,rgba(15,23,46,.97) 80%,transparent);
  --provnone:#101828; --grat:#1a2547; --provstroke:#2a3a66;
  --apc:#9fb6e8; --apcedge:#0d1428; --apl:#8fa0c9; --aplring:rgba(10,15,30,.68);
  --hl:#fff; --scroll:#2a3a68; --spintrack:#1e2c56;
}
/* ── 浅色「纸上航图」主题（产品色已过浅面全对校验 #f2f1ec） ── */
html[data-theme="light"]{
  color-scheme: light;
  --bg:#f2f1ec;
  --panel:rgba(252,251,248,.86);
  --panel2:rgba(240,238,231,.9);
  --line:rgba(23,24,28,.14);
  --hair:#ddd9cd;
  --ink:#17181c; --ink2:#4a4e59; --ink3:#8b8f9c;
  --ac:#2a78d6; --ac2:#c73e3d;
  --bar:#2a78d6;
  --track:#e4e1d7;
  --p666:#2a78d6; --p2666:#e34948; --p66666:#eda100; --p499:#1baf7a;
  --pop:rgba(255,255,255,.96);
  --gradtop:linear-gradient(180deg,rgba(242,241,236,.92),rgba(242,241,236,.3) 75%,transparent);
  --gradgrp:linear-gradient(180deg,rgba(250,249,245,.97) 80%,transparent);
  --provnone:#e7e4da; --grat:#dcd8cb; --provstroke:#c8c3b4;
  --apc:#5a5e6a; --apcedge:#f2f1ec; --apl:#4a4e59; --aplring:rgba(242,241,236,.85);
  --hl:#17181c; --scroll:#c8c4b8; --spintrack:#ddd9cd;
}
html[data-theme="light"] #space{background:
  radial-gradient(1100px 640px at 78% -10%, rgba(42,120,214,.10), transparent 62%),
  radial-gradient(900px 600px at -12% 108%, rgba(27,175,122,.08), transparent 60%),
  var(--bg)}
html[data-theme="light"] #space::before{opacity:0}
html[data-theme="light"] #title h1{background:linear-gradient(90deg,#1c5cab,#7a3fa0 55%,#b03a48);
  -webkit-background-clip:text;background-clip:text}
html[data-theme="light"] .sugg .sg:hover,html[data-theme="light"] .sugg .sg.on{background:rgba(42,120,214,.12)}
html[data-theme="light"] .sugg .tag.p{color:#1c5cab;background:rgba(42,120,214,.12);border-color:rgba(42,120,214,.4)}
html[data-theme="light"] .sugg .tag.c{color:#0a6e50;background:rgba(27,175,122,.12);border-color:rgba(27,175,122,.4)}
html[data-theme="light"] .chip.on{background:rgba(42,120,214,.12)}
html[data-theme="light"] .it:hover{background:rgba(42,120,214,.07);border-color:rgba(42,120,214,.25)}
html[data-theme="light"] .it .no{color:#0f2749}
html[data-theme="light"] .it .rt{color:#5c6470}
html[data-theme="light"] .grp{color:#1c5cab}
html[data-theme="light"] .bo{color:#8a5a00;background:rgba(165,106,0,.1);border-color:rgba(165,106,0,.35)}
html[data-theme="light"] .ftag{background:rgba(42,120,214,.1);border-color:rgba(42,120,214,.45);color:#1c5cab}
html[data-theme="light"] .ftag i{background:rgba(23,24,28,.08);color:var(--ink2)}
html[data-theme="light"] .ftag:hover{background:rgba(208,59,59,.12);border-color:var(--p2666);color:#a12626}
html[data-theme="light"] .ftag:hover i{background:var(--p2666);color:#fff}
html[data-theme="light"] .qd button.on{color:#fff;background:rgba(42,120,214,.85);border-color:var(--ac)}
html[data-theme="light"] .linkbtn{background:rgba(42,120,214,.12);border-color:rgba(42,120,214,.45);color:#1c5cab}
html[data-theme="light"] .linkbtn:hover{background:rgba(42,120,214,.24);color:#0f2749}
html[data-theme="light"] .plane{fill:#17181c}
html[data-theme="light"] .halo{stroke:#2a78d6}
/* ── 黑金航图主题（60-30-10：黑底 60% · 中性香槟 30% · 金属金点缀 ≤10%。
   金只出现在：标题/logo 金属渐变、主 CTA、细金线、选中态、实时发光弧线；
   其余一律中性暖灰——大面积染金=土。产品色在 #0b0a08 上全对校验 PASS ── */
html[data-theme="gold"]{
  color-scheme: dark;
  --bg:#0b0a08;
  --panel:rgba(20,18,14,.8);
  --panel2:rgba(28,25,19,.85);
  --line:rgba(212,175,55,.14);
  --hair:#26221a;
  --ink:#ece5d8; --ink2:#a89e8c; --ink3:#6f685a;
  --ac:#d4af37; --ac2:#f0d060;
  --bar:#d4af37;
  --track:#1d1a14;
  --p666:#e85058; --p2666:#8f7bff; --p66666:#9c781c; --p499:#0d9488;
  --pop:rgba(21,19,15,.96);
  --gradtop:linear-gradient(180deg,rgba(11,10,8,.92),rgba(11,10,8,.35) 75%,transparent);
  --gradgrp:linear-gradient(180deg,rgba(20,18,14,.97) 80%,transparent);
  --provnone:#0d0b08; --grat:#1f1c14; --provstroke:#26221a;
  --apc:#d5c9a8; --apcedge:#0b0a08; --apl:#a89e8c; --aplring:rgba(11,10,8,.72);
  --hl:#f3dfa0; --scroll:#332e24; --spintrack:#26221a;
}
html[data-theme="gold"] #space{background:
  radial-gradient(1200px 700px at 80% -12%, rgba(212,175,55,.06), transparent 60%),
  var(--bg)}
html[data-theme="gold"] #logo{background:linear-gradient(135deg,#8c6d1f,#f6e27a);
  box-shadow:0 4px 18px rgba(212,175,55,.25),inset 0 1px 0 rgba(255,255,255,.18)}
html[data-theme="gold"] #title h1{background:linear-gradient(100deg,#f6e27a,#d4af37 55%,#9a7b24);
  -webkit-background-clip:text;background-clip:text}
/* KPI 数字：金属渐变（小面积高亮点睛） */
html[data-theme="gold"] .ktile .kv{background:linear-gradient(180deg,#f6e27a,#cfa62e);
  -webkit-background-clip:text;background-clip:text;color:transparent}
html[data-theme="gold"] .sugg .sg:hover,html[data-theme="gold"] .sugg .sg.on{background:rgba(255,255,255,.05)}
html[data-theme="gold"] .sugg .tag.p{color:#d4af37;background:rgba(212,175,55,.1);border-color:rgba(212,175,55,.35)}
html[data-theme="gold"] .chip.on{background:rgba(255,255,255,.05)}
html[data-theme="gold"] .it:hover{background:rgba(255,255,255,.045);border-color:rgba(212,175,55,.22)}
html[data-theme="gold"] .it .no{color:#e9dfc8}
html[data-theme="gold"] .grp{color:#d4af37}
html[data-theme="gold"] .ftag{background:transparent;border-color:rgba(212,175,55,.35);color:#d4af37}
html[data-theme="gold"] .ftag i{background:rgba(255,255,255,.08);color:var(--ink2)}
html[data-theme="gold"] .ftag:hover{background:rgba(232,80,88,.14);border-color:var(--p666);color:#ffd9db}
html[data-theme="gold"] .ftag:hover i{background:var(--p666);color:#fff}
html[data-theme="gold"] .qd button.on{color:#d4af37;background:transparent;border-color:#d4af37}
html[data-theme="gold"] .sw input:checked+i{background:rgba(212,175,55,.55);border-color:#d4af37}
/* 主 CTA：全页唯一的大面积金属金 */
html[data-theme="gold"] .linkbtn{background:linear-gradient(135deg,#f0d060,#c89b2e);
  border-color:#a5841f;color:#141006;font-weight:700}
html[data-theme="gold"] .linkbtn:hover{background:linear-gradient(135deg,#f6e27a,#d4af37);color:#0b0a08}
html[data-theme="gold"] .lb{background:rgba(212,175,55,.08);border-color:rgba(212,175,55,.35);color:#e9d98f}
html[data-theme="gold"] .prov.selF{stroke:#d4af37}
html[data-theme="gold"] .prov.selT{stroke:#e9dfc8}
html[data-theme="gold"] .plane{fill:#f3dfa0}
html[data-theme="gold"] .halo{stroke:#d4af37}
html[data-theme="gold"] #credit{color:#57503f}
/* ── B「石墨蓝灰」GitHub 风（#161b22 面板，产品色过全对校验） ── */
html[data-theme="graphite"]{
  color-scheme: dark;
  --bg:#0d1117;
  --panel:rgba(22,27,34,.8);
  --panel2:rgba(28,33,40,.9);
  --line:rgba(240,246,252,.1);
  --hair:#21262d;
  --ink:#e6edf3; --ink2:#9aa4ae; --ink3:#6e7681;
  --ac:#2f81f7; --ac2:#a371f7;
  --bar:#2f81f7;
  --track:#1b222b;
  --p666:#e85058; --p2666:#a371f7; --p66666:#a56a00; --p499:#0d9488;
  --pop:rgba(28,33,40,.96);
  --gradtop:linear-gradient(180deg,rgba(13,17,23,.9),rgba(13,17,23,.35) 75%,transparent);
  --gradgrp:linear-gradient(180deg,rgba(22,27,34,.97) 80%,transparent);
  --provnone:#141a22; --grat:#1c242e; --provstroke:#2d3d50;
  --apc:#9fb0c0; --apcedge:#0d1117; --apl:#8b98a6; --aplring:rgba(13,17,23,.7);
  --hl:#fff; --scroll:#2d3d50; --spintrack:#21262d;
}
html[data-theme="graphite"] #space{background:
  radial-gradient(1100px 640px at 78% -10%, rgba(47,129,247,.10), transparent 62%),
  radial-gradient(900px 600px at -12% 108%, rgba(163,113,247,.07), transparent 60%),
  var(--bg)}
html[data-theme="graphite"] #title h1{background:linear-gradient(90deg,#79b8ff,#b392f0 55%,#ffb0a8);
  -webkit-background-clip:text;background-clip:text}
/* ── C「塔台琥珀」FR24 雷达风（近黑 + 琥珀强调，产品色过全对校验） ── */
html[data-theme="radar"]{
  color-scheme: dark;
  --bg:#0e1116;
  --panel:rgba(20,23,28,.82);
  --panel2:rgba(25,29,35,.92);
  --line:rgba(240,244,248,.09);
  --hair:#21262e;
  --ink:#f2f4f7; --ink2:#98a2ae; --ink3:#5f6975;
  --ac:#e8a13c; --ac2:#a371f7;
  --bar:#e8a13c;
  --track:#1d232b;
  --p666:#e85058; --p2666:#a371f7; --p66666:#a56a00; --p499:#0d9488;
  --pop:rgba(25,29,35,.96);
  --gradtop:linear-gradient(180deg,rgba(14,17,22,.9),rgba(14,17,22,.35) 75%,transparent);
  --gradgrp:linear-gradient(180deg,rgba(20,23,28,.97) 80%,transparent);
  --provnone:#12151a; --grat:#1d242d; --provstroke:#2e3742;
  --apc:#e8a13c; --apcedge:#0e1116; --apl:#96a0ac; --aplring:rgba(14,17,22,.72);
  --hl:#fff; --scroll:#2e3742; --spintrack:#21262e;
}
html[data-theme="radar"] #space{background:
  radial-gradient(1100px 640px at 78% -10%, rgba(232,161,60,.09), transparent 62%),
  radial-gradient(900px 600px at -12% 108%, rgba(232,161,60,.05), transparent 60%),
  var(--bg)}
html[data-theme="radar"] #title h1{background:linear-gradient(90deg,#ffd08a,#ffc9a0 55%,#f2b6c0);
  -webkit-background-clip:text;background-clip:text}
html[data-theme="radar"] .logo{background:linear-gradient(135deg,#c87f1e,#e8a13c)}
html[data-theme="radar"] .btrack i{background:var(--ac)}
/* ── D「石墨靛紫」Linear 风（微紫石墨 + 靛紫强调，产品色过全对校验） ── */
html[data-theme="indigo"]{
  color-scheme: dark;
  --bg:#191a23;
  --panel:rgba(33,34,48,.8);
  --panel2:rgba(40,42,58,.92);
  --line:rgba(160,166,200,.14);
  --hair:#2e3042;
  --ink:#f7f8fa; --ink2:#9ba0b5; --ink3:#6b7089;
  --ac:#5e6ad2; --ac2:#8f7bff;
  --bar:#5e6ad2;
  --track:#262838;
  --p666:#e85058; --p2666:#8f7bff; --p66666:#a56a00; --p499:#0d9488;
  --pop:rgba(40,42,58,.96);
  --gradtop:linear-gradient(180deg,rgba(25,26,35,.9),rgba(25,26,35,.35) 75%,transparent);
  --gradgrp:linear-gradient(180deg,rgba(33,34,48,.97) 80%,transparent);
  --provnone:#1f2029; --grat:#26283a; --provstroke:#3b3f56;
  --apc:#a2a8c4; --apcedge:#191a23; --apl:#9298b2; --aplring:rgba(25,26,35,.7);
  --hl:#fff; --scroll:#3b3f56; --spintrack:#2e3042;
}
html[data-theme="indigo"] #space{background:
  radial-gradient(1100px 640px at 78% -10%, rgba(94,106,210,.16), transparent 62%),
  radial-gradient(900px 600px at -12% 108%, rgba(143,123,255,.08), transparent 60%),
  var(--bg)}
html[data-theme="indigo"] #title h1{background:linear-gradient(90deg,#aebafc,#c4b2ff 55%,#f0b6c8);
  -webkit-background-clip:text;background-clip:text}
/* ── E「合成波」SynthWave '84 风（深紫 + 霓虹粉/青，产品色过全对校验） ── */
html[data-theme="synth"]{
  color-scheme: dark;
  --bg:#262143;
  --panel:rgba(43,33,68,.82);
  --panel2:rgba(54,42,84,.92);
  --line:rgba(255,126,219,.16);
  --hair:#3a2d5c;
  --ink:#f1f0ff; --ink2:#b6b0d8; --ink3:#7d76a3;
  --ac:#36d1e0; --ac2:#ff7edb;
  --bar:#36d1e0;
  --track:#332851;
  --p666:#fd3f5e; --p2666:#9d50e0; --p66666:#9a6a10; --p499:#149cae;
  --pop:rgba(54,42,84,.96);
  --gradtop:linear-gradient(180deg,rgba(38,33,67,.9),rgba(38,33,67,.35) 75%,transparent);
  --gradgrp:linear-gradient(180deg,rgba(43,33,68,.97) 80%,transparent);
  --provnone:#221a38; --grat:#3a2d5c; --provstroke:#51407a;
  --apc:#7ee8f0; --apcedge:#262143; --apl:#a49dd0; --aplring:rgba(38,33,67,.7);
  --hl:#fff; --scroll:#51407a; --spintrack:#3a2d5c;
}
html[data-theme="synth"] #space{background:
  radial-gradient(1100px 640px at 78% -10%, rgba(255,126,219,.13), transparent 62%),
  radial-gradient(900px 600px at -12% 108%, rgba(54,209,224,.10), transparent 60%),
  var(--bg)}
html[data-theme="synth"] #title h1{background:linear-gradient(90deg,#ff7edb,#36d1e0 60%,#fede5d);
  -webkit-background-clip:text;background-clip:text}
html[data-theme="synth"] .logo{background:linear-gradient(135deg,#ff2e97,#36d1e0)}
/* ── F「新粗野」Neo-Brutalism（奶油底 + 黑描边 + 硬投影，产品色过全对校验） ── */
html[data-theme="brutal"]{
  color-scheme: light;
  --bg:#fffdf5;
  --panel:rgba(255,253,245,.94);
  --panel2:rgba(250,247,238,.95);
  --line:#17181c;
  --hair:#e3dcc8;
  --ink:#17181c; --ink2:#43454d; --ink3:#85878f;
  --ac:#1f4fd8; --ac2:#e02f3d;
  --bar:#17181c;
  --track:#efe9d8;
  --p666:#e02f3d; --p2666:#1f4fd8; --p66666:#eda100; --p499:#00a86b;
  --pop:rgba(255,253,245,.98);
  --gradtop:linear-gradient(180deg,rgba(255,253,245,.95),rgba(255,253,245,.3) 75%,transparent);
  --gradgrp:linear-gradient(180deg,rgba(255,253,245,.98) 80%,transparent);
  --provnone:#f3ead8; --grat:#e8e2d0; --provstroke:#17181c;
  --apc:#17181c; --apcedge:#fffdf5; --apl:#43454d; --aplring:rgba(255,253,245,.9);
  --hl:#17181c; --scroll:#17181c; --spintrack:#e3dcc8;
}
html[data-theme="brutal"] #space{background:
  radial-gradient(1100px 640px at 78% -10%, rgba(255,220,88,.20), transparent 62%),
  radial-gradient(900px 600px at -12% 108%, rgba(31,79,216,.07), transparent 60%),
  var(--bg)}
html[data-theme="brutal"] #space::before{opacity:0}
html[data-theme="brutal"] #title h1{background:none;color:#17181c;
  -webkit-background-clip:initial;background-clip:initial}
html[data-theme="brutal"] #logo,
html[data-theme="brutal"] #panel,
html[data-theme="brutal"] #tools button,
html[data-theme="brutal"] #legend,
html[data-theme="brutal"] #toast{
  border:1.6px solid #17181c !important;
  box-shadow:3px 3px 0 #17181c;
}
html[data-theme="brutal"] #logo{background:#ffdc58}
html[data-theme="brutal"] .chip,
html[data-theme="brutal"] .ftag,
html[data-theme="brutal"] .pd,
html[data-theme="brutal"] .wd,
html[data-theme="brutal"] .sw i,
html[data-theme="brutal"] .qd button,
html[data-theme="brutal"] .tog input[type=date]{color-scheme:dark;color-scheme:dark;
  border:1.4px solid #17181c !important;
}
html[data-theme="brutal"] .chip.on{background:#ffdc58}
html[data-theme="brutal"] .btrack,
html[data-theme="brutal"] .btrack i{border-radius:0}
html[data-theme="brutal"] .it .no{color:#17181c}
html[data-theme="brutal"] .it .rt{color:#5c6470}
html[data-theme="brutal"] .it .tm{color:#43454d}
html[data-theme="brutal"] .it .rr{color:#85878f}
html[data-theme="brutal"] .it:hover{background:rgba(31,79,216,.06);border-color:#17181c}
html[data-theme="brutal"] .grp{color:#b3541e}
html[data-theme="brutal"] .bo{color:#8a5a00;background:rgba(237,161,0,.14);border:1px solid #17181c}
html[data-theme="brutal"] .qd button.on{color:#17181c;background:#ffdc58}
html[data-theme="brutal"] .sw input:checked+i{background:#ffdc58;border-color:#17181c}
html[data-theme="brutal"] .sw input:checked+i::after{background:#17181c}
html[data-theme="brutal"] .linkbtn{background:#ffdc58;border:1.4px solid #17181c;color:#17181c;
  box-shadow:2px 2px 0 #17181c;border-radius:8px}
html[data-theme="brutal"] .linkbtn:hover{background:#ffe98a}
html[data-theme="brutal"] .ftag{background:#fff;border-color:#17181c;color:#17181c;
  box-shadow:2px 2px 0 #17181c;border-radius:8px}
html[data-theme="brutal"] .ftag i{background:#17181c;color:#fff}
html[data-theme="brutal"] .ftag:hover{background:#ffdc58;border-color:#17181c;color:#17181c;
  box-shadow:2px 2px 0 #e02f3d}
html[data-theme="brutal"] .fclear{border:1.4px dashed #17181c;color:#43454d}
html[data-theme="brutal"] .fclear:hover{background:#ffdc58;color:#17181c;border-color:#17181c}
html[data-theme="brutal"] .sugg .tag.p{color:#1f4fd8;background:rgba(31,79,216,.08);border-color:#17181c}
html[data-theme="brutal"] .sugg .tag.c{color:#00a86b;background:rgba(0,168,107,.08);border-color:#17181c}
html[data-theme="brutal"] .sugg .sg:hover,.sugg .sg.on{background:rgba(255,220,88,.5)}
html[data-theme="brutal"] .halo{stroke:#e02f3d}
html[data-theme="brutal"] .lb{background:#fff;border:1.2px solid #17181c;color:#17181c;box-shadow:2px 2px 0 #17181c}
html[data-theme="brutal"] .kp{background:rgba(255,253,245,.9);border:1.4px solid #17181c;box-shadow:2px 2px 0 #17181c}
/* ── G「琥珀终端」CRT/Bloomberg 风（暖黑 + 琥珀单色，产品色过全对校验） ── */
html[data-theme="crt"]{
  color-scheme: dark;
  --bg:#0b0906;
  --panel:rgba(22,18,12,.85);
  --panel2:rgba(30,25,17,.92);
  --line:rgba(255,176,0,.14);
  --hair:#241f18;
  --ink:#ffe9c4; --ink2:#c9a86a; --ink3:#8a744e;
  --ac:#ffb000; --ac2:#a371f7;
  --bar:#ffb000;
  --track:#1c1710;
  --p666:#e85058; --p2666:#a371f7; --p66666:#a56a00; --p499:#0d9488;
  --pop:rgba(30,25,17,.96);
  --gradtop:linear-gradient(180deg,rgba(11,9,6,.9),rgba(11,9,6,.35) 75%,transparent);
  --gradgrp:linear-gradient(180deg,rgba(22,18,12,.97) 80%,transparent);
  --provnone:#0f0c08; --grat:#1e1912; --provstroke:#332c20;
  --apc:#ffb000; --apcedge:#0b0906; --apl:#b09468; --aplring:rgba(11,9,6,.72);
  --hl:#fff; --scroll:#332c20; --spintrack:#241f18;
}
html[data-theme="crt"] #space{background:
  radial-gradient(1100px 640px at 78% -10%, rgba(255,176,0,.08), transparent 62%),
  radial-gradient(900px 600px at -12% 108%, rgba(255,176,0,.04), transparent 60%),
  var(--bg)}
html[data-theme="crt"] #title h1{background:linear-gradient(90deg,#ffd08a,#ffb000 55%,#f2e2b6);
  -webkit-background-clip:text;background-clip:text}
html[data-theme="crt"] .logo{background:linear-gradient(135deg,#b37400,#ffb000)}
/* 实时余票徽章与结果区 */
.lb{display:inline-flex;align-items:center;gap:4px;font-size:10.8px;padding:1.5px 8px;border-radius:999px;
  background:rgba(78,142,233,.14);border:1px solid rgba(78,142,233,.4);color:#c9dcff}
.lb b{font-weight:700}
.lb.reg{background:var(--panel2);border-color:var(--hair);color:var(--ink3)}
html[data-theme="light"] .lb{background:rgba(42,120,214,.1);border-color:rgba(42,120,214,.4);color:#1c5cab}
#liveout{padding-top:8px}
#liveout .ph{color:var(--ink3);font-size:12px;padding:8px 4px;line-height:1.8}
#liveout .pg{font-size:12px;color:var(--ink2);padding:9px 12px;border:1px solid var(--line);
  border-radius:var(--r-md);background:var(--panel2);line-height:1.8}
#liveout .pg .cur{color:var(--ink);font-weight:700}
#liveout .err{margin:6px 0;padding:10px 13px;border:1px solid var(--p666);border-radius:var(--r-md);
  color:var(--p666);font-size:12.5px;white-space:pre-wrap;line-height:1.8}
#liveout .sum{margin:10px 0 6px;padding:9px 13px;border:1px solid var(--line);border-radius:var(--r-md);
  background:var(--panel2);font-size:12.5px;color:var(--ink2);line-height:1.9}
#liveout .sum b{color:var(--ink);font-size:14.5px;font-weight:700}
#liveout table,#arcdetail table{width:100%;border-collapse:collapse;font-size:11.8px;margin:2px 0 12px}
#liveout th,#arcdetail th{color:var(--ink3);font-weight:400;text-align:left;padding:4px 6px;border-bottom:1px solid var(--hair)}
#liveout td,#arcdetail td{padding:4.5px 6px;border-bottom:1px solid var(--hair);color:var(--ink2);
  font-variant-numeric:tabular-nums}
#liveout td.no,#arcdetail td.no{color:var(--ink);font-weight:700}
#liveout td.seats,#arcdetail td.seats{color:var(--ink);font-weight:700;font-size:12.5px}
#arcdetail{padding:2px 0 8px;border-bottom:1px solid var(--hair);margin-bottom:6px}
#arcdetail:empty{display:none}
#arcdetail .hd{display:flex;align-items:baseline;gap:8px;padding:8px 2px 4px;font-size:13px;color:#9cc4ff;
  font-weight:700;letter-spacing:1px}
#arcdetail .hd .x{margin-left:auto;font-size:11px;color:var(--ink3);cursor:pointer;font-weight:400}
#arcdetail .hd .x:hover{color:var(--p666)}
html[data-theme="light"] #arcdetail .hd{color:#1c5cab}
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
  gap:14px;padding:0 16px;background:var(--gradtop);
  pointer-events:none}
#topbar>*{pointer-events:auto}
#logo{width:34px;height:34px;border-radius:10px;flex:none;display:grid;place-items:center;font-size:17px;
  background:linear-gradient(135deg,#3b74e0,#8f7bff);box-shadow:0 4px 18px rgba(78,142,233,.35),inset 0 1px 0 rgba(255,255,255,.25)}
#title h1{font-size:17.5px;font-weight:700;letter-spacing:5px;line-height:1.2;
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
#ctrlbar{display:flex;align-items:center;gap:10px;padding:7px 12px;border-bottom:1px solid var(--hair)}
#ctrltog{background:none;border:none;color:var(--ink2);font-size:12.5px;cursor:pointer;
  display:flex;align-items:center;gap:6px;padding:2px 0}
#ctrltog:hover{color:var(--ink)}
#ctrltog i{font-style:normal;display:inline-block;transition:transform .25s}
body.ctrl-off #ctrltog i{transform:rotate(-90deg)}
#ctrlsum{font-size:11px;color:var(--ink3)}
body.ctrl-off #ctrl{display:none}
#ctrl{padding:14px 14px 12px;display:flex;flex-direction:column;gap:10px;border-bottom:1px solid var(--hair);
  max-height:52vh;overflow-y:auto;scrollbar-width:thin}
.row{display:flex;gap:8px;align-items:stretch}
.fld{position:relative;flex:1;min-width:0}
.fld label{position:absolute;left:11px;top:-8px;font-size:10px;color:var(--ink3);background:var(--pop);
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
.sugg{position:fixed;left:0;top:0;width:0;min-width:230px;max-width:calc(100vw - 16px);background:var(--pop);backdrop-filter:blur(16px);
  border:1px solid var(--line);border-radius:var(--r-md);overflow:auto;display:none;z-index:40;
  box-shadow:0 14px 40px rgba(3,8,24,.6);max-height:262px;
  -webkit-overflow-scrolling:touch;overscroll-behavior:contain}
.sugg .sg{padding:10px 12px;cursor:pointer;font-size:13.5px;display:flex;align-items:center;gap:8px}
.sugg .sg:hover,.sugg .sg.on{background:rgba(78,142,233,.16)}
.sugg .tag{font-size:10px;padding:1px 6px;border-radius:5px;flex:none;letter-spacing:1px}
.sugg .tag.p{color:#9cc4ff;background:rgba(78,142,233,.16);border:1px solid rgba(78,142,233,.35)}
.sugg .tag.c{color:#9fe6cf;background:rgba(13,148,136,.16);border:1px solid rgba(13,148,136,.4)}
.sugg .k{color:var(--ink3);font-size:11px;margin-left:auto}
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
.tog input[type=date]{color-scheme:dark;color-scheme:dark;background:var(--panel2);border:1px solid var(--line);border-radius:8px;color:var(--ink);min-width:0;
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
#res{flex:1;overflow-y:auto;padding:10px 12px 16px;scrollbar-width:thin;scrollbar-color:var(--scroll) transparent}
#res::-webkit-scrollbar{width:8px}
#res::-webkit-scrollbar-thumb{background:var(--scroll);border-radius:4px}
#empty{padding:28px 18px;text-align:center;color:var(--ink3);font-size:12.5px;line-height:2}
#empty .big{font-size:34px;opacity:.6;display:block;margin-bottom:4px}
.grp{position:sticky;top:-10px;z-index:3;margin:8px -4px 4px;padding:6px 8px;font-size:13px;color:#9cc4ff;
  font-weight:700;letter-spacing:1px;display:flex;align-items:baseline;gap:7px;cursor:pointer;user-select:none;
  background:var(--gradgrp)}
.grp .arrow{display:inline-block;width:0;height:0;align-self:center;margin-right:1px;
  border-left:5px solid currentColor;border-top:4px solid transparent;border-bottom:4px solid transparent;
  transition:transform .18s;transform:rotate(90deg)}
.grpwrap.closed .grp .arrow{transform:rotate(0)}
.grpwrap.closed .grpb{display:none}
.grp:hover{filter:brightness(1.25)}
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
#mapwrap{position:fixed;inset:0 0 0 406px;z-index:1;user-select:none;-webkit-user-select:none}
html.mob #mapwrap{inset:0}
svg#map{width:100%;height:100%;display:block;cursor:grab;touch-action:none}
svg#map text{user-select:none;-webkit-user-select:none}
svg#map.drag{cursor:grabbing}
.grat{stroke:var(--grat);stroke-width:.7;opacity:.55}
.prov{stroke:var(--provstroke);stroke-width:.55;transition:filter .18s;cursor:pointer}
.prov:hover{filter:brightness(1.35)}
.prov.selF{stroke:#4e8ee9;stroke-width:1.4}
.prov.selT{stroke:#8f7bff;stroke-width:1.4}
.arc{fill:none;opacity:.30;pointer-events:stroke;cursor:pointer;transition:opacity .15s}
.arc:hover{opacity:.95}
.arc.live{opacity:.9}
.arc.sel{opacity:.95;stroke-dasharray:7 8;animation:dashflow 1.1s linear infinite}
@keyframes dashflow{to{stroke-dashoffset:-15}}
#hl{fill:none;stroke:var(--hl);stroke-width:2.4;opacity:.9}
.apc{fill:var(--apc);stroke:var(--apcedge);stroke-width:1.2;cursor:pointer;transition:fill .15s}
.apc:hover,.apc.end{fill:#fff}
.halo{fill:none;stroke:#9cc4ff;stroke-width:1.6;transform-box:fill-box;transform-origin:center;
  animation:pulse 2.2s ease-out infinite;pointer-events:none}
@keyframes pulse{0%{transform:scale(1);opacity:.65}75%{transform:scale(3.2);opacity:0}100%{opacity:0}}
.apl{fill:var(--apl);font-size:10px;font-weight:400;letter-spacing:.6px;
  font-family:"FFL Serif","Songti SC","STSong","SimSun","Noto Serif CJK SC",serif;
  paint-order:stroke;stroke:var(--aplring);stroke-width:1.7px;pointer-events:none}
.plane{fill:#fff;opacity:.95;filter:drop-shadow(0 0 4px rgba(255,255,255,.6))}

/* 工具栏 */
#tools{position:absolute;right:14px;top:70px;z-index:16;display:flex;flex-direction:column;gap:8px}
#tools button{width:40px;height:40px;border-radius:12px;background:var(--panel);backdrop-filter:blur(14px);
  border:1px solid var(--line);color:var(--ink2);cursor:pointer;font-size:16px;display:grid;place-items:center;
  transition:.15s;box-shadow:0 6px 20px rgba(3,8,24,.4)}
#tools button:hover{color:var(--ink);border-color:var(--ac)}

/* 图例 */
#legend{position:absolute;right:14px;bottom:14px;z-index:16;background:var(--pop);backdrop-filter:blur(14px);
  border:1px solid var(--line);border-radius:var(--r-md);padding:11px 14px;font-size:11.5px;color:var(--ink2);
  box-shadow:0 8px 26px rgba(3,8,24,.45)}
#legend .lt{font-size:10.5px;color:var(--ink3);letter-spacing:1px;margin-bottom:5px}
#legend .l{display:flex;align-items:center;gap:7px;margin:3px 0}
#legend .d{width:15px;height:3px;border-radius:2px}
#legend .sep{height:1px;background:var(--hair);margin:7px 0}
#legend .pr{display:flex;align-items:center;gap:4px}
#legend .pr i{width:13px;height:9px;border-radius:2px;display:inline-block}
#legend .note{color:var(--ink3);font-size:10.5px;margin-top:5px}
#credit{position:absolute;left:16px;bottom:12px;z-index:5;color:var(--ink3);font-size:10.5px;pointer-events:none}
#zoomtip{position:absolute;left:50%;transform:translateX(-50%);bottom:16px;color:var(--ink2);font-size:11.5px;
  background:var(--pop);border:1px solid var(--line);padding:6px 16px;border-radius:999px;z-index:16;
  backdrop-filter:blur(10px);transition:opacity .5s;white-space:nowrap}
#zoomtip.off{opacity:0;pointer-events:none}

/* 提示浮层 */
#tip{position:fixed;background:var(--pop);backdrop-filter:blur(12px);border:1px solid var(--line);
  border-radius:var(--r-md);padding:9px 13px;font-size:12.5px;pointer-events:none;display:none;z-index:60;
  box-shadow:0 14px 40px rgba(3,8,24,.6);max-width:360px}
#tip .t{font-weight:700;margin-bottom:3px;font-size:13px}
#tip .s{color:var(--ink2)}
#tip .m{margin-top:3px}
#menu{position:fixed;background:var(--pop);border:1px solid var(--line);border-radius:var(--r-md);
  overflow:hidden;display:none;z-index:60;box-shadow:0 14px 40px rgba(3,8,24,.6);min-width:168px}
#menu div{padding:9px 15px;cursor:pointer;font-size:13px}
#menu div:hover{background:rgba(78,142,233,.16)}
#thememenu{position:fixed;background:var(--pop);backdrop-filter:blur(14px);border:1px solid var(--line);
  border-radius:var(--r-md);display:none;z-index:60;box-shadow:0 14px 40px rgba(3,8,24,.6);min-width:158px;overflow:hidden}
#thememenu div{padding:9px 15px;cursor:pointer;font-size:12.5px;color:var(--ink2)}
#thememenu div:hover{background:rgba(78,142,233,.16);color:var(--ink)}
#toast{position:fixed;left:50%;bottom:58px;transform:translate(-50%,16px);background:var(--pop);
  border:1px solid var(--line);border-radius:999px;padding:8px 20px;font-size:13px;z-index:70;opacity:0;
  pointer-events:none;transition:.28s;box-shadow:0 10px 30px rgba(3,8,24,.5)}
#toast.on{opacity:1;transform:translate(-50%,0)}

/* 启动加载 */
#boot{position:fixed;inset:0;z-index:100;background:var(--bg);display:grid;place-items:center;transition:opacity .45s}
#boot.off{opacity:0;pointer-events:none}
#boot .bx{text-align:center}
.spin{width:44px;height:44px;margin:0 auto 16px;border-radius:50%;border:3px solid var(--spintrack);
  border-top-color:var(--ac);animation:rot 1s linear infinite}
@keyframes rot{to{transform:rotate(360deg)}}
#boot .t1{font-size:15px;color:var(--ink2);letter-spacing:2px}
#boot .t2{font-size:11px;color:var(--ink3);margin-top:6px}

/* 响应式 */
@media (max-width:900px){
  #kpi{display:none}
}
/* 手机端（视口 ≤760 或 UA/短边判定 → html.mob，见头部脚本；窄 Android WebView 无视
   viewport meta 时媒体查询会失灵，类名兜底保证仍走抽屉布局） */
#sheetbar,#fabbar{display:none}
html.mob #kpi{display:none}
/* 顶栏压缩为单行 */
html.mob #topbar{height:calc(56px + env(safe-area-inset-top));padding:env(safe-area-inset-top) 10px 0;gap:8px}
html.mob #logo{width:28px;height:28px;border-radius:8px;font-size:14px}
html.mob #title{min-width:0;flex:1}
html.mob #title h1{font-size:15px;letter-spacing:2px}
html.mob #title .sub{font-size:10px;line-height:1.35;max-width:calc(100vw - 92px);
  display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
/* 面板 = 底部抽屉（全宽贴底，含安全区） */
html.mob #panel{left:0;right:0;top:auto;bottom:0;width:auto;max-height:70vh;min-height:240px;
  transform:translateY(115%);border-radius:16px 16px 0 0;border-bottom:none;overflow:hidden;
  padding-bottom:env(safe-area-inset-bottom);transition:transform .3s cubic-bezier(.4,0,.2,1)}
body.panel-open #panel{transform:translateY(0)}
body.collapsed #panel{transform:translateY(115%)}
/* 抽屉内部分区滚动：控制区收缩给结果区让位，避免"框看不到" */
html.mob #ctrlbar{flex:none;min-height:46px;padding:0 12px;cursor:pointer;user-select:none}
html.mob #ctrltog{flex:1;min-width:0;justify-content:flex-start;gap:9px;min-height:46px;padding:0;font-size:14.5px;color:var(--ink)}
html.mob #ctrltog i{font-size:16px;width:16px;text-align:center;color:var(--ac);font-weight:700}
html.mob body.ctrl-off #ctrltog i{transform:none}   /* 文本已是 ▸，不再旋转 */
html.mob #ctrlsum{margin-left:auto;font-size:11.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;min-width:0}
html.mob #ctrl{flex:none;max-height:min(34vh,260px);overflow-y:auto;overflow-x:hidden;min-height:0;scrollbar-width:thin;
  -webkit-overflow-scrolling:touch}
html.mob #ctrl{padding:10px 12px 10px;gap:9px}
html.mob #fbar{flex:none}
/* 主 CTA 行固定在控制区底部，滚动时「查实时余票」始终可点 */
html.mob #ctrl #liverow{position:sticky;bottom:-10px;background:var(--pop);margin:0 -12px -10px;
  padding:8px 12px 10px;border-top:1px solid var(--hair);z-index:2;backdrop-filter:blur(12px)}
html.mob #res{flex:1 1 auto;min-height:150px;overflow-y:auto}
html.mob #stat{flex:none}
html.mob .tog input[type=date]{min-width:0;width:auto;max-width:38vw;
  -webkit-appearance:none;appearance:none}
html.mob .orow{flex-wrap:wrap}
html.mob #liveout table,html.mob #arcdetail table{display:block;overflow-x:auto;white-space:nowrap}
html.mob .it{font-size:12.5px}
html.mob .it+.it{border-top:1px solid var(--hair)}
html.mob #sheetbar{display:flex;align-items:center;gap:6px;padding:8px 12px 2px;touch-action:none;flex:none}
html.mob #sheetbar>i{flex:1;height:4px;border-radius:2px;background:var(--line);max-width:76px;margin:0 auto}
html.mob #sheetbar button{width:38px;height:38px;border:none;background:transparent;color:var(--ink3);
  font-size:17px;cursor:pointer;flex:none}
html.mob #sheetbar button i{font-style:normal;display:inline-block;line-height:1}
/* 抽屉收起时的悬浮入口（左下角，与右侧工具列对称） */
html.mob #fabbar{display:flex;position:absolute;left:12px;bottom:calc(14px + env(safe-area-inset-bottom));
  z-index:16;align-items:center;gap:8px;background:var(--panel);backdrop-filter:blur(14px);
  border:1px solid var(--line);border-radius:999px;padding:11px 18px;color:var(--ink2);font-size:13px;
  cursor:pointer;box-shadow:0 6px 20px rgba(3,8,24,.4);transition:opacity .25s}
body.panel-open #fabbar{opacity:0;pointer-events:none}
/* 搜索纵向排列：出发 / ⇅ / 到达 */
html.mob #ctrl .row:first-of-type{position:relative;flex-direction:column;gap:10px}
html.mob #ctrl .row:first-of-type .fld input{padding-right:46px}
html.mob #ctrl .row:first-of-type .fld{width:100%}
html.mob #swap{position:absolute;right:10px;top:50%;transform:translateY(-50%);width:38px;height:38px;border-radius:50%;flex:none;padding:0;z-index:3}
html.mob #swap i{display:inline-block}
/* 输入 16px 防 iOS 聚焦缩放；日期行可收缩——min-content 一旦超屏（≤360px 机型），
   布局视口会被撑爆、整页错位缩放 */
html.mob .fld input,html.mob .tog input[type=date]{color-scheme:dark;color-scheme:dark;font-size:16px}
/* 手机端文本框与日期框统一 42px：触控目标够大，两行视觉等高 */
html.mob .fld input{height:42px;min-height:42px;padding-top:0;padding-bottom:0}
html.mob .tog.dates{flex:1 1 100%;min-width:0;align-items:center}
html.mob .tog.dates input[type=date]{color-scheme:dark;color-scheme:dark;flex:1 1 0;min-width:0;
  -webkit-appearance:none;appearance:none;
  height:42px;min-height:42px;padding:0 12px;border-radius:11px;font-size:16px;
  display:flex;align-items:center;line-height:normal}
/* iOS Safari 空日期时「年/月/日」默认居中且偏小，这里左对齐并撑满 */
html.mob .tog.dates input[type=date]::-webkit-date-and-time-value{text-align:left}
html.mob .tog.dates input[type=date]::-webkit-calendar-picker-indicator{
  display:none;-webkit-appearance:none}   /* 窄屏下图标压字；Android 点框即弹选择器 */
html.mob .orow{row-gap:8px}
html.mob .qd{flex:0 1 auto;gap:5px}
html.mob .qd button{padding:6px 14px;font-size:12.5px}
html.mob .chips{gap:6px}
html.mob .chip{padding:5px 11px}
/* 工具按钮紧凑化（右下纵列，抽屉打开时淡出） */
html.mob #tools{top:auto;right:10px;bottom:calc(14px + env(safe-area-inset-bottom));gap:7px;transition:opacity .25s}
body.panel-open #tools{opacity:0;pointer-events:none}
html.mob #tools button{width:36px;height:36px;font-size:14px}
html.mob #tools #collapse{display:none}   /* 与左下悬浮入口重复 */
/* 结果滚动 + 实时/航线明细表格横向滚动 */
html.mob #res{-webkit-overflow-scrolling:touch;padding:8px 10px 14px}
/* 手机端结果最大化（mobile_patch.py） */
/* 控制区收起（点「筛选与查询」整行）→ 抽屉撑满顶栏以下，结果区独占 */
html.mob body.ctrl-off #panel{max-height:none;height:calc(100vh - 56px - env(safe-area-inset-top));height:calc(100dvh - 56px - env(safe-area-inset-top))}
html.mob #liveout table,html.mob #arcdetail table{display:block;overflow-x:auto;white-space:nowrap}
html.mob #stat{padding:6px 12px 8px}
html.mob #stat .sr{font-size:11.5px}
html.mob #stat .bt,html.mob #stat .brow{display:none}   /* 手机只留命中汇总，省高度给结果 */
html.mob #toast{bottom:calc(76px + env(safe-area-inset-bottom));max-width:calc(100vw - 24px);font-size:12px}
html.mob #legend,html.mob #zoomtip,html.mob #credit{display:none}
/* 手机地图图面：总览时隐藏城市文字（10 SVG 单位≈4px 挤成一团），放大后按实际像素反算字号 */
html.mob svg#map .apl{display:none}
html.mob svg#map.zoomed .apl{display:block;font-size:var(--aplfs,12px)}
html.mob #tools #collapse{display:none}
</style>
</head>
<body>
<div id="space"></div>

<div id="topbar">
  <div id="logo">✈</div>
  <div id="title">
    <h1>随心航图</h1>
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
  <div id="sheetbar"><i></i><button id="sheetclose" aria-label="收起面板">✕</button></div>
  <div id="ctrlbar"><button id="ctrltog"><i>▾</i> 筛选与查询</button><span id="ctrlsum"></span></div>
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
      <label class="tog dates">📅 <input type="date" id="d1" min="__MINDATE__" max="__MAXDATE__"> ~
        <input type="date" id="d2" min="__MINDATE__" max="__MAXDATE__"></label>
      <div class="qd" id="qdates"></div>
      <label class="tog" style="margin-left:auto">只看直飞
        <span class="sw"><input type="checkbox" id="direct"><i></i></span></label>
    </div>
    <div class="orow" id="liverow">
      <button class="linkbtn" id="live" style="margin-top:0">🛰 查实时余票</button>
      <label class="tog">存快照
        <span class="sw"><input type="checkbox" id="livesnap"><i></i></span></label>
      <button id="livecancel" style="display:none;background:var(--panel2);border:1px solid var(--line);
        color:var(--p666);border-radius:999px;padding:3px 12px;font-size:11.5px;cursor:pointer">⏹ 停止</button>
      <span id="livehint" style="color:var(--ink3);font-size:11px"></span>
    </div>
  </div>
  <div id="fbar"></div>
  <div id="res">
    <div id="arcdetail"></div>
    <div id="reslist">
      <div id="empty"><span class="big">🛫</span>
        在上方选出发 / 到达（可多个），或直接<br>
        <b style="color:var(--ink2)">点地图上的省份 / 机场 / 航线</b><br><br>
        <span style="font-size:11.5px">底表口径：可售 span（经停自动拆段）<br>
        666 / 2666 已扣除春运黑出日期 · 「查实时余票」需本机 server.py<br>
        <span style="color:var(--ink3)">底表为社区快照，个别航班可能已被航司调整——以实时查询为准</span></span></div>
    </div>
    <div id="liveout"></div>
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
  <button id="theme" title="切换深浅主题">◐</button>
  <button id="zin" title="放大">＋</button>
  <button id="zout" title="缩小">－</button>
  <button id="zhome" title="复位视图">⌂</button>
</div>

<button id="fabbar">☰ 航线控制台</button>
<div id="legend"></div>
<div id="credit">底表 __GENERATED__ · 数据源 HNA666-flight-map · 页面构建 __BUILD__</div>
<div id="zoomtip">滚轮缩放 · 拖动平移 · 点省份 / 机场<b>多选</b>出发到达（再点取消） · 点航线看班次</div>

<div id="tip"></div>
<div id="menu"></div>
<div id="thememenu"></div>
<div id="toast"></div>

<div id="boot"><div class="bx">
  <div class="spin"></div>
  <div class="t1">展开航线底表 …</div>
  <div class="t2">全部数据内嵌本页 · 构建 __BUILD__</div>
</div></div>

<script id="pay" type="application/gzip+base64">__PAYLOAD__</script>
<script id="geo" type="application/gzip+base64">__GEO__</script>
<script>
"use strict";
/* 全局错误红条：任何脚本错误直接显示在页面上（远程排障用） */
window.addEventListener("error",function(e){
  var b=document.createElement("div");
  b.style.cssText="position:fixed;left:10px;right:10px;bottom:10px;z-index:999;background:#7a1d1d;color:#fff;padding:10px 14px;border-radius:10px;font-size:12px;white-space:pre-wrap;box-shadow:0 8px 24px #0008";
  b.textContent="⚠ 页面脚本错误："+(e.message||e.type)+"（第 "+(e.lineno||"?")+" 行）——截图发给 Claude";
  document.body.appendChild(b);
});
const $ = s => document.querySelector(s);
const NS = "http://www.w3.org/2000/svg";
/* 手机端判定（与头部 html.mob 同一来源；UA 兜底时媒体查询不可靠） */
const isMob = () => document.documentElement.classList.contains("mob");
async function unpack(id){
  const b = Uint8Array.from(atob(document.getElementById(id).textContent.trim()), c => c.charCodeAt(0));
  const st = new Blob([b]).stream().pipeThrough(new DecompressionStream('gzip'));
  return await new Response(st).json();
}
const hexRGB = h => [parseInt(h.slice(1,3),16), parseInt(h.slice(3,5),16), parseInt(h.slice(5,7),16)];
const hexA = (h,a) => `rgba(${hexRGB(h).join(",")},${a})`;

/* ── 状态 ── */
let D, GEO, AIRP;
let S = {f:[],t:[],prods:new Set(),d1:null,d2:null,direct:false,showAll:false};
const COLLAPSED=new Set();   // 结果列表里被折叠的出发城市
let VB, VB0, PROVCITY = {}, ARC_AGG = new Map(), SEL_ARC = null, introDone = false;
let twRaf = 0, LAST_LIVE = null, LIVE = {timer:null,running:false,dateWarnAt:0};

/* ── 主题 ── */
const THEMES = {
  /* 各主题产品色（prod）均按各自面板底色跑过 CVD 全对校验（validate_palette --pairs all 全 PASS）；
     亮红+暗金的亮度阶梯是色障兜底，勿拉平。ramp = 省份按通航机场数 1/3/6/10+ 的单色阶。 */
  dark:   {name:"✦ 深空蓝", ramp:["#18355c","#1d4170","#235089","#2a62a8"], none:"#101828",
           prod:["#e85058","#8f7bff","#a56a00","#0d9488"]},
  radar:  {name:"◎ 塔台琥珀", ramp:["#20262f","#272e39","#2f3743","#37404e"], none:"#12151a",
           prod:["#e85058","#a371f7","#a56a00","#0d9488"]},
  synth:  {name:"🌆 合成波", ramp:["#3a2d5c","#45346a","#51407a","#5e4c8c"], none:"#221a38",
           prod:["#fd3f5e","#9d50e0","#9a6a10","#149cae"]},
  brutal: {name:"🧱 新粗野", ramp:["#ffd9a8","#ffc171","#ffa438","#ff8a1f"], none:"#f3ead8",
           prod:["#e02f3d","#1f4fd8","#eda100","#00a86b"]},
  crt:    {name:"▮ 琥珀终端", ramp:["#241f18","#2b251c","#332c20","#3b3325"], none:"#0f0c08",
           prod:["#e85058","#a371f7","#a56a00","#0d9488"]}
};
if(!THEMES[document.documentElement.dataset.theme])
  document.documentElement.dataset.theme="crt";  // 清理已删除主题的旧记忆
const theme = () => document.documentElement.dataset.theme || "crt";
const prodCol = i => THEMES[theme()].prod[i] || "#888";
function applyThemeColors(){
  document.querySelectorAll(".prov").forEach(p=>{
    const b=+p.dataset.bin;
    p.style.fill = b>=0? THEMES[theme()].ramp[b] : THEMES[theme()].none;
  });
  document.querySelectorAll("#prods .chip .dot").forEach((d,i)=>d.style.background=prodCol(i));
  const tc=document.querySelector('meta[name="theme-color"]');
  if(tc) tc.content=getComputedStyle(document.documentElement).getPropertyValue("--bg").trim();
  if($("#legend").innerHTML) buildLegend();
  drawArcs();
}
function buildLegend(){
  $("#legend").innerHTML=`<div class="lt">产品</div>`+
    D.products.map((p,i)=>`<div class="l"><span class="d" style="background:${prodCol(i)}"></span>${
      p[0]==="HNA666"?"海航666":p[0]==="HNA2666"?"海航2666":p[0]==="HNA66666"?"海航66666":"长龙499"
    }</div>`).join("")+
    `<div class="sep"></div><div class="lt">省份 · 通航机场数</div>
     <div class="pr">${THEMES[theme()].ramp.map((c,i)=>`<i style="background:${c}"></i>`).join("")}
     <span style="color:var(--ink3);margin-left:4px">1 · 3 · 6 · 10+</span></div>
     <div class="note">弧线颜色 = 主导产品 · 粗细 = 可售段数</div>`;
}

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
  const out=[], seen=new Set();
  for(const [k,v,alias,full,ini] of D.pinyin){
    if(seen.has(k+v)) continue;   /* 别名条目与主条目同一地区，只留主条目 */
    if(t===v.toLowerCase()||t===alias) continue;
    if(v.toLowerCase().includes(t)||full.startsWith(t)||alias.startsWith(t)){
      seen.add(k+v); out.push([k,v,alias||full]);
    }
    if(out.length>=9) break;
  }
  return out;
}
function citiesOf(kind,val){
  if(kind==="p"){ const s=new Set(); for(const a of AIRP) if(a[2]===val) s.add(a[1]); return s; }
  if(kind==="c") return new Set([val]);
  return new Set();
}
function citiesOfSel(list){
  const s=new Set();
  for(const r of list) for(const c of citiesOf(r.k,r.v)) s.add(c);
  return s;
}
/* 多选出发/到达：重复点击同一区域 = 取消 */
function addRegion(side,k,v){
  const arr=S[side];
  const i=arr.findIndex(r=>r.k===k&&r.v===v);
  let added;
  if(i>=0){arr.splice(i,1);added=false;} else {arr.push({k,v});added=true;}
  toast((side==="f"?"✈ 出发":"◉ 到达")+(added?" ＋ ":" － ")+v
    +"　｜ 已选 "+arr.length+" 个",1900);
  apply();
  // 手机端：选了出发/到达就弹出结果抽屉；出发+到达都选了且有命中才收起控制区
  //（只选了一边就收起，用户还得再展开去选另一边）
  if(added) openSheetIfMobile(S.f.length>0 && S.t.length>0 && matchSpans().length>0);
}
/* 手机端弹出抽屉；collapse=true 时顺带收起控制区（结果区独占），
   用户点「筛选与查询」整行即可展开——不再有右上角小箭头 */
function openSheetIfMobile(collapse){
  if(!isMob()) return;
  document.body.classList.add("panel-open");
  if(collapse && window.__setCtrl) window.__setCtrl(true);
}
function closeSheet(){
  document.body.classList.remove("panel-open");
}
function dayNum(iso){ return Math.round((new Date(iso+"T00:00:00")-new Date(D.min_date+"T00:00:00"))/86400000); }
function winDays(){
  if(!S.d1&&!S.d2) return null;
  const a=S.d1?dayNum(S.d1):null, b=S.d2?dayNum(S.d2):null;
  return [Math.min(a??b,b??a), Math.max(a??b,b??a)];
}
function clipRuns(flat, lo, hi){
  const out=[];
  for(let i=0;i<flat.length;i+=2){
    const a=flat[i], b=flat[i+1];
    if(b<lo||a>hi) continue;
    out.push(Math.max(a,lo),Math.min(b,hi));
  }
  return out;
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
  const fc = S.f.length? citiesOfSel(S.f):null, tc = S.t.length? citiesOfSel(S.t):null;
  const want = [...S.prods];
  const w = winDays();
  for(const [fi,fa,ta,dep,arr,runs] of D.spans){
    const route = D.flights[fi][3];
    if(S.direct && !(fa===route[0] && ta===route[route.length-1] && route.length===2)) continue;
    if(fc && !fc.has(AIRP[fa][1])) continue;
    if(tc && !tc.has(AIRP[ta][1])) continue;
    let rr = runs.filter(([pi])=>want.length===0||want.includes(pi));
    if(!rr.length) continue;
    if(w){
      rr = rr.map(([pi,flat])=>[pi,clipRuns(flat,w[0],w[1])]).filter(([,flat])=>flat.length);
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
  /* 完整适配：viewBox 覆盖全国并按地图元素区域（桌面=面板右侧，手机=全屏）的
     宽高比加黑边 letterbox——全国必完整可见、居中、尽量大 */
  const svg=$("#map");
  const availW=Math.max(200, svg.clientWidth);
  const availH=Math.max(200, svg.clientHeight-(isMob()?150:100));
  const mA=VB0.w/VB0.h, tA=availW/availH;
  let w,h;
  if(mA>tA){ w=VB0.w; h=w/tA; } else { h=VB0.h; w=h*tA; }
  VB={w:w, h:h, x:0, y:VB0.y-(h-VB0.h)/2};
  VB0={...VB};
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
function syncMapZoom(){
  /* 手机：放大到总览 1.8 倍以上才显示城市名，并把字号换算成屏幕像素（地图缩放时文字不跟着变小） */
  if(!isMob()) return;
  const svg=$("#map");
  const zoomed=VB.w < VB0.w/1.8;
  svg.classList.toggle("zoomed", zoomed);
  if(zoomed && svg.clientWidth>0){
    svg.style.setProperty("--aplfs", Math.max(9, 11*VB.w/svg.clientWidth).toFixed(1)+"px");
  }
}
function tweenVB(t, ms=480){
  cancelAnimationFrame(twRaf);
  const f={...VB}, st=performance.now();
  const ease=u=>u<.5?4*u*u*u:1-Math.pow(-2*u+2,3)/2;
  (function step(now){
    const u=Math.min(1,(now-st)/ms), e=ease(u);
    VB={x:f.x+(t.x-f.x)*e, y:f.y+(t.y-f.y)*e, w:f.w+(t.w-f.w)*e, h:f.h+(t.h-f.h)*e};
    $("#map").setAttribute("viewBox",`${VB.x} ${VB.y} ${VB.w} ${VB.h}`);
    syncMapZoom();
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
function provBin(n){ return n>=10?3 : n>=6?2 : n>=3?1 : n>=1?0 : -1; } // 通航机场数 1/3/6/10+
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
      p.style.fill = b>=0? THEMES[theme()].ramp[b] : THEMES[theme()].none; // inline，避免被类样式覆盖
      p.dataset.bin=b;
      p.setAttribute("class","prov"+(cities.length?"":" none"));
      p.dataset.name=g.name;
      p.addEventListener("click",e=>{e.stopPropagation();provMenu(e,g.name,"p",cities.length>0);});
      p.addEventListener("mousemove",e=>{
        const list=cities.slice(0,6).join(" · ")+(cities.length>6?" …":"");
        showTip(e,`<div class="t">${g.name}</div><div class="s">${cities.length?
          cities.length+" 个通航城市<br>"+list:"无通航机场"}</div>
          <div class="s m">点击 → 加入出发 / 到达（可多选）</div>`);});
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
      c.addEventListener("click",e=>{e.stopPropagation();provMenu(e,city,"c",true);});
      c.addEventListener("mousemove",e=>{
        const lv=liveForCity(city);
        const lvs=lv? `<div class="s m" style="color:var(--ink)">🛰 `+
          lv.sum.slice(0,3).map(([k,v])=>
            `${k} 余${v.s}${isFinite(v.p)?" ¥"+v.p:""} (${v.d.length}天)`).join(" ｜ ")+
          (lv.sum.length>3?` <span style="color:var(--ink3)">+${lv.sum.length-3}条</span>`:"")+`</div>` : "";
        showTip(e,`<div class="t">${city} · ${prov}</div>
        <div class="s">${name}</div>${lvs}<div class="s m">点击 → 加入出发 / 到达${lv?" / 查看实时明细":""}</div>`);
      });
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
/* 实时结果 → 按机场对聚合，供弧线高亮与悬停展示（只算飞飞乐档位，普通票不发光） */
function liveForArc(fa,ta){
  if(!LAST_LIVE||!LAST_LIVE.results) return null;
  const fc=AIRP[fa][1], tc=AIRP[ta][1];
  const dates={}; let seats=0, n=0;
  for(const r of LAST_LIVE.results){
    if(r.fc!==fc||r.tc!==tc||!(r.flights||[]).length) continue;
    let s=0, minp=Infinity, reg=false;
    for(const f of r.flights){
      const fp=fflPrice(f);
      if(fp!=null){ s+=f.seats||0; if(fp<minp) minp=fp; }
      else if(regPrice(f)!=null) reg=true;
    }
    if(s>0){ dates[r.date]={s, p:minp}; seats+=s; n+=r.flights.length; }
    else if(reg){ dates[r.date]={s:0, p:null, reg:true}; }
  }
  return n?{dates,seats,n}:null;
}
/* 城市 → 实时余票聚合（有飞飞乐票的航线，按余票排序） */
function liveForCity(city){
  if(!LAST_LIVE||!LAST_LIVE.results) return null;
  const agg={};
  for(const r of LAST_LIVE.results){
    const out=r.fc===city, inn=r.tc===city;
    if(!out&&!inn||!(r.flights||[]).length) continue;
    const other=out?r.tc:r.fc;
    let s=0, minp=Infinity, has=false;
    for(const f of r.flights){
      const fp=fflPrice(f);
      if(fp!=null){ has=true; s+=f.seats||0; if(fp<minp) minp=fp; }
    }
    if(!has) continue;
    const k=(out?"→":"←")+other;
    if(!agg[k]) agg[k]={s:0,p:Infinity,d:[]};
    agg[k].s+=s; if(minp<agg[k].p) agg[k].p=minp;
    agg[k].d.push(r.date.slice(5));
  }
  const entries=Object.entries(agg).sort((a,b)=>b[1].s-a[1].s);
  return entries.length?{sum:entries}:null;
}
/* 点击城市 → 面板下方展开该城市全部有票航线的实时明细 */
function renderCityDetail(city){
  const head=`<div class="hd">🛰 ${city} 实时余票明细<span class="x" onclick="this.closest('#arcdetail').innerHTML=''">收起 ✕</span></div>`;
  if(!LAST_LIVE||!LAST_LIVE.results)
    return head+`<div class="ph">还没有实时数据——点「🛰 查实时余票」后再点城市，这里显示与该城市相关的全部有票航线明细。</div>`;
  let body="";
  for(const r of LAST_LIVE.results){
    if(r.fc!==city&&r.tc!==city) continue;
    const fls=[...(r.flights||[])].sort((a,b)=>(fflPrice(b)!=null)-(fflPrice(a)!=null)||b.seats-a.seats);
    if(!fls.length) continue;
    body+=`<div class="grp" style="position:static;padding:4px 2px;margin:6px -4px 0">✈ ${r.fc} → ${r.tc} · ${r.date}</div>
      <table><tr><th>航班</th><th>时刻</th><th>类型</th><th>余票</th><th>档位</th><th>价格</th></tr>`+
      fls.map(f=>{
        const fp=fflPrice(f), rp=regPrice(f);
        return `<tr${fp==null?' style="opacity:.62"':""}><td class="no">${f.flight}</td><td>${f.dep}-${f.arr}</td>
        <td>${f.stop||""}</td><td class="seats">${f.seats}</td>
        <td>${sortedProducts(f).map(([t,v])=>{
          if(isFFL(t)){
            const pc=(D.products.find(p=>p[1]===t)||[])[2]||"#8b98c4";
            return `<span style="white-space:nowrap"><i class="dot" style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${pc};margin-right:5px;vertical-align:1px"></i><b style="color:var(--ink)">${t}</b> 余${v.seats}${v.price!=null?" ¥"+v.price:""}</span>`;
          }
          return `<span style="white-space:nowrap;color:var(--ink3)">普通 余${v.seats}${v.price!=null?" ¥"+v.price:""}</span>`;
        }).join("<br>")}</td>
        <td>${fp!=null?`<b style="color:var(--ac)">¥${fp}</b>`:"—"}${rp!=null?`<span style="color:var(--ink3);font-size:11px">（普通¥${rp}）</span>`:""}</td></tr>`;
      }).join("")+`</table>`;
  }
  return head+(body||`<div class="ph">${city} 相关航线在本次查询里都没有飞飞乐票（或不在查询范围）。</div>`);
}
function showCityDetail(city){
  $("#arcdetail").innerHTML=renderCityDetail(city);
  if(window.__setCtrl) window.__setCtrl(true);
  openSheetIfMobile(true);
  $("#arcdetail").scrollIntoView({behavior:"smooth",block:"start"});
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
    const col=prodCol(dom);
    const live=liveForArc(a.fa,a.ta);
    const p=document.createElementNS(NS,"path");
    p.setAttribute("d",arcPath(p1[0],p1[1],p2[0],p2[1]));
    p.setAttribute("stroke",col);
    p.setAttribute("stroke-width",Math.min(4.2,1.15+Math.log2(a.n)*.42+(live?1.2:0)).toFixed(2));
    p.setAttribute("stroke-linecap","round");
    p.setAttribute("class","arc"+(live?" live":""));
    p.setAttribute("id","ar"+i);
    if(live) p.style.filter=`drop-shadow(0 0 6px ${hexA(col,.8)})`;  // 查到有票：发光高亮
    p.addEventListener("click",e=>{e.stopPropagation();
      S.f=[{k:"c",v:AIRP[a.fa][1]}]; S.t=[{k:"c",v:AIRP[a.ta][1]}];
      $("#from").value=""; $("#to").value="";
      apply({focus:true});
      showArcDetail(a.fa,a.ta);});
    p.addEventListener("mousemove",e=>{
      p.style.opacity=.95;
      const lt = live? `<div class="s m" style="color:var(--ink)">🛰 实时：`+
        Object.entries(live.dates).map(([d,v])=>
          v.reg? `<span style="color:var(--ink3)">${d.slice(5)} 仅普通</span>`
               : `${d.slice(5)} 余${v.s}${v.p!=null?" ¥"+v.p:""}`).join(" ｜ ")+`</div>` : "";
      showTip(e,`<div class="t">${AIRP[a.fa][0].split("/")[0]} → ${AIRP[a.ta][0].split("/")[0]}</div>
       <div class="s">${a.n} 个可售段</div>
       <div class="s m">${Object.keys(a.pc).map(pi=>
         `<span class="pd"><span class="dot" style="background:${prodCol(pi)}"></span>${D.products[pi][1]} × ${a.pc[pi]}</span>`).join(" ")}</div>
       ${lt}
       <div class="s m">点击 → 只看此航线</div>`);});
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
  // 选中航线：流光虚线 + 小飞机（两侧都有选择时）
  SEL_ARC=null;
  if(S.f.length&&S.t.length&&selKey){
    const a=agg[selKey];
    const el=document.getElementById("ar"+keys.indexOf(selKey));
    if(el){ el.classList.add("sel"); el.setAttribute("filter","url(#glow)"); SEL_ARC=el; setPlane(el,a); }
  }
  // 选中端点机场：脉冲光环（全部已选城市）
  if(S.f.length||S.t.length){
    const want=new Set([...citiesOfSel(S.f),...citiesOfSel(S.t)]);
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
  const col=a? prodCol(+Object.keys(a.pc).sort((x,y)=>a.pc[y]-a.pc[x])[0]) : "#fff";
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
  const hasF=v=>S.f.some(r=>r.k==="p"&&r.v===v), hasT=v=>S.t.some(r=>r.k==="p"&&r.v===v);
  document.querySelectorAll(".prov").forEach(p=>{
    p.classList.toggle("selF", hasF(p.dataset.name));
    p.classList.toggle("selT", !hasF(p.dataset.name)&&hasT(p.dataset.name));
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
  const el=$("#reslist");
  const hasSel = !!(S.f.length||S.t.length);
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
        `<span class="pd"><span class="dot" style="background:${prodCol(pi)}"></span>${D.products[pi][1]}</span>`).join("");
      body+=`<div class="it" data-arc="${fa}|${ta}" data-no="${f[0]}">
        <span class="no">${f[0]}<span class="al">${D.airlines[f[1]]} · ${f[2]}</span></span>
        <span class="tm">${dep}–${arr}</span>
        <span class="rt">${AIRP[fa][0].split("/")[0]} → ${AIRP[ta][0].split("/")[0]} <i>· ${type}</i></span>
        <span class="tags">${pdots}<span class="wd">${wd}</span></span>
        <span class="rr">${fmtRuns(allflat)}</span>
      </div>`;
    }
    html+=`<div class="grpwrap${COLLAPSED.has(c)?" closed":""}" data-c="${c}">
      <div class="grp" title="点击折叠 / 展开"><i class="arrow"></i>${c}<span style="color:var(--ink3);font-weight:400;font-size:11px">${provOf[c]||""}</span>
      <span class="cnt">${gcnt} 班</span></div>
      <div class="grpb">${body}</div></div>`;
    if(truncated) break;
  }
  const cities=Object.keys(byCity).sort();
  const allClosed=cities.length>0&&cities.every(c=>COLLAPSED.has(c));
  if(cities.length>=3||allClosed)
    html=`<button class="linkbtn" id="foldall" style="margin:2px 0 8px;padding:4px 12px">${allClosed?"全部展开":"全部折叠"}</button>`+html;
  if(truncated) html+=`<div id="empty" style="padding:14px 10px">已显示前 ${total} 段——请用出发 / 到达 / 产品缩小范围</div>`;
  el.innerHTML=html;
  el.querySelectorAll(".grpwrap").forEach(w=>{
    w.querySelector(".grp").addEventListener("click",()=>{
      const c=w.dataset.c;
      if(COLLAPSED.has(c)) COLLAPSED.delete(c); else COLLAPSED.add(c);
      w.classList.toggle("closed");
      syncFoldBtn(el);
    });
  });
  const fa2=$("#foldall");
  if(fa2) fa2.addEventListener("click",()=>{
    const fold=fa2.textContent.includes("折叠");
    if(fold) cities.forEach(c=>COLLAPSED.add(c)); else COLLAPSED.clear();
    render(matchSpans());
  });
  el.querySelectorAll(".it").forEach(it=>{
    it.addEventListener("mouseenter",()=>{
      const [fa,ta]=it.dataset.arc.split("|").map(Number);
      const p1=px(AIRP[fa][4],AIRP[fa][3]), p2=px(AIRP[ta][4],AIRP[ta][3]);
      $("#hl").setAttribute("d",arcPath(p1[0],p1[1],p2[0],p2[1]));
    });
    it.addEventListener("mouseleave",()=>$("#hl").setAttribute("d",""));
  });
  $("#stat").innerHTML=statHTML;
  injectBadges();
}

function syncFoldBtn(el){
  const b=el.querySelector("#foldall"); if(!b) return;
  const ws=[...el.querySelectorAll(".grpwrap")];
  if(!ws.length) return;
  b.textContent=ws.every(w=>w.classList.contains("closed"))?"全部展开":"全部折叠";
}
function apply(opts={}){
  drawArcs(); render(matchSpans()); markSel(); renderFbar(); updateHint();
  if(opts.focus){
    const pts=[...ARC_AGG.values()].flatMap(a=>{
      const p1=px(AIRP[a.fa][4],AIRP[a.fa][3]), p2=px(AIRP[a.ta][4],AIRP[a.ta][3]);
      return [p1,p2];
    });
    if(pts.length) focusPts(pts,140);
  }
}

/* ── 筛选条件栏：每个条件可单独移除，或一键清空 ── */
function filterTags(){
  const t=[];
  for(const r of S.f) t.push({k:"f:"+r.k+":"+r.v,label:"出发 · "+r.v});
  for(const r of S.t) t.push({k:"t:"+r.k+":"+r.v,label:"到达 · "+r.v});
  if(S.d1||S.d2){ const f=x=>x?x.slice(5).replace("-","/"):"…";
    t.push({k:"date",label:"日期 "+f(S.d1)+" ~ "+f(S.d2)}); }
  if(S.prods.size) t.push({k:"prods",
    label:"产品 "+[...S.prods].sort((a,b)=>a-b).map(i=>D.products[i][1]).join("/")});
  if(S.direct) t.push({k:"direct",label:"只看直飞"});
  return t;
}
function clearFilter(k){
  if(k.startsWith("f:")||k.startsWith("t:")){
    const [,kk,vv]=k.split(":");
    const arr=S[k[0]];
    const i=arr.findIndex(r=>r.k===kk&&r.v===vv);
    if(i>=0) arr.splice(i,1);
  }
  else if(k==="date"){S.d1=null;S.d2=null;$("#d1").value="";$("#d2").value="";
    document.querySelectorAll("#qdates button").forEach(b=>b.classList.remove("on"));}
  else if(k==="prods"){S.prods.clear();
    document.querySelectorAll("#prods .chip").forEach(c=>c.classList.remove("on"));}
  else if(k==="direct"){S.direct=false;$("#direct").checked=false;}
  apply();
}
function renderFbar(){
  const bar=$("#fbar");
  const ts=filterTags();
  if(!ts.length){bar.style.display="none";bar.innerHTML="";return;}
  bar.style.display="flex";
  bar.innerHTML=ts.map(t=>`<span class="ftag" data-k="${t.k}" title="点击移除该条件">${t.label}<i>✕</i></span>`).join("")
    +`<button class="fclear">清空全部</button>`;
  bar.querySelectorAll(".ftag").forEach(el=>el.addEventListener("click",()=>clearFilter(el.dataset.k)));
  bar.querySelector(".fclear").addEventListener("click",resetAll);
}
function resetAll(){
  S={f:[],t:[],prods:new Set(),d1:null,d2:null,direct:false,showAll:false};
  COLLAPSED.clear();
  $("#from").value="";$("#to").value="";$("#d1").value="";$("#d2").value="";$("#direct").checked=false;
  document.querySelectorAll("#prods .chip").forEach(c=>c.classList.remove("on"));
  document.querySelectorAll("#qdates button").forEach(b=>b.classList.remove("on"));
  $("#hl").setAttribute("d",""); $("#gPlane").innerHTML="";
  $("#arcdetail").innerHTML="";
  tweenVB({...VB0},520);
  apply();
  toast("已清空全部筛选");
}

/* ── 搜索框 ── */
function setField(which, text){
  $(which==="from"?"#from":"#to").value = text;
}
function pickSugg(which,k,v){
  addRegion(which==="from"?"f":"t",k,v);
  setField(which,""); hideSugg(which);
}
function hideSugg(which){ $(which==="from"?"#suggF":"#suggT").style.display="none"; }
/* 建议层挂在 body 下按视口定位：避免被 #ctrl 的滚动容器裁切，键盘弹起时也贴住输入框 */
function placeSugg(inp, box){
  const r=inp.getBoundingClientRect();
  const vv=window.visualViewport;
  const vh=vv?vv.height:innerHeight, vtop=vv?vv.offsetTop:0;
  const gap=6, spaceBottom=vh-(r.bottom-vtop), spaceTop=r.top-vtop;
  box.style.left=Math.max(4,r.left)+"px";
  box.style.width=Math.max(120,r.width)+"px";
  box.style.minWidth=Math.min(230, innerWidth-16)+"px";
  if(spaceBottom>=180 || spaceBottom>=spaceTop){
    box.style.top=(r.bottom+gap)+"px";
    box.style.bottom="auto";
    box.style.maxHeight=Math.max(120,Math.min(262,spaceBottom-gap-8))+"px";
  }else{
    box.style.bottom=(innerHeight-r.top+gap)+"px";
    box.style.top="auto";
    box.style.maxHeight=Math.max(120,Math.min(262,spaceTop-gap-8))+"px";
  }
}
function bindSearch(which){
  const inp = $(which==="from"?"#from":"#to");
  const box = $(which==="from"?"#suggF":"#suggT");
  if(box.parentElement!==document.body) document.body.appendChild(box);
  let idx=-1;
  const renderSg=sg=>{
    box.innerHTML=sg.map(([k,v,note])=>`<div class="sg" role="option" data-k="${k}" data-v="${v}">
      <span class="tag ${k}">${k==="p"?"省":"市"}</span>${v}
      <span class="k">${note||""}</span></div>`).join("");
    box.style.display="block"; idx=-1; placeSugg(inp,box);
    box.querySelectorAll(".sg").forEach(d=>d.addEventListener("pointerdown",e=>{
      e.preventDefault(); e.stopPropagation(); pickSugg(which,d.dataset.k,d.dataset.v);
    }));
  };
  window.__placeSugg=window.__placeSugg||{};
  window.__placeSugg[which]=()=>{ if(box.style.display==="block") placeSugg(inp,box); };
  if(!window.__suggRelay){
    window.__suggRelay=1;
    const relay=()=>requestAnimationFrame(()=>{ for(const k in (window.__placeSugg||{})) window.__placeSugg[k](); });
    addEventListener("resize",relay);
    addEventListener("scroll",relay,true);
    if(window.visualViewport){ visualViewport.addEventListener("resize",relay); visualViewport.addEventListener("scroll",relay); }
    const ctrl=$("#ctrl"); if(ctrl) ctrl.addEventListener("scroll",relay,{passive:true});
  }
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
function provMenu(e,name,kind,has){
  hideTip();
  if(!has){ hideMenu(); toast("「"+name+"」无通航机场，不能作出发/到达",2400); return; }
  const inf=S.f.some(r=>r.k===kind&&r.v===name);
  const int_=S.t.some(r=>r.k===kind&&r.v===name);
  const lv = kind==="c" && liveForCity(name);
  const m=$("#menu");
  m.innerHTML=`<div data-a="f">✈ ${inf?"移除出发":"加入出发"}：${name}</div>
    <div data-a="t">◉ ${int_?"移除到达":"加入到达"}：${name}</div>`+
    (lv?`<div data-live="1">🛰 查看实时余票明细（${lv.sum.length} 条有票航线）</div>`:"");
  m.style.display="block"; m.style.left=Math.min(e.clientX,innerWidth-180)+"px";
  m.style.top=Math.min(e.clientY,innerHeight-100)+"px";
  m.querySelectorAll("div").forEach(d=>d.addEventListener("click",()=>{
    if(d.dataset.live){ showCityDetail(name); hideMenu(); return; }
    addRegion(d.dataset.a,kind,name);
    hideMenu();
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
      svg.classList.add("drag"); }   /* 不在此处捕获：否则 click 被劫持到 svg，省份/机场点不了 */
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
      syncMapZoom();
      return;
    }
    if(ptrs.size===1){
      const kx=VB.w/svg.clientWidth, ky=VB.h/svg.clientHeight;
      const dx=e.clientX-lastX, dy=e.clientY-lastY;
      if(Math.abs(dx)+Math.abs(dy)>2){
        moved=true;
        try{ svg.setPointerCapture(e.pointerId); }catch{}  /* 拖出画布也能续跟；纯点击不捕获，保住 click */
      }
      VB.x-=dx*kx; VB.y-=dy*ky;
      lastX=e.clientX; lastY=e.clientY;
      cancelAnimationFrame(twRaf);
      svg.setAttribute("viewBox",`${VB.x} ${VB.y} ${VB.w} ${VB.h}`);
      syncMapZoom();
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
function bindCtrl(){
  bindSearch("from"); bindSearch("to");
  /* 控制区收纳筐：收起让位给结果；点搜索框自动展开；查询启动/看明细时自动收起 */
  const setCtrl=off=>{
    document.body.classList.toggle("ctrl-off",off);
    const i=$("#ctrltog i"); if(i) i.textContent=off?"▸":"▾";
    const s=$("#ctrlsum");
    if(s) s.textContent=off?("已收起 · "+(filterTags().length||0)+" 项条件"):"";
  };
  const toggleCtrl=()=>setCtrl(!document.body.classList.contains("ctrl-off"));
  $("#ctrltog").addEventListener("click",toggleCtrl);
  /* 手机端整行（含右侧"已收起 · N 项条件"）都可点，目标大 */
  $("#ctrlbar").addEventListener("click",e=>{ if(isMob() && !e.target.closest("#ctrltog")) toggleCtrl(); });
  $("#from").addEventListener("focus",()=>setCtrl(false));
  $("#to").addEventListener("focus",()=>setCtrl(false));
  window.__setCtrl=setCtrl;
  $("#theme").addEventListener("click",e=>{
    e.stopPropagation();
    const m=$("#thememenu");
    m.innerHTML=Object.entries(THEMES).map(([k,t])=>
      `<div data-t="${k}"><span style="display:inline-block;width:16px;color:var(--ac)">${k===theme()?"✓":""}</span>${t.name}</div>`).join("");
    m.style.display="block";
    const r=e.currentTarget.getBoundingClientRect();
    m.style.left=Math.min(r.left,innerWidth-180)+"px";
    /* 手机端工具列贴底：下方放不下就往上弹 */
    let top=r.bottom+8;
    const mh=m.offsetHeight;
    if(top+mh>innerHeight-8) top=Math.max(8,r.top-mh-8);
    m.style.top=top+"px";
    m.querySelectorAll("div").forEach(d=>d.addEventListener("click",()=>{
      const h=document.documentElement;
      h.dataset.theme=d.dataset.t;
      localStorage.setItem("ffl-theme-v2",d.dataset.t);
      applyThemeColors();
      m.style.display="none";
      toast(THEMES[d.dataset.t].name);
    }));
  });
  document.addEventListener("click",e=>{
    const m=$("#thememenu");
    if(m.style.display==="block" && !m.contains(e.target) && e.target!==$("#theme")
       && !$("#theme").contains(e.target)) m.style.display="none";
  },true);   /* 捕获阶段：地图省份/航线 click 会 stopPropagation，冒泡阶段收不到 */
  $("#swap").addEventListener("click",e=>{
    const i=e.currentTarget.querySelector("i");
    i.style.transform="rotate(180deg)";
    setTimeout(()=>i.style.transform="",320);
    [S.f,S.t]=[S.t,S.f];
    $("#from").value=""; $("#to").value=""; apply();
  });
  const pc=$("#prods");
  for(let i=0;i<D.products.length;i++){
    const [name,label,col]=D.products[i];
    const c=document.createElement("span");
    c.className="chip";
    c.innerHTML=`<span class="dot" style="background:${prodCol(i)}"></span><span style="color:var(--ink)">${label}</span>`;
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
      if(S.d1===val&&S.d2===val){ $("#d1").value=""; $("#d2").value=""; }
      else{ $("#d1").value=val; $("#d2").value=val; }
      updDates();
    });
    qd.appendChild(b);
  }
  function updDates(){
    S.d1=$("#d1").value||null; S.d2=$("#d2").value||null;
    qd.querySelectorAll("button").forEach(b=>b.classList.toggle("on",b.dataset.d===S.d1&&S.d1===S.d2));
    apply();
  }
  $("#d1").addEventListener("change",updDates);
  $("#d2").addEventListener("change",updDates);
  $("#direct").addEventListener("change",e=>{S.direct=e.target.checked;apply();});
  $("#zin").addEventListener("click",()=>{const s=$("#map");zoomAt(s.clientWidth/2,s.clientHeight/2,1/1.45);});
  $("#zout").addEventListener("click",()=>{const s=$("#map");zoomAt(s.clientWidth/2,s.clientHeight/2,1.45);});
  $("#zhome").addEventListener("click",()=>tweenVB({...VB0},520));
  $("#collapse").addEventListener("click",()=>{
    if(isMob()) document.body.classList.toggle("panel-open");
    else document.body.classList.toggle("collapsed");
  });
  $("#fabbar").addEventListener("click",()=>{ if(window.__setCtrl) window.__setCtrl(false); document.body.classList.add("panel-open"); });
  $("#backdrop").addEventListener("click",closeSheet);
  /* 手机端抽屉：✕ 关闭 + 把手下拉关闭 */
  $("#sheetclose").addEventListener("click",closeSheet);
  {
    const sb=$("#sheetbar"), pn=$("#panel");
    let sy=null;
    sb.addEventListener("pointerdown",e=>{
      if(e.target.closest("button")) return;   /* ✕ 自己收 click；捕获会把 click 一起劫走 */
      sy=e.clientY;
      sb.setPointerCapture(e.pointerId);
      pn.style.transition="none";
    });
    sb.addEventListener("pointermove",e=>{
      if(sy===null) return;
      pn.style.transform=`translateY(${Math.max(0,e.clientY-sy)}px)`;
    });
    const sheetUp=e=>{
      if(sy===null) return;
      const d=e.clientY-sy;
      sy=null;
      pn.style.transition="";
      pn.style.transform="";
      if(d>70) closeSheet();
    };
    sb.addEventListener("pointerup",sheetUp);
    sb.addEventListener("pointercancel",()=>{sy=null;pn.style.transition="";pn.style.transform="";});
  }
  /* iOS 键盘不压缩布局视口：抽屉里输入时把抽屉整体抬到键盘上方（Android 走
     interactive-widget=resizes-content，innerHeight 已自动收缩，这里算出 0 不干预） */
  if(window.visualViewport){
    const vv=window.visualViewport, pn=$("#panel");
    const kbReset=()=>{ pn.style.maxHeight=""; pn.style.transform=""; };
    const kbSync=()=>{
      if(!isMob() || !document.body.classList.contains("panel-open")){ kbReset(); return; }
      const ae=document.activeElement;
      const typing=ae&&pn.contains(ae)&&ae.tagName==="INPUT";
      const kb=Math.round(innerHeight-vv.height-vv.offsetTop);
      if(typing&&kb>60){
        pn.style.maxHeight=vv.height+"px";
        pn.style.transform=`translateY(${-kb}px)`;
      }else kbReset();
    };
    vv.addEventListener("resize",kbSync);
    vv.addEventListener("scroll",kbSync);
    document.addEventListener("focusin",()=>setTimeout(kbSync,80));
    document.addEventListener("focusout",()=>setTimeout(kbReset,120));
  }
  addEventListener("keydown",e=>{
    if(e.key==="Escape"){ hideMenu(); hideTip(); closeSheet(); }
  });
}

/* ── 实时余票（需本机 server.py）── */
function estimateLive(){
  const fc=S.f.length?citiesOfSel(S.f):null, tc=S.t.length?citiesOfSel(S.t):null;
  const want=[...S.prods]; const w=winDays();
  const pairs=new Set();
  for(const [fi,fa,ta,dep,arr,runs] of D.spans){
    const route=D.flights[fi][3];
    if(S.direct && !(fa===route[0] && ta===route[route.length-1] && route.length===2)) continue;
    if(fc && !fc.has(AIRP[fa][1])) continue;
    if(tc && !tc.has(AIRP[ta][1])) continue;
    let rr = runs.filter(([pi])=>want.length===0||want.includes(pi));
    if(!rr.length) continue;
    if(w && !rr.some(([,flat])=>{for(let i=0;i<flat.length;i+=2){if(flat[i+1]>=w[0]&&flat[i]<=w[1])return true;}return false;})) continue;
    pairs.add(fa+"|"+ta);
  }
  const days = w? Math.max(1,w[1]-w[0]+1) : 1;
  return {pairs:pairs.size, days};
}
function updateHint(){
  if(LIVE.running){ $("#livehint").textContent="查询中…"; return; }
  if(!S.f.length||!S.t.length){ $("#livehint").textContent=""; return; }
  const {pairs,days}=estimateLive();
  const n=pairs*days;
  $("#livehint").textContent=`≈ ${n} 次查询 · 约 ${Math.max(1,Math.round(n*2/60))} 分钟（含接口延迟）`+
    (n>60?"（超上限只查前 60）":"");
}
function injectBadges(){
  document.querySelectorAll("#reslist .lbbadge").forEach(e=>e.remove());
  if(!LAST_LIVE) return;
  const byNo={};
  const emptyQ=new Set();  // 实时查过且官方无票的 (城市对,日期) → 底表行打"官方查无"
  for(const r of (LAST_LIVE.results||[])){
    if(!(r.flights||[]).length){ emptyQ.add(r.fc+"|"+r.tc+"|"+r.date); continue; }
    for(const f of r.flights){
      const fp=fflPrice(f), rp=regPrice(f);
      (byNo[f.flight]=byNo[f.flight]||[]).push({
        d:r.date, reg:fp==null,
        s: fp!=null? (f.products?Object.entries(f.products).filter(([t])=>isFFL(t)).reduce((x,[,v])=>x+v.seats,0):0) : (regPrice(f)?f.seats:0),
        p: fp!=null?fp:rp
      });
    }
  }
  document.querySelectorAll("#reslist .it").forEach(it=>{
    const host=it.querySelector(".tags");
    if(!host) return;
    const arr=byNo[it.dataset.no];
    if(arr) host.insertAdjacentHTML("beforeend", arr.slice(0,3).map(x=>
      x.reg
        ? `<span class="lb lbbadge reg"><b>${x.d.slice(5).replace("-","/")}</b> 仅普通 ¥${x.p??"—"}</span>`
        : `<span class="lb lbbadge"><b>${x.d.slice(5).replace("-","/")}</b> 余${x.s} ¥${x.p??"—"}</span>`
    ).join(""));
    const [fa,ta]=it.dataset.arc.split("|").map(Number);
    if(AIRP[fa]&&AIRP[ta]){
      const fc=AIRP[fa][1], tc=AIRP[ta][1];
      const empties=[...emptyQ].filter(k=>k.startsWith(fc+"|"+tc+"|")).map(k=>k.split("|")[2]).sort();
      if(empties.length) host.insertAdjacentHTML("beforeend",
        empties.slice(0,3).map(d=>`<span class="lb lbbadge reg"><b>${d.slice(5).replace("-","/")}</b> 官方查无</span>`).join("")
        +(empties.length>3?`<span class="lb lbbadge reg">还有${empties.length-3}天查无</span>`:""));
    }
  });
}
/* 飞飞乐档位(666/2666/66666/499) 与 普通票(几千元) 区分 */
const isFFL = t => t!=="普通";
function fflPrice(f){ let p=null;
  for(const [t,v] of Object.entries(f.products||{}))
    if(isFFL(t)&&v.price!=null&&(p==null||v.price<p)) p=v.price;
  return p; }
function regPrice(f){ const v=(f.products||{})["普通"]; return v&&v.price!=null?v.price:null; }
function sortedProducts(f){
  const order=["666","2666","66666","499","普通"];
  const ents=Object.entries(f.products||{});
  return ents.sort((a,b)=>{
    const ia=order.indexOf(a[0]), ib=order.indexOf(b[0]);
    return (ia<0?9:ia)-(ib<0?9:ib);
  });
}
function liveTables(st){
  let html="";
  for(const r of (st.results||[])){
    const fls=[...(r.flights||[])].sort((a,b)=>(fflPrice(b)!=null)-(fflPrice(a)!=null)||b.seats-a.seats);
    if(!fls.length) continue;
    html+=`<div class="grp">▸ ${r.fc} → ${r.tc} · ${r.date}</div>
      <table><tr><th>航班</th><th>时刻</th><th>类型</th><th>余票</th><th>档位</th><th>价格</th></tr>`+
      fls.map(f=>{
        const fp=fflPrice(f), rp=regPrice(f);
        return `<tr${fp==null?' style="opacity:.62"':""}><td class="no">${f.flight}</td><td>${f.dep}-${f.arr}</td>
        <td>${f.stop||""}</td><td class="seats">${f.seats}</td>
        <td>${sortedProducts(f).map(([t,v])=>{
          if(isFFL(t)){
            const pc=(D.products.find(p=>p[1]===t)||[])[2]||"#8b98c4";
            return `<span style="white-space:nowrap"><i class="dot" style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${pc};margin-right:5px;vertical-align:1px"></i><b style="color:var(--ink)">${t}</b> 余${v.seats}${v.price!=null?" ¥"+v.price:""}</span>`;
          }
          return `<span style="white-space:nowrap;color:var(--ink3)">普通 余${v.seats}${v.price!=null?" ¥"+v.price:""}</span>`;
        }).join("<br>")}</td>
        <td>${fp!=null?`<b style="color:var(--ac)">¥${fp}</b>`:"—"}${rp!=null?`<span style="color:var(--ink3);font-size:11px">（普通¥${rp}）</span>`:""}${f.tax!=null?`<span style="color:var(--ink3);font-size:11px"> +${f.tax}</span>`:""}</td></tr>`;
      }).join("")+
      `</table>`;
  }
  return html;
}
/* 点击航线 → 面板下方展开该城市对的 日期×航班 实时明细 */
function renderPairDetail(fc,tc){
  const head=`<div class="hd">🛰 ${fc} → ${tc} 实时明细<span class="x" onclick="this.closest('#arcdetail').innerHTML=''">收起 ✕</span></div>`;
  if(!LAST_LIVE||!LAST_LIVE.results)
    return head+`<div class="ph">还没有实时数据——点「🛰 查实时余票」后，这里显示该航线 日期×航班 的时间/余票/价格明细。</div>`;
  let body="";
  for(const r of LAST_LIVE.results){
    if(r.fc!==fc||r.tc!==tc||!(r.flights||[]).length) continue;
    const fls=[...r.flights].sort((a,b)=>(fflPrice(b)!=null)-(fflPrice(a)!=null)||b.seats-a.seats);
    body+=`<div class="grp" style="position:static;padding:4px 2px;margin:6px -4px 0">📅 ${r.date}</div>
      <table><tr><th>航班</th><th>时刻</th><th>类型</th><th>余票</th><th>档位</th><th>价格</th></tr>`+
      fls.map(f=>{
        const fp=fflPrice(f), rp=regPrice(f);
        return `<tr${fp==null?' style="opacity:.62"':""}><td class="no">${f.flight}</td><td>${f.dep}-${f.arr}</td>
        <td>${f.stop||""}</td><td class="seats">${f.seats}</td>
        <td>${sortedProducts(f).map(([t,v])=>{
          if(isFFL(t)){
            const pc=(D.products.find(p=>p[1]===t)||[])[2]||"#8b98c4";
            return `<span style="white-space:nowrap"><i class="dot" style="display:inline-block;width:7px;height:7px;border-radius:50%;background:${pc};margin-right:5px;vertical-align:1px"></i><b style="color:var(--ink)">${t}</b> 余${v.seats}${v.price!=null?" ¥"+v.price:""}</span>`;
          }
          return `<span style="white-space:nowrap;color:var(--ink3)">普通 余${v.seats}${v.price!=null?" ¥"+v.price:""}</span>`;
        }).join("<br>")}</td>
        <td>${fp!=null?`<b style="color:var(--ac)">¥${fp}</b>`:"—"}${rp!=null?`<span style="color:var(--ink3);font-size:11px">（普通¥${rp}）</span>`:""}</td></tr>`;
      }).join("")+`</table>`;
  }
  return head+(body||`<div class="ph">该航线不在刚才的查询范围里，或所查日期均无票——调整范围后重新点「🛰 查实时余票」。</div>`);
}
function showArcDetail(fa,ta){
  $("#arcdetail").innerHTML=renderPairDetail(AIRP[fa][1],AIRP[ta][1]);
  if(window.__setCtrl) window.__setCtrl(true);
  openSheetIfMobile(true);
  $("#arcdetail").scrollIntoView({behavior:"smooth",block:"start"});
}
function liveProgress(st){
  const done=st.lines.filter(l=>l.status==="done"||l.status==="empty").length;
  const cur=[...st.lines].reverse().find(l=>l.status==="start");
  $("#liveout").innerHTML=`<div class="pg">🛰 查询中 ${done}/${st.lines.at(-1)?.total??""} ·
    <span class="cur">${cur?cur.label:""}</span><br>
    <span style="color:var(--ink3)">被限流自动退避 · 每查完一对立刻显示在下方</span></div>`
    + liveTables(st);
  $("#liveout").scrollIntoView({behavior:"smooth",block:"nearest"});
}
function liveResult(st, fromSnap){
  LAST_LIVE=st;
  $("#livecancel").style.display="none";
  LIVE.running=false; $("#live").disabled=false; updateHint();
  const s=st.summary||{};
  if(st.error) toast("❌ 查询失败："+st.error.slice(0,40),3600);
  else if(fromSnap) toast("📡 连不上实时后端——以下为服务器定时快照，不是即时查询",3800);
  else if(s.flights) toast(`✅ 完成：${s.pairs??0} 城市对有票，共 ${s.flights} 个航班 余票≈${s.seats??0} 张`,4200);
  else if(st.lines.length) toast("查询完成：没有查到有票航班",3200);
  if(st.error){
    $("#liveout").innerHTML=`<div class="err">❌ ${st.error}
      （电脑浏览器登录 m.hnair.com 查一次飞飞乐 → F12 → airLowFareSearch → Copy as cURL →
      存到服务器 data/curl.txt）</div>`;
    $("#liveout").scrollIntoView({behavior:"smooth",block:"nearest"});
    return;
  }
  let html="";
  if(Object.keys(s).length){
    html+=`<div class="sum">📊 实时统计：有票 <b>${s.pairs??0}</b> 城市对 ｜ 可换航班 <b>${s.flights??0}</b>
      ｜ 余票 ≈<b>${s.seats??0}</b> 张`+
      (s.queried!=null?` ｜ 查询 ${s.queried} 次 / ${s.seconds??0}s`:"")+
      (s.cancelled?" ｜ <span style='color:var(--p666)'>已中断</span>":"")+"</div>";
  }
  html+=liveTables(st);
  if(html.trim()){ $("#liveout").innerHTML=html; }
  else if(st.lines.length){ $("#liveout").innerHTML='<div class="ph">实时查询完成：没有查到有票航班。</div>'; }
  apply();   // 地图弧线高亮有票航线 + 列表徽章
  $("#liveout").scrollIntoView({behavior:"smooth",block:"start"});
  const hit=[...new Set((st.results||[]).filter(r=>(r.flights||[]).some(f=>fflPrice(f)!=null)).map(r=>r.fc+"→"+r.tc))];
  if(hit.length) setTimeout(()=>toast((fromSnap?"🗺 快照里有票的航线：":"🗺 地图上发光的航线 = 查到有票：")+hit.slice(0,4).join("、")+(hit.length>4?" 等":""),4200),400);
}
/* 连不上实时后端 → 用服务器定时快照兜底。
   只展示与当前筛选（出发 / 到达 / 日期）匹配的航线；匹配不到就直说"没有"，
   ⛔ 不拿无关的监控航线冒充查询结果；想看快照全部内容再点按钮 */
function renderSnapFallback(headline){
  const all=(SNAP.results||[]).filter(r=>(r.flights||[]).length);
  const fc=S.f.length?citiesOfSel(S.f):null, tc=S.t.length?citiesOfSel(S.t):null;
  const w=winDays();
  const inRange=d=>{ if(!w) return true; const n=dayNum(d); return n>=w[0]&&n<=w[1]; };
  const hit=all.filter(r=>(!fc||fc.has(r.fc))&&(!tc||tc.has(r.tc))&&inRange(r.date));
  const route=S.f.map(x=>x.v).join("/")+" → "+S.t.map(x=>x.v).join("/");
  const when=w?`（${S.d1.slice(5).replace("-","/")}~${S.d2.slice(5).replace("-","/")}）`:"";
  const lan="__LANURL__", ts="__TSURL__";
  const how=`要查即时 / 其他航线 / 其他日期，需连接本机 server.py——`+
    (ts?`装了 Tailscale 的设备直接开 <a href="${ts}" style="color:#9cc4ff">${ts}</a>；`:"")+
    (lan?`同一 Wi-Fi 直接开 <a href="${lan}" style="color:#9cc4ff">${lan}</a>；`:"")+
    `或在能 SSH 的电脑执行 ssh -L 8000:127.0.0.1:8000 用户@服务器，再刷新本页。`;
  const box=html=>`<div class="err" style="border-color:var(--ac);color:var(--ink2);background:var(--panel2)">${html}</div>`;
  const summarize=rows=>{ const pairs=new Set(); let fl=0, seats=0;
    for(const r of rows){ const f=(r.flights||[]).filter(x=>fflPrice(x)!=null); if(!f.length) continue;
      pairs.add(r.fc+"→"+r.tc); fl+=f.length; seats+=f.reduce((a,x)=>a+(x.seats||0),0); }
    return {pairs:pairs.size, flights:fl, seats:seats}; };
  if(hit.length){
    liveResult({results:hit, summary:summarize(hit), error:"", lines:[]}, true);
    $("#liveout").insertAdjacentHTML("afterbegin", box(
      `${headline}<br>📡 快照 ${SNAP.generated||"未知时间"} 服务器抓取（数据日期 ${SNAP.date||"—"}，每 30 分钟更新）：`+
      `<b>与「${route}${when}」匹配 ${hit.length} 条航线</b>。`+
      `<details style="margin-top:6px"><summary style="cursor:pointer;color:var(--ink3)">如何查即时 / 其他航线 / 其他日期？</summary>`+
      `<div style="margin-top:4px">${how}</div></details>`));
  }else{
    $("#liveout").innerHTML=box(
      `${headline}<br>⚠️ 最近快照（${SNAP.generated||"未知时间"} 抓取，数据日期 ${SNAP.date||"—"}）只覆盖服务器监控的 ${all.length} 条航线，`+
      `<b>没有「${route}${when}」的数据</b>。底部「命中 N 个可售段」是离线底表统计，不是实时余票。${how}`)+
      `<div style="padding:8px 2px 2px"><button class="linkbtn" id="snapAll" style="margin-top:0">↓ 仍要查看快照全部内容（${all.length} 条监控航线）</button></div>`;
    $("#snapAll").addEventListener("click",()=>{
      liveResult({results:all, summary:SNAP.summary||summarize(all), error:"", lines:[]}, true);
      $("#liveout").insertAdjacentHTML("afterbegin", box(
        `📡 以下是快照<b>全部内容</b>（${SNAP.generated||""} 抓取，数据日期 ${SNAP.date||""}）——与你的筛选「${route}${when}」无关。`));
      $("#liveout").firstElementChild.scrollIntoView({behavior:"smooth",block:"start"});
    });
  }
  $("#liveout").firstElementChild.scrollIntoView({behavior:"smooth",block:"start"});
}
/* API 基址：同源 → 已保存的自定义后端（?api= 或面板里填）→ 本机 8000（Pages/文件打开 + 本机后端） */
let SNAP=null;                   // 服务器定时快照（web/live-snapshot.json），无后端时的保底数据
let LIVE_API=null;               // "" = 同源；探测成功后粘住
const liveSaved=()=>localStorage.getItem("ffl-api")||"";
const liveKey=()=>localStorage.getItem("ffl-key")||"";
function liveBases(){
  const s=liveSaved().replace(/\/+$/,"");
  // ts.net = Tailscale 内网 HTTPS 入口（装了 Tailscale 的外网/手机设备可达，无混合内容问题）；
  // LAN = 同一 Wi-Fi 直达；loopback = 本机/SSH 隧道。
  return [...new Set([...(s?[s]:[]), "", "__TSURL__", "__LANURL__",
    "http://127.0.0.1:8000", "http://localhost:8000"])];
}
async function apiProbe(){
  for(const b of liveBases()){
    try{
      const h=liveKey()?{"X-FFL-Key":liveKey()}:{};
      const r=await fetch(b+"/api/live/status",{headers:h,signal:AbortSignal.timeout(1500)});
      if(r.ok){
        const j=await r.json().catch(()=>null);
        if(j && typeof j.running==="boolean"){ LIVE_API=b; return b; }
      }
    }catch{}
  }
  return null;
}
const ap=p=>(LIVE_API||"")+p;    // p 形如 /api/live/status
const apiHeaders=()=>liveKey()?{"X-FFL-Key":liveKey()}:{};
async function pollLive(){
  LIVE.timer=setInterval(async()=>{
    let st;
    try{ st=await(await fetch(ap("/api/live/status"),{headers:apiHeaders()})).json(); }catch{ return; }
    if(st.running){ liveProgress(st); return; }
    clearInterval(LIVE.timer); LIVE.timer=null;
    liveResult(st);
  },1500);
}
$("#live").addEventListener("click",async()=>{
  if(LIVE.running) return;
  if(!S.f.length||!S.t.length){
    toast("⚠ 先选出发和到达——搜索框或点地图，可多选",2600);
    $("#liveout").innerHTML='<div class="ph">先选出发和到达（搜索框或点地图，可多选）。</div>';
    $("#liveout").scrollIntoView({behavior:"smooth",block:"nearest"});
    return;
  }
  // 关键步骤：没选日期必须先提醒，8 秒内二次点击确认才放行
  if(!S.d1 && !S.d2){
    const now=Date.now();
    if(!(LIVE.dateWarnAt && now-LIVE.dateWarnAt<8000)){
      LIVE.dateWarnAt=now;
      toast("⚠ 还没选日期——先填 📅 起止范围！确定只查明天的话，8 秒内再点一次",4600);
      return;
    }
  }
  LIVE.dateWarnAt=0;
  const body={from:S.f,to:S.t,d1:S.d1||"",d2:S.d2||"",
    products:[...S.prods].map(i=>D.products[i][0]),direct:S.direct,snapshot:$("#livesnap").checked};
  const est=estimateLive();
  if(LIVE_API===null){
    const b=await apiProbe();
    if(!b){
      const lan="__LANURL__", ts="__TSURL__";
      if(SNAP){
        // 有定时快照 → 只展示与你筛选匹配的部分，匹配不到明说
        renderSnapFallback("这个在线网页（GitHub Pages）连不上实时服务——手机流量打开时属正常。");
        return;
      }
      $("#liveout").innerHTML=`<div class="err">❌ 这个在线网页连不了实时票——完整版就在你自己的服务器上。<br>
        ${lan?`<a href="${lan}" style="color:#9cc4ff;text-decoration:underline;word-break:break-all">👉 点这里打开服务器完整版（实时查票开箱即用）</a><br>`:""}
        <span style="color:var(--ink3)">同一 Wi-Fi 直接点上面链接；不在同一网络就在任意能 SSH 的电脑上执行
        <b>ssh -L 8000:127.0.0.1:8000 用户@服务器</b>，然后刷新本页会自动连上 127.0.0.1:8000</span>
        <div style="display:flex;gap:6px;margin-top:8px;align-items:center">
          <input id="apiurl" placeholder="或手动填后端地址"
            style="flex:1;min-width:0;background:var(--panel2);border:1px solid var(--line);border-radius:9px;
            color:var(--ink);padding:7px 10px;font-size:16px;outline:none">
          <button id="apisave" class="linkbtn" style="margin-top:0;padding:6px 14px;white-space:nowrap">连接</button>
        </div></div>`;
      $("#liveout").scrollIntoView({behavior:"smooth",block:"nearest"});
      $("#apisave").addEventListener("click",async()=>{
        const u=$("#apiurl").value.trim().replace(/\/+$/,"");
        if(!u){ toast("先填后端地址"); return; }
        localStorage.setItem("ffl-api",u);
        const ok=await apiProbe();
        if(ok){ toast("🔗 已连接 "+(ok||"（同源）")); $("#liveout").innerHTML=""; }
        else toast("❌ 这个地址也连不上——确认 server.py 在跑、地址正确、来源在 CORS 白名单");
      });
      return;
    }
    toast("🔗 已连接实时服务 "+(b||"（同源）"),2400);
  }
  let j;
  try{
    j=await(await fetch(ap("/api/live/start"),{method:"POST",headers:{...apiHeaders(),"Content-Type":"application/json"},body:JSON.stringify(body)})).json();
  }catch{
    LIVE_API=null;   // 后端可能刚关掉，下次点击重新探测
    if(SNAP){
      renderSnapFallback("📡 后端连接断开（隧道断了或服务器没开）。");
    }else{
      toast("❌ 连不上本机服务——请确认 server.py 还在运行",3200);
      $("#liveout").innerHTML='<div class="err">❌ 连不上本机服务（探测过的地址：同源 / Tailscale / 局域网 / 127.0.0.1 / localhost）。<br>确认 server.py 在运行；外网设备装 Tailscale 开 __TSURL__，或先建隧道 ssh -L 8000:127.0.0.1:8000 用户@服务器。</div>';
    }
    $("#liveout").scrollIntoView({behavior:"smooth",block:"nearest"});
    return;
  }
  if(!j.ok){
    if((j.error||"").includes("已有查询")){
      // 已有任务在跑 → 直接接入它的进度显示，而不是报错
      toast("⏳ 已有查询在跑——已接入它的进度",2600);
      LIVE.running=true; $("#live").disabled=true;
      $("#livecancel").style.display="";
      $("#liveout").innerHTML='<div class="pg">接入中…</div>';
      $("#liveout").scrollIntoView({behavior:"smooth",block:"start"});
      pollLive();
      return;
    }
    toast("❌ "+(j.error||"启动失败"),3200);
    $("#liveout").innerHTML=`<div class="err">❌ ${j.error||"启动失败"}</div>`;
    $("#liveout").scrollIntoView({behavior:"smooth",block:"nearest"});
    return;
  }
  LIVE.running=true; $("#live").disabled=true;
  $("#livecancel").style.display="";
  if(window.__setCtrl) window.__setCtrl(true);   // 查询启动 → 收起控制区，把空间让给结果
  toast(`🛰 已启动：约 ${est.pairs*est.days} 次查询，预计 ${Math.max(1,Math.round(est.pairs*est.days*2/60))} 分钟`,3600);
  $("#liveout").innerHTML='<div class="pg">任务已启动…</div>';
  $("#liveout").scrollIntoView({behavior:"smooth",block:"start"});
  pollLive();
});
$("#livecancel").addEventListener("click",()=>fetch(ap("/api/live/cancel"),{method:"POST",headers:apiHeaders()}));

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
  buildLegend();
  countUp($("#kF"),D.flights.length);
  countUp($("#kS"),D.spans.length);
  countUp($("#kA"),AIRP.length);
  countUp($("#kD"),Math.round((new Date(D.max_date+"T00:00:00")-new Date(D.min_date+"T00:00:00"))/86400000)+1);
  fitProj(); bindMap(); bindCtrl(); drawMap(); syncMapZoom();
  addEventListener("resize",()=>{ syncMapZoom(); });
  addEventListener("orientationchange",()=>setTimeout(syncMapZoom,300));
  // URL 参数直达：?q=广东>云南&date=2027-01-10&prods=666,499&direct=1&api=后端地址&key=共享密钥
  const qp=new URLSearchParams(location.search);
  if(qp.get("api")) localStorage.setItem("ffl-api",qp.get("api").replace(/\/+$/,""));
  if(qp.get("key")) localStorage.setItem("ffl-key",qp.get("key"));
  const q=qp.get("q");
  if(q){
    const parts=q.split(/[>→~,,]/).filter(Boolean);
    parts.forEach((p,i)=>{
      const r=resolve(p.trim());
      if(r&&r.k!=="multi") S[i%2?"t":"f"].push({k:r.k,v:r.v});
    });
    $("#from").value=""; $("#to").value="";
  }
  if(qp.get("date")&&qp.get("date")>=D.min_date&&qp.get("date")<=D.max_date){
    S.d1=qp.get("date"); S.d2=S.d1; $("#d1").value=S.d1; $("#d2").value=S.d2;
    document.querySelectorAll("#qdates button").forEach(b=>b.classList.toggle("on",b.dataset.d===S.d1));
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
  const hasF=!!(q||S.d1||S.d2||S.prods.size||S.direct);
  apply({focus:hasF});
  if(hasF) openSheetIfMobile(S.f.length>0 && S.t.length>0 && matchSpans().length>0);   // 手机端：带参数直达时弹出结果抽屉
  // 恢复服务器上已有的实时查询结果（刷新页面后本地 LAST_LIVE 会丢）
  fetch("/api/live/status").then(r=>r.json()).then(st=>{
    if(st && (st.results||[]).length){
      LAST_LIVE=st;
      injectBadges(); drawArcs();   // 徽章 + 弧线发光恢复
    }
  }).catch(()=>{});
  // 定时快照（同源静态文件；手机流量打开 Pages 时的保底数据）
  fetch("live-snapshot.json",{cache:"no-store"}).then(r=>r.ok?r.json():null).then(j=>{
    if(j && (j.results||[]).length){
      SNAP=j; LAST_LIVE=j;
      injectBadges();              // 底表行内直接标注快照余票
    }
  }).catch(()=>{});
  $("#boot").classList.add("off");
  setTimeout(()=>$("#boot").remove(),500);
  setTimeout(()=>$("#zoomtip").classList.add("off"),7000);
})();
</script>

<style>
/* 内嵌思源宋体子集（构建时生成；空则回退系统宋体栈）。
   故意放在 body 末尾：这 580KB 若写在 head 里会阻塞渲染，手机要等整个
   HTML 下完才出字；放这里首屏先用系统宋体出地图并可交互，字体到达后 swap */
@font-face{font-family:"FFL Serif";
  src:url(data:font/woff2;base64,__FONT_R__) format("woff2");
  font-weight:400;font-display:swap}
@font-face{font-family:"FFL Serif";
  src:url(data:font/woff2;base64,__FONT_B__) format("woff2");
  font-weight:700;font-display:swap}
</style>
</body>

</html>
"""


if __name__ == "__main__":
    main()
