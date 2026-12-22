# -*- coding: utf-8 -*-
"""本机后端：静态页面 + 实时余票查询 API（网页交互用）。

    python3 server.py                  # 127.0.0.1:8000
    python3 server.py --interval 45    # 每次请求间隔秒（默认 30）
    python3 server.py --max-queries 80 # 单次任务查询上限（默认 60）

接口：
    GET  /                     → web/index.html（及其余静态文件）
    POST /api/live/start       → {from:[{k,v}...], to:[...], d1, d2,
                                  products:["666","2666"...], fare:"plus"|"normal"|"both",
                                  direct, snapshot}
    GET  /api/live/status      → 进度 + 结果（flights[].products 按档位分列余票/价格）
    POST /api/live/cancel      → 停止当前任务

安全：只绑 127.0.0.1（走 SSH 隧道访问）；票据在服务端 data/curl.txt，不下发给浏览器。
"""

import argparse
import json
import threading
import time
from datetime import date as _date, timedelta
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

BASE = Path(__file__).resolve().parent
sys_path = str(BASE)
import sys  # noqa: E402
sys.path.insert(0, sys_path)

import live  # noqa: E402
from fff import load  # noqa: E402
import hna_geo  # noqa: E402

WEB = BASE / "web"
MIME = {".html": "text/html", ".js": "text/javascript", ".css": "text/css",
        ".json": "application/json", ".png": "image/png", ".svg": "image/svg+xml",
        ".ico": "image/x-image"}


# ———————— 任务状态 ————————


class LiveJob:
    def __init__(self):
        self.lock = threading.Lock()
        self.running = False
        self.cancel = False
        self.thread = None   # 工作线程句柄（用于识别"线程已死但状态卡住"）
        self.lines = []      # 进度行 {k,total,label,status,msg}
        self.results = []    # [{fc,tc,prov_f,prov_t,date,flights:[...]}]
        self.rows = []       # 快照用扁平行
        self.summary = {}
        self.error = ""
        self.date = ""

    def snapshot(self):
        with self.lock:
            return {
                "running": self.running,
                "lines": list(self.lines[-400:]),
                "results": list(self.results),
                "summary": dict(self.summary),
                "error": self.error,
                "date": self.date,
            }


JOB = LiveJob()
CFG = SimpleNamespace(interval=30, max_queries=60, max_days=31, allow_origins=(), key="")
DATA, AIRPORTS = None, None
IATA = {}
_INDEX = None


def prepare():
    global DATA, AIRPORTS, IATA, _INDEX
    DATA, AIRPORTS = load()
    IATA = live.load_iata_map()
    _INDEX = hna_geo.GeoIndex([a["name"] for a in AIRPORTS])  # 与网页搜索同一套模糊索引


def region_cities(regions):
    """[{k:'p'|'c', v:名}] → 城市集合；v 支持别名/拼音/简名模糊解析。"""
    city_of = {a["name"]: a["city"] for a in AIRPORTS}
    provs = {a["province"] for a in AIRPORTS}
    cities = set(city_of.values())
    out = set()
    for r in regions:
        k, v = r.get("k"), str(r.get("v") or "").strip()
        if k == "p" and v in provs:
            out |= {a["city"] for a in AIRPORTS if a["province"] == v}
        elif k == "c" and v in cities:
            out.add(v)
        elif v:  # 模糊兜底：banna / 潮汕 / 简名 等
            kind, val = _INDEX.resolve(v)
            if kind == "province" and val in provs:
                out |= {a["city"] for a in AIRPORTS if a["province"] == val}
            elif kind == "city" and val in cities:
                out.add(val)
            elif kind == "airport":
                c = city_of.get(val)
                if c:
                    out.add(c)
            elif kind in ("multi", "ambiguous", "unknown") and isinstance(val, list):
                for item in val:
                    if item in cities:
                        out.add(item)
                    elif item in provs:
                        out |= {a["city"] for a in AIRPORTS if a["province"] == item}
    return out


def date_list(d1, d2):
    """(''或ISO, ''或ISO) → ISO 日期列表（≤ max_days）。"""
    today = _date.today()
    d1 = d1 or (d2 or "")
    d2 = d2 or d1
    if not d1:
        return [(today + timedelta(days=1)).isoformat()]
    try:
        a, b = _date.fromisoformat(d1), _date.fromisoformat(d2)
    except ValueError:
        raise ValueError(f"日期格式不对：{d1}~{d2}")
    if a > b:
        a, b = b, a
    days = []
    cur = a
    while cur <= b and len(days) < CFG.max_days:
        days.append(cur.isoformat())
        cur += timedelta(days=1)
    return days


def run_job(payload):
    """工作线程：选对 → 逐(对,日期)查询。"""
    t0 = time.time()
    try:
        a_cities = region_cities(payload.get("from") or [])
        b_cities = region_cities(payload.get("to") or [])
        if not a_cities or not b_cities:
            raise ValueError("出发/到达至少各选一个省或市")
        dates = date_list(payload.get("d1") or "", payload.get("d2") or "")
        fares = ["plus", "normal"] if payload.get("fare") == "both" else [payload.get("fare") or "plus"]
        # 前端可能发 "HNA666"/"666" 两种风格 → 归一化为档位名（666/2666/66666/499/普通）
        tiers_wanted = {t.replace("HNA", "").replace("GJ", "")
                        for t in (payload.get("products") or [])}
        tiers_wanted = {t for t in tiers_wanted if t in live.TIER_ORDER} or None
        args = SimpleNamespace(
            date=(dates[0], dates[-1]) if len(dates) > 1 else dates[0],
            product=",".join(payload.get("products") or []) or None,
            direct=bool(payload.get("direct")),
        )
        pairs = live.pick_pairs(DATA, AIRPORTS, a_cities, b_cities, args)
        combos = [(p[0], d) for p in pairs for d in dates]  # p=((出发,到达),span数)
        budget = min(len(combos), CFG.max_queries)
        with JOB.lock:
            JOB.date = f"{dates[0]}~{dates[-1]}" if len(dates) > 1 else dates[0]
        if len(combos) > CFG.max_queries:
            JOB.line(-1, len(combos), "", "warn",
                     f"组合 {len(combos)} 个超过上限，只查前 {budget} 个（缩小范围或调 server --max-queries）")
        if len(fares) > 1:
            JOB.line(-1, len(combos), "", "warn", "both 模式：每个组合发 2 次请求（plus+normal），耗时×2")
        tpl = live.load_template()
    except Exception as e:  # noqa: BLE001
        with JOB.lock:
            JOB.error = str(e)
            JOB.running = False
        return

    ok_pairs, n_flights, seats = set(), 0, 0
    dyn_interval = CFG.interval  # 自适应间隔：限流翻倍(≤30s)，连续成功逐步降回
    for k, (pair, day) in enumerate(combos[:budget], 1):
        if JOB.cancel:
            with JOB.lock:
                JOB.summary["cancelled"] = True
            break
        f_, t_ = pair
        dep_i, arr_i = IATA.get(f_), IATA.get(t_)
        label = f"{f_.split('/')[0]}→{t_.split('/')[0]} {day}"
        JOB.line(k, budget, label, "start", "")
        if not dep_i or not arr_i:
            JOB.line(k, budget, label, "skip", "缺三字码")
            continue
        merged = {}
        dead = None
        for fi, fare in enumerate(fares):
            req = live.build_request(tpl, dep_i, arr_i, day, tier=fare, resign=False)
            try:
                its = live.fetch_one(req)
            except live.TicketExpired as e:
                with JOB.lock:
                    JOB.error = f"票据失效（{e}）：重新抓包覆盖 data/curl.txt"
                dead = True
                break
            if its is None:
                dyn_interval = min(dyn_interval * 2, 30)  # 429/网络异常 → 退避
            else:
                dyn_interval = max(CFG.interval, dyn_interval // 2)
            if its:
                for x in (live.parse_itinerary(it) for it in its):
                    if not x:
                        continue
                    m = merged.get(x["flight"])
                    if m:
                        for t, v in x["products"].items():
                            old = m["products"].get(t)
                            if old is None or (v["price"] is not None
                                               and (old["price"] is None or v["price"] < old["price"])):
                                m["products"][t] = v
                        m["seats"] = sum(v["seats"] for v in m["products"].values())
                        ps = [v["price"] for v in m["products"].values() if v["price"] is not None]
                        m["price"] = min(ps) if ps else None
                        m["tiers"] = "/".join(t for t in live.TIER_ORDER if t in m["products"])
                    else:
                        merged[x["flight"]] = x
            if fi < len(fares) - 1:
                time.sleep(dyn_interval)
        if dead:
            break
        flights = sorted(merged.values(), key=lambda x: -x["seats"])
        flights = live.filter_tiers(flights, tiers_wanted)
        fc, tc = f_.split("/")[0], t_.split("/")[0]
        prov_f = next((a["province"] for a in AIRPORTS if a["name"] == f_), "")
        prov_t = next((a["province"] for a in AIRPORTS if a["name"] == t_), "")
        with JOB.lock:
            JOB.results.append({"fc": fc, "tc": tc, "prov_f": prov_f, "prov_t": prov_t,
                                "date": day, "flights": flights})
        for f in flights:
            JOB.rows.append({"fc": fc, "tc": tc, "date": day, **f})
        if flights:
            ok_pairs.add((fc, tc))
            n_flights += len(flights)
            seats += sum(f["seats"] for f in flights)
        JOB.line(k, budget, label, "done" if flights else "empty",
                 f"{len(flights)} 个航班" if flights else "无票")
        time.sleep(dyn_interval)

    with JOB.lock:
        JOB.summary.update({
            "pairs": len(ok_pairs), "flights": n_flights, "seats": seats,
            "queried": min(k, budget) if combos else 0,
            "seconds": int(time.time() - t0),
        })
        JOB.running = False
    if payload.get("snapshot") and JOB.rows:
        try:
            live.live_snapshot(JOB.rows, dates[0])
        except Exception as e:  # noqa: BLE001
            JOB.line(-1, budget, "", "warn", f"快照写入失败：{e}")


def _add_line(self, k, total, label, status, msg):
    with self.lock:
        self.lines.append({"k": k, "total": total, "label": label, "status": status, "msg": msg})


LiveJob.line = _add_line


def _safe_run(payload):
    """线程兜底：任何逃逸异常都打印堆栈并把 running 复位，绝不卡死状态。"""
    try:
        run_job(payload)
    except Exception:  # noqa: BLE001
        import traceback
        traceback.print_exc()
        with JOB.lock:
            if not JOB.error:
                JOB.error = "任务异常中断（详见服务端日志 /tmp/fff-server.log）"
            JOB.running = False


# ———————— HTTP ————————


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # 安静模式
        pass

    # CORS：放行自家的 GitHub Pages 站点与本机来源（file:// 的 Origin 是 "null"），
    # 服务只绑 127.0.0.1，且票据不出服务端——浏览器端只拿到查询结果。
    ALLOWED_ORIGIN_PREFIXES = ("http://localhost", "http://127.0.0.1")
    ALLOWED_ORIGINS = ("https://meng-taiyu.github.io", "null")

    def _cors(self):
        o = self.headers.get("Origin") or ""
        ok = o in self.ALLOWED_ORIGINS or o.startswith(self.ALLOWED_ORIGIN_PREFIXES)
        if not ok:
            for pat in CFG.allow_origins:            # "*." 开头 = 后缀匹配（如 *.trycloudflare.com）
                if pat.startswith("*.") and o.endswith(pat[1:]): ok = True; break
                if o.startswith(pat): ok = True; break
        if ok:
            self.send_header("Access-Control-Allow-Origin", o)
            self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type, X-FFL-Key")

    def _authed(self):
        """CFG.key 为空 = 不启用；否则校验 X-FFL-Key 头或 ?key= 参数。"""
        if not CFG.key:
            return True
        q = parse_qs(urlsplit(self.path).query).get("key", [""])
        return (self.headers.get("X-FFL-Key") or q[0]) == CFG.key

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")  # 页面更新即时生效，防旧缓存
        if urlsplit(self.path).path.startswith("/api/"):
            self._cors()
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"))

    def do_GET(self):
        path = urlsplit(self.path).path
        if path == "/api/live/status":
            if not self._authed():
                self._json({"ok": False, "error": "需要密钥（X-FFL-Key 或 ?key=）"}, 401)
                return
            self._json(JOB.snapshot())
            return
        f = WEB / (path.lstrip("/") or "index.html")
        if not f.exists() or not f.is_file() or ".." in path:
            self._send(404, b"not found", "text/plain")
            return
        self._send(200, f.read_bytes(), MIME.get(f.suffix, "application/octet-stream"))

    def do_POST(self):
        if self.path != "/api/live/start" and self.path != "/api/live/cancel":
            self._send(404, b"not found", "text/plain")
            return
        if not self._authed():
            self._json({"ok": False, "error": "需要密钥（X-FFL-Key 或 ?key=）"}, 401)
            return
        if self.path == "/api/live/cancel":
            JOB.cancel = True
            with JOB.lock:  # 线程已死时 cancel 也能立刻解锁
                if JOB.thread is not None and not JOB.thread.is_alive():
                    JOB.running = False
                    JOB.summary["cancelled"] = True
            self._json({"ok": True})
            return
        try:
            n = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(n) or b"{}")
        except (ValueError, json.JSONDecodeError):
            self._json({"ok": False, "error": "请求体不是 JSON"}, 400)
            return
        with JOB.lock:
            # 线程已死但 running 卡住 → 自动接管，绝不永久 409
            if JOB.running and JOB.thread is not None and not JOB.thread.is_alive():
                JOB.running = False
            if JOB.running:
                self._json({"ok": False, "error": "已有查询在进行，请等它结束或先停止"}, 409)
                return
            JOB.__dict__.update(lines=[], results=[], rows=[], summary={}, error="",
                                cancel=False, running=True, date="")
        th = threading.Thread(target=_safe_run, args=(payload,), daemon=True)
        with JOB.lock:
            JOB.thread = th
        th.start()
        self._json({"ok": True})


def main():
    ap = argparse.ArgumentParser(description="飞飞乐本机服务（静态页 + 实时余票 API）")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1", help="绑定地址（默认 127.0.0.1；配合隧道无需改）")
    ap.add_argument("--interval", type=float, default=0.1, help="每次请求间隔秒（默认 0.1；瓶颈是接口延迟，被限流会自动退避）")
    ap.add_argument("--max-queries", type=int, default=60, help="单次任务查询上限（默认 60）")
    ap.add_argument("--allow-origin", action="append", default=[],
                    help="额外出战的 CORS 允许源：前缀或 *.后缀（如 *.trycloudflare.com），可多次")
    ap.add_argument("--key", default="", help="共享密钥：设置后 /api/* 需带 X-FFL-Key 头或 ?key=（暴露公网时建议）")
    a = ap.parse_args()
    CFG.interval = max(0.1, a.interval)
    CFG.max_queries = a.max_queries
    CFG.allow_origins = tuple(a.allow_origin)
    CFG.key = a.key
    prepare()
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    print(f"✅ http://{a.host}:{a.port}  （频控 {CFG.interval}s，单任务上限 {CFG.max_queries} 次查询"
          + (f"，额外来源 {len(a.allow_origin)} 个" if a.allow_origin else "")
          + ("，密钥保护" if a.key else "") + "）")
    srv.serve_forever()


if __name__ == "__main__":
    main()
