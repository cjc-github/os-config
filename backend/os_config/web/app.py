"""兼容层：Web 服务实现已迁移到顶层 backend/ 包。"""

from __future__ import annotations

import sys
from pathlib import Path

_here = Path(__file__).resolve()
# backend/（os_config 源码目录）与仓库根（backend Web 包所在目录）都加入 sys.path
for _p in (_here.parents[2], _here.parents[3]):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from backend.app.main import create_app, main
from backend.app.core.settings import AppConfig
from backend.app.services.events import EventBus
from backend.app.services.runner import RunJob

__all__ = ["AppConfig", "create_app", "main", "EventBus", "RunJob"]

if __name__ == "__main__":
    main()
