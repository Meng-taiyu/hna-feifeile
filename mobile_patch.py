# -*- coding: utf-8 -*-
"""手机端 UI 补丁（对模板与产物同串双写，重建不丢）。

修四处（2026-12-22 他反馈「手机端 UI 还是不行」后的截图诊断）：
  1. ⇅ 交换钮在手机上被拉成整行灰条 → 改为悬浮在两输入框交界右侧的小圆钮
  2. 底部抽屉 78vh 太高盖住地图 → 70vh
  3. 原生日期输入在深色主题下刺眼 → input[type=date]{color-scheme:dark}
  4. 悬浮圆钮会压住输入框文字 → 输入框右侧预留 46px 内边距

用法：python3 mobile_patch.py   （幂等，重复跑只报 already applied）
"""

import re
from pathlib import Path

BASE = Path(__file__).resolve().parent
TPL = BASE / "build_web.py"
OUT = BASE / "web" / "index.html"

PATCHES = [
    (
        "html.mob #swap{width:100%;height:28px;align-self:stretch}",
        "html.mob #swap{position:absolute;right:10px;top:50%;transform:translateY(-50%);"
        "width:38px;height:38px;border-radius:50%;flex:none;padding:0;z-index:3}",
    ),
    (
        "html.mob #swap i{display:inline-block;transform:rotate(90deg)}",
        "html.mob #swap i{display:inline-block}",
    ),
    (
        "html.mob #ctrl .row:first-of-type{flex-direction:column;gap:7px}",
        "html.mob #ctrl .row:first-of-type{position:relative;flex-direction:column;gap:10px}\n"
        "html.mob #ctrl .row:first-of-type .fld input{padding-right:46px}",
    ),
    (
        "max-height:78vh",
        "max-height:70vh",
    ),
    (
        "input[type=date]{",
        "input[type=date]{color-scheme:dark;",
    ),
    # ── 结果最大化：手机抽屉里结果区可撑满，控制区可收起 ──
    (
        "html.mob #res{-webkit-overflow-scrolling:touch;padding:8px 10px 14px}",
        "html.mob #res{-webkit-overflow-scrolling:touch;padding:8px 10px 14px}\n"
        "/* 手机端结果最大化（mobile_patch.py） */\n"
        "html.mob body.res-max #panel{max-height:96vh}\n"
        "html.mob body.res-max #ctrl{display:none}\n"
        "html.mob #sheetbar #resbig{width:30px;height:30px;border:none;background:transparent;"
        "color:var(--ink3);font-size:15px;cursor:pointer;flex:none;line-height:1}",
    ),
    (
        '<div id="sheetbar"><i></i><button id="sheetclose" aria-label="收起面板">✕</button></div>',
        '<div id="sheetbar"><i></i><button id="resbig" aria-label="结果区放大 / 还原">'
        '<i>⌃</i></button><button id="sheetclose" aria-label="收起面板">✕</button></div>',
    ),
]

# 附加脚本（追加在 </body> 前，带幂等标记）
JS_BLOCK = """
<script>
(function(){
  if (window.__fflResBig) return; window.__fflResBig = 1;
  function mob(){ return document.documentElement.classList.contains("mob"); }
  var b = document.getElementById("resbig");
  if (!b) return;
  function set(on){
    document.body.classList.toggle("res-max", on);
    var i = b.querySelector("i"); if (i) i.textContent = on ? "⌄" : "⌃";
  }
  b.addEventListener("click", function(){
    set(!document.body.classList.contains("res-max"));
  });
  var res = document.getElementById("res");
  var t0 = Date.now();
  if (res && "MutationObserver" in window){
    new MutationObserver(function(){
      if (mob() && document.body.classList.contains("panel-open") && Date.now() - t0 > 2500) set(true);
    }).observe(res, {childList: true, subtree: true});
  }
})();
</script>
</body>
"""


def main():
    for f in (TPL, OUT):
        s = f.read_text(encoding="utf-8")
        changed = []
        for old, new in PATCHES:
            if new in s and old not in s:
                changed.append(f"  = already applied: {old[:36]}…")
                continue
            n = s.count(old)
            if n == 0:
                changed.append(f"  ⚠️ not found (skip): {old[:36]}…")
                continue
            s = s.replace(old, new)
            changed.append(f"  ✓ patched ×{n}: {old[:36]}…")
        # 附加脚本（幂等：有标记就跳过）
        if "__fflResBig" not in s:
            if "</body>" in s:
                s = s.replace("</body>", JS_BLOCK, 1)
                changed.append("  ✓ 已注入结果最大化脚本")
            else:
                changed.append("  ⚠️ 找不到 </body>，脚本未注入")
        else:
            changed.append("  = 脚本已存在")
        f.write_text(s, encoding="utf-8")
        print(f"{f.name}:")
        print("\n".join(changed))


if __name__ == "__main__":
    main()
