"""兼容层：schema 已迁移到顶层 backend.config.schema。"""

from __future__ import annotations

import sys
from pathlib import Path

_repo_root = str(Path(__file__).resolve().parents[3])
if _repo_root not in sys.path:
    sys.path.insert(0, _repo_root)

from backend.config import schema as _schema

sys.modules[__name__] = _schema
