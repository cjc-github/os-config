"""汇总所有 /api 路由，并统一挂载本机 token 鉴权依赖。"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from backend.config.security import require_auth
from backend.api import catalog, lists, runs, system, versions

api_router = APIRouter(prefix="/api", dependencies=[Depends(require_auth)])
api_router.include_router(catalog.router)
api_router.include_router(lists.router)
api_router.include_router(versions.router)
api_router.include_router(system.router)
api_router.include_router(runs.router)
