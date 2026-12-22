# -*- coding: utf-8 -*-
"""生成自包含交互地图 web/index.html（全离线、零 CDN 依赖）。

    python3 build_web.py
    # 输出 web/index.html —— 浏览器直接打开

嵌入内容（均 gzip+base64，浏览器 DecompressionStream 解包）：
  payload  —— 精简航班表（机场用下标、日期用相对天数、日期段压缩成 [起,止] 整数对）
  geo      —— 省级行政区多边形（来自上游 fm.html 的 map-boundaries，adcode 映射省名）
  pinyin   —— 省/市/别名/全拼/首字母 索引（Python 侧用 pypinyin 预生成）
"""

import base64
import gzip
import json
import re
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
    ("HNA666", "666", "#ff5c5c"),
    ("HNA2666", "2666", "#8f7bff"),
    ("HNA66666", "66666", "#ffb84d"),
    ("GJ499", "499", "#3ddc97"),
]


def gb64(obj):
    return base64.b64encode(gzip.compress(
        json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), 9)).decode()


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
        key = f["no"]
        if key not in f_idx:
            f_idx[key] = len(flights)
            ai = airlines.setdefault(f["airline"], len(airlines))
            flights.append([key, ai, f["ac"], [ap_idx[r] for r in f["route"]]])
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

    html = TEMPLATE
    for token, val in [
        ("__PAYLOAD__", PAYLOAD), ("__GEO__", GEODATA),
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
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=1">
<title>飞飞乐航线地图 · 海航随心飞票源</title>
<style>
:root{
  --bg:#0b1020; --panel:#131a2ecc; --panel2:#1a2240; --line:#2a3560;
  --tx:#e8ecff; --tx2:#9aa5cf; --ac:#5b8cff; --ok:#3ddc97; --warn:#ffb84d;
  --p666:#ff5c5c; --p2666:#8f7bff; --p66666:#ffb84d; --p499:#3ddc97;
}
*{box-sizing:border-box;margin:0;padding:0}
html,body{height:100%}
body{background:var(--bg);color:var(--tx);font:14px/1.5 "PingFang SC","Microsoft YaHei",system-ui,sans-serif;overflow:hidden}
#app{display:flex;height:100%}
/* ── 左面板 ── */
#panel{width:380px;min-width:340px;background:var(--panel);backdrop-filter:blur(10px);
  border-right:1px solid var(--line);display:flex;flex-direction:column;z-index:5;transition:margin .25s}
body.collapsed #panel{margin-left:-380px}
#head{padding:14px 16px 10px;border-bottom:1px solid var(--line)}
#head h1{font-size:17px;letter-spacing:.5px;background:linear-gradient(90deg,#7fb2ff,#b48cff,#ff9ec6);
  -webkit-background-clip:text;background-clip:text;color:transparent;display:inline-block}
#head .sub{color:var(--tx2);font-size:11.5px;margin-top:3px}
#ctrl{padding:12px 14px;display:flex;flex-direction:column;gap:9px;border-bottom:1px solid var(--line)}
.row{display:flex;gap:8px;align-items:center}
.fld{position:relative;flex:1}
.fld label{position:absolute;left:10px;top:-8px;font-size:10.5px;color:var(--tx2);background:var(--panel2);
  padding:0 5px;border-radius:4px;z-index:2}
.fld input{width:100%;background:var(--panel2);border:1px solid var(--line);border-radius:9px;
  color:var(--tx);padding:9px 10px;font-size:14px;outline:none}
.fld input:focus{border-color:var(--ac)}
#swap{background:var(--panel2);border:1px solid var(--line);color:var(--tx2);border-radius:9px;
  width:34px;height:36px;cursor:pointer;flex:none;font-size:16px}
#swap:hover{color:var(--tx);border-color:var(--ac)}
#sugg{position:absolute;left:0;right:0;top:calc(100% + 4px);background:#1b2344f2;border:1px solid var(--line);
  border-radius:10px;overflow:hidden;display:none;z-index:30;box-shadow:0 8px 24px #0008}
#sugg div{padding:8px 12px;cursor:pointer;font-size:13.5px}
#sugg div:hover,#sugg div.on{background:#2a3560}
#sugg .k{color:var(--tx2);font-size:11px;margin-left:6px}
.chips{display:flex;gap:6px;flex-wrap:wrap}
.chip{display:inline-flex;align-items:center;gap:5px;background:var(--panel2);border:1px solid var(--line);
  border-radius:999px;padding:4px 10px;font-size:12px;cursor:pointer;user-select:none;color:var(--tx2)}
.chip .dot{width:8px;height:8px;border-radius:50%}
.chip.on{color:var(--tx);border-color:currentColor}
.tog{display:flex;align-items:center;gap:6px;font-size:12.5px;color:var(--tx2);cursor:pointer;user-select:none}
.tog input{accent-color:var(--ac)}
#res{flex:1;overflow-y:auto;padding:10px 12px 20px}
#res::-webkit-scrollbar{width:8px}
#res::-webkit-scrollbar-thumb{background:#2a3560;border-radius:4px}
.grp{margin:10px 0 4px;font-size:13px;color:#aab4e8;font-weight:600}
.it{padding:7px 9px;border-radius:9px;cursor:pointer;display:flex;flex-wrap:wrap;gap:4px 10px;align-items:baseline}
.it:hover{background:#1d274e}
.it .no{font-weight:700;color:#cfe0ff;min-width:64px}
.it .tm{color:var(--tx2);font-size:12.5px}
.it .rt{font-size:12px;color:#8fa3d6}
.pd{font-size:11px;padding:1px 7px;border-radius:999px;border:1px solid}
#stat{padding:10px 14px;border-top:1px solid var(--line);font-size:12px;color:var(--tx2)}
#stat b{color:var(--tx)}
.bar{height:6px;border-radius:3px;background:#1d274e;overflow:hidden;margin-top:4px}
.bar i{display:block;height:100%;border-radius:3px}
/* ── 地图 ── */
#mapwrap{flex:1;position:relative;background:radial-gradient(1200px 700px at 70% 20%,#16204a 0%,var(--bg) 70%)}
svg#map{width:100%;height:100%;display:block;cursor:grab}
svg#map.drag{cursor:grabbing}
.prov{fill:#182247;stroke:#2c3a6e;stroke-width:.6;transition:fill .15s}
.prov:hover{fill:#243366}
.prov.selF{fill:#1e3a5f;stroke:#5b8cff}
.prov.selT{fill:#3a2a5f;stroke:#b48cff}
.prov.none{fill:#12192f}
.arc{fill:none;opacity:.30;pointer-events:stroke;cursor:pointer}
.arc:hover{opacity:.95}
#hl{fill:none;stroke:#fff;stroke-width:2.2;opacity:.95;filter:drop-shadow(0 0 6px #fff8)}
.apc{fill:#8fa8ff;stroke:#0b1020;stroke-width:1;cursor:pointer}
.apc:hover{fill:#fff}
.apl{fill:#9aa5cf;font-size:11px;pointer-events:none}
#tip{position:fixed;background:#1b2344f5;border:1px solid var(--line);border-radius:10px;padding:8px 12px;
  font-size:12.5px;pointer-events:none;display:none;z-index:50;box-shadow:0 8px 24px #000a;max-width:340px}
#tip .t{font-weight:700;margin-bottom:2px}
#tip .s{color:var(--tx2)}
#menu{position:fixed;background:#1b2344f5;border:1px solid var(--line);border-radius:10px;overflow:hidden;
  display:none;z-index:50;box-shadow:0 8px 24px #000a;min-width:150px}
#menu div{padding:9px 14px;cursor:pointer;font-size:13px}
#menu div:hover{background:#2a3560}
#btns{position:absolute;right:14px;top:12px;display:flex;gap:8px;z-index:6}
#btns button{background:var(--panel);backdrop-filter:blur(8px);border:1px solid var(--line);color:var(--tx2);
  border-radius:9px;padding:7px 12px;cursor:pointer;font-size:12.5px}
#btns button:hover{color:var(--tx);border-color:var(--ac)}
#legend{position:absolute;right:14px;bottom:14px;background:#131a2eb8;backdrop-filter:blur(8px);
  border:1px solid var(--line);border-radius:10px;padding:9px 12px;font-size:12px;color:var(--tx2);z-index:6}
#legend .l{display:flex;align-items:center;gap:6px;margin:2px 0}
#legend .d{width:16px;height:3px;border-radius:2px}
#zoomtip{position:absolute;left:50%;transform:translateX(-50%);bottom:16px;color:var(--tx2);font-size:11.5px;
  background:#131a2e99;padding:5px 12px;border-radius:999px;z-index:6}
@media (max-width:760px){
  #panel{position:absolute;left:0;top:0;bottom:0;width:86%;min-width:0}
  body.collapsed #panel{margin-left:-100%}
}
</style>
</head>
<body>
<div id="app">
  <div id="panel">
    <div id="head">
      <h1>飞飞乐航线地图</h1>
      <div class="sub">海航随心飞 666 / 2666 / 66666 / 长龙499 · 可售窗口 <span id="win"></span><br>
      <span id="geninfo"></span></div>
    </div>
    <div id="ctrl">
      <div class="row">
        <div class="fld"><label>出发（省/市/别名/拼音）</label><input id="from" autocomplete="off" placeholder="如：广东 / 潮汕 / banna"><div id="suggF" class="sugg"></div></div>
        <button id="swap" title="交换出发/到达">⇄</button>
        <div class="fld"><label>到达（省/市/别名/拼音）</label><input id="to" autocomplete="off" placeholder="如：云南 / bj"><div id="suggT" class="sugg"></div></div>
      </div>
      <div class="row" style="justify-content:space-between">
        <div class="chips" id="prods"></div>
      </div>
      <div class="row" style="gap:14px">
        <label class="tog"><input type="date" id="date" min="__MINDATE__" max="__MAXDATE__"> 只看这天可飞</label>
        <label class="tog"><input type="checkbox" id="direct"> 只要直飞</label>
      </div>
    </div>
    <div id="res"><div style="color:var(--tx2);font-size:12.5px;padding:8px 4px">选出发/到达后这里列出全部航班；点地图省份或机场也能选。<br><br>底表口径：可售 span（经停自动拆段）；666/2666 已扣除春运黑出 2027-01-22~03-02。</div></div>
    <div id="stat"></div>
  </div>
  <div id="mapwrap">
    <svg id="map"><g id="gProv"></g><g id="gArc"></g><g id="gAp"></g><path id="hl" d=""/></svg>
    <div id="btns">
      <button id="collapse">☰ 面板</button>
      <button id="reset">复位</button>
    </div>
    <div id="legend"></div>
    <div id="zoomtip">滚轮缩放 · 拖动平移 · 点省份/机场设出发到达 · 点航线看班次</div>
  </div>
</div>
<div id="tip"></div>
<div id="menu"></div>

<script id="pay" type="application/gzip+base64">__PAYLOAD__</script>
<script id="geo" type="application/gzip+base64">__GEO__</script>
<script>
"use strict";
const $ = s => document.querySelector(s);
async function unpack(id){
  const b = Uint8Array.from(atob(document.getElementById(id).textContent.trim()), c => c.charCodeAt(0));
  const st = new Blob([b]).stream().pipeThrough(new DecompressionStream('gzip'));
  return await new Response(st).json();
}

/* ── 状态 ── */
let D, GEO, AIRP, CITYOF, PROVOF, S = {fk:null,fv:null,tk:null,tv:null,prods:new Set(),date:null,direct:false};
let VB = {x:0,y:0,w:1000,h:700}, VB0;

const PROD_ALIAS = {"666":0,"2666":1,"66666":2,"499":3};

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
    if(out.length>=8) break;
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
  const pd = D.products.map(p=>p[0]);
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
  const h = (y1-y0)*SC + 20;
  VB = {x:0,y:0,w:1000,h};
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

/* ── 渲染 ── */
function drawMap(){
  const svg=$("#map");
  svg.setAttribute("viewBox",`${VB.x} ${VB.y} ${VB.w} ${VB.h}`);
  const gp=$("#gProv");
  if(!gp.hasChildNodes()){
    for(const g of GEO){
      const has = AIRP.some(a=>a[2]===g.name);
      const p=document.createElementNS("http://www.w3.org/2000/svg","path");
      p.setAttribute("d", g.rings.map(ringPath).join(" "));
      p.setAttribute("class","prov"+(has?"":" none"));
      p.dataset.name=g.name;
      p.addEventListener("click",e=>{e.stopPropagation();provMenu(e,g.name,has);});
      p.addEventListener("mousemove",e=>showTip(e,`<div class="t">${g.name}</div><div class="s">${has?"点设出发/到达":"无通航机场"}</div>`));
      p.addEventListener("mouseleave",hideTip);
      gp.appendChild(p);
    }
    const ga=$("#gArc"), gap=$("#gAp");
    for(let k=0;k<AIRP.length;k++){
      const [name,city,prov,lat,lon]=AIRP[k];
      const [x,y]=px(lon,lat);
      const c=document.createElementNS("http://www.w3.org/2000/svg","circle");
      c.setAttribute("cx",x.toFixed(1)); c.setAttribute("cy",y.toFixed(1)); c.setAttribute("r",2.6);
      c.setAttribute("class","apc"); c.dataset.k=k;
      c.addEventListener("click",e=>{e.stopPropagation();provMenu(e,city,true);});
      c.addEventListener("mousemove",e=>showTip(e,`<div class="t">${city} · ${prov}</div><div class="s">${name} · 点设出发/到达</div>`));
      c.addEventListener("mouseleave",hideTip);
      gap.appendChild(c);
      if(!gap.querySelector(`[data-c="${city}"]`)){
        const t=document.createElementNS("http://www.w3.org/2000/svg","text");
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
function arcPath(x1,y1,x2,y2){
  const dx=x2-x1, dy=y2-y1, dist=Math.hypot(dx,dy);
  const mx=(x1+x2)/2 - dy/dist*dist*0.16, my=(y1+y2)/2 + dx/dist*dist*0.16;
  return `M${x1.toFixed(1)} ${y1.toFixed(1)} Q${mx.toFixed(1)} ${my.toFixed(1)} ${x2.toFixed(1)} ${y2.toFixed(1)}`;
}
function drawArcs(){
  const ga=$("#gArc"); ga.innerHTML="";
  const agg = {};
  for(const [fi,fa,ta,dep,arr,rr] of matchSpans()){
    const key=fa+"→"+ta;
    (agg[key]=agg[key]||{fa:+fa,ta:+ta,n:0,pc:{}}).n++;
    for(const [pi] of rr) agg[key].pc[pi]=(agg[key].pc[pi]||0)+1;
  }
  const keys=Object.keys(agg);
  for(const key of keys){
    const a=agg[key];
    const p1=px(AIRP[a.fa][4],AIRP[a.fa][3]), p2=px(AIRP[a.ta][4],AIRP[a.ta][3]);
    const dom=+Object.keys(a.pc).sort((x,y)=>a.pc[y]-a.pc[x])[0];
    const col=D.products[dom][2];
    const p=document.createElementNS("http://www.w3.org/2000/svg","path");
    p.setAttribute("d",arcPath(p1[0],p1[1],p2[0],p2[1]));
    p.setAttribute("stroke",col);
    p.setAttribute("stroke-width",Math.min(3.2,1+Math.log2(a.n)*.45).toFixed(2));
    p.setAttribute("class","arc");
    p.addEventListener("click",e=>{e.stopPropagation();
      setField("from",AIRP[a.fa][1]); setField("to",AIRP[a.ta][1]); apply();});
    p.addEventListener("mousemove",e=>showTip(e,
      `<div class="t">${AIRP[a.fa][0].split("/")[0]} → ${AIRP[a.ta][0].split("/")[0]}</div>
       <div class="s">${a.n} 个可售段 ｜ ${Object.keys(a.pc).map(pi=>D.products[pi][1]+"×"+a.pc[pi]).join("　")}</div>
       <div class="s">点击：按此航线筛选</div>`));
    p.addEventListener("mouseleave",hideTip);
    ga.appendChild(p);
  }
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
  const spans=rs.map(([a,b])=>{
    const f=d=>{const t=new Date(new Date(D.min_date+"T00:00:00").getTime()+d*86400000);
      return (t.getMonth()+1)+"/"+t.getDate();};
    return a===b? f(a) : f(a)+"-"+f(b);
  });
  return spans.join(" ");
}
function render(spans){
  const el=$("#res");
  if(!spans.length){
    el.innerHTML='<div style="color:var(--tx2);padding:10px">没有命中——放宽产品/日期，或换出发到达。</div>';
    $("#stat").innerHTML=""; return;
  }
  const byCity={};
  for(const s of spans){
    const c=AIRP[s[1]][1];
    (byCity[c]=byCity[c]||[]).push(s);
  }
  const provOf={}; for(const a of AIRP) provOf[a[1]]=a[2];
  let html="", total=0;
  for(const c of Object.keys(byCity).sort()){
    html+=`<div class="grp">▸ ${c}（${provOf[c]||""}）</div>`;
    const seen=new Set();
    for(const [fi,fa,ta,dep,arr,rr] of byCity[c]){
      const f=D.flights[fi], key=f[0]+fa+ta;
      if(seen.has(key)) continue; seen.add(key); total++;
      const route=f[3];
      let type="直飞";
      if(!(route[0]===+fa&&route[route.length-1]===+ta&&route.length===2))
        type=route.length===2?"单段":"经停"+route.slice(1,-1).map(i=>AIRP[i][1]).join("·");
      const prods=[...new Set(rr.map(r=>D.products[r[0]][1]))].join("/");
      let allflat=[]; for(const [,flat] of rr) allflat=allflat.concat(flat);
      const wd=weekdayText(allflat);
      html+=`<div class="it" data-arc="${fa}|${ta}">
        <span class="no">${f[0]}</span>
        <span class="tm">${dep}–${arr}</span>
        <span class="rt">${D.airlines[f[1]]} ${f[2]}</span>
        <span class="rt">${AIRP[fa][0].split("/")[0]}→${AIRP[ta][0].split("/")[0]}</span>
        <span class="rt">${type}</span>
        <span class="pd" style="color:#c9d4ff;border-color:#3a4a8a">${prods}</span>
        <span class="rt">${wd}</span>
        <span class="rt" style="width:100%;font-size:11px;color:#7684b8">${fmtRuns(allflat)}</span>
      </div>`;
    }
  }
  el.innerHTML=html;
  el.querySelectorAll(".it").forEach(it=>{
    it.addEventListener("mouseenter",()=>{
      const [fa,ta]=it.dataset.arc.split("|").map(Number);
      const p1=px(AIRP[fa][4],AIRP[fa][3]), p2=px(AIRP[ta][4],AIRP[ta][3]);
      $("#hl").setAttribute("d",arcPath(p1[0],p1[1],p2[0],p2[1]));
    });
    it.addEventListener("mouseleave",()=>$("#hl").setAttribute("d",""));
  });
  // 统计
  const pair={};
  for(const s of spans){ const k=AIRP[s[1]][1]+"→"+AIRP[s[2]][1]; pair[k]=(pair[k]||0)+1; }
  const top=Object.entries(pair).sort((a,b)=>b[1]-a[1]).slice(0,5);
  const mx=top[0]?top[0][1]:1;
  $("#stat").innerHTML=`命中 <b>${spans.length}</b> 个可售段 ｜ <b>${Object.keys(pair).length}</b> 个城市对`+
    (top.length?"<div style='margin-top:6px'>"+top.map(([k,n])=>
      `<div style="display:flex;align-items:center;gap:8px;margin:3px 0"><span style="width:110px;flex:none">${k}</span><span class="bar" style="flex:1"><i style="width:${(n/mx*100).toFixed(0)}%;background:linear-gradient(90deg,#5b8cff,#b48cff)"></i></span><span>${n}</span></div>`).join("")+"</div>":"");
}

function apply(){ drawArcs(); render(matchSpans()); markSel(); }

/* ── 搜索框 ── */
function setField(which, text){
  const inp = $(which==="from"?"#from":"#to");
  inp.value = text;
}
function bindSearch(which){
  const inp = $(which==="from"?"#from":"#to");
  const box = $(which==="from"?"#suggF":"#suggT");
  inp.addEventListener("input",()=>{
    const t=inp.value.trim();
    if(!t){ box.style.display="none"; return; }
    const sg=suggest(t);
    if(!sg.length){ box.style.display="none"; return; }
    box.innerHTML=sg.map(([k,v,note])=>`<div data-k="${k}" data-v="${v}">${v}<span class="k">${k==="p"?"省":"市"}${note?" · "+note:""}</span></div>`).join("");
    box.style.display="block";
    box.querySelectorAll("div").forEach(d=>d.addEventListener("mousedown",e=>{
      e.preventDefault();
      S[which==="from"?"fk":"tk"]=d.dataset.k; S[which==="from"?"fv":"tv"]=d.dataset.v;
      inp.value=d.dataset.v; box.style.display="none"; apply();
    }));
  });
  inp.addEventListener("blur",()=>setTimeout(()=>box.style.display="none",150));
  inp.addEventListener("keydown",e=>{
    if(e.key==="Enter"){
      const r=resolve(inp.value);
      if(!r){ inp.style.borderColor="#ff5c5c"; setTimeout(()=>inp.style.borderColor="",800); return; }
      if(r.k==="multi"){ inp.value=r.v[0]; }
      S[which==="from"?"fk":"tk"]=r.k==="multi"?"c":r.k;
      S[which==="from"?"fv":"tv"]=r.k==="multi"?r.v[0]:r.v;
      inp.value=r.k==="multi"?r.v[0]:r.v;
      box.style.display="none"; apply();
    }
  });
}

/* ── 地图交互 ── */
function provMenu(e,name,has){
  if(!has){ hideMenu(); return; }
  const m=$("#menu");
  m.innerHTML=`<div data-a="from">✈ 设为出发：${name}</div><div data-a="to">◉ 设为到达：${name}</div>`;
  m.style.display="block"; m.style.left=Math.min(e.clientX,innerWidth-170)+"px"; m.style.top=e.clientY+"px";
  m.querySelectorAll("div").forEach(d=>d.addEventListener("click",()=>{
    const w=d.dataset.a;
    S[w==="from"?"fk":"tk"]="p"; S[w==="from"?"fv":"tv"]=name;
    setField(w,name); hideMenu(); apply();
  }));
}
function hideMenu(){ $("#menu").style.display="none"; }
function showTip(e,html){ const t=$("#tip"); t.innerHTML=html; t.style.display="block";
  t.style.left=Math.min(e.clientX+14,innerWidth-360)+"px"; t.style.top=(e.clientY+14)+"px"; }
function hideTip(){ $("#tip").style.display="none"; }

function bindMap(){
  const svg=$("#map");
  svg.addEventListener("click",()=>hideMenu());
  let drag=null;
  svg.addEventListener("pointerdown",e=>{drag={x:e.clientX,y:e.clientY,vb:{...VB}};svg.classList.add("drag");svg.setPointerCapture(e.pointerId);});
  svg.addEventListener("pointermove",e=>{
    if(!drag) return;
    const kx=VB.w/svg.clientWidth, ky=VB.h/svg.clientHeight;
    VB.x=drag.vb.x-(e.clientX-drag.x)*kx; VB.y=drag.vb.y-(e.clientY-drag.y)*ky;
    svg.setAttribute("viewBox",`${VB.x} ${VB.y} ${VB.w} ${VB.h}`);
  });
  svg.addEventListener("pointerup",()=>{drag=null;svg.classList.remove("drag");});
  svg.addEventListener("wheel",e=>{
    e.preventDefault();
    const k=e.deltaY>0?1.18:1/1.18;
    const mx=VB.x+e.offsetX/svg.clientWidth*VB.w, my=VB.y+e.offsetY/svg.clientHeight*VB.h;
    VB={x:mx-(mx-VB.x)*k, y:my-(my-VB.y)*k, w:VB.w*k, h:VB.h*k};
    if(VB.w>VB0.w*3){VB={...VB0};}
    svg.setAttribute("viewBox",`${VB.x} ${VB.y} ${VB.w} ${VB.h}`);
  },{passive:false});
}

/* ── 控件 ── */
function bindCtrl(){
  bindSearch("from"); bindSearch("to");
  $("#swap").addEventListener("click",()=>{
    [S.fk,S.tk]=[S.tk,S.fk]; [S.fv,S.tv]=[S.tv,S.fv];
    $("#from").value=S.fv||""; $("#to").value=S.tv||""; apply();
  });
  const pc=$("#prods");
  for(let i=0;i<D.products.length;i++){
    const [name,label,col]=D.products[i];
    const c=document.createElement("span");
    c.className="chip"; c.innerHTML=`<span class="dot" style="background:${col}"></span>${label}`;
    c.style.color=col;
    c.addEventListener("click",()=>{
      if(S.prods.has(i)){S.prods.delete(i);c.classList.remove("on");}
      else{S.prods.add(i);c.classList.add("on");}
      apply();
    });
    pc.appendChild(c);
  }
  $("#date").addEventListener("change",e=>{S.date=e.target.value||null;apply();});
  $("#direct").addEventListener("change",e=>{S.direct=e.target.checked;apply();});
  $("#reset").addEventListener("click",()=>{
    S={fk:null,fv:null,tk:null,tv:null,prods:new Set(),date:null,direct:false};
    $("#from").value="";$("#to").value="";$("#date").value="";$("#direct").checked=false;
    document.querySelectorAll("#prods .chip").forEach(c=>c.classList.remove("on"));
    $("#hl").setAttribute("d","");
    VB={...VB0}; drawMap(); render(matchSpans());
  });
  $("#collapse").addEventListener("click",()=>document.body.classList.toggle("collapsed"));
}

/* ── 启动 ── */
(async function(){
  D = window.__PRE_D__ || await unpack("pay");
  GEO = (window.__PRE_GEO__ ? window.__PRE_GEO__.provinces : (await unpack("geo")).provinces);
  AIRP = D.airports;
  CITYOF = {}; PROVOF = {};
  for(const a of AIRP){ CITYOF[a[0]]=a[1]; PROVOF[a[0]]=a[2]; }
  $("#win").textContent = D.min_date+" ~ "+D.max_date;
  $("#geninfo").textContent = `底表 ${D.generated} · ${D.flights.length} 航班 / ${D.spans.length} 可售段 · 数据源 HNA666-flight-map`;
  $("#legend").innerHTML = D.products.map(p=>`<div class="l"><span class="d" style="background:${p[2]}"></span>${p[0].replace("HNA","海航")}${p[0]==="GJ499"?"（长龙）":""}</div>`).join("")
    + `<div class="l" style="margin-top:4px;color:#7684b8">黑出：${D.blackouts.map(b=>b[0]+"~"+b[1]).join("、")}</div>`;
  fitProj(); bindMap(); bindCtrl(); drawMap(); render(matchSpans());
})();
</script>
</body>
</html>
"""


if __name__ == "__main__":
    main()
