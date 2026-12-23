# -*- coding: utf-8 -*-
"""手机端 UI 补丁（已并入 build_web.py 模板，留作兼容占位）。

2026-12-22 的四处修复 + 结果最大化补丁已全部写进 src/ffl/build_web.py 的
模板本体（`html.mob` 段），重建产物即生效，不再需要对模板/产物做字符串双写。
本脚本保留仅为兼容旧命令调用：只做检查，不再修改任何文件。
"""

from .paths import PROJECT_ROOT as BASE

TPL = BASE / "src" / "ffl" / "build_web.py"
OUT = BASE / "web" / "index.html"

MARKERS = [
    "html.mob #swap{position:absolute;right:10px;top:50%;transform:translateY(-50%)",
    "html.mob #ctrl .row:first-of-type .fld input{padding-right:46px}",
    "html.mob body.ctrl-off #panel{max-height:none",   # 控制区收起 → 抽屉撑满（替代旧 res-max/右上角小箭头）
    "html.mob #ctrlbar{flex:none;min-height:46px",      # 「筛选与查询」整行大号可点
]


def main():
    for f in (TPL, OUT):
        s = f.read_text(encoding="utf-8")
        missing = [m for m in MARKERS if m not in s]
        if missing:
            print(f"{f.name}: ⚠️ 缺少 {len(missing)} 个手机端标记（应重建 build_web.py）: "
                  + "; ".join(m[:36] for m in missing))
        else:
            print(f"{f.name}: ✓ 手机端适配已在模板内（mobile_patch 已并入，无需再跑）")


if __name__ == "__main__":
    main()
