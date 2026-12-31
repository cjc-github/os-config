#!/usr/bin/env python3
"""跨平台一键启动脚本：开发模式（后端 8765 + Vite 5173，Vite 代理 /api）。

用法：
  python3 scripts/start.py                      # 开发模式（后端 8765 + Vite 5173）
  python3 scripts/start.py --no-open
"""

from __future__ import annotations

import argparse
import os
import secrets
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.request
import webbrowser
from pathlib import Path

PROJECT_DIR = Path(__file__).resolve().parents[1]


def _python_base_env() -> dict[str, str]:
    env = os.environ.copy()
    # 同时加入仓库根目录与 backend/，无需 editable 安装也能运行 backend 与 os_config
    paths = [str(PROJECT_DIR), str(PROJECT_DIR / "backend")]
    for entry in env.get("PYTHONPATH", "").split(os.pathsep):
        if entry and entry not in paths:
            paths.append(entry)
    env["PYTHONPATH"] = os.pathsep.join(paths)
    return env


def _port_type(value: str) -> int:
    try:
        port = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"端口必须是整数：{value}") from exc
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError(f"端口必须在 1-65535 之间：{value}")
    return port


def _port_free(host: str, port: int) -> bool:
    bind_host = host or "0.0.0.0"
    family = socket.AF_INET6 if ":" in bind_host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((bind_host, port))
        except OSError:
            return False
    return True


def _find_free_port(host: str, start: int, skip: set[int]) -> int | None:
    for candidate in range(start + 1, 65536):
        if candidate not in skip and _port_free(host, candidate):
            return candidate
    return None


def _check_ports(host: str, backend_port: int, frontend_port: int | None) -> None:
    backend_free = _port_free(host, backend_port)
    frontend_free = _port_free(host, frontend_port) if frontend_port is not None else True

    conflicts: list[str] = []
    if not backend_free:
        conflicts.append(f"后端端口 {backend_port} 已被占用")
    if frontend_port is not None and not frontend_free:
        conflicts.append(f"前端端口 {frontend_port} 已被占用")
    if not conflicts:
        return

    suggested_backend = backend_port
    suggested_frontend = frontend_port or 0
    if not backend_free:
        suggested_backend = _find_free_port(
            host, backend_port, {frontend_port} if frontend_port is not None else set()
        ) or 0
    if frontend_port is not None and not frontend_free:
        suggested_frontend = _find_free_port(host, frontend_port, {suggested_backend}) or 0

    lines = ["ERROR: " + "；".join(conflicts)]
    if suggested_backend and (frontend_port is None or suggested_frontend):
        if os.name == "nt":
            command = f".\\scripts\\start.ps1 --backend-port {suggested_backend}"
            if frontend_port is not None:
                command += f" --frontend-port {suggested_frontend}"
        else:
            command = f"./scripts/start.sh --backend-port {suggested_backend}"
            if frontend_port is not None:
                command += f" --frontend-port {suggested_frontend}"
        lines.append("请改用其他端口启动，例如：")
        lines.append(f"  {command}")
    else:
        lines.append("附近没有找到可用的空闲端口，请手动指定其他端口。")
    lines.append("查看端口占用进程：")
    for port in [p for p, free in ((backend_port, backend_free), (frontend_port, frontend_free)) if p is not None and not free]:
        if os.name == "nt":
            lines.append(f"  netstat -ano | findstr :{port}")
        else:
            lines.append(f"  ss -ltnp | grep :{port}")
            lines.append(f"  lsof -iTCP:{port} -sTCP:LISTEN")
    raise SystemExit("\n".join(lines))


def _npm_cmd() -> str:
    name = "npm.cmd" if os.name == "nt" else "npm"
    found = shutil.which(name) or shutil.which("npm")
    if not found:
        raise SystemExit("未找到 npm，请先安装 Node.js（建议 20.19+ 或 22.12+）")
    return found


def _spawn(cmd: list[str], env: dict[str, str], cwd: Path, log_file) -> subprocess.Popen:
    kwargs: dict = {
        "cwd": str(cwd),
        "env": env,
        "stdin": subprocess.DEVNULL,
        "stdout": log_file,
        "stderr": subprocess.STDOUT,
    }
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    return subprocess.Popen(cmd, **kwargs)


def _terminate(proc: subprocess.Popen | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        if os.name == "nt":
            proc.terminate()
        else:
            os.killpg(proc.pid, signal.SIGTERM)
        proc.wait(timeout=5)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


def _wait_http(url: str, timeout: float = 40.0, proc: subprocess.Popen | None = None) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc is not None and proc.poll() is not None:
            raise SystemExit(f"子进程提前退出（退出码 {proc.returncode}）：{url}")
        try:
            with urllib.request.urlopen(url, timeout=5) as resp:
                if resp.status < 500:
                    return
        except Exception:
            time.sleep(0.25)
    raise SystemExit(f"等待服务就绪超时：{url}")


def _wait_port(host: str, port: int, timeout: float = 60.0, proc: subprocess.Popen | None = None) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc is not None and proc.poll() is not None:
            raise SystemExit(f"前端开发服务器提前退出（退出码 {proc.returncode}）")
        try:
            with socket.create_connection((host, port), timeout=1):
                return
        except OSError:
            time.sleep(0.25)
    raise SystemExit(f"等待前端端口就绪超时：{host}:{port}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="os-config 前后端分离启动脚本（开发模式）")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--backend-port", type=_port_type, default=8765)
    parser.add_argument("--frontend-port", type=_port_type, default=5173)
    parser.add_argument("--root", type=Path, default=None, help="运行数据根目录（默认源码仓根目录）")
    parser.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args(argv)

    if args.backend_port == args.frontend_port:
        parser.error(f"前后端端口不能相同：{args.backend_port}")

    host = args.host if args.host not in ("0.0.0.0", "") else "127.0.0.1"
    bind_host = args.host or "0.0.0.0"
    _check_ports(bind_host, args.backend_port, args.frontend_port)
    env = _python_base_env()
    token = env.get("OS_CONFIG_UI_TOKEN") or secrets.token_urlsafe(32)
    env["OS_CONFIG_UI_TOKEN"] = token

    npm = _npm_cmd()
    frontend_dir = PROJECT_DIR / "frontend"
    logs_dir = PROJECT_DIR / "backend" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    backend_log_path = logs_dir / "launcher-backend.log"
    frontend_log_path = logs_dir / "launcher-frontend.log"
    backend_log = backend_log_path.open("w", encoding="utf-8")
    frontend_log = frontend_log_path.open("w", encoding="utf-8")

    backend_procs: list[subprocess.Popen] = []
    frontend_proc: subprocess.Popen | None = None

    def cleanup(*_args) -> None:
        _terminate(frontend_proc)
        for p in backend_procs:
            _terminate(p)

    signal.signal(signal.SIGINT, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))

    try:
        backend_cmd = [
            sys.executable, "-m", "backend.app.main",
            "--host", host,
            "--port", str(args.backend_port),
            "--no-open",
        ]
        if args.root is not None:
            backend_cmd += ["--root", str(args.root.resolve())]

        backend_proc = _spawn(backend_cmd, env, PROJECT_DIR, backend_log)
        backend_procs.append(backend_proc)
        try:
            _wait_http(
                f"http://{host}:{args.backend_port}/api/health?token={token}",
                timeout=30.0,
                proc=backend_proc,
            )
        except SystemExit as exc:
            raise SystemExit(f"{exc}\n日志: {backend_log_path}") from None

        vite_env = dict(env)
        vite_env["VITE_DEV_PROXY_TARGET"] = f"http://127.0.0.1:{args.backend_port}"
        frontend_proc = _spawn(
            [npm, "run", "dev", "--", "--host", host, "--port", str(args.frontend_port), "--strictPort", "--bypass-lock"],
            vite_env,
            frontend_dir,
            frontend_log,
        )
        try:
            _wait_port(host, args.frontend_port, proc=frontend_proc)
        except SystemExit as exc:
            raise SystemExit(f"{exc}\n日志: {frontend_log_path}") from None

        page_url = f"http://{host}:{args.frontend_port}/?token={token}"
        backend_url = f"http://{host}:{args.backend_port}/?token={token}"
        print(f"页面地址: {page_url}", flush=True)
        print(f"后端接口: {backend_url}", flush=True)

        if not args.no_open:
            try:
                webbrowser.open(page_url)
            except Exception:
                pass

        while True:
            if backend_proc.poll() is not None:
                return backend_proc.returncode or 0
            if frontend_proc.poll() is not None:
                return frontend_proc.returncode or 0
            time.sleep(0.5)
    except KeyboardInterrupt:
        return 0
    finally:
        cleanup()
        backend_log.close()
        frontend_log.close()


if __name__ == "__main__":
    raise SystemExit(main())
