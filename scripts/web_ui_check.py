# -*- coding: utf-8 -*-
"""web/index.html 前端回归自检（项目无测试框架，这个就是前端「跑测试」的等价物）。

    python3 scripts/web_ui_check.py                    # 检查 web/index.html，失败则退出码 1
    python3 scripts/web_ui_check.py --shots /tmp/ui    # 另存各视口截图，供人工过目
    python3 scripts/web_ui_check.py --page 路径         # 默认 web/index.html
    python3 scripts/web_ui_check.py --browser CHROME   # Playwright 自带的 Chromium 版本对不上时指定

覆盖：手机 / 平板 / 电脑共 7 种设备 × 深 / 浅两套主题，每种都走
「首屏 → 带条件直达 → 打开「关于」 → 切换主题」。断言：
  1. 无未捕获 JS 异常；每个 <use href="#i-…"> 都有对应 symbol
  2. 无横向溢出（scrollWidth ≤ clientWidth）
  3. 可见文字字号 ≥ 11px（地图 SVG 标签随缩放变化，不计）
  4. 触屏设备上，纯图标按钮热区 ≥ 44px
  5. 顶栏标题为「随心飞」；可见文本不出现 emoji / 旧符号图标
  6. 内嵌数据的拼音索引非空（用 miniconda 的 python3 构建会静默丢拼音，搜索框输拼音失效）

只读本地文件，不访问网络，不调用后端。
"""

import argparse
import sys
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# (名称, 视口宽, 视口高, 设备像素比, 是否手机版式, 是否触屏, UA)
DEVICES = [
    ("phone-360",  360,  640, 2, True,  True,
     "Mozilla/5.0 (Linux; Android 13) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"),
    ("phone-390",  390,  844, 3, True,  True,
     "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
     "Version/17.0 Mobile/15E148 Safari/604.1"),
    ("phone-430",  430,  932, 3, True,  True,
     "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) "
     "Version/17.0 Mobile/15E148 Safari/604.1"),
    # iPad Safari 报桌面 UA：页面按视口判定，走桌面版式——这是平板档的现状，特意盯住
    ("tablet-768", 768, 1024, 2, False, True,
     "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
     "Version/17.0 Safari/605.1.15"),
    ("tablet-834", 834, 1194, 2, False, True,
     "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
     "Version/17.0 Safari/605.1.15"),
    ("tablet-1024", 1024, 768, 2, False, True,
     "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) "
     "Version/17.0 Safari/605.1.15"),
    ("desktop-1440", 1440, 900, 1, False, False, None),
]

# 曾用作图标的字形：再出现即视为回退
OLD_GLYPHS = "✈⌃✕▾▸⌄☰◐⌂⇅📅🛰⏹🛫❌✅📊🗺📡👉🔗⏳◉"

AUDIT_JS = r"""(OLD_GLYPHS) => {
  const out = {problems: [], smallText: [], smallButtons: [], emoji: []};
  const vw = innerWidth, vh = innerHeight;
  const shown = e => {
    const cs = getComputedStyle(e), r = e.getBoundingClientRect();
    if (cs.display === "none" || cs.visibility === "hidden" || +cs.opacity === 0) return false;
    if (r.width < 1 || r.height < 1) return false;
    if (r.right <= 0 || r.bottom <= 0 || r.left >= vw || r.top >= vh) return false;   // 整个在视口外
    let p = e;
    while (p && p !== document.body) {               // 祖先 opacity:0（如抽屉打开时的工具列）
      if (+getComputedStyle(p).opacity === 0) return false;
      p = p.parentElement;
    }
    return true;
  };
  // 1. 图标引用
  const ids = new Set([...document.querySelectorAll("symbol[id]")].map(s => s.id));
  document.querySelectorAll("use").forEach(u => {
    const h = u.getAttribute("href") || u.getAttribute("xlink:href") || "";
    if (!h.startsWith("#") || !ids.has(h.slice(1))) {
      const host = u.closest("button,.ftag,.grp,#toast,#menu");
      if (!host || shown(host)) out.problems.push("图标未定义：" + h);
    }
  });
  // 2. 横向溢出
  const de = document.documentElement;
  if (de.scrollWidth > de.clientWidth + 1) out.problems.push(`横向溢出 scrollWidth=${de.scrollWidth} > ${de.clientWidth}`);
  // 3~5. 可见文字
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const seen = new Set();
  for (let n = walker.nextNode(); n; n = walker.nextNode()) {
    const txt = n.nodeValue; if (!txt || !txt.trim()) continue;
    const e = n.parentElement; if (!e || seen.has(e)) continue;
    if (e.closest("script,style,symbol,#boot,#zoomtip")) continue;
    if (!shown(e)) continue;
    seen.add(e);
    for (const ch of txt) {
      const cp = ch.codePointAt(0);
      if (OLD_GLYPHS.includes(ch) || (cp >= 0x1F000 && cp <= 0x1FAFF))
        out.emoji.push(ch + "@" + e.tagName.toLowerCase() + (e.id ? "#" + e.id : ""));
    }
    if (e.closest("svg#map")) continue;               // 地图标签字号随缩放变化
    const fs = parseFloat(getComputedStyle(e).fontSize);
    if (fs < 11) out.smallText.push(`${fs}px ${txt.trim().slice(0, 14)} <${e.tagName.toLowerCase()}>`);
  }
  // 4. 触屏图标按钮热区
  for (const b of document.querySelectorAll("button")) {
    if (!b.querySelector(".ic") || b.textContent.trim() || !shown(b)) continue;   // 只管纯图标按钮
    const r = b.getBoundingClientRect();
    if (Math.min(r.width, r.height) < 44) out.smallButtons.push(`#${b.id || "?"} ${Math.round(r.width)}×${Math.round(r.height)}`);
  }
  out.title = document.querySelector("#title h1").textContent;
  out.theme = document.documentElement.dataset.theme;
  out.mob = document.documentElement.classList.contains("mob");
  out.win = document.querySelector("#win").textContent;
  out.subLines = Math.round(document.querySelector("#title .sub").getBoundingClientRect().height);
  out.topbarH = Math.round(document.querySelector("#topbar").getBoundingClientRect().height);
  out.iconSizes = [...new Set([...document.querySelectorAll(".ic")].filter(shown)
    .map(i => Math.round(i.getBoundingClientRect().width)))].sort((a, b) => a - b);
  return out;
}"""


def check_pinyin(page_path):
    """解 <script id="pay"> 的 gzip+base64，确认拼音/首字母索引已写入（防用错解释器静默丢索引）。"""
    import base64
    import gzip
    import json
    import re
    html = page_path.read_text(encoding="utf-8")
    m = re.search(r'<script id="pay" type="application/gzip\+base64">(.*?)</script>', html, re.S)
    if not m:
        return ["页面里找不到内嵌数据 <script id=\"pay\">"]
    try:
        payload = json.loads(gzip.decompress(base64.b64decode(m.group(1))))
    except Exception as e:
        return [f"内嵌数据解包失败：{e}"]
    py = payload.get("pinyin") or []
    full = sum(1 for r in py if len(r) > 3 and r[3])
    ini = sum(1 for r in py if len(r) > 4 and r[4])
    if not py or full < len(py) * 0.9 or ini < len(py) * 0.9:
        return [f"拼音索引为空/不完整：共 {len(py)} 条，全拼非空 {full}，首字母非空 {ini}"
                "（重建请用 /usr/bin/python3 build_web.py）"]
    return []


def launch_browser(p, explicit):
    """优先用指定路径；否则用 Playwright 自带的 Chromium，版本对不上就找本机缓存里已有的。"""
    if explicit:
        return p.chromium.launch(executable_path=explicit, args=["--no-sandbox"])
    try:
        return p.chromium.launch(args=["--no-sandbox"])
    except Exception as first_error:
        import glob
        import os
        home = os.path.expanduser("~")
        roots = [os.environ.get("PLAYWRIGHT_BROWSERS_PATH", ""),
                 os.path.join(home, ".cache", "ms-playwright"),
                 os.path.join(home, "Library", "Caches", "ms-playwright"),
                 os.path.join(os.environ.get("LOCALAPPDATA", home), "ms-playwright")]
        found = [c for r in roots if r
                 for c in glob.glob(os.path.join(r, "chromium-*", "chrome-linux*", "chrome"))
                 + glob.glob(os.path.join(r, "chromium_headless_shell-*", "*", "chrome-headless-shell"))]
        for exe in sorted(found, reverse=True):
            try:
                return p.chromium.launch(executable_path=exe, args=["--no-sandbox"])
            except Exception:
                continue
        raise SystemExit(f"启动 Chromium 失败：{first_error}\n"
                         "执行 playwright install chromium，或用 --browser 指定可执行文件路径")


def main():
    ap = argparse.ArgumentParser(description="web/index.html 前端回归自检")
    ap.add_argument("--page", default=str(ROOT / "web" / "index.html"))
    ap.add_argument("--shots", help="截图输出目录")
    ap.add_argument("--browser", help="Chromium 可执行文件路径")
    ap.add_argument("--only", help="只跑名称包含该子串的设备，如 phone / tablet / desktop")
    args = ap.parse_args()

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("需要 playwright：pip3 install playwright && playwright install chromium")
        return 2

    page_path = Path(args.page).resolve()
    if not page_path.exists():
        print(f"找不到页面：{page_path}（先 python3 build_web.py）")
        return 2
    static_problems = check_pinyin(page_path)
    shots = Path(args.shots) if args.shots else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)

    failures = 0
    rows = []
    with sync_playwright() as p:
        browser = launch_browser(p, args.browser)
        for name, w, h, dsf, is_mobile, touch, ua in DEVICES:
            if args.only and args.only not in name:
                continue
            for theme in ("dark", "light"):
                ctx = browser.new_context(
                    viewport={"width": w, "height": h}, device_scale_factor=dsf,
                    is_mobile=is_mobile, has_touch=touch, user_agent=ua)
                pg = ctx.new_page()
                errors = []
                pg.on("pageerror", lambda e: errors.append(str(e).split("\n")[0]))
                url = page_path.as_uri() + f"?theme={theme}&q=广东>云南"
                pg.goto(url)
                pg.wait_for_selector("#boot", state="detached", timeout=15000)
                pg.wait_for_timeout(900)
                results = []

                def audit(state, first=False):
                    r = pg.evaluate(AUDIT_JS, OLD_GLYPHS)
                    bad = list(r["problems"])
                    if first and r["theme"] != theme: bad.append(f"?theme={theme} 未生效（实际 {r['theme']}）")
                    if r["title"] != "随心飞": bad.append("标题=" + r["title"])
                    bad += ["小字 " + x for x in r["smallText"]]
                    if touch: bad += ["热区<44 " + x for x in r["smallButtons"]]
                    bad += ["符号图标回退 " + x for x in r["emoji"]]
                    results.append((state, r, bad))

                def shot(tag):
                    if shots:
                        pg.screenshot(path=str(shots / f"{name}-{theme}-{tag}.png"))

                if is_mobile:
                    # 带条件直达 → 结果抽屉自动弹出（工具列此刻按设计淡出）
                    pg.wait_for_timeout(400)
                    if not pg.evaluate("() => document.body.classList.contains('panel-open')"):
                        results.append(("抽屉", None, ["带条件直达后抽屉没有自动打开"]))
                    # 出发+到达都有且有命中 → 筛选区应收起，结果区独占（点「筛选」整行可展开）
                    if not pg.evaluate("() => document.body.classList.contains('ctrl-off')"):
                        results.append(("抽屉", None, ["带条件直达后筛选区应收起（结果区独占）"]))
                    pg.click("#ctrlbar")             # 整行可点：展开筛选区
                    pg.wait_for_timeout(250)
                    if pg.evaluate("() => document.body.classList.contains('ctrl-off')"):
                        results.append(("抽屉", None, ["点「筛选」整行没有展开筛选区"]))
                    pg.click("#ctrlbar")
                    pg.wait_for_timeout(250)
                    audit("抽屉", first=True)
                    shot("1-drawer")
                    pg.click("#sheetclose")         # ✕ 收起抽屉（小屏结果最大化时遮罩只剩顶栏一条，点不到）
                    pg.wait_for_timeout(450)
                    pg.click("#fabbar")             # 再从悬浮入口打开：带筛选区的常规抽屉
                    pg.wait_for_timeout(500)
                    if not pg.evaluate("() => document.querySelector('#ctrl').getBoundingClientRect().height > 40"):
                        results.append(("筛选面板", None, ["从悬浮入口打开抽屉后，筛选区没有展开"]))
                    audit("筛选面板", first=True)
                    shot("2-controls")
                    pg.click("#sheetclose")
                    pg.wait_for_timeout(450)
                audit("首屏", first=True)
                shot("3-home")
                # 「关于」浮层：打开 → Esc 关闭
                pg.click("#about")
                pg.wait_for_timeout(250)
                if pg.evaluate("() => document.querySelector('#aboutpop').hidden"):
                    results.append(("关于", None, ["「关于」浮层没打开"]))
                audit("关于")
                shot("4-about")
                pg.keyboard.press("Escape")
                pg.wait_for_timeout(100)
                if not pg.evaluate("() => document.querySelector('#aboutpop').hidden"):
                    results.append(("关于", None, ["Esc 没有关闭「关于」浮层"]))
                # 主题切换 + 记忆
                pg.click("#theme")
                pg.wait_for_timeout(250)
                now = pg.evaluate("() => document.documentElement.dataset.theme")
                want = "light" if theme == "dark" else "dark"
                if now != want: results.append(("主题", None, [f"切换后={now}，应为 {want}"]))
                stored = pg.evaluate("() => localStorage.getItem('ffl-theme-v2')")
                if stored != want: results.append(("主题", None, [f"localStorage={stored}，应为 {want}"]))
                audit("切换后")
                shot("4-theme-switched")
                if errors: results.append(("JS", None, ["未捕获异常 " + x for x in errors]))
                ctx.close()

                bad = [f"[{s}] {b}" for s, _, bs in results for b in bs]
                failures += len(bad)
                home = next((r for st, r, _ in results if st == "首屏" and r), None) or {}
                rows.append((name, theme, "PASS" if not bad else "FAIL",
                             f"{'手机版式' if home.get('mob') else '桌面版式'} · 顶栏 {home.get('topbarH')}px · "
                             f"图标 {home.get('iconSizes')}px"))
                for b in bad:
                    rows.append(("", "", "  ↳", b))
        browser.close()

    print(f"页面：{page_path}（{page_path.stat().st_size // 1024} KB）")
    for p in static_problems:
        print(f"静态检查  FAIL   ↳ {p}")
        failures += 1
    for name, theme, status, note in rows:
        print(f"{name:<14}{theme:<7}{status:<6}{note}")
    print("全部通过" if not failures else f"共 {failures} 项未通过")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
