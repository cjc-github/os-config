"""本机 token 鉴权、Cookie 下发与日志脱敏。"""

from __future__ import annotations

import re
import secrets

from fastapi import HTTPException, Request, Response

from .settings import TOKEN_COOKIE

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_REDACT_PATTERNS = (
    (re.compile(r"((?:sk-|token|password|passphrase|api[_-]?key|secret)=)[^\s]+", re.I), r"\1****"),
    (re.compile(r"(^|[^A-Za-z0-9_-])(sk-[A-Za-z0-9_-]{8,})"), r"\1sk-****"),
    (re.compile(r"(^|[^A-Za-z0-9_-])(gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,})"), r"\1****"),
    (re.compile(r"(Authorization:\s*Bearer\s+)[^\s]+", re.I), r"\1****"),
    (re.compile(r"(https?://)[^/@\s]+:[^/@\s]+@"), r"\1****:****@"),
)


def strip_ansi(line: str) -> str:
    return _ANSI_RE.sub("", line)


def redact(line: str) -> str:
    for pattern, repl in _REDACT_PATTERNS:
        line = pattern.sub(repl, line)
    return line


def require_auth(request: Request) -> str:
    expected: str = request.app.state.config.token
    if not expected:
        raise HTTPException(401, "unauthorized")
    candidates = []
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        candidates.append(header[len("Bearer "):].strip())
    if request.headers.get("X-UI-Token"):
        candidates.append(request.headers["X-UI-Token"].strip())
    if TOKEN_COOKIE in request.cookies:
        candidates.append(request.cookies[TOKEN_COOKIE])
    if "token" in request.query_params:
        candidates.append(request.query_params["token"])
    if any(secrets.compare_digest(c, expected) for c in candidates if c is not None):
        return expected
    raise HTTPException(401, "unauthorized")


def cookie_response(response: Response, request: Request) -> Response:
    if "token" in request.query_params:
        response.set_cookie(TOKEN_COOKIE, request.app.state.config.token,
                            httponly=True, samesite="strict", path="/")
    return response
