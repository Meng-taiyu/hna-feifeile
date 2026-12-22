# -*- coding: utf-8 -*-
"""实时余票查询 CLI —— 模糊搜索（省/市/别名/拼音）→ 批量查海航飞飞乐实时余票。

用法：
    python3 live.py 广东→云南 --date 2027-01-28      # 模糊查询 + 实时余票
    python3 live.py 广州→bj --limit 10               # 限制城市对数（默认 20）
    python3 live.py 广东→云南 --dry-run              # 只列出会查哪些城市对，不发请求
    python3 live.py --check                          # 验证票据有效性（只查一对）
    python3 live.py 广东→云南 --snapshot             # 结果落盘 + 与上次对比（趋势）
    python3 live.py 广东→云南 --csv live.csv

可选：--date 2027-01-28（缺省明天）｜ --product 666/2666/66666/499 ｜ --direct
      --fare plus/normal/both（档位：plus=会员专享 666/2666 端点 ffl/，默认；
        normal=普通票价；both=两档都查，请求次数×2）
      --limit N（本次最多查 N 对，默认 20）｜ --interval 秒（默认 30，勿调低）
      --resign（刷新时间戳并按官方算法重签；默认关）

结果按产品档位分列：每个航班给 `666 余N ¥价 ｜ 2666 余N ¥价`，
CSV/快照含 余666/价666/余2666/价2666/… 各档交叉列。

票据（一次性准备）：
    电脑浏览器登录 m.hnair.com → 查一次飞飞乐航线 → F12 → Network →
    找到 airLowFareSearch 请求 → 右键 Copy as cURL → 整段粘贴保存为 data/curl.txt
    票据几天会过期：报「票据失效」时重新抓一次覆盖 data/curl.txt 即可。
    ⚠️ data/curl.txt 含你的登录凭证，已在 .gitignore 中，切勿提交或外传。

接口实现参考 shrekcg/hnair-fare-hawk (MIT)。
"""

import argparse
import csv
import hashlib
import hmac
import json
import re
import shlex
import sys
import time
from copy import deepcopy
from datetime import date as _date, timedelta
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import requests

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import hna_geo  # noqa: E402
from fff import PRODUCT_ALIAS, in_dates, load, match_side  # noqa: E402

CURL_FILE = BASE / "data" / "curl.txt"
SNAP_DIR = BASE / "snapshots"

URL_PLUS = "https://app.hnair.com/ticket/lfs/ffl/airLowFareSearch"
URL_NORMAL = "https://app.hnair.com/ticket/lfs/airLowFareSearch"

# 海航 H5 客户端签名常量（公开逆向结果，非用户凭证）
SIGN_HARD_CODE = "21047C596EAD45209346AE29F0350491"
SIGN_CERTIFICATE_HASH = "6093941774D84495A5D15D8F909CAA1E"

PLUS_TIER_RE = re.compile(r"(\d{3,6})\s*海航\s*PLUS\s*会员专享")
SOLD_OUT_STATUS = {"SOLD_OUT", "CLOSED", "CANCELLED", "NO_SEAT"}
# 产品档位：666/2666/66666/499 = PLUS 会员专享命名里的数字；「普通」= 非专享票价
TIER_ORDER = ["666", "2666", "66666", "499", "普通"]


class TicketExpired(Exception):
    """token/cookie/签名失效或被风控。"""


# ———————— curl 模板 ————————


def parse_curl(text):
    """解析 Copy as cURL 文本 → {url, query, headers, payload}。"""
    tokens = shlex.split(text.strip())
    req = {"method": "GET", "url": "", "headers": {}, "data": None}
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        if tok in ("-X", "--request") and i + 1 < len(tokens):
            req["method"] = tokens[i + 1].upper()
            i += 1
        elif tok == "--url" and i + 1 < len(tokens):
            req["url"] = tokens[i + 1]
            i += 1
        elif tok in ("-H", "--header") and i + 1 < len(tokens):
            if ":" in tokens[i + 1]:
                k, v = tokens[i + 1].split(":", 1)
                req["headers"][k.strip().lower()] = v.strip()
            i += 1
        elif tok in ("-b", "--cookie") and i + 1 < len(tokens):
            req["headers"]["cookie"] = tokens[i + 1]
            i += 1
        elif tok in ("-d", "--data", "--data-raw", "--data-binary") and i + 1 < len(tokens):
            req["data"] = tokens[i + 1]
            req["method"] = "POST"
            i += 1
        elif tok.startswith(("http://", "https://")):
            req["url"] = tok
        i += 1
    if not req["url"]:
        raise SystemExit("❌ curl.txt 里没找到请求 URL，确认复制的是完整 cURL")
    parts = urlsplit(req["url"])
    payload = {}
    if req["data"]:
        try:
            payload = json.loads(req["data"])
        except json.JSONDecodeError as e:
            raise SystemExit(f"❌ curl 请求体不是合法 JSON：{e}")
    return {
        "url": f"{parts.scheme}://{parts.netloc}{parts.path}",
        "query": dict(parse_qsl(parts.query)),
        "headers": req["headers"],
        "payload": payload,
    }


def load_template():
    if not CURL_FILE.exists():
        raise SystemExit(
            "❌ 缺票据文件 data/curl.txt。准备方法：\n"
            "   电脑浏览器登录 m.hnair.com → 查一次飞飞乐航线 → F12 → Network →\n"
            "   找 airLowFareSearch 请求 → 右键 Copy as cURL → 粘贴保存为 data/curl.txt"
        )
    tpl = parse_curl(CURL_FILE.read_text(encoding="utf-8"))
    token = tpl["query"].get("token", "")
    cookie = tpl["headers"].get("cookie", "")
    if not token or not cookie:
        raise SystemExit("❌ curl.txt 里没提取到 token/cookie，确认抓的是登录态下的请求")
    return tpl


def mask(v, n=6):
    v = str(v or "")
    return f"{v[:n]}…({len(v)}字符)" if len(v) > n else v


def make_sign(headers, query, payload):
    """海航 H5 官方签名：HMAC-SHA1，见 hnair-fare-hawk 逆向说明。"""
    hna_vals = [str(headers[k]) for k in sorted(headers) if str(k).startswith("hna")]
    q_vals = [str(query[k]) for k in sorted(query) if k != "hnairSign"]
    merged = {}
    for sec in ("common", "data"):
        v = payload.get(sec)
        if isinstance(v, dict):
            merged.update(v)
    d_vals = [str(merged[k]) for k in sorted(merged)
              if isinstance(merged[k], (int, float, str, bool))]
    msg = "".join(hna_vals) + "".join(q_vals) + "".join(d_vals) + SIGN_CERTIFICATE_HASH
    return hmac.new(SIGN_HARD_CODE.encode(), msg.encode(), hashlib.sha1).hexdigest().upper()


def build_request(tpl, dep_code, arr_code, date, tier="plus", resign=False):
    """按档位构造请求。plus → ffl/airLowFareSearch + specialZone=ffl（会员专享 666/2666）；
    normal → airLowFareSearch、不带 specialZone。两档共用同一套 token/签名，
    差异只有端点与 specialZone（hnair-fare-hawk 逆向结论），抓包抓到哪档都能派生另一档。"""
    req = {
        "url": tpl["url"],
        "query": dict(tpl["query"]),
        "headers": dict(tpl["headers"]),
        "payload": deepcopy(tpl["payload"]),
    }
    data = req["payload"].setdefault("data", {})
    ods = data.setdefault("originDestinations", [{}])
    if ods and isinstance(ods[0], dict):
        ods[0]["origin"] = dep_code.upper()
        ods[0]["destination"] = arr_code.upper()
        ods[0]["departureDate"] = date
    if tier == "plus":
        req["url"] = URL_PLUS
        data["specialZone"] = "ffl"
    else:
        req["url"] = URL_NORMAL
        data.pop("specialZone", None)
    if resign:
        common = req["payload"].setdefault("common", {})
        common["stime"] = int(time.time() * 1000)
        req["query"]["hnairSign"] = make_sign(req["headers"], req["query"], req["payload"])
    return req


# ———————— 请求与解析 ————————


def fetch_one(req, allow_resign=True):
    """发一次请求。返回 itineraries 列表（可能为空）。票据失效抛 TicketExpired。
    E00001（签名/时间戳校验不过，常见于改 payload 后沿用抓包原签名）→
    自动刷新 stime 重签重试一次。"""
    try:
        r = requests.post(req["url"], params=req["query"], headers=req["headers"],
                          json=req["payload"], timeout=20)
    except requests.RequestException as e:
        print(f"      ⚠️ 网络异常 {e.__class__.__name__}")
        return None
    if r.status_code in (401, 403):
        raise TicketExpired(f"HTTP {r.status_code}")
    if r.status_code == 429:
        print("      ⚠️ 429 限流，本轮跳过该对")
        return None
    if r.status_code in (500, 502, 503, 504):
        print(f"      ⚠️ 网关 {r.status_code}，本轮跳过该对")
        return None
    if r.status_code != 200:
        print(f"      ⚠️ HTTP {r.status_code}")
        return None
    try:
        data = r.json()
    except ValueError:
        raise TicketExpired("接口返回非 JSON（票据大概率失效）")
    code = str(data.get("code") or data.get("errorCode") or data.get("status") or "")
    msg = str(data.get("message") or data.get("msg") or "")
    if code == "E00001" and allow_resign:
        req = deepcopy(req)
        req["payload"].setdefault("common", {})["stime"] = int(time.time() * 1000)
        req["query"]["hnairSign"] = make_sign(req["headers"], req["query"], req["payload"])
        return fetch_one(req, allow_resign=False)
    if code in {"401", "403", "1001", "1002", "1003", "TOKEN_EXPIRED",
                "SIGN_INVALID", "UNAUTHORIZED", "FORBIDDEN"} or \
            any(kw in msg.lower() for kw in ("token", "sign", "auth", "expire", "登录", "失效", "鉴权")):
        raise TicketExpired(f"code={code} msg={msg}")
    d = data.get("data") if isinstance(data.get("data"), dict) else data
    its = d.get("airItineraries") or d.get("itineraries") or []
    od = d.get("originDestinations")
    if not its and isinstance(od, list) and od and isinstance(od[0], dict):
        its = od[0].get("airItineraries") or []
    return its if isinstance(its, list) else []


def _int(v):
    try:
        if isinstance(v, bool):
            return None
        return int(v)
    except (TypeError, ValueError):
        return None


def hhmm(v):
    s = str(v or "").strip()
    if " " in s:
        s = s.split(" ")[-1]
    return s[:5] if len(s) >= 5 and s[2] == ":" else s


def _tier_of(opt):
    """价格产品 → 档位字符串。「2666海航PLUS会员专享」→ 2666；
    带 purchaseUserTags（会员门槛）但命名无数字 → 保守归 666；否则普通票价。"""
    name = str(opt.get("fareFamilyName") or "")
    m = PLUS_TIER_RE.search(name)
    if m:
        return m.group(1)
    if opt.get("purchaseUserTags"):
        return "666"
    return "普通"


def _opt_price(opt):
    """单价格产品的票面价（不含税）。"""
    for key in ("minLowPrice", "memberPrice", "plusPrice", "lowPrice", "lowPriceC",
                "price", "adultPrice", "basePrice"):
        v = _int(opt.get(key))
        if v is not None:
            return v
    tp = opt.get("travelerPrices")
    if isinstance(tp, list):
        for t in tp:
            if isinstance(t, dict):
                for key in ("ticketPrice", "baseFare", "basePrice", "price", "adultPrice"):
                    v = _int(t.get(key))
                    if v is not None:
                        return v
    return None


def parse_itinerary(it):
    """单 itinerary → 按产品档位拆分余票/价格（666 与 2666 分开算），或 None。

    响应结构（hnair-fare-hawk 2026-09 实测）：airItineraries[].airItineraryPrices[]
    每项 = 一个价格产品（fareFamilyName 区分 666/2666/普通档），各自带
    flightBookingClasses[]{bookingClass, inventoryQuantity, inventoryStatus}。
    同一舱位跨产品重复出现（同一物理库存的不同产品视图），按档位内去重取最大。
    """
    if not isinstance(it, dict):
        return None
    if str(it.get("flightStatus", "")).upper() in SOLD_OUT_STATUS:
        return None
    opts = it.get("airItineraryPrices")
    if not isinstance(opts, list) or not opts:
        return None

    prods = {}   # tier → {"price":最低票面价, "cabins":{舱位:余量}}
    for o in opts:
        if not isinstance(o, dict):
            continue
        if str(o.get("status", "")).upper() in ("SOLD_OUT", "UNAVAILABLE", "CLOSED"):
            continue
        tier = _tier_of(o)
        cur = prods.setdefault(tier, {"price": None, "cabins": {}})
        p = _opt_price(o)
        if p is not None and (cur["price"] is None or p < cur["price"]):
            cur["price"] = p
        for b in o.get("flightBookingClasses") or []:
            if not isinstance(b, dict):
                continue
            code = str(b.get("bookingClass") or "").strip()
            if not code:
                continue
            qty = _int(b.get("inventoryQuantity")) or 0
            if str(b.get("inventoryStatus") or "").upper() in ("A", "AVAILABLE"):
                qty = max(qty, 10)
            cur["cabins"][code] = max(cur["cabins"].get(code, 0), max(qty, 0))

    # 只留有价格或有库存的档位
    products = {}
    for tier, v in prods.items():
        if v["price"] is None and not any(v["cabins"].values()):
            continue
        products[tier] = {
            "price": v["price"],
            "seats": sum(v["cabins"].values()),
            "cabins": " ".join(f"{c}:{q}" for c, q in sorted(v["cabins"].items())),
        }
    if not products:
        return None

    segs = it.get("flightSegments") or it.get("segments") or []
    segs = segs if isinstance(segs, list) else []
    s0 = segs[0] if segs and isinstance(segs[0], dict) else {}
    s1 = segs[-1] if segs and isinstance(segs[-1], dict) else {}
    airline = str(s0.get("airline") or s0.get("marketingAirlineCode") or "")
    fno = str(s0.get("flightNumber") or s0.get("flightNo") or "")
    flight = (airline + fno) if airline and fno else str(s0.get("flightCode") or "?")

    stop = "直飞"
    if len(segs) > 1:
        fnos = {airline + str(s.get("flightNumber") or s.get("flightNo") or "") for s in segs}
        stop = "经停" if len(fnos) <= 1 else "中转"
        via = [str(s.get("arrivalAirportCode") or "").upper() for s in segs[:-1]]
        stop += "·".join(v for v in via if v)

    prices = [v["price"] for v in products.values() if v["price"] is not None]
    return {
        "flight": flight,
        "dep": hhmm(s0.get("departureTime")),
        "arr": hhmm(s1.get("arrivalTime")),
        "stop": stop,
        "products": products,
        "seats": sum(v["seats"] for v in products.values()),
        "price": min(prices) if prices else None,
        "tax": _int(it.get("taxPrice")),
        "tiers": "/".join(t for t in TIER_ORDER if t in products) or "/".join(products),
    }


def filter_tiers(flights, wanted):
    """wanted: None=全留；set(档位名) → 每个航班只留 wanted 档位，无命中则丢弃。"""
    if wanted is None:
        return flights
    out = []
    for f in flights:
        keep = {t: v for t, v in f["products"].items() if t in wanted}
        if not keep:
            continue
        g = dict(f)
        g["products"] = keep
        g["seats"] = sum(v["seats"] for v in keep.values())
        ps = [v["price"] for v in keep.values() if v["price"] is not None]
        g["price"] = min(ps) if ps else None
        g["tiers"] = "/".join(t for t in TIER_ORDER if t in keep)
        out.append(g)
    return out


def fmt_products(f, verbose=False):
    """航班的产品档位摘要：`666 余8 ¥666 ｜ 2666 余3 ¥2666`。"""
    parts = []
    for t in TIER_ORDER:
        v = f["products"].get(t)
        if not v:
            continue
        p = f"¥{v['price']}" if v["price"] is not None else "价—"
        seg = f"{t} 余{v['seats']} {p}"
        if verbose and v["cabins"]:
            seg += f"（{v['cabins']}）"
        parts.append(seg)
    for t, v in f["products"].items():
        if t not in TIER_ORDER:
            parts.append(f"{t} 余{v['seats']} ¥{v['price']}")
    return " ｜ ".join(parts)


def normalize_tiers(text):
    """'666,2666' / 'HNA666,GJ499' → set(档位名)；解析失败返回 None。"""
    if not text:
        return None
    out = set()
    for p in text.split(","):
        p = p.strip().lower()
        if not p:
            continue
        hna = PRODUCT_ALIAS.get(p)
        if hna:
            out.add(hna.replace("HNA", "").replace("GJ", ""))
        elif p in TIER_ORDER:
            out.add(p)
    return out or None


# ———————— 城市对选择（复用底表）————————


def load_iata_map():
    """CN273 CSV：简名(城市/机场名) → IATA。简名与 airports_full.name 同构。"""
    m = {}
    import csv as _csv
    p = BASE / "data" / "CN273_cityairport_name_IATA_ICAO_coords.csv"
    with open(p, encoding="utf-8-sig") as fh:
        for row in _csv.reader(fh):
            if len(row) >= 3 and "/" in row[0] and re.fullmatch(r"[A-Z]{3}", row[2] or ""):
                m[row[0]] = row[2]
    return m


def pick_pairs(data, airports_full, a_cities, b_cities, args):
    """从底表选出  dep∈A、arr∈B、(可选日期/产品/直飞过滤) 的机场对，按 span 数降序。"""
    city_of = {a["name"]: a["city"] for a in airports_full}
    prods = [PRODUCT_ALIAS[p.strip().lower()] for p in args.product.split(",")] if args.product else None
    pairs = {}
    for f in data["flights"]:
        for sp in f["spans"]:
            fc, tc = city_of.get(sp["from"]), city_of.get(sp["to"])
            if fc not in a_cities or tc not in b_cities:
                continue
            if args.direct and (sp["from"] != f["route"][0] or sp["to"] != f["route"][-1]):
                continue
            ps = sp["products"]
            if prods:
                ps = {k: v for k, v in ps.items() if k in prods}
            if not ps:
                continue
            if args.date:
                # 单日 str 或范围 tuple(a,b)：任一产品日期段与窗口相交即命中
                dr = args.date if isinstance(args.date, tuple) else (args.date, args.date)
                if not any(not (b < dr[0] or a > dr[1]) for r in ps.values() for a, b in r):
                    continue
            key = (sp["from"], sp["to"])
            pairs[key] = pairs.get(key, 0) + 1
    return sorted(pairs.items(), key=lambda kv: -kv[1])


# ———————— 统计与快照 ————————

TIER_NAMES = ("666", "2666", "66666", "499", "普通")


def tier_cells(f):
    """扁平行 → 每档位 [余票, 价格] 交叉表单元格。"""
    cells = []
    for t in TIER_NAMES:
        v = (f.get("products") or {}).get(t)
        cells += [v["seats"] if v else "", v["price"] if v else ""]
    return cells


def cab_detail(f):
    """各档位舱位明细：666[Z:4 R:2] 2666[R:3]。"""
    return " ".join(f"{t}[{v['cabins']}]" for t, v in f["products"].items() if v["cabins"])


def print_stats(results, n_pairs):
    """查询结束后的统计摘要。results: [{pair, date, flights:[...]}]"""
    ok_pairs = {(r["pair"][0], r["pair"][1]) for r in results if r["flights"]}
    all_f = [f for r in results for f in r["flights"]]
    total_seats = sum(f["seats"] for f in all_f)
    print(f"\n📊 统计：查 {n_pairs} 对 ｜ 有票 {len(ok_pairs)} 对 ｜ "
          f"可换航班 {len(all_f)} 个 ｜ 合计余票 ≈{total_seats} 张")
    by_tier = {}
    for f in all_f:
        for t, v in f["products"].items():
            a = by_tier.setdefault(t, [0, 0])
            a[0] += v["seats"]
            a[1] += 1
    if by_tier:
        print("   分档位合计：" + " ｜ ".join(
            f"{t} 余{a[0]}({a[1]}航班)" for t, a in sorted(by_tier.items(), key=lambda kv: -kv[1][0])))
    if all_f:
        top = sorted(all_f, key=lambda f: -f["seats"])[:5]
        print("   余票 Top5：")
        for r in results:
            for f in r["flights"]:
                if f in top:
                    print(f"     {r['pair'][0].split('/')[0]}→{r['pair'][1].split('/')[0]}  "
                          f"{r['date']}  {f['flight']:<8} {fmt_products(f)}")


def live_snapshot(rows, date_str):
    """rows → snapshots/live-YYYY-MM-DD.csv（分档位列），并与上一次快照对比输出变化。"""
    SNAP_DIR.mkdir(exist_ok=True)
    out = SNAP_DIR / f"live-{date_str}.csv"
    cols = (["日期", "出发城市", "到达城市", "航班", "起飞", "到达", "类型", "总余票", "最低价", "税费"]
            + [c for t in TIER_NAMES for c in (f"余{t}", f"价{t}")] + ["舱位明细"])
    with open(out, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(cols)
        for r in rows:
            w.writerow([r["date"], r["fc"], r["tc"], r["flight"], r["dep"], r["arr"], r["stop"],
                        r["seats"], r["price"], r["tax"], *tier_cells(r), cab_detail(r)])

    prevs = sorted(SNAP_DIR.glob("live-*.csv"))
    prevs = [p for p in prevs if p != out and p.stem < out.stem]
    if prevs:
        prev_file = prevs[-1]
        prev = {}
        with open(prev_file, encoding="utf-8-sig") as fh:
            for row in csv.DictReader(fh):
                # 兼容旧版列名（余票/价格）
                seats = _int(row.get("总余票")) or _int(row.get("余票")) or 0
                price = row.get("最低价") if row.get("最低价") not in (None, "") else row.get("价格", "")
                prev[(row["日期"], row["航班"], row["出发城市"], row["到达城市"])] = (seats, str(price))
        cur = {(r["date"], r["flight"], r["fc"], r["tc"]): (r["seats"], str(r["price"])) for r in rows}
        new = [k for k in cur if k not in prev]
        gone = [k for k in prev if k not in cur]
        changed = [k for k in cur if k in prev and cur[k] != prev[k]]
        print(f"\n📄 快照 {out.name} ｜ 对比 {prev_file.name}："
              f"新增 {len(new)} ｜ 消失 {len(gone)} ｜ 变化 {len(changed)}")
        for k in new[:8]:
            print(f"   🆕 {k[1]} {k[2]}→{k[3]} 余票{cur[k][0]} ¥{cur[k][1]}")
        for k in gone[:8]:
            print(f"   🚫 {k[1]} {k[2]}→{k[3]} 已无票")
        for k in changed[:8]:
            print(f"   🔄 {k[1]} {k[2]}→{k[3]} 余票{prev[k][0]}→{cur[k][0]} ¥{prev[k][1]}→{cur[k][1]}")
    else:
        print(f"\n📄 快照已存 {out.name}（首次，无对比基准）")


# ———————— 主流程 ————————


def main():
    ap = argparse.ArgumentParser(description="飞飞乐实时余票查询（模糊搜索）")
    ap.add_argument("query", nargs="?", help="如 广东→云南 / banna→北京 / gd→yn")
    ap.add_argument("--date", help="YYYY-MM-DD 或 起~止（如 2027-01-20~2027-02-05；缺省明天）")
    ap.add_argument("--fare", choices=("plus", "normal", "both"), default="plus",
                    help="plus=会员专享档 666/2666（默认，端点 ffl/airLowFareSearch）｜"
                         "normal=普通票价｜both=两档都查（请求次数×2）")
    ap.add_argument("--product", help="666/2666/66666/499，逗号并列（同时用于底表选对与结果分档过滤）")
    ap.add_argument("--direct", action="store_true", help="只看直飞")
    ap.add_argument("--limit", type=int, default=20, help="最多查几个城市对（默认 20）")
    ap.add_argument("--max-queries", type=int, default=60, help="单次最多发多少次请求（默认 60）")
    ap.add_argument("--interval", type=int, default=30, help="每次请求间隔秒（默认 30，勿低于 15）")
    ap.add_argument("--resign", action="store_true", help="刷新 stime 并重签（默认用抓包原签名）")
    ap.add_argument("--dry-run", action="store_true", help="只列出将查询的城市对，不发请求")
    ap.add_argument("--check", action="store_true", help="只验证票据（查一对）")
    ap.add_argument("--snapshot", action="store_true", help="结果落盘 snapshots/ 并与上次对比")
    ap.add_argument("--csv", help="结果另存 CSV")
    args = ap.parse_args()

    interval = max(15, args.interval)

    data, airports_full = load()
    iata = load_iata_map()
    index = hna_geo.GeoIndex([a["name"] for a in airports_full])
    city_of = {a["name"]: a["city"] for a in airports_full}
    prov_of = {a["name"]: a["province"] for a in airports_full}

    # 日期：单日 或 起~止范围（接口一天一查，范围会展开成多天）
    raw = args.date or ""
    if "~" in raw:
        a, b = (s.strip() for s in raw.split("~", 1))
        d0, d1 = a, b
    elif raw:
        d0 = d1 = raw
    else:
        d0 = d1 = (_date.today() + timedelta(days=1)).isoformat()
    if _date.fromisoformat(d0) > _date.fromisoformat(d1):
        d0, d1 = d1, d0
    days = []
    cur = _date.fromisoformat(d0)
    while cur <= _date.fromisoformat(d1) and len(days) < 31:
        days.append(cur.isoformat())
        cur += timedelta(days=1)
    args.date = (d0, d1)  # pick_pairs 按窗口相交筛选
    base_min, base_max = data.get("min_date"), data.get("max_date")
    if base_min and (d1 < base_min or d0 > base_max):
        print(f"⚠️ {d0}~{d1} 与底表窗口 {base_min}~{base_max} 无交集，大概率无票")
    win = f"{d0}" if d0 == d1 else f"{d0}~{d1}"

    if args.check:
        a_cities, b_cities = {"广州"}, {"北京"}
    else:
        if not args.query:
            raise SystemExit("查询格式：起点→终点（如 广东→云南），或 --check 验证票据")
        a_txt, b_txt = [s.strip() for s in re.split("→|->|=>|到", args.query, maxsplit=1)]
        ka, va = match_side(a_txt, index)
        kb, vb = match_side(b_txt, index)

        def cities(kind, val):
            if kind == "province":
                return set(index.cities_in_province(val, city_of))
            if kind in ("city", "airport"):
                return {val if kind == "city" else city_of[val]}
            return set()

        a_cities, b_cities = cities(ka, va), cities(kb, vb)

    pairs = pick_pairs(data, airports_full, a_cities, b_cities, args)
    n_total = len(pairs)
    pairs = pairs[: 1 if args.check else args.limit]
    combos = [(p[0], d) for p in pairs for d in days]  # p=((出发,到达),span数) → (出发,到达)
    budget = min(len(combos), args.max_queries)
    print(f"「{'/'.join(sorted(a_cities))[:30]}」→「{'/'.join(sorted(b_cities))[:30]}」  {win}")
    print(f"底表命中 {n_total} 个机场对 × {len(days)} 天 = {len(combos)} 次查询"
          + (f"，本次查前 {budget} 个（--max-queries 上限；预计 {budget * interval // 60} 分钟）"
             if len(combos) > budget else f"（预计 {budget * interval // 60} 分钟）"))

    if args.dry_run:
        for (f_, t_), n in pairs:
            print(f"  {f_}→{t_}  底表span {n}")
        return

    tpl = load_template()
    print(f"票据 OK：token {mask(tpl['query'].get('token'))}  cookie {mask(tpl['headers'].get('cookie'), 8)}")
    fares = ["plus", "normal"] if args.fare == "both" else [args.fare]
    tiers_wanted = normalize_tiers(args.product)
    if tiers_wanted:
        print(f"档位过滤：{'/'.join(t for t in TIER_ORDER if t in tiers_wanted)}")

    results, rows = [], []
    t0 = time.time()
    try:
        for k, ((f_, t_), day) in enumerate(combos[:budget], 1):
            dep_i, arr_i = iata.get(f_), iata.get(t_)
            if not dep_i or not arr_i:
                print(f"[{k}/{budget}] {f_}→{t_} {day}  ⚠️ 缺三字码，跳过")
                continue
            print(f"[{k}/{budget}] {f_.split('/')[0]}→{t_.split('/')[0]} {day}（{dep_i}-{arr_i}"
                  + (f" {'+'.join(fares)}）" if len(fares) > 1 else "）"), end="", flush=True)
            merged = {}
            dead = None
            for fi, fare in enumerate(fares):
                req = build_request(tpl, dep_i, arr_i, day, tier=fare, resign=args.resign)
                try:
                    its = fetch_one(req)
                except TicketExpired as e:
                    if args.resign:  # 重签被拒 → 回退抓包原签名再试一次
                        its = fetch_one(build_request(tpl, dep_i, arr_i, day, tier=fare, resign=False))
                    else:
                        dead = e
                        break
                if args.check and its:
                    names = [str(o.get("fareFamilyName")) for it in its
                             for o in (it.get("airItineraryPrices") or []) if isinstance(o, dict)]
                    if names:
                        print(f"\n      fareFamilyName 样本：{' / '.join(dict.fromkeys(names))[:180]}")
                for x in (parse_itinerary(it) for it in (its or [])):
                    if not x:
                        continue
                    m = merged.get(x["flight"])
                    if m:  # both 模式：同航班合并两档（同档取更低票面价）
                        for t, v in x["products"].items():
                            old = m["products"].get(t)
                            if old is None or (v["price"] is not None
                                               and (old["price"] is None or v["price"] < old["price"])):
                                m["products"][t] = v
                        m["seats"] = sum(v["seats"] for v in m["products"].values())
                        ps = [v["price"] for v in m["products"].values() if v["price"] is not None]
                        m["price"] = min(ps) if ps else None
                        m["tiers"] = "/".join(t for t in TIER_ORDER if t in m["products"])
                    else:
                        merged[x["flight"]] = x
                if fi < len(fares) - 1:
                    time.sleep(interval)
            if dead is not None:
                raise SystemExit(
                    f"\n❌ 票据失效（{dead}）。重新抓包覆盖 data/curl.txt：\n"
                    "   m.hnair.com 查一次飞飞乐 → F12 → airLowFareSearch → Copy as cURL")
            flights = sorted(merged.values(), key=lambda x: -x["seats"])
            flights = filter_tiers(flights, tiers_wanted)
            if flights or merged:
                results.append({"pair": (f_, t_), "date": day, "flights": flights})
                for f in flights:
                    rows.append({"fc": f_.split("/")[0], "tc": t_.split("/")[0], "date": day,
                                 "prov_f": prov_of.get(f_, ""), "prov_t": prov_of.get(t_, ""), **f})
            print(f"  {'✅ ' + str(len(flights)) + ' 个航班' if flights else '— 无票'}")
            if k < budget:
                time.sleep(interval)
    except KeyboardInterrupt:
        print("\n⏹ 已中断，显示已完成部分")

    print(f"\n⏱ 用时 {int(time.time() - t0)} 秒")
    if not results:
        print("没有查到任何航班。")
        return

    for r in results:
        fc, tc = r["pair"][0].split("/")[0], r["pair"][1].split("/")[0]
        print(f"\n▸ {fc}→{tc}  {r['date']}")
        for f in r["flights"]:
            tax = f"/税费{f['tax']}" if f["tax"] is not None else ""
            print(f"  {f['flight']:<8} {f['dep']}-{f['arr']:<6} {f['stop']:<10} {fmt_products(f)}{tax}")

    print_stats(results, budget)

    if args.snapshot:
        live_snapshot(rows, days[0])
    if args.csv:
        cols = (["日期", "出发城市", "省", "到达城市", "省", "航班", "起飞", "到达", "类型",
                 "总余票", "最低价", "税费"]
                + [c for t in TIER_NAMES for c in (f"余{t}", f"价{t}")] + ["舱位明细"])
        with open(args.csv, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(cols)
            for r in rows:
                w.writerow([r["date"], r["fc"], r.get("prov_f", ""), r["tc"], r.get("prov_t", ""),
                            r["flight"], r["dep"], r["arr"], r["stop"],
                            r["seats"], r["price"], r["tax"], *tier_cells(r), cab_detail(r)])
        print(f"\n📄 已写出 {args.csv}")


if __name__ == "__main__":
    main()
