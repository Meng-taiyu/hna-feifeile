# -*- coding: utf-8 -*-
"""从 HNA666-flight-map 的 fm.html 解包航班底表，生成本地可查询数据。

用法：
    python3 update_data.py                 # 用 data/fm.html 解码
    python3 update_data.py --fetch         # 先从 GitHub 拉最新 fm.html 再解码
    python3 update_data.py --file xxx.html # 指定本地 html

产出：
    data/flights_norm.json  —— 全部航班（航段+可售 span+产品可飞日期）
    data/airports_full.json —— 机场（城市/省/别名/坐标）
"""

import argparse
import base64
import gzip
import json
import re
import sys
import urllib.request
from datetime import date, datetime
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"

RAW_URLS = [
    "https://raw.githubusercontent.com/Blackxool/HNA666-flight-map/main/fm.html",
    "https://ghfast.top/https://raw.githubusercontent.com/Blackxool/HNA666-flight-map/main/fm.html",
    "https://gh-proxy.com/https://raw.githubusercontent.com/Blackxool/HNA666-flight-map/main/fm.html",
]


def fetch_html(dest: Path) -> None:
    last_err = None
    for url in RAW_URLS:
        try:
            print(f"拉取 {url.split('/')[2]} ...")
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            blob = urllib.request.urlopen(req, timeout=60).read()
            if len(blob) > 100_000:
                dest.write_bytes(blob)
                print(f"  已保存 {dest} ({len(blob)//1024} KB)")
                return
            last_err = RuntimeError(f"响应过小: {len(blob)}B")
        except Exception as e:  # noqa: BLE001
            last_err = e
            print(f"  失败: {e}")
    raise SystemExit(f"所有镜像拉取失败：{last_err}；可手动下载 fm.html 放到 data/ 后重跑")


def parse_clock_minutes(text):
    m = re.match(r"(\d{1,2}):(\d{2})", text or "")
    if not m:
        return None
    return int(m.group(1)) * 60 + int(m.group(2))


def plus_one(text):
    return bool(re.search(r"次日|\+1", text or ""))


def compress_runs(dates):
    """ISO 日期列表 → [ [start,end], ... ] 连续段压缩。"""
    if not dates:
        return []
    ds = sorted(set(dates))
    runs = []
    start = prev = datetime.strptime(ds[0], "%Y-%m-%d").date()
    for d in ds[1:]:
        cur = datetime.strptime(d, "%Y-%m-%d").date()
        if (cur - prev).days == 1:
            prev = cur
        else:
            runs.append([start.isoformat(), prev.isoformat()])
            start = prev = cur
    runs.append([start.isoformat(), prev.isoformat()])
    return runs


def main():
    ap = argparse.ArgumentParser(description="解包飞飞乐航班底表")
    ap.add_argument("--fetch", action="store_true", help="先从 GitHub 拉最新 fm.html")
    ap.add_argument("--file", help="指定本地 html 路径")
    args = ap.parse_args()

    html_path = Path(args.file) if args.file else DATA / "fm.html"
    if args.fetch:
        fetch_html(html_path)
    if not html_path.exists():
        raise SystemExit(f"找不到 {html_path}，先运行 --fetch 或手动下载")

    s = html_path.read_text(encoding="utf-8")
    m = re.search(r'<script[^>]*id="map-data"[^>]*>(.*?)</script>', s, re.S)
    if not m:
        raise SystemExit("fm.html 中找不到 map-data 数据块（上游格式可能变了）")
    payload = json.loads(gzip.decompress(base64.b64decode(m.group(1).strip())))

    airports = [a[0] for a in payload["airports"]]          # 「城市/机场名」
    coords = {a[0]: (a[1], a[2]) for a in payload["airports"]}
    layers = payload["layers"]                              # [{name,label,brand}]
    clocks = payload["clocks"]                              # [["HH:MM", note]]
    calendars = payload["calendars"]                        # [[iso, ...]]
    records = payload["records"]

    mb = re.search(r"const hnaBlackouts\s*=\s*(\[\[.*?\]\])", s, re.S)
    blackouts = json.loads(mb.group(1)) if mb else []
    blackouts.sort()

    def dates_of(cal_idx, product):
        days = calendars[cal_idx]
        if product in ("HNA666", "HNA2666"):
            days = [d for d in days if not any(a <= d <= b for a, b in blackouts)]
        return days

    all_days = sorted({d for c in calendars for d in c})
    flights = []
    for airline, no, ac, stops, times, intervals in records:
        route = [airports[i] for i in stops]
        legs = []
        for k in range(len(route) - 1):
            dep_txt, _ = clocks[times[2 * k]]
            arr_txt, _ = clocks[times[2 * k + 1]]
            legs.append({
                "from": route[k], "to": route[k + 1],
                "dep": dep_txt, "arr": arr_txt,
            })
        spans = []
        for i, j, rights in intervals:
            if j - i > len(legs):
                continue
            dep_txt = clocks[times[2 * i]][0]
            arr_txt = clocks[times[2 * (j - 1) + 1]][0]
            products = {}
            for layer_idx, cal_idx in rights:
                name = layers[layer_idx]["name"]
                days = dates_of(cal_idx, name)
                if days:
                    products[name] = compress_runs(days)
            if products:
                spans.append({
                    "from": route[i], "to": route[j],
                    "dep": dep_txt, "arr": arr_txt,
                    "products": products,
                })
        flights.append({
            "airline": airline, "no": no, "ac": ac, "route": route,
            "legs": legs, "spans": spans,
        })

    # —— 机场表：城市/省/别名/坐标 ——
    sys.path.insert(0, str(BASE))
    import hna_geo

    geo = hna_geo.CITY_PROVINCE
    airports_full = []
    for full in airports:
        city, _, airport = full.partition("/")
        airports_full.append({
            "name": full, "city": city, "airport": airport or city,
            "province": geo.get(city, "未知"),
            "coords": coords.get(full),
        })

    unknown = sorted({a["city"] for a in airports_full if a["province"] == "未知"})
    if unknown:
        print(f"⚠️ 未匹配省份的城市（补 hna_geo.CITY_PROVINCE）: {' '.join(unknown)}")

    out_flights = {
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "source": "Blackxool/HNA666-flight-map fm.html",
        "min_date": all_days[0] if all_days else None,
        "max_date": all_days[-1] if all_days else None,
        "blackouts": blackouts,
        "products": [l["name"] for l in layers],
        "flights": flights,
    }
    (DATA / "flights_norm.json").write_text(
        json.dumps(out_flights, ensure_ascii=False), encoding="utf-8")
    (DATA / "airports_full.json").write_text(
        json.dumps(airports_full, ensure_ascii=False), encoding="utf-8")

    n_span = sum(len(f["spans"]) for f in flights)
    print(f"✅ 航班 {len(flights)} 条 | 可售 span {n_span} 个 | 机场 {len(airports)} 个")
    print(f"   可售窗口 {out_flights['min_date']} ~ {out_flights['max_date']}")
    print(f"   666/2666 黑出段 {len(blackouts)} 条（春运等）")


if __name__ == "__main__":
    main()
