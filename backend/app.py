"""FastAPI Web 后端应用工厂、SPA/静态产物托管与命令行入口。"""

from __future__ import annotations

import argparse
import os
import secrets
import sys
import threading
import webbrowser
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response

from os_config.paths import Paths

from backend.api.router import api_router
from backend.config import schema
from backend.config.security import cookie_response, require_auth
from backend.config.settings import AppConfig, TOKEN_COOKIE
from backend.services.events import EventBus


def create_app(config: AppConfig) -> FastAPI:
    app = FastAPI(title="os-config", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.config = config
    app.state.current_job = None
    app.state.catalog_cache = None
    app.state.catalog_cache_key = None
    app.state.event_bus = EventBus()
    app.state.run_lock = threading.Lock()
    app.state.lock_path = config.state_dir / "ui" / "run.lock"
    app.state.lists_lock = threading.Lock()

    @app.exception_handler(HTTPException)
    async def http_error(_: Request, exc: HTTPException):
        return JSONResponse({"error": exc.detail}, status_code=exc.status_code)

    @app.middleware("http")
    async def auth_cookie_middleware(request: Request, call_next):
        # 无论访问页面还是经 Vite 代理调用 /api/*?token=...，都下发 HttpOnly Cookie（端口无关）
        response: Response = await call_next(request)
        token = request.query_params.get("token")
        if token and config.token and secrets.compare_digest(token, config.token):
            has_cookie = any(
                key.lower() == b"set-cookie" and value.startswith(TOKEN_COOKIE.encode() + b"=")
                for key, value in response.raw_headers
            )
            if not has_cookie:
                response.set_cookie(TOKEN_COOKIE, config.token, httponly=True, samesite="strict", path="/")
        return response

    # /api 路由先注册，避免被前端 SPA fallback 吞掉
    app.include_router(api_router)

    def _index_response(request: Request) -> Response:
        path = config.static_dir / "index.html"
        if not path.is_file():
            raise HTTPException(404, "前端产物未构建：请先执行 npm run build，或使用 ./scripts/start.sh 启动开发模式")
        # 禁用启发式缓存，避免 HTML 与 JS/CSS 新旧版本混用导致事件绑定失败
        resp = FileResponse(path, media_type="text/html; charset=utf-8",
                            headers={"Cache-Control": "no-cache"})
        return cookie_response(resp, request)

    def _file_response(root: Path, rel: str, request: Request) -> Response:
        candidate = schema.safe_static_path(root, rel)
        if candidate is None or not candidate.is_file():
            raise HTTPException(404, "not found")
        return cookie_response(FileResponse(candidate, headers={"Cache-Control": "no-cache"}), request)

    @app.get("/", dependencies=[Depends(require_auth)])
    @app.get("/index.html", dependencies=[Depends(require_auth)])
    def index(request: Request):
        return _index_response(request)

    @app.get("/assets/{rel:path}", dependencies=[Depends(require_auth)])
    def assets_file(rel: str, request: Request):
        return _file_response(config.static_dir / "assets", rel, request)

    @app.get("/static/{rel:path}", dependencies=[Depends(require_auth)])
    def static_file(rel: str, request: Request):
        return _file_response(config.static_dir, rel, request)

    @app.get("/{full_path:path}", dependencies=[Depends(require_auth)])
    def spa_fallback(full_path: str, request: Request):
        if full_path.startswith("api/") or full_path == "api":
            raise HTTPException(404, "not found")
        if full_path:
            if ".." in Path(full_path).parts:
                raise HTTPException(404, "not found")
            candidate = schema.safe_static_path(config.static_dir, full_path)
            if candidate is not None and candidate.is_file():
                return cookie_response(FileResponse(candidate, headers={"Cache-Control": "no-cache"}), request)
            # 带扩展名的请求视为静态资源，未命中直接 404，避免把 JS/HTML 返回给脚本请求
            if "." in Path(full_path).name:
                raise HTTPException(404, "not found")
        return _index_response(request)

    return app


def main(argv: list[str] | None = None) -> None:
    root = Paths().root
    parser = argparse.ArgumentParser(prog="os-config-ui")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--root", type=Path, default=root)
    parser.add_argument("--static-dir", type=Path, default=None,
                        help="前端构建产物目录（默认 <root>/frontend/dist 或仓库 frontend/dist）")
    parser.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args(argv)
    if args.host not in ("127.0.0.1", "localhost"):
        print("只允许监听本机地址（127.0.0.1 或 localhost）", file=sys.stderr)
        raise SystemExit(2)
    token = os.environ.get("OS_CONFIG_UI_TOKEN") or secrets.token_urlsafe(32)
    url = f"http://{args.host}:{args.port}/?token={token}"
    print(url, flush=True)
    cfg = AppConfig(root=args.root, static_dir=args.static_dir, host=args.host, port=args.port, token=token)
    app = create_app(cfg)
    if not args.no_open:
        try:
            webbrowser.open(url)
        except Exception:
            pass
    import uvicorn
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
