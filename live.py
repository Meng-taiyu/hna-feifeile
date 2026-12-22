# -*- coding: utf-8 -*-
"""飞飞乐实时查票 —— 用 data/curl.txt 里他自己的登录票据查官方实时接口。

用法：
    python3 live.py HAK SHA 2027-01-10          # 城市/机场码 → 实时航班+余票+价格
    python3 live.py 海口 西安 2027-01-10        # 中文城市名自动转三字码
    python3 live.py HAK XIY 2027-01-10 --ffl    # 走 ffl 会员价端点（默认就是 ffl）
    python3 live.py HAK SHA 2027-01-10 --normal # 走普通经济舱价端点对比
    python3 live.py --replay                    # 原样重放抓包请求（自检票据是否有效）

票据失效表现：errorCode E00001「验签错误」→ 重新抓包发我更新 data/curl.txt。
"""

import argparse
import hashlib
import hmac
import json
import shlex
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

BASE = Path(__file__).resolve().parent
CURL = BASE / "data" / "curl.txt"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36 Edg/159.0.0.0")
URL_FFL = "https://app.hnair.com/ticket/lfs/ffl/airLowFareSearch"
URL_NORMAL = "https://app.hnair.com/ticket/lfs/airLowFareSearch"
MIN_INTERVAL = 30.0          # 防风控：真实请求最小间隔（秒）
_LAST_TS = 0.0

# 海航 H5 官方签名算法（fare-hawk 2026-09-02 从 app.ff7f308e1a.js 逆向，
# 已用本机真实抓包逐字符验证）
SIGN_KEY = "21047C596EAD45209346AE29F0350491"
SIGN_CERT = "6093941774D84495A5D15D8F909CAA1E"

CITY_MAP = {}                # 中文城市名 → 三字码，从 airports_full.json 懒加载


def make_sign(headers, query, payload):
    """headers: dict(小写名→值)；query: URL query dict；payload: 请求体 dict。"""
    hna_vals = [headers[k] for k in sorted(headers) if k.startswith("hna")]
    q_vals = [str(query[k]) for k in sorted(query) if k != "hnairSign"]
    merged = {**payload.get("common", {}), **payload.get("data", {})}
    d_vals = [str(merged[k]) for k in sorted(merged)
              if isinstance(merged[k], (int, float, str, bool))]
    msg = "".join(hna_vals) + "".join(q_vals) + "".join(d_vals) + SIGN_CERT
    return hmac.new(SIGN_KEY.encode(), msg.encode(), hashlib.sha1).hexdigest().upper()


def parse_curl(path=CURL):
    """解析抓包的 curl 命令 → (url, headers, body_dict)"""
    text = path.read_text(encoding="utf-8").replace("\\\n", " ")
    toks = shlex.split(text)
    url, headers, body = None, [], None
    i = 0
    while i < len(toks):
        t = toks[i]
        if t in ("--url",):
            url = toks[i + 1]; i += 2
        elif t in ("-H",):
            headers.append(toks[i + 1]); i += 2
        elif t in ("-b", "--cookie"):
            headers.append(f"cookie: {toks[i + 1]}"); i += 2
        elif t in ("--data-raw", "--data"):
            body = toks[i + 1]; i += 2
        elif t == "curl":
            i += 1
        else:
            i += 1
    return url, headers, json.loads(body)


def throttled_curl(url, headers, body_dict, timeout=25):
    """真实请求（带 30s 频控）。用 subprocess+curl 复用浏览器同款请求形态。"""
    global _LAST_TS
    wait = MIN_INTERVAL - (time.time() - _LAST_TS)
    if wait > 0:
        print(f"⏳ 防风控频控，等 {wait:.0f}s …")
        time.sleep(wait)
    _LAST_TS = time.time()
    cmd = ["curl", "-s", "--max-time", str(timeout), "--url", url]
    for h in headers:
        if h.lower().startswith(("sec-", "priority", "accept-language")):
            continue
        cmd += ["-H", h]
    cmd += ["-H", f"user-agent: {UA}", "-H", "content-type: application/json",
            "--data-raw", json.dumps(body_dict, ensure_ascii=False, separators=(",", ":"))]
    p = subprocess.run(cmd, capture_output=True, text=True)
    try:
        return json.loads(p.stdout)
    except Exception:
        return {"success": False, "errorMessage": "非JSON响应: " + p.stdout[:200]}


def city_code(name):
    global CITY_MAP
    if not CITY_MAP:
        aps = json.loads((BASE / "data" / "airports_full.json").read_text(encoding="utf-8"))
        csv = (BASE / "data" / "CN273_cityairport_name_IATA_ICAO_coords.csv")
        import csv as _csv
        name2code = {}
        with open(csv, encoding="utf-8") as fh:
            for row in _csv.reader(fh):
                if len(row) >= 3 and row[2] and len(row[2]) == 3 and row[2].isupper():
                    name2code[row[0]] = row[2]
                    name2code[row[1]] = row[2]
        for a in aps:
            name2code.setdefault(a["city"], None)
        CITY_MAP = name2code
    n = name.strip()
    if len(n) == 3 and n.isupper():
        return n
    hit = CITY_MAP.get(n)
    if hit:
        return hit
    # 城市 → 优先主机场：从底表找该城市的任意机场名再映射
    for k, v in CITY_MAP.items():
        if k.startswith(n + "/"):
            return v
    raise SystemExit(f"认不出城市「{name}」，试三字码（如 HAK/XIY/SYA）")


def show(resp, title):
    print(f"\n===== {title} =====")
    if not resp.get("success", True):
        print(f"❌ code={resp.get('errorCode')} | {resp.get('errorMessage')}")
        if resp.get("errorCode") == "E00001":
            print("   → 票据过期/验签失败：重新抓包 airLowFareSearch 发我更新 data/curl.txt")
        if resp.get("errorCode") == "0903":
            print("   → 该日期无可订航班（可试附近日期）")
        return
    try:
        od = resp["data"]["originDestinations"][0]
        itins = od.get("airItineraries") or []
    except Exception:
        print(json.dumps(resp, ensure_ascii=False)[:600]); return
    dp = od.get("departureDates", [{}])
    if dp and isinstance(dp, list):
        d0 = dp[0]
        print(f"{od.get('origin')}→{od.get('destination')} {d0.get('date')}  "
              f"最低 ¥{d0.get('minPrice')}（含税 ¥{d0.get('minPriceWithTax')}）\n")
    if not itins:
        print("（返回成功但无航班）"); return
    for it in itins:
        seg = it["flightSegments"][0]
        no = seg["operatingAirlineCode"] + seg["flightNumber"]
        airline = (seg.get("marketingAirlineName") or "").replace("新海航 | ", "")
        stops = it.get("stopCitys") or []
        stop_txt = "直飞" if not stops else "经停" + "/".join(stops)
        inv = str(it.get("inventoryQuantity", "?"))
        inv_txt = "≥9" if inv == "A" else (f"{inv}张" if inv.isdigit() else inv)
        state = {"allowSales": "", "soldOut": "🚫售罄"}.get(it.get("saleState"), it.get("saleState"))
        line = (f"{no:<8} {airline:<6} {seg.get('displayAircraftName','')[:8]:<10}"
                f" {seg['departureTime']}→{seg['arrivalTime']:<6} {stop_txt:<10}"
                f" 库存{inv_txt:<5} {state}")
        print(line)
        for p in it.get("airItineraryPrices") or []:
            ff = p.get("fareFamilyName") or p.get("fareFamilyCode", "?")
            low = p.get("discount")
            # 价格在 travelerPrices 或 itinerary 级标量里
            tp = p.get("travelerPrices") or []
            p_txt = ""
            if tp and isinstance(tp[0], dict):
                t0 = tp[0]
                fare = t0.get("price") or t0.get("fare") or t0.get("minLowPrice")
                if fare:
                    p_txt = f"¥{fare}"
            if not p_txt:
                p_txt = f"¥{it.get('minLowPrice')}(含税¥{it.get('minLowPriceWithTax')})"
            if low:
                try:
                    low = f"{float(low) * 10:.1f}折"
                except ValueError:
                    low = f"{low}折"
                print(f"    └ {ff}  {p_txt}  {low}")
            else:
                print(f"    └ {ff}  {p_txt}")
        print()


def main():
    ap = argparse.ArgumentParser(description="飞飞乐实时查票")
    ap.add_argument("args", nargs="*", help="起点 终点 日期（或 --replay）")
    ap.add_argument("--replay", action="store_true", help="原样重放抓包请求自检票据")
    ap.add_argument("--normal", action="store_true", help="走普通端点（默认走 ffl 会员价端点）")
    args = ap.parse_args()

    url0, headers_list, body = parse_curl()

    if args.replay:
        show(throttled_curl(url0, headers_list, body), "重放抓包原请求（票据自检）")
        return

    if len(args.args) != 3:
        raise SystemExit("用法: live.py 起点 终点 日期   或   live.py --replay")
    o, d, date = args.args
    o, d = city_code(o), city_code(d)
    body["data"]["originDestinations"] = [{
        "departureDate": date, "destination": d, "origin": o,
        "destinationType": "1", "originType": "1",
    }]
    # 会员价端点必须带 specialZone=ffl；普通端点必须去掉（否则 0903 无航班）
    if args.normal:
        body["data"].pop("specialZone", None)
    else:
        body["data"]["specialZone"] = "ffl"
    body["common"]["stime"] = int(time.time() * 1000)

    headers = {}
    for h in headers_list:
        if ":" in h:
            k, v = h.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    q = dict(parse_qsl(urlsplit(url0).query))
    q["hnairSign"] = make_sign(headers, {"token": q["token"]}, body)
    url = (URL_NORMAL if args.normal else URL_FFL) + \
        f"?token={q['token']}&hnairSign={q['hnairSign']}"
    show(throttled_curl(url, headers_list, body),
         f"实时查票 {o}→{d} {date} {'普通端点' if args.normal else 'ffl会员价端点'}")


if __name__ == "__main__":
    main()
