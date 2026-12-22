# -*- coding: utf-8 -*-
"""飞飞乐航线查询 CLI —— 支持 省→省 / 省→市 / 市→省 / 模糊别名 / 拼音。

用法：
    python3 fff.py 广东→北京            # 省到市
    python3 fff.py 广州→云南            # 市到省
    python3 fff.py 广东→云南            # 省到省
    python3 fff.py 潮汕→北京 --date 2027-01-10
    python3 fff.py banna→北京           # 拼音（全拼或首字母）
    python3 fff.py 广东→北京 --product 666 --direct
    python3 fff.py 广东→北京 --csv out.csv

可选：--date 2027-01-10 ｜ --product 666/2666/66666/499（可逗号并列）
      --direct 只看直飞 ｜ --csv 路径 ｜ --max 每城市最多显示条数
"""

import argparse
import csv
import json
import sys
from datetime import date as _date
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import hna_geo  # noqa: E402

PRODUCT_ALIAS = {
    "666": "HNA666", "2666": "HNA2666", "66666": "HNA66666", "499": "GJ499",
    "hna666": "HNA666", "hna2666": "HNA2666", "hna66666": "HNA66666", "gj499": "GJ499",
}


def load():
    d = json.loads((BASE / "data" / "flights_norm.json").read_text(encoding="utf-8"))
    aps = json.loads((BASE / "data" / "airports_full.json").read_text(encoding="utf-8"))
    return d, aps


def parse_query(q):
    for sep in ("→", "->", "=>", "到", "—", "—"):
        if sep in q:
            a, b = q.split(sep, 1)
            return a.strip(), b.strip()
    raise SystemExit("查询格式：起点→终点（如 广东→北京）")


def in_dates(runs, day):
    for a, b in runs:
        if a <= day <= b:
            return True
    return False


def weekday_summary(runs):
    """可飞日期段 → 每周几摘要（如 周二四六）。超过 5 天/周 直接给『每日』。"""
    days = set()
    for a, b in runs:
        cur = _date.fromisoformat(a)
        end = _date.fromisoformat(b)
        while cur <= end and len(days) < 8:
            days.add(cur.weekday())
            cur = cur.fromordinal(cur.toordinal() + 1)
    names = "一二三四五六日"
    if len(days) >= 6:
        return "每日"
    return "周" + "".join(names[i] for i in sorted(days))


def match_side(side, airports_index):
    geo = airports_index
    kind, val = geo.resolve(side)
    if kind == "unknown":
        tip = geo.suggest(side) if hasattr(geo, "suggest") else []
        raise SystemExit(f"❌ 认不出「{side}」" + (f"，你是不是要找：{' '.join(tip)}" if tip else "。试 省/市/机场别名/拼音"))
    if kind in ("multi", "ambiguous"):
        opts = val if isinstance(val, list) else val.get("city", []) + val.get("province", [])
        raise SystemExit(f"❌ 「{side}」有歧义：{' '.join(opts)}")
    return kind, val


def main():
    ap = argparse.ArgumentParser(description="飞飞乐航线查询（省/市/模糊）")
    ap.add_argument("query", help="如 广东→北京 / 潮汕→云南 / banna→北京")
    ap.add_argument("--date", help="只要该日期可飞：YYYY-MM-DD")
    ap.add_argument("--product", help="666 / 2666 / 66666 / 499，逗号并列")
    ap.add_argument("--direct", action="store_true", help="只看直飞（不含经停段）")
    ap.add_argument("--csv", help="结果另存 CSV 路径")
    ap.add_argument("--max", type=int, default=999, help="每对城市最多显示条数")
    args = ap.parse_args()

    data, airports_full = load()
    index = hna_geo.GeoIndex([a["name"] for a in airports_full])
    city_of = {a["name"]: a["city"] for a in airports_full}
    prov_of = {a["name"]: a["province"] for a in airports_full}

    a_txt, b_txt = parse_query(args.query)
    ka, va = match_side(a_txt, index)
    kb, vb = match_side(b_txt, index)

    products = None
    if args.product:
        products = []
        for p in args.product.split(","):
            key = PRODUCT_ALIAS.get(p.strip().lower())
            if not key:
                raise SystemExit(f"未知产品 {p}（可选 666/2666/66666/499）")
            products.append(key)

    def side_cities(kind, val):
        if kind == "province":
            return set(index.cities_in_province(val, city_of))
        if kind == "city":
            return {val}
        if kind == "airport":
            return {city_of[val]}
        return set()

    a_cities, b_cities = side_cities(ka, va), side_cities(kb, vb)

    rows = []
    for f in data["flights"]:
        for sp in f["spans"]:
            fc, tc = city_of.get(sp["from"]), city_of.get(sp["to"])
            if fc not in a_cities or tc not in b_cities:
                continue
            if args.direct and sp["from"] != f["route"][0]:
                continue
            prods = sp["products"]
            if products:
                prods = {k: v for k, v in prods.items() if k in products}
            if not prods:
                continue
            if args.date:
                if not any(in_dates(runs, args.date) for runs in prods.values()):
                    continue
            rows.append((fc, tc, sp, f, prods))

    rows.sort(key=lambda r: (r[0], r[1], r[3]["no"]))
    # 去重：同一航班同一 span 不重复
    seen, uniq = set(), []
    for fc, tc, sp, f, prods in rows:
        key = (f["no"], sp["from"], sp["to"])
        if key in seen:
            continue
        seen.add(key)
        uniq.append((fc, tc, sp, f, prods))

    label_a = va if ka != "airport" else a_txt
    label_b = vb if kb != "airport" else b_txt
    win = f"{data['min_date']} ~ {data['max_date']}"
    print(f"「{label_a}」→「{label_b}」  可售窗口 {win}")
    if args.date:
        print(f"限日期 {args.date}" + (f"｜产品 {'/'.join(products)}" if products else ""))
    print(f"命中 {len(uniq)} 条（航班×可售段）\n")

    header = f"{'航段':<22}{'航班':<9}{'航司':<10}{'机型':<7}{'时刻':<13}{'类型':<5}{'产品':<16}{'班期'}"
    print(header)
    print("-" * len(header.expandtabs()))
    cur_city = None
    for fc, tc, sp, f, prods in uniq:
        if fc != cur_city:
            cur_city = fc
            prov = prov_of.get(sp["from"], "")
            print(f"\n▸ {fc}（{prov}）")
        stops_note = "直飞" if f["route"][0] == sp["from"] and f["route"][-1] == sp["to"] and len(f["route"]) == 2 else (
            "直飞" if "-" not in "" and len(f["route"]) == 2 else f"经停{'→'.join(c.split('/')[0] for c in f['route'][1:-1])}"
        )
        if f["route"][0] != sp["from"] or f["route"][-1] != sp["to"]:
            stops_note = f"段{f['route'].index(sp['from'])+1}-{f['route'].index(sp['to'])+1}"
        seg = f"{sp['from'].split('/')[0]}/{sp['from'].split('/')[1] if '/' in sp['from'] else ''}→{sp['to'].split('/')[0]}"
        all_runs = []
        for r in prods.values():
            all_runs.extend(r)
        wd = weekday_summary(all_runs)
        prod_names = "/".join(p.replace("HNA", "") for p in prods)
        line = (f"  {seg:<20} {f['no']:<8} {f['airline']:<9} {f['ac']:<6} "
                f"{sp['dep']}-{sp['arr']:<6} {stops_note:<5} {prod_names:<15} {wd}")
        print(line)

    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8-sig") as fh:
            w = csv.writer(fh)
            w.writerow(["出发城市", "省", "出发机场", "到达城市", "省", "到达机场",
                        "航班号", "航司", "机型", "起飞", "到达", "类型", "产品", "班期", "可飞日期段"])
            for fc, tc, sp, f, prods in uniq:
                all_runs = []
                for r in prods.values():
                    all_runs.extend(r)
                stops_note = "直飞" if len(f["route"]) == 2 else "经停"
                if f["route"][0] != sp["from"] or f["route"][-1] != sp["to"]:
                    stops_note = "部分段"
                w.writerow([fc, prov_of.get(sp["from"], ""), sp["from"],
                            tc, prov_of.get(sp["to"], ""), sp["to"],
                            f["no"], f["airline"], f["ac"], sp["dep"], sp["arr"],
                            stops_note, "/".join(prods), weekday_summary(all_runs),
                            ";".join(f"{a}~{b}" for a, b in all_runs)])
        print(f"\n📄 已写出 {args.csv}")


if __name__ == "__main__":
    main()
