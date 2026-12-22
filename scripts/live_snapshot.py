#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""定时实时快照：按 data/watchlist.txt 的航线清单查真实余票，产出 web/live-snapshot.json，
供 GitHub Pages 手机端直接展示（数据标注生成时间，每轮自动推送）。

由 systemd user timer（ffl-snapshot.timer）每 30 分钟调用；也可手动运行。
查询走服务器本机出口（与 curl.txt 同源 IP，风控最友好）；失败时保留上一份快照不覆盖。
"""

import json
import re
import sys
import time
from copy import deepcopy
from datetime import date as _date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

BASE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BASE))
import live  # noqa: E402
import hna_geo  # noqa: E402
from fff import load  # noqa: E402

WATCH = BASE / "data" / "watchlist.txt"
OUT = BASE / "web" / "live-snapshot.json"
MAX_PAIRS = 2      # 每条航线最多查几个机场对
INTERVAL = 5       # 请求间隔秒（6 次查询 ≈ 30 秒一轮）
DEFAULT_TIERS = None  # 默认不限档位；行尾 |666,2666 可按航线覆盖


def read_watchlist():
    routes = []
    for line in WATCH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            routes.append(line)
    return routes


def parse_route(line):
    """'广东→云南|666,2666' → (a_txt, b_txt, tiers|None)"""
    parts = [s.strip() for s in line.split("|")]
    segs = [s for s in re.split("→|->|=>|到", parts[0]) if s.strip()]
    if len(segs) < 2:
        raise ValueError(f"航线格式不对：{line}")
    tiers = live.normalize_tiers(parts[1]) if len(parts) > 1 else None
    return segs[0], segs[1], tiers


def main():
    t0 = time.time()
    data, aps = load()
    iata = live.load_iata_map()
    index = hna_geo.GeoIndex([a["name"] for a in aps])
    prov_of = {a["name"]: a["province"] for a in aps}

    routes = read_watchlist()
    if not routes:
        print("watchlist 为空，跳过")
        return

    day = (_date.today() + timedelta(days=1)).isoformat()   # 每轮固定查「明天」
    tpl = live.load_template()

    results, rows = [], []
    n_ok = n_flights = total_seats = nq = 0
    ok_pairs = set()

    for q in routes:
        try:
            a_txt, b_txt, tiers = parse_route(q)
        except ValueError as e:
            print(f"⚠ {e}")
            continue
        ka, va = live.match_side(a_txt, index)
        kb, vb = live.match_side(b_txt, index)

        def cities(kind, val):
            if kind == "province":
                return set(index.cities_in_province(val, city_of))
            if kind in ("city", "airport"):
                return {val if kind == "city" else city_of[val]}
            return set()

        city_of = {a["name"]: a["city"] for a in aps}
        a_cities, b_cities = cities(ka, va), cities(kb, vb)
        args = SimpleNamespace(date=day, product=q.split("|", 1)[1] if "|" in q else None, direct=False)
        pairs = live.pick_pairs(data, aps, a_cities, b_cities, args)[:MAX_PAIRS]
        if not pairs:
            print(f"· {q}：底表无命中，跳过")
            continue

        merged = {}
        for ((f_, t_), _n) in pairs:
            dep_i, arr_i = iata.get(f_), iata.get(t_)
            if not dep_i or not arr_i:
                continue
            req = live.build_request(tpl, dep_i, arr_i, day, tier="plus", resign=False)
            try:
                its = live.fetch_one(req)
            except live.TicketExpired as e:
                raise SystemExit(
                    f"❌ 票据失效（{e}）——重新抓包覆盖 data/curl.txt 后重跑。本轮保留旧快照。")
            nq += 1
            for x in (live.parse_itinerary(it) for it in (its or [])):
                if not x:
                    continue
                m = merged.get(x["flight"])
                if m:
                    for t, v in x["products"].items():
                        old = m["products"].get(t)
                        if old is None or (v["price"] is not None and
                                           (old["price"] is None or v["price"] < old["price"])):
                            m["products"][t] = v
                    m["seats"] = sum(v["seats"] for v in m["products"].values())
                    ps = [v["price"] for v in m["products"].values() if v["price"] is not None]
                    m["price"] = min(ps) if ps else None
                else:
                    merged[x["flight"]] = x
            time.sleep(INTERVAL)

        flights = sorted(merged.values(), key=lambda x: -x["seats"])
        flights = live.filter_tiers(flights, tiers)
        fc, tc = f_.split("/")[0], t_.split("/")[0]
        results.append({"fc": fc, "tc": tc, "date": day,
                        "prov_f": prov_of.get(f_, ""), "prov_t": prov_of.get(t_, ""),
                        "flights": flights})
        for f in flights:
            rows.append({"fc": fc, "tc": tc, "date": day, **f})
        if flights:
            ok_pairs.add((fc, tc))
            n_flights += len(flights)
            total_seats += sum(f["seats"] for f in flights)
        print(f"· {q} → {fc}→{tc}：{len(flights)} 个航班")

    snap = {
        "running": False,
        "lines": [],
        "results": results,
        "summary": {"pairs": len(ok_pairs), "flights": n_flights, "seats": total_seats,
                    "queried": nq, "seconds": int(time.time() - t0), "snapshot": True},
        "error": "", "date": day, "watchlist": routes,
        "generated": datetime.now().strftime("%Y-%m-%d %H:%M"),
    }
    OUT.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
    print(f"✅ 快照已写入 {OUT.name}（{day}，{n_flights} 航班，余票≈{total_seats}，{nq} 次查询）")

    # 推送到 GitHub（Pages 自动部署）。复写最近一次快照提交，避免历史膨胀；
    # 若顶端提交不是快照提交（说明有新的人工提交），则另立新提交。
    import subprocess
    try:
        def git(*args):
            return subprocess.run(["git", *args], cwd=BASE, check=True,
                                  capture_output=True, text=True).stdout.strip()
        git("add", "web/live-snapshot.json")
        last = git("log", "-1", "--format=%s")
        if last.startswith("live: 定时快照"):
            git("commit", "--amend", "--no-edit")
        else:
            git("commit", "-m", "live: 定时快照（自动更新）")
        git("push", "-f")
        print("✅ 已推送到 GitHub（Pages 自动部署中）")
    except subprocess.CalledProcessError as e:
        print("⚠ git 推送失败（快照已保存在本地）:", (e.stderr or e.stdout or "")[-200:])


if __name__ == "__main__":
    main()
