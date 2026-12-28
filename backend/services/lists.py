"""自定义清单持久化：config 目录下 custom-lists.json 的原子读写与元信息校验。"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from fastapi import HTTPException

from backend.config import schema
from backend.config.settings import AppConfig

CUSTOM_LIST_MAX_NAME = 40
CUSTOM_LIST_MAX_DESC = 120


def custom_lists_path(config: AppConfig) -> Path:
    return config.config_dir / "custom-lists.json"


def load_custom_lists(config: AppConfig, *, strict: bool = False) -> list[dict]:
    """读取本地自定义清单；页面加载时容忍缺失/损坏，写操作使用 strict=True 防止误覆盖。"""
    path = custom_lists_path(config)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    except OSError as exc:
        if strict:
            raise HTTPException(500, f"读取自定义清单失败：{exc}")
        return []
    try:
        data = json.loads(raw)
        items = data.get("lists") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise ValueError("missing lists")
        out = []
        for item in items:
            if isinstance(item, dict) and isinstance(item.get("name"), str) and isinstance(item.get("tools"), list):
                out.append({
                    "name": item["name"],
                    "desc": str(item.get("desc") or ""),
                    "tools": [t for t in item["tools"] if isinstance(t, str)],
                    "updated": str(item.get("updated") or ""),
                })
        return sorted(out, key=lambda x: x["name"])
    except ValueError:
        if strict:
            raise HTTPException(500, "custom-lists.json 格式损坏，请先修复或删除该文件")
        return []


def save_custom_lists(config: AppConfig, items: list[dict]) -> None:
    path = custom_lists_path(config)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps({"version": 1, "lists": items}, ensure_ascii=False, indent=2) + "\n"
    fd, tmp = tempfile.mkstemp(prefix=".custom-lists.", dir=str(path.parent))
    try:
        os.chmod(tmp, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def validate_list_meta(name, desc) -> tuple[str, str]:
    if not isinstance(name, str):
        raise HTTPException(400, "清单名称必须是字符串")
    clean_name = name.strip()
    if not clean_name or len(clean_name) > CUSTOM_LIST_MAX_NAME or schema._CONTROL_RE.search(clean_name):
        raise HTTPException(400, f"清单名称需为 1-{CUSTOM_LIST_MAX_NAME} 个字符，且不能包含控制字符")
    clean_desc = desc.strip() if isinstance(desc, str) else None
    if clean_desc is None or len(clean_desc) > CUSTOM_LIST_MAX_DESC or schema._CONTROL_RE.search(clean_desc):
        raise HTTPException(400, f"清单说明需不超过 {CUSTOM_LIST_MAX_DESC} 个字符")
    return clean_name, clean_desc
