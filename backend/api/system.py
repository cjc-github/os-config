"""系统辅助接口：sudo 授权状态检测。"""

from __future__ import annotations

import os
import shutil

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from backend.config.security import cookie_response
from backend.services.system import sudo_available
from backend.api.deps import json_body

router = APIRouter()


@router.get("/health")
def api_health():
    # 轻量就绪探针：不触发目录子进程与 SQLite 建库，供启动脚本快速轮询
    return {"ok": True}


@router.post("/sudo/check")
async def api_sudo(request: Request):
    await json_body(request)
    payload = {"available": sudo_available(), "sudo": shutil.which("sudo") is not None, "platform": os.name}
    return cookie_response(JSONResponse(payload), request)
