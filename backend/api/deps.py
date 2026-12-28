"""路由共享的请求解析与业务校验辅助。"""

from __future__ import annotations

import json

from fastapi import FastAPI, HTTPException, Request

from backend.config import schema
from backend.config.settings import MAX_BODY_BYTES, RUN_VERBS
from backend.services.catalog import load_catalog
from backend.services.versions import merged_params as _merged_params


async def json_body(request: Request) -> dict:
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        raise HTTPException(413, "request body too large")
    if request.headers.get("content-type", "").split(";")[0].strip() != "application/json":
        raise HTTPException(415, "Content-Type must be application/json")
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise HTTPException(400, "invalid JSON body")
    if not isinstance(data, dict):
        raise HTTPException(400, "JSON body must be an object")
    return data


def catalog_index(app: FastAPI) -> tuple[set[str], dict[str, list[str]]]:
    data = load_catalog(app)
    ids: set[str] = set()
    deps: dict[str, list[str]] = {}
    for e in data.get("catalog", []):
        if not isinstance(e, dict) or not isinstance(e.get("id"), str):
            continue
        ids.add(e["id"])
        deps[e["id"]] = [p for p in str(e.get("deps") or "").replace(",", " ").split() if p]
    return ids, deps


def validate_request_body(app: FastAPI, body: dict):
    verb = body.get("verb", "install")
    if verb not in RUN_VERBS:
        raise HTTPException(400, f"unsupported verb: {verb!r}")
    try:
        ids, _ = catalog_index(app)
        pick = schema.validate_pick(body.get("pick"), ids)
        params = body.get("params") or {}
        reset = body.get("reset_params") or []
        schema.validate_params(params, reset)
    except schema.ValidationError as exc:
        raise HTTPException(400, str(exc))
    return verb, pick, params, reset


def selection_from_state(state_dir, catalog: dict) -> dict:
    path = state_dir / "ui" / "selection.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        data = None
    ids = {x.get("id") for x in catalog.get("catalog", []) if isinstance(x, dict)}
    if isinstance(data, dict):
        tools = [t for t in data.get("tools", []) if isinstance(t, str) and t in ids] if isinstance(data.get("tools"), list) else []
        adhoc = []
        for t in data.get("adhoc", []) if isinstance(data.get("adhoc"), list) else []:
            if isinstance(t, str) and ":" in t:
                try:
                    schema.normalize_adhoc_id(t)
                    adhoc.append(t)
                except schema.ValidationError:
                    pass
        verb = data.get("verb") if isinstance(data.get("verb"), str) else "install"
        return {"tools": tools, "adhoc": adhoc, "verb": verb}
    tools = []
    for p in catalog.get("profiles", []):
        if isinstance(p, dict) and p.get("name") == "default":
            tools = [t for t in p.get("tools", []) if isinstance(t, str) and t in ids]
            break
    return {"tools": tools, "adhoc": [], "verb": "install"}


def merged_params(config) -> dict[str, str]:
    return _merged_params(config)
