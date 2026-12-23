"""Compatibility entry point; implementation lives in src/ffl."""

import runpy
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
if __name__ == "__main__":
    runpy.run_module("ffl.build_web", run_name="__main__")
else:
    from ffl import build_web as _impl
    sys.modules[__name__] = _impl
