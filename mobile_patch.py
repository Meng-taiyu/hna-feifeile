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
]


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
        f.write_text(s, encoding="utf-8")
        print(f"{f.name}:")
        print("\n".join(changed))


if __name__ == "__main__":
    main()
