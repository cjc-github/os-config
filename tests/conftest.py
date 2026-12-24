from __future__ import annotations

import os
import shutil
import stat
from pathlib import Path

import pytest

from os_config.engine.runtime import Runtime, RuntimeOptions
from os_config.paths import Paths

PKG = Path(__file__).resolve().parent.parent / "src" / "os_config"


def write_exec(path: Path, body: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return path


@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    root = tmp_path
    deployments = root / "deployments"
    config = root / "config"
    state = root / "state"
    logs = root / "logs"
    home = root / "home"
    shutil.copytree(PKG / "deployments", deployments)
    config.mkdir(parents=True)
    shutil.copy2(PKG / "config" / "versions.env", config / "versions.env")
    home.mkdir(parents=True)
    monkeypatch.setenv("OS_CONFIG_ROOT", str(root))
    monkeypatch.setenv("OS_CONFIG_DEPLOYMENTS_DIR", str(deployments))
    monkeypatch.setenv("OS_CONFIG_CONFIG_DIR", str(config))
    monkeypatch.setenv("OS_CONFIG_STATE_DIR", str(state))
    monkeypatch.setenv("OS_CONFIG_LOG_DIR", str(logs))
    monkeypatch.setenv("OS_CONFIG_DB", str(root / "var" / "db" / "os-config.db"))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    data = {"root": root, "deployments": deployments, "config": config,
            "state": state, "logs": logs, "home": home, "bin": root / "bin"}
    data["bin"].mkdir()
    return data


@pytest.fixture
def rt_factory(sandbox):
    def make(env_updates: dict | None = None, options: RuntimeOptions | None = None):
        env = dict(os.environ)
        env["HOME"] = str(sandbox["home"])
        env["USERPROFILE"] = str(sandbox["home"])
        env["PATH"] = str(sandbox["bin"]) + os.pathsep + env.get("PATH", "")
        if env_updates:
            env.update(env_updates)
        paths = Paths(
            root=sandbox["root"],
            deployments_dir=sandbox["deployments"],
            config_dir=sandbox["config"],
            state_dir=sandbox["state"],
            logs_dir=sandbox["logs"],
            db_file=sandbox["root"] / "var" / "db" / "os-config.db",
        )
        return Runtime(paths=paths, options=options or RuntimeOptions(), env=env,
                       log_file=sandbox["logs"] / "test.log")
    return make
