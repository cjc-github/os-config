"""npm 最新版本查询接口。"""

from __future__ import annotations

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from backend.config.security import cookie_response
from backend.services import versions as versions_service
from backend.api.deps import json_body

router = APIRouter()


@router.post("/versions/latest")
async def api_latest_versions(request: Request):
    body = await json_body(request)
    payload = versions_service.query_latest_versions(request.app, body)
    return cookie_response(JSONResponse(payload), request)
