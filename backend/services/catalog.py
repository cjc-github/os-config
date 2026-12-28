"""catalog 加载、子进程环境与自定义清单合并。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import os_config
from fastapi import FastAPI, HTTPException

from backend.config import schema
from backend.config.settings import AppConfig
from backend.services import lists as lists_service


def env_for(config: AppConfig) -> dict[str, str]:
    env = os.environ.copy()
    env["OS_CONFIG_ROOT"] = str(config.root)
    env["OS_CONFIG_STATE_DIR"] = str(config.state_dir)
    env["OS_CONFIG_CONFIG_DIR"] = str(config.config_dir)
    env["OS_CONFIG_DEPLOYMENTS_DIR"] = str(config.deployments_dir)
    env["OS_CONFIG_LOG_DIR"] = str(config.logs_dir)
    env["OS_CONFIG_DB"] = str(config.db_file)
    roots: list[str] = []
    # os_config 所在的源码目录（backend/ 或 site-packages/），与 backend Web 包所在位置解耦
    pkg_src = Path(os_config.__file__).resolve().parents[1]
    roots.append(str(pkg_src))
    root_src = config.root / "backend"
    if root_src.is_dir() and str(root_src) not in roots:
        roots.append(str(root_src))
    for entry in sys.path:
        if entry and entry not in roots:
            roots.append(entry)
    for entry in env.get("PYTHONPATH", "").split(os.pathsep):
        if entry and entry not in roots:
            roots.append(entry)
    env["PYTHONPATH"] = os.pathsep.join(roots)
    return env


def catalog_fingerprint(config: AppConfig) -> tuple:
    parts = []
    for directory, pattern in ((config.deployments_dir, "*.json"),):
        try:
            for p in sorted(directory.glob(pattern)):
                st = p.stat()
                parts.append((str(p), st.st_mtime_ns, st.st_size))
        except OSError:
            pass
    for name in ("versions.env", "user.env", "ui.env"):
        p = config.config_dir / name
        try:
            st = p.stat()
            parts.append((str(p), st.st_mtime_ns, st.st_size))
        except OSError:
            pass
    return tuple(parts)


def load_catalog(app: FastAPI) -> dict:
    config: AppConfig = app.state.config
    key = catalog_fingerprint(config)
    if app.state.catalog_cache is not None and app.state.catalog_cache_key == key:
        return app.state.catalog_cache
    cmd = list(config.engine_cmd or []) + ["--list", "--json"]
    env = env_for(config)
    try:
        proc = subprocess.run(cmd, cwd=str(config.root), capture_output=True, text=True,
                              encoding="utf-8", timeout=15, env=env, check=False)
    except subprocess.TimeoutExpired:
        raise HTTPException(502, "catalog command timed out")
    except OSError as exc:
        raise HTTPException(502, f"catalog command failed: {exc}")
    if proc.returncode != 0:
        raise HTTPException(502, f"catalog command exited {proc.returncode}: {(proc.stderr or proc.stdout or '').strip()}")
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise HTTPException(502, f"invalid catalog JSON: {exc}")
    if not isinstance(data, dict):
        raise HTTPException(502, "invalid catalog JSON: expected an object")
    data.setdefault("catalog", [])
    data.setdefault("profiles", [])
    data["param_groups"] = schema.PARAM_GROUPS
    app.state.catalog_cache = data
    app.state.catalog_cache_key = key
    return data


def custom_profile_entries(config: AppConfig) -> list[dict]:
    return [{"name": item["name"], "desc": item["desc"], "tools": list(item["tools"]), "custom": True}
            for item in lists_service.load_custom_lists(config)]


def catalog_with_custom(app: FastAPI) -> dict:
    # 自定义清单合并在缓存副本之外，避免污染内置 catalog 缓存
    catalog = dict(load_catalog(app))
    catalog["profiles"] = [*catalog.get("profiles", []), *custom_profile_entries(app.state.config)]
    return catalog
