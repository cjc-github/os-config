"""Web 后端配置对象与运行常量。"""

from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path

from os_config.paths import Paths

MAX_BODY_BYTES = 1 << 20
PLAN_TIMEOUT = 60
RUN_VERBS = ("install", "update", "remove", "verify", "status")
PLAN_VERBS = ("install", "update", "remove")
HISTORY_LOG_LIMIT = 1024 * 1024
TOKEN_COOKIE = "os_config_token"
LATEST_VERSION_TIMEOUT = 8.0
LATEST_CACHE_SECONDS = 20

REPO_ROOT = Path(__file__).resolve().parents[2]


@dataclass
class AppConfig:
    """Web 服务配置；``static_dir`` 指向 Vue 构建产物目录（frontend/dist）。"""

    root: Path | None = None
    static_dir: Path | None = None
    state_dir: Path | None = None
    config_dir: Path | None = None
    deployments_dir: Path | None = None
    logs_dir: Path | None = None
    db_file: Path | None = None
    host: str = "127.0.0.1"
    port: int = 8765
    token: str = ""
    engine_cmd: list[str] | None = None
    paths: Paths = field(init=False)

    def __post_init__(self) -> None:
        root = Path(self.root).resolve() if self.root else None
        default_paths = Paths(root=root)
        self.paths = Paths(
            root=root,
            deployments_dir=self.deployments_dir or default_paths.deployments_dir,
            config_dir=self.config_dir or default_paths.config_dir,
            state_dir=self.state_dir or (Path(root) / "var" / "state" if root else None),
            logs_dir=self.logs_dir or (Path(root) / "var" / "logs" if root else None),
            db_file=self.db_file or (Path(root) / "var" / "db" / "os-config.db" if root else None),
        )
        self.root = self.paths.root
        self.state_dir = self.paths.state_dir
        self.config_dir = self.paths.config_dir
        self.deployments_dir = self.paths.deployments_dir
        self.logs_dir = self.paths.logs_dir
        self.db_file = self.paths.db_file
        default_dist = (self.root / "frontend" / "dist") if self.root else (REPO_ROOT / "frontend" / "dist")
        # 显式指定 root 且未显式传 static_dir 时：优先 root/frontend/dist，缺失则回退源码仓 frontend/dist（方便源码内临时 root 测试）
        if self.static_dir:
            self.static_dir = Path(self.static_dir)
        elif default_dist.is_dir() or not (REPO_ROOT / "frontend" / "dist").is_dir():
            self.static_dir = default_dist
        else:
            self.static_dir = REPO_ROOT / "frontend" / "dist"
        if self.engine_cmd is None:
            self.engine_cmd = [sys.executable, "-m", "os_config"]
