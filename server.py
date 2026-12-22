# -*- coding: utf-8 -*-
"""飞飞乐实时服务 —— 静态页面 + /api/live 实时余票。

    python3 server.py            # 监听 0.0.0.0:8000
    python3 server.py --port 8001 --bind 127.0.0.1

取代 `python3 -m http.server`：同样的静态服务（web/ 目录，并给 HTML 自动注入
「实时余票」浮层），外加 /api/live 实时查询接口（复用 live.py 的票据与签名，
全局 30s 频控 + 3 分钟结果缓存）。

安全：接口只暴露「查询」，不暴露票据本身；如需收紧 --bind 127.0.0.1 + SSH 隧道。
"""

import argparse
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

BASE = Path(__file__).resolve().parent
WEB = BASE / "web"
sys_path = str(BASE)
import sys  # noqa: E402
sys.path.insert(0, sys_path)

import live as _live  # noqa: E402
from live import city_code, make_sign, parse_curl, throttled_curl  # noqa: E402
from urllib.parse import parse_qsl as _pq  # noqa: E402

_LOCK = threading.Lock()
_CACHE = {}
CACHE_TTL = 180.0


def _parse_headers(headers_list):
    headers = {}
    for h in headers_list:
        if ":" in h:
            k, v = h.split(":", 1)
            headers[k.strip().lower()] = v.strip()
    return headers


def query_live(o, d, date, normal=False):
    """带锁+缓存的实时查询，返回解析后的 JSON（可直接给前端）。"""
    key = (o, d, date, normal)
    now = time.time()
    if key in _CACHE and now - _CACHE[key][0] < CACHE_TTL:
        return {**_CACHE[key][1], "cached": True}
    with _LOCK:
        now = time.time()
        if key in _CACHE and now - _CACHE[key][0] < CACHE_TTL:
            return {**_CACHE[key][1], "cached": True}
        url0, headers_list, body = parse_curl()
        try:
            oc, dc = city_code(o), city_code(d)
        except SystemExit as e:
            return {"error": str(e)}
        body["data"]["originDestinations"] = [{
            "departureDate": date, "destination": dc, "origin": oc,
            "destinationType": "1", "originType": "1",
        }]
        if normal:
            body["data"].pop("specialZone", None)
        else:
            body["data"]["specialZone"] = "ffl"
        body["common"]["stime"] = int(time.time() * 1000)
        headers = _parse_headers(headers_list)
        q = dict(_pq(urlsplit(url0).query))
        q["hnairSign"] = make_sign(headers, {"token": q["token"]}, body)
        url = (_live.URL_NORMAL if normal else _live.URL_FFL) + \
            f"?token={q['token']}&hnairSign={q['hnairSign']}"
        resp = throttled_curl(url, headers_list, body)
        if not resp.get("success", True):
            return {"error": f"{resp.get('errorCode')} {resp.get('errorMessage','')}",
                    "expired": resp.get("errorCode") == "E00001"}
        try:
            od = resp["data"]["originDestinations"][0]
            flights = []
            for it in od.get("airItineraries") or []:
                seg = it["flightSegments"][0]
                fares = []
                for p in it.get("airItineraryPrices") or []:
                    fares.append({
                        "name": p.get("fareFamilyName") or p.get("fareFamilyCode"),
                        "price": it.get("minLowPrice"),
                        "withTax": it.get("minLowPriceWithTax"),
                        "discount": p.get("discount"),
                    })
                flights.append({
                    "no": seg["operatingAirlineCode"] + seg["flightNumber"],
                    "airline": (seg.get("marketingAirlineName") or "").replace("新海航 | ", ""),
                    "ac": seg.get("displayAircraftName", ""),
                    "dep": seg["departureTime"], "arr": seg["arrivalTime"],
                    "stops": it.get("stopCitys") or [],
                    "inventory": str(it.get("inventoryQuantity", "")),
                    "saleState": it.get("saleState"),
                    "fares": fares or [{"name": "经济舱", "price": it.get("minLowPrice"),
                                        "withTax": it.get("minLowPriceWithTax"),
                                        "discount": None}],
                })
            dp = (od.get("departureDates") or [{}])[0]
            out = {"origin": od.get("origin"), "destination": od.get("destination"),
                   "date": date, "minPrice": dp.get("minPrice"),
                   "minPriceWithTax": dp.get("minPriceWithTax"), "flights": flights}
            _CACHE[key] = (now, out)
            return {**out, "cached": False}
        except Exception as e:  # noqa: BLE001
            return {"error": f"解析失败: {e}"}


LIVE_OVERLAY = """
<style>
.ffl-live-btn{position:fixed;right:16px;bottom:64px;z-index:99998;background:linear-gradient(135deg,#ff5c5c,#ffb84d);
  color:#fff;border:none;border-radius:999px;padding:10px 18px;font-size:14px;font-weight:700;cursor:pointer;
  box-shadow:0 6px 20px #0006}
.ffl-live-panel{position:fixed;right:16px;bottom:116px;z-index:99999;width:min(400px,92vw);max-height:70vh;
  overflow:auto;background:#131a2ef8;color:#e8ecff;border:1px solid #2a3560;border-radius:14px;padding:14px;
  font:13px/1.5 "PingFang SC","Microsoft YaHei",sans-serif;display:none;box-shadow:0 10px 30px #000a}
.ffl-live-panel h4{margin:0 0 8px;font-size:14px}
.ffl-live-panel .r{display:flex;gap:6px;margin:6px 0;flex-wrap:wrap}
.ffl-live-panel input{flex:1;min-width:90px;background:#1a2240;border:1px solid #2a3560;color:#e8ecff;
  border-radius:8px;padding:7px 9px;font-size:13px;outline:none}
.ffl-live-panel button.go{width:100%;background:linear-gradient(135deg,#5b8cff,#b48cff);color:#fff;border:none;
  border-radius:8px;padding:9px;font-size:14px;font-weight:700;cursor:pointer;margin-top:6px}
.ffl-live-panel .out{margin-top:8px;font-size:12.5px}
.ffl-live-panel .fl{padding:6px 0;border-bottom:1px dashed #2a3560}
.ffl-live-panel .fl b{color:#fff}
.ffl-live-panel .pr{color:#ffb84d;font-weight:700}
.ffl-live-panel .inv{color:#3ddc97}
.ffl-live-panel .warn{color:#ff9a9a;font-size:12px}
.ffl-live-panel .tip{color:#9aa5cf;font-size:11.5px;margin-top:8px}
</style>
<button class="ffl-live-btn" id="fflLiveBtn">⚡ 实时余票</button>
<div class="ffl-live-panel" id="fflLivePanel">
  <h4>⚡ 实时余票（官方接口·会员价）</h4>
  <div class="r"><input id="fflO" placeholder="出发（城市/三字码）"><input id="fflD" placeholder="到达"><input id="fflDate" type="date"></div>
  <button class="go" id="fflGo">查 询</button>
  <div class="out" id="fflOut"><div class="tip">查指定日期某航线的实时剩余票数与专享价。注意：相邻两次查询间隔约 30 秒（防风控）。</div></div>
</div>
<script>
(function(){
  var btn=document.getElementById("fflLiveBtn"),pan=document.getElementById("fflLivePanel");
  btn.addEventListener("click",function(){
    pan.style.display=pan.style.display==="block"?"none":"block";
    var di=document.getElementById("fflDate");
    if(!di.value){var t=new Date(Date.now()+86400000);di.value=t.toISOString().slice(0,10);}
  });
  function esc(s){return String(s==null?"":s).replace(/[<>&"]/g,function(c){return{"<":"&lt;",">":"&gt;","&":"&amp;",'"':"&quot;"}[c];});}
  function go(){
    var o=document.getElementById("fflO").value.trim(),d=document.getElementById("fflD").value.trim(),
        dt=document.getElementById("fflDate").value,out=document.getElementById("fflOut");
    if(!o||!d||!dt){out.innerHTML='<span class="warn">出发/到达/日期都要填</span>';return;}
    out.innerHTML="查询中…（防风控频控，最长等 30 秒）";
    fetch("/api/live?o="+encodeURIComponent(o)+"&d="+encodeURIComponent(d)+"&date="+dt)
      .then(function(r){return r.json();})
      .then(function(j){
        if(j.error){
          out.innerHTML='<span class="warn">'+esc(j.error)+(j.expired?"<br>→ 票据过期：重抓一条 airLowFareSearch 发给 AI 更新":"")+"</span>";
          return;
        }
        var h=(j.cached?"<div class='tip'>（3 分钟内缓存）</div>":"")+
          "<div>最低 <b class='pr'>¥"+esc(j.minPrice)+"</b>（含税 ¥"+esc(j.minPriceWithTax)+"）</div>";
        if(!j.flights||!j.flights.length){h+="<div class='tip'>该日期无航班返回</div>";}
        j.flights.forEach(function(f){
          h+="<div class='fl'><b>"+esc(f.no)+"</b> "+esc(f.airline)+" "+esc(f.ac)+"<br>"+
             esc(f.dep)+"→"+esc(f.arr)+" "+(f.stops&&f.stops.length?"经停"+esc(f.stops.join("/")):"直飞")+
             " ｜ <span class='inv'>库存 "+esc(f.inventory==="A"?"≥9":f.inventory)+" 张</span>";
          f.fares.forEach(function(p){
            h+="<br><span class='pr'>¥"+esc(p.price)+"</span>（含税 ¥"+esc(p.withTax)+"）"+esc(p.name||"")+
               (p.discount?" "+(parseFloat(p.discount)*10).toFixed(1)+"折":"");
          });
          h+="</div>";
        });
        out.innerHTML=h;
      })
      .catch(function(e){
        out.innerHTML='<span class="warn">请求失败：'+esc(e)+'<br>如果本页是 file:// 打开的，请改用 http://服务器IP:8000/ 访问</span>';
      });
  }
  document.getElementById("fflGo").addEventListener("click",go);
  ["fflO","fflD","fflDate"].forEach(function(id){
    document.getElementById(id).addEventListener("keydown",function(e){if(e.key==="Enter")go();});
  });
})();
</script>
"""


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # 安静一点
        pass

    def _send(self, code, body, ctype="text/html; charset=utf-8"):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parts = urlsplit(self.path)
        qs = dict(parse_qsl(parts.query))
        if parts.path == "/api/live":
            o, d, date = qs.get("o", "").strip(), qs.get("d", "").strip(), qs.get("date", "").strip()
            if not (o and d and date):
                self._send(200, json.dumps({"error": "参数：o=出发 d=到达 date=YYYY-MM-DD"},
                                           ensure_ascii=False).encode())
                return
            out = query_live(o, d, date, normal=qs.get("normal") == "1")
            self._send(200, json.dumps(out, ensure_ascii=False).encode())
            return
        path = parts.path.lstrip("/") or "index.html"
        f = (WEB / path).resolve()
        if not str(f).startswith(str(WEB.resolve())) or not f.is_file():
            self._send(404, b"not found", "text/plain")
            return
        blob = f.read_bytes()
        if f.suffix == ".html" and b"</body>" in blob:
            blob = blob.replace(b"</body>", LIVE_OVERLAY.encode("utf-8") + b"</body>", 1)
        ctype = {".html": "text/html; charset=utf-8", ".js": "text/javascript",
                 ".css": "text/css", ".json": "application/json"}.get(f.suffix, "application/octet-stream")
        self._send(200, blob, ctype)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--bind", default="0.0.0.0")
    args = ap.parse_args()
    srv = ThreadingHTTPServer((args.bind, args.port), Handler)
    print(f"✅ http://{args.bind}:{args.port}/  静态=web/ + /api/live 实时余票（30s 频控，3min 缓存）")
    srv.serve_forever()


if __name__ == "__main__":
    main()
