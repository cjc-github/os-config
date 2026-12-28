"""自定义清单 CRUD 接口。"""

from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

from backend.config import schema
from backend.config.security import cookie_response
from backend.services import lists as lists_service
from backend.services.catalog import load_catalog
from backend.api.deps import catalog_index, json_body

router = APIRouter()


def _validate_list_tools(app, raw_tools) -> list[str]:
    ids, _ = catalog_index(app)
    try:
        pick = schema.validate_pick(raw_tools, ids)
    except schema.ValidationError as exc:
        raise HTTPException(400, str(exc))
    if not pick:
        raise HTTPException(400, "清单至少包含一个工具")
    return pick


def _builtin_profile_names(app) -> set[str]:
    data = load_catalog(app)
    return {p["name"] for p in data.get("profiles", [])
            if isinstance(p, dict) and isinstance(p.get("name"), str)}


@router.get("/lists")
def api_lists(request: Request):
    config = request.app.state.config
    return cookie_response(JSONResponse({"lists": lists_service.load_custom_lists(config)}), request)


@router.post("/lists")
async def api_create_list(request: Request):
    app = request.app
    config = app.state.config
    body = await json_body(request)
    clean_name, clean_desc = lists_service.validate_list_meta(body.get("name"), body.get("desc", ""))
    pick = _validate_list_tools(app, body.get("tools"))
    with app.state.lists_lock:
        items = lists_service.load_custom_lists(config, strict=True)
        if clean_name in _builtin_profile_names(app):
            raise HTTPException(409, "不能与内置预设同名：" + clean_name)
        if any(it["name"] == clean_name for it in items):
            raise HTTPException(409, "清单名称已存在：" + clean_name)
        item = {"name": clean_name, "desc": clean_desc, "tools": pick,
                "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        items.append(item)
        items.sort(key=lambda x: x["name"])
        lists_service.save_custom_lists(config, items)
    return cookie_response(JSONResponse({"list": item}, status_code=201), request)


@router.put("/lists/{name}")
async def api_update_list(name: str, request: Request):
    app = request.app
    config = app.state.config
    body = await json_body(request)
    with app.state.lists_lock:
        items = lists_service.load_custom_lists(config, strict=True)
        current = next((it for it in items if it["name"] == name), None)
        if current is None:
            raise HTTPException(404, "清单不存在：" + name)
        next_name, next_desc = lists_service.validate_list_meta(
            body.get("name", current["name"]),
            body.get("desc", current["desc"]),
        )
        next_tools = _validate_list_tools(app, body["tools"]) if "tools" in body else list(current["tools"])
        if next_name != current["name"]:
            if next_name in _builtin_profile_names(app):
                raise HTTPException(409, "不能与内置预设同名：" + next_name)
            if any(it["name"] == next_name for it in items):
                raise HTTPException(409, "清单名称已存在：" + next_name)
        updated = {"name": next_name, "desc": next_desc, "tools": next_tools,
                   "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        items = [updated if it["name"] == name else it for it in items]
        items.sort(key=lambda x: x["name"])
        lists_service.save_custom_lists(config, items)
    return cookie_response(JSONResponse({"list": updated}), request)


@router.delete("/lists/{name}")
def api_delete_list(name: str, request: Request):
    app = request.app
    config = app.state.config
    with app.state.lists_lock:
        items = lists_service.load_custom_lists(config, strict=True)
        remaining = [it for it in items if it["name"] != name]
        if len(remaining) == len(items):
            raise HTTPException(404, "清单不存在：" + name)
        lists_service.save_custom_lists(config, remaining)
    return cookie_response(JSONResponse({"ok": True}), request)
