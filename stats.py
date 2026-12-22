# -*- coding: utf-8 -*-
"""飞飞乐航线统计 —— 全国/省/市 概览 + 日期快照（做趋势用）。

用法：
    python3 stats.py                     # 全国：每省 航班数/城市数/航段数
    python3 stats.py 广东                # 省内：每城市可达目的地与航班数
    python3 stats.py 广州                # 单市：全部目的地明细
    python3 stats.py 广东 --date 2027-01-10 --product 666
    python3 stats.py --snapshot          # 写 snapshots/ 快照并与上次对比（新增/停飞航线）
    python3 stats.py --top               # 全国航线 Top30（按航班数）
"""

import argparse
import csv
import json
import sys
from collections import defaultdict
from datetime import date as _date
from pathlib import Path

BASE = Path(__file__).resolve().parent
sys.path.insert(0, str(BASE))
import hna_geo  # noqa: E402
from fff import PRODUCT_ALIAS, in_dates, load, weekday_summary  # noqa: E402


def flatten(data, airports_full, args, index):
    """按过滤条件摊平所有可售 span → [(fromCity,toCity,span,flight,prods)]。"""
    city_of = {a["name"]: a["city"] for a in airports_full}
    products = [PRODUCT_ALIAS[p.strip().lower()] for p in args.product.split(",")] if args.product else None
    out = []
    for f in data["flights"]:
        for sp in f["spans"]:
            prods = sp["products"]
            if products:
                prods = {k: v for k, v in prods.items() if k in products}
            if not prods:
                continue
            if args.date and not any(in_dates(r, args.date) for r in prods.values()):
                continue
            out.append((city_of[sp["from"]], city_of[sp["to"]], sp, f, prods))
    return out


def dedup_pairs(rows):
    """城市对 → 航班号集合（一条航线一行）。"""
    pairs = defaultdict(set)
    spaninfo = {}
    for fc, tc, sp, f, prods in rows:
        key = (fc, tc)
        pairs[key].add(f["no"])
        spaninfo[key] = (sp, prods)
    return pairs, spaninfo


def main():
    ap = argparse.ArgumentParser(description="飞飞乐航线统计")
    ap.add_argument("target", nargs="?", help="省名或城市名，缺省=全国")
    ap.add_argument("--date")
    ap.add_argument("--product")
    ap.add_argument("--snapshot", action="store_true", help="写快照并对比上次")
    ap.add_argument("--top", action="store_true", help="全国航线 Top30")
    args = ap.parse_args()

    data, airports_full = load()
    index = hna_geo.GeoIndex([a["name"] for a in airports_full])
    prov_of = {a["name"]: a["province"] for a in airports_full}
    rows = flatten(data, airports_full, args, index)

    if args.snapshot:
        do_snapshot(rows, data)
        return

    if args.top:
        pairs, spaninfo = dedup_pairs(rows)
        ranked = sorted(pairs.items(), key=lambda kv: -len(kv[1]))[:30]
        print(f"全国航线 Top30（可售窗口 {data['min_date']}~{data['max_date']}）\n")
        for (fc, tc), nos in ranked:
            sp, prods = spaninfo[(fc, tc)]
            all_runs = [r for v in prods.values() for r in v]
            print(f"  {fc:<8}→{tc:<8} {len(nos):>2} 班  {sp['dep']}-{sp['arr']:<6} "
                  f"{'/'.join(p.replace('HNA','') for p in prods):<15} {weekday_summary(all_runs)}")
        return

    if not args.target:
        # 全国概览：按省
        prov_seg = defaultdict(set)     # 省 → {(航班号,出发机场,到达机场)}
        prov_city = defaultdict(set)    # 省 → {通航城市}
        for fc, tc, sp, f, prods in rows:
            prov = prov_of_key(fc, index)
            prov_seg[prov].add((f["no"], sp["from"], sp["to"]))
            for c in (fc, tc):
                cprov = hna_geo.CITY_PROVINCE.get(c)
                if cprov:
                    prov_city[cprov].add(c)
        print(f"全国概览  可售窗口 {data['min_date']} ~ {data['max_date']}  "
              f"航班 {len(data['flights'])} 条\n")
        print(f"{'省/区':<6}{'通航城市':>6}{'航线段':>8}")
        for prov in sorted(prov_seg, key=lambda p: -len(prov_seg[p])):
            print(f"{prov:<6}{len(prov_city[prov]):>7}{len(prov_seg[prov]):>8}")
        print("\n用法：stats.py 广东（省详情）｜stats.py 广州（市详情）｜--snapshot --top")
        return

    kind, val = index.resolve(args.target)
    if kind == "province":
        show_province(val, rows, index)
    elif kind in ("city", "airport"):
        city = val if kind == "city" else index.city_of_airport[val]
        show_city(city, rows, index)
    else:
        raise SystemExit(f"认不出「{args.target}」，先试 fff.py 的查询确认拼写")


def prov_of_key(city, index):
    import hna_geo
    return hna_geo.CITY_PROVINCE.get(city, "未知")


def show_province(prov, rows, index):
    cities = index.cities_in_province(prov)
    per_city_out = defaultdict(set)      # 出发城市 → 目的地城市集合
    per_city_in = defaultdict(set)
    per_city_flights = defaultdict(set)
    detail = defaultdict(lambda: defaultdict(set))
    for fc, tc, sp, f, prods in rows:
        if fc in cities or tc in cities:
            per_city_flights[fc].add(f["no"])
            per_city_flights[tc].add(f["no"])
        if fc in cities:
            per_city_out[fc].add(tc)
            detail[fc][tc].add(f["no"])
        if tc in cities:
            per_city_in[tc].add(fc)
    print(f"「{prov}」航线概览（进出双向）\n")
    print(f"{'城市':<8}{'出港航线':>6}{'进港航线':>6}{'涉及航班':>6}   主要目的地（按航班数）")
    for c in cities:
        if c not in per_city_flights:
            continue
        outs = per_city_out.get(c, set())
        ins = per_city_in.get(c, set())
        top = sorted(detail[c].items(), key=lambda kv: -len(kv[1]))[:6]
        tops = " ".join(f"{t[0]}{len(nos)}班" for t, nos in top)
        print(f"{c:<8}{len(outs):>7}{len(ins):>7}{len(per_city_flights[c]):>8}   {tops}")


def show_city(city, rows, index):
    out_rows = [(fc, tc, sp, f, prods) for fc, tc, sp, f, prods in rows if fc == city]
    in_rows = [(fc, tc, sp, f, prods) for fc, tc, sp, f, prods in rows if tc == city]
    print(f"「{city}」出港 {len(out_rows)} 段｜进港 {len(in_rows)} 段\n")
    agg = defaultdict(set)
    for fc, tc, sp, f, prods in out_rows:
        agg[tc].add(f["no"])
    print("目的地（按航班数）:")
    for tc, nos in sorted(agg.items(), key=lambda kv: -len(kv[1])):
        print(f"  → {tc:<8} {len(nos)} 班")
    print("\n出港航班明细:")
    for fc, tc, sp, f, prods in sorted(out_rows, key=lambda r: r[3]["no"]):
        all_runs = [r for v in prods.values() for r in v]
        prods_s = "/".join(p.replace("HNA", "") for p in prods)
        print(f"  {f['no']:<8} {tc:<8} {sp['dep']}-{sp['arr']:<6} {prods_s:<15} {weekday_summary(all_runs)}")


def do_snapshot(rows, data):
    snap_dir = BASE / "snapshots"
    snap_dir.mkdir(exist_ok=True)
    today = _date.today().isoformat()
    pairs, _ = dedup_pairs(rows)
    path = snap_dir / f"snapshot-{today}.csv"
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["出发城市", "到达城市", "航班数", "航班号"])
        for (fc, tc), nos in sorted(pairs.items()):
            w.writerow([fc, tc, len(nos), " ".join(sorted(nos))])
    print(f"📄 快照已写 {path}（{len(pairs)} 个航线对）")
    prevs = sorted(snap_dir.glob("snapshot-*.csv"))
    if len(prevs) >= 2:
        old_path = prevs[-2]
        old = {}
        with open(old_path, encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                old[(r["出发城市"], r["到达城市"])] = r["航班号"]
        cur = {k: v for k, v in ((k, " ".join(sorted(v))) for k, v in pairs.items())}
        added = set(cur) - set(old)
        removed = set(old) - set(cur)
        changed = {k for k in set(cur) & set(old) if cur[k] != old[k]}
        print(f"\n对比 {old_path.name} → 今日：")
        print(f"  新增航线 {len(added)}: " + " ".join(f"{a}→{b}" for a, b in sorted(added)[:20]))
        print(f"  消失航线 {len(removed)}: " + " ".join(f"{a}→{b}" for a, b in sorted(removed)[:20]))
        print(f"  班期变化 {len(changed)}")


if __name__ == "__main__":
    main()
