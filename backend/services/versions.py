"""npm 最新版本查询（只读，不写 ui.env，带短时缓存）。"""

from __future__ import annotations

import json
import re
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

from fastapi import FastAPI, HTTPException

from backend.config import schema
from backend.config.settings import LATEST_CACHE_SECONDS, LATEST_VERSION_TIMEOUT


def fetch_npm_latest(pkg: str, registry: str) -> str:
    """通过 npm registry HTTP 接口查询 latest 标签对应的版本号（无需本机安装 npm）。"""
    base = (registry or "https://registry.npmjs.org").rstrip("/")
    url = f"{base}/{urllib.parse.quote(pkg, safe='@/')}/latest"
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "os-config-web"})
    with urllib.request.urlopen(req, timeout=LATEST_VERSION_TIMEOUT) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    version = str((data or {}).get("version") or "").strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.\-]+)?", version):
        raise ValueError("registry 返回中缺少有效版本号")
    return version


def latest_version_targets() -> list[tuple[str, str]]:
    targets: list[tuple[str, str]] = []
    for group in schema.PARAM_GROUPS:
        for f in group["fields"]:
            key = f.get("key", "")
            if f.get("allow_latest") and key.endswith("_VERSION"):
                pkg_key = key[:-len("_VERSION")] + "_PKG"
                if pkg_key in schema.PARAM_KEYS:
                    targets.append((key, pkg_key))
    return targets


def merged_params(config) -> dict[str, str]:
    merged = schema.read_env_file(config.config_dir / "versions.env")
    merged.update(schema.read_env_file(config.config_dir / "user.env"))
    merged.update(schema.read_env_file(config.config_dir / "ui.env"))
    return merged


def query_latest_versions(app: FastAPI, body: dict) -> dict:
    """只读查询远端最新版本：合并页面未保存的参数覆盖（包名/npm 源），但不写入 ui.env。"""
    raw_params = body.get("params") or {}
    if not isinstance(raw_params, dict):
        raise HTTPException(400, "params 必须是对象")
    overrides: dict[str, str] = {}
    for k, v in raw_params.items():
        if k not in schema.PARAM_KEYS or not isinstance(v, str):
            raise HTTPException(400, f"非法参数：{k!r}")
        if not schema.PARAM_SPECS[k]["secret"]:
            overrides[k] = v
    merged = merged_params(app.state.config)
    merged.update(overrides)
    registry = merged.get("NPM_REGISTRY") or "https://registry.npmjs.org"
    if not schema._valid_url(registry):
        raise HTTPException(400, "NPM_REGISTRY 必须是 http/https 地址")

    pairs = [(key, (merged.get(pkg_key) or "").strip()) for key, pkg_key in latest_version_targets()]
    cache_key = (registry, tuple(pairs))
    now = time.monotonic()
    cached = getattr(app.state, "latest_versions_cache", None)
    results_map = None
    if not body.get("force") and cached and cached[0] == cache_key and cached[1] > now:
        results_map = cached[2]
    if results_map is None:
        def query(item: tuple[str, str]) -> tuple[str, dict]:
            key, pkg = item
            if not pkg or not schema._valid_pkg_name(pkg) or ".." in pkg:
                return key, {"pkg": pkg, "latest": "", "error": "包名为空或格式非法"}
            try:
                return key, {"pkg": pkg, "latest": fetch_npm_latest(pkg, registry), "error": ""}
            except Exception as exc:
                return key, {"pkg": pkg, "latest": "", "error": str(exc) or type(exc).__name__}

        with ThreadPoolExecutor(max_workers=max(1, len(pairs))) as pool:
            results_map = dict(pool.map(query, pairs))
        app.state.latest_versions_cache = (cache_key, now + LATEST_CACHE_SECONDS, results_map)

    items = [{
        "key": key,
        "pkg": results_map[key]["pkg"],
        "current": merged.get(key, ""),
        "latest": results_map[key]["latest"],
        "error": results_map[key]["error"],
    } for key, _ in pairs]
    return {"items": items, "registry": registry}
