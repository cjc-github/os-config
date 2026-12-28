"""运行时路径解析：包内资源与项目运行目录。"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _default_project_root() -> Path:
    env = os.environ.get("OS_CONFIG_ROOT")
    if env:
        return Path(env).expanduser().resolve()
    here = Path(__file__).resolve()
    # 源码树：<repo>/backend/os_config/paths.py（pyproject.toml 在 backend/ 下，优先以 .git 定位仓库根）
    for parent in here.parents:
        if (parent / ".git").exists():
            return parent
    for parent in here.parents:
        if (parent / "pyproject.toml").is_file() and (parent / "backend").is_dir():
            return parent
    return Path.cwd().resolve()


@dataclass
class Paths:
    root: Path | None = None
    deployments_dir: Path | None = None
    config_dir: Path | None = None
    state_dir: Path | None = None
    logs_dir: Path | None = None
    db_file: Path | None = None

    def __post_init__(self) -> None:
        pkg = Path(__file__).resolve().parent
        backend_dir = pkg.parent
        repo_root = backend_dir.parent
        self.root = Path(self.root or _default_project_root()).resolve()
        # 默认运行态对齐 playbox：backend/data（数据库与状态）与 backend/logs（日志）。
        # 指定外部 root 时放到该 root 的 data/ 与 logs/，保证隔离不污染源码仓。
        if self.root == repo_root.resolve():
            data_dir = backend_dir / "data"
            logs_dir = backend_dir / "logs"
        else:
            data_dir = self.root / "data"
            logs_dir = self.root / "logs"
        self.deployments_dir = Path(
            self.deployments_dir
            or os.environ.get("OS_CONFIG_DEPLOYMENTS_DIR")
            or pkg / "deployments"
        )
        self.config_dir = Path(
            self.config_dir
            or os.environ.get("OS_CONFIG_CONFIG_DIR")
            or pkg / "config"
        )
        self.state_dir = Path(
            self.state_dir
            or os.environ.get("OS_CONFIG_STATE_DIR")
            or data_dir / "state"
        )
        self.logs_dir = Path(
            self.logs_dir
            or os.environ.get("OS_CONFIG_LOG_DIR")
            or logs_dir
        )
        self.db_file = Path(
            self.db_file
            or os.environ.get("OS_CONFIG_DB")
            or data_dir / "os-config.db"
        )

    @property
    def ui_state_dir(self) -> Path:
        return self.state_dir / "ui"
