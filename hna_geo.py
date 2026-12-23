"""Compatibility import; implementation lives in src/ffl."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from ffl import hna_geo as _impl
sys.modules[__name__] = _impl
