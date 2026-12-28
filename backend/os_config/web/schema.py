"""兼容层：schema 已迁移到顶层 backend.config.schema。"""

from __future__ import annotations

import sys
from pathlib import Path

_here = Path(__file__).resolve()
for _p in (_here.parents[2], _here.parents[3]):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from backend.config import schema as _schema

sys.modules[__name__] = _schema
