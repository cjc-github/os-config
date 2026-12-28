"""兼容层：Web 服务实现已迁移到顶层 backend/ 包。"""

from __future__ import annotations

import sys
from pathlib import Path

_repo_root = str(Path(__file__).resolve().parents[3])
if _repo_root not in sys.path:
    sys.path.insert(0, _repo_root)

from backend.app import create_app, main
from backend.config.settings import AppConfig
from backend.services.events import EventBus
from backend.services.runner import RunJob

__all__ = ["AppConfig", "create_app", "main", "EventBus", "RunJob"]

if __name__ == "__main__":
    main()
