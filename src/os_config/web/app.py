"""FastAPI Web UI：本地 token 鉴权、引擎子进程编排与 SSE 日志。"""

from __future__ import annotations

import argparse
import json
import os
import queue
import re
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response, StreamingResponse

from ..paths import Paths
from . import schema

_MAX_BODY_BYTES = 1 << 20
_PLAN_TIMEOUT = 60
_RUN_VERBS = ("install", "update", "remove", "verify", "status")
_PLAN_VERBS = ("install", "update", "remove")
_HISTORY_LOG_LIMIT = 1024 * 1024
_TOKEN_COOKIE = "os_config_token"
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_REDACT_PATTERNS = (
    (re.compile(r"((?:sk-|token|password|passphrase|api[_-]?key|secret)=)[^\s]+", re.I), r"\1****"),
    (re.compile(r"(^|[^A-Za-z0-9_-])(sk-[A-Za-z0-9_-]{8,})"), r"\1sk-****"),
    (re.compile(r"(^|[^A-Za-z0-9_-])(gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,})"), r"\1****"),
    (re.compile(r"(Authorization:\s*Bearer\s+)[^\s]+", re.I), r"\1****"),
    (re.compile(r"(https?://)[^/@\s]+:[^/@\s]+@"), r"\1****:****@"),
)
_LOG_ITEM_RE = re.compile(r"^\[(?:INFO|OK|WARN|ERROR|DEBUG)\]\s+\[([A-Za-z0-9][A-Za-z0-9_-]*)\]")


def _redact(line: str) -> str:
    for pattern, repl in _REDACT_PATTERNS:
        line = pattern.sub(repl, line)
    return line


@dataclass
class AppConfig:
    root: Path | None = None
    static_dir: Path | None = None
    state_dir: Path | None = None
    config_dir: Path | None = None
    deployments_dir: Path | None = None
    logs_dir: Path | None = None
    db_file: Path | None = None
    host: str = "127.0.0.1"
    port: int = 8765
    token: str = ""
    engine_cmd: list[str] | None = None
    paths: Paths = field(init=False)

    def __post_init__(self) -> None:
        root = Path(self.root).resolve() if self.root else None
        pkg = Path(__file__).resolve().parent
        default_paths = Paths(root=root)
        self.paths = Paths(
            root=root,
            deployments_dir=self.deployments_dir or default_paths.deployments_dir,
            config_dir=self.config_dir or default_paths.config_dir,
            state_dir=self.state_dir or (Path(root) / "var" / "state" if root else None),
            logs_dir=self.logs_dir or (Path(root) / "var" / "logs" if root else None),
            db_file=self.db_file or (Path(root) / "var" / "db" / "os-config.db" if root else None),
        )
        self.root = self.paths.root
        self.state_dir = self.paths.state_dir
        self.config_dir = self.paths.config_dir
        self.deployments_dir = self.paths.deployments_dir
        self.logs_dir = self.paths.logs_dir
        self.db_file = self.paths.db_file
        self.static_dir = Path(self.static_dir) if self.static_dir else pkg / "static"
        if self.engine_cmd is None:
            self.engine_cmd = [sys.executable, "-m", "os_config"]


class EventBus:
    def __init__(self, capacity: int = 2000):
        self._lock = threading.Lock()
        self._events: deque[tuple[int, str, dict]] = deque(maxlen=capacity)
        self._next_id = 0
        self._subscribers: set[queue.Queue] = set()

    def publish(self, name: str, data: dict) -> tuple[int, str, dict]:
        with self._lock:
            self._next_id += 1
            item = (self._next_id, name, data)
            self._events.append(item)
            subscribers = list(self._subscribers)
        for sub in subscribers:
            try:
                sub.put_nowait(item)
            except queue.Full:
                pass
        return item

    def subscribe(self) -> tuple[queue.Queue, list[tuple[int, str, dict]]]:
        q: queue.Queue = queue.Queue(maxsize=1000)
        with self._lock:
            backlog = list(self._events)
            self._subscribers.add(q)
        return q, backlog

    def unsubscribe(self, q: queue.Queue) -> None:
        with self._lock:
            self._subscribers.discard(q)


def _terminate_process_tree(proc: subprocess.Popen) -> None:
    if os.name == "nt":
        try:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True, timeout=15, check=False)
            return
        except (OSError, subprocess.SubprocessError):
            pass
    else:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
            return
        except OSError:
            pass
    try:
        proc.kill()
    except OSError:
        pass


def _env_for(config: AppConfig) -> dict[str, str]:
    env = os.environ.copy()
    env["OS_CONFIG_ROOT"] = str(config.root)
    env["OS_CONFIG_STATE_DIR"] = str(config.state_dir)
    env["OS_CONFIG_CONFIG_DIR"] = str(config.config_dir)
    env["OS_CONFIG_DEPLOYMENTS_DIR"] = str(config.deployments_dir)
    env["OS_CONFIG_LOG_DIR"] = str(config.logs_dir)
    env["OS_CONFIG_DB"] = str(config.db_file)
    roots: list[str] = []
    pkg_src = Path(__file__).resolve().parents[2]
    roots.append(str(pkg_src))
    root_src = config.root / "src"
    if root_src.is_dir() and str(root_src) not in roots:
        roots.append(str(root_src))
    for entry in sys.path:
        if entry and entry not in roots:
            roots.append(entry)
    for entry in env.get("PYTHONPATH", "").split(os.pathsep):
        if entry and entry not in roots:
            roots.append(entry)
    env["PYTHONPATH"] = os.pathsep.join(roots)
    return env


def _catalog_fingerprint(config: AppConfig) -> tuple:
    parts = []
    for directory, pattern in ((config.deployments_dir, "*.json"),):
        try:
            for p in sorted(directory.glob(pattern)):
                st = p.stat()
                parts.append((str(p), st.st_mtime_ns, st.st_size))
        except OSError:
            pass
    for name in ("versions.env", "user.env", "ui.env"):
        p = config.config_dir / name
        try:
            st = p.stat()
            parts.append((str(p), st.st_mtime_ns, st.st_size))
        except OSError:
            pass
    return tuple(parts)


def _capture_process(config: AppConfig, cmd: list[str], timeout: float | None = None):
    with tempfile.TemporaryDirectory(prefix="os-config-capture-") as tmp:
        events_path = Path(tmp) / "events.jsonl"
        env = _env_for(config)
        env["OS_CONFIG_EVENTS"] = str(events_path)
        env["ASSUME_YES"] = "1"
        try:
            proc = subprocess.Popen(
                cmd, cwd=str(config.root), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, bufsize=1, text=True, encoding="utf-8",
                env=env, start_new_session=True,
            )
        except OSError:
            raise
        timed_out = False
        try:
            out, _ = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            _terminate_process_tree(proc)
            out, _ = proc.communicate()
        logs = [_redact(_ANSI_RE.sub("", line)) for line in (out or "").splitlines()]
        events: list[dict] = []
        try:
            text = events_path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        for line in text.splitlines():
            line = line.strip()
            if line:
                try:
                    ev = json.loads(line)
                    if isinstance(ev, dict):
                        events.append(ev)
                except json.JSONDecodeError:
                    pass
    return logs, events, (None if timed_out else proc.returncode), timed_out


class RunJob:
    def __init__(self, app: FastAPI, *, verb: str, pick: list[str], params: dict,
                 reset_params: list[str], keep_going: bool = False,
                 verify_after: bool = False, dry_run: bool = False,
                 force: bool = False, confirm: bool = False):
        self.app = app
        self.config: AppConfig = app.state.config
        self.verb = verb
        self.pick = list(pick)
        self.params = dict(params)
        self.reset_params = list(reset_params)
        self.keep_going = keep_going
        self.verify_after = verify_after
        self.dry_run = dry_run
        self.force = force
        self.confirm = confirm
        now = datetime.now(timezone.utc)
        self.run_id = now.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
        self.started = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        self.running = False
        self.rc: int | None = None
        self.rolled_back = False
        self.ok = 0
        self.skipped = 0
        self.failed = 0
        self.verify_rc: int | None = None
        self._memory_locked = False
        self._file_locked = False
        self._thread: threading.Thread | None = None
        run_dir = self.config.state_dir / "ui" / "runs"
        self._run_dir = run_dir / self.run_id
        self._events_path = self._run_dir / "events.jsonl"
        self._log_path = self._run_dir / "run.log"
        self._event_offset = 0
        self._event_bytes = b""
        self._run_end: dict | None = None
        self._current_item: str | None = None

    def start(self) -> bool:
        if self.verb not in _RUN_VERBS:
            raise schema.ValidationError(f"unsupported verb: {self.verb!r}")
        if self.verb == "remove" and not self.confirm:
            raise schema.ValidationError("remove requires confirm")
        schema.validate_pick(self.pick, self._catalog_ids())
        schema.validate_params(self.params, self.reset_params)
        if not self.app.state.run_lock.acquire(blocking=False):
            return False
        self._memory_locked = True
        try:
            if not self._acquire_file_lock():
                self._release_lock()
                return False
            if not self.dry_run:
                self._write_ui_env()
            self._prepare_run_dir()
        except BaseException:
            self._release_lock()
            raise
        self.running = True
        self.app.state.current_job = self
        self._thread = threading.Thread(target=self._run, daemon=True, name=f"os-config-run-{self.run_id}")
        self._thread.start()
        return True

    def _catalog_ids(self) -> set[str]:
        data = _load_catalog(self.app)
        return {e["id"] for e in data.get("catalog", []) if isinstance(e, dict) and isinstance(e.get("id"), str)}

    def _acquire_file_lock(self) -> bool:
        path = self.app.state.lock_path
        path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            except FileExistsError:
                if self._clear_stale_lock():
                    continue
                return False
            except OSError:
                return False
            try:
                os.write(fd, str(os.getpid()).encode("ascii"))
            finally:
                os.close(fd)
            self._file_locked = True
            return True
        return False

    def _clear_stale_lock(self) -> bool:
        path = self.app.state.lock_path
        try:
            raw = path.read_text(encoding="utf-8").strip()
            pid = int(raw)
        except (OSError, ValueError):
            pid = -1
        if pid > 0 and pid != os.getpid():
            try:
                os.kill(pid, 0)
            except ProcessLookupError:
                pass
            except PermissionError:
                return False
            except OSError as exc:
                if os.name == "nt" and getattr(exc, "winerror", None) == 87:
                    pass
                else:
                    return False
            else:
                return False
        try:
            path.unlink()
            return True
        except OSError:
            return False

    def _release_lock(self) -> None:
        if self._file_locked:
            self._file_locked = False
            try:
                self.app.state.lock_path.unlink()
            except OSError:
                pass
        if self._memory_locked:
            self._memory_locked = False
            try:
                self.app.state.run_lock.release()
            except RuntimeError:
                pass

    def _write_ui_env(self) -> None:
        path = self.config.config_dir / "ui.env"
        existing = schema.read_env_file(path)
        merged = schema.apply_param_changes(existing, self.params, self.reset_params)
        schema.write_ui_env(path, merged, self.config.state_dir / "ui" / "env-backups")

    def _prepare_run_dir(self) -> None:
        self._run_dir.mkdir(parents=True, exist_ok=True)
        for p in (self._events_path, self._log_path):
            fd = os.open(p, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
            os.close(fd)

    def _write_meta(self) -> None:
        self._atomic_write_json(self._run_dir / "meta.json", {
            "run_id": self.run_id, "verb": self.verb, "pick": self.pick,
            "started": self.started,
            "finished": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "rc": self.rc, "rolled_back": self.rolled_back, "ok": self.ok,
            "skipped": self.skipped, "failed": self.failed, "verify_rc": self.verify_rc,
        })

    def _write_selection(self) -> None:
        tools = [t for t in self.pick if ":" not in t]
        adhoc = [t for t in self.pick if ":" in t]
        self._atomic_write_json(self.config.state_dir / "ui" / "selection.json", {
            "version": 1, "tools": tools, "adhoc": adhoc, "verb": self.verb,
            "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        })

    @staticmethod
    def _atomic_write_json(path: Path, payload: dict) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=f".{path.name}.", dir=str(path.parent))
        try:
            os.chmod(tmp, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(payload, handle, ensure_ascii=False)
            os.replace(tmp, path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        os.chmod(path, 0o600)

    def _run(self) -> None:
        try:
            rc = self._run_phase(self.verb)
            if self.verb == "install" and self.verify_after and rc == 0 and not self.rolled_back:
                self.verify_rc = self._run_phase("verify")
            else:
                self.verify_rc = None
            if self.verify_rc:
                rc = self.verify_rc
            self.rc = rc
        except Exception as exc:
            self.rc = 1
            self._emit_log(f"run failed: {exc}")
        finally:
            try:
                self._write_meta()
            except Exception as exc:
                self._emit_log(f"meta write failed: {exc}")
            try:
                if self.verb == "install" and not self.dry_run:
                    self._write_selection()
            except Exception:
                pass
            self.app.state.event_bus.publish("summary", {
                "run_id": self.run_id, "verb": self.verb, "rc": self.rc,
                "ok": self.ok, "skipped": self.skipped, "failed": self.failed,
                "rolled_back": self.rolled_back, "verify_rc": self.verify_rc,
            })
            self.app.state.event_bus.publish("done", {
                "run_id": self.run_id, "rc": self.rc, "verify_rc": self.verify_rc,
            })
            self._release_lock()
            if self.app.state.current_job is self:
                self.app.state.current_job = None
            self.running = False

    def _run_phase(self, verb: str) -> int:
        cmd = list(self.config.engine_cmd or []) + [verb, "--pick", ",".join(self.pick), "--yes"]
        if self.keep_going:
            cmd.append("--keep-going")
        if self.force:
            cmd.append("--force")
        if self.dry_run:
            cmd.append("--dry-run")
        env = _env_for(self.config)
        env["OS_CONFIG_EVENTS"] = str(self._events_path)
        env["ASSUME_YES"] = "1"
        proc = subprocess.Popen(
            cmd, cwd=str(self.config.root), stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT, bufsize=1, text=True, encoding="utf-8",
            env=env, start_new_session=True,
        )
        stop = threading.Event()
        tail = threading.Thread(target=self._tail_events, args=(stop,), daemon=True)
        tail.start()
        try:
            assert proc.stdout is not None
            for raw in proc.stdout:
                self._emit_log(_ANSI_RE.sub("", raw.rstrip("\r\n")))
            rc = proc.wait()
        finally:
            stop.set()
            tail.join(timeout=5)
            if proc.stdout is not None:
                proc.stdout.close()
        if isinstance(self._run_end, dict) and self._run_end.get("rolled_back"):
            self.rolled_back = True
        return rc

    def _tail_events(self, stop: threading.Event) -> None:
        while not stop.wait(0.1):
            self._pump_events()
        self._pump_events()

    def _pump_events(self) -> None:
        try:
            with self._events_path.open("rb") as fh:
                fh.seek(self._event_offset)
                chunk = fh.read()
        except OSError:
            return
        if not chunk:
            return
        self._event_offset += len(chunk)
        self._event_bytes += chunk
        *lines, self._event_bytes = self._event_bytes.split(b"\n")
        for raw in lines:
            line = raw.decode("utf-8", errors="replace").strip()
            if line:
                self._handle_event(line)

    def _handle_event(self, line: str) -> None:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            return
        if not isinstance(event, dict):
            return
        name = event.get("event")
        if name in ("item_start", "item_end"):
            if name == "item_start":
                self._current_item = event.get("id") or None
            elif event.get("id") in (None, self._current_item):
                self._current_item = None
            self.app.state.event_bus.publish("item", {**event, "run_id": self.run_id})
            if name == "item_end":
                st = event.get("status")
                if st == "ok": self.ok += 1
                elif st == "skipped": self.skipped += 1
                elif st == "failed": self.failed += 1
        elif name == "rollback":
            self.rolled_back = True
            self.app.state.event_bus.publish("rollback", {**event, "run_id": self.run_id})
        elif name == "run_start":
            self.app.state.event_bus.publish("plan", {
                "run_id": self.run_id, "verb": event.get("verb", self.verb),
                "phase": event.get("phase", self.verb), "ids": event.get("ids", []),
            })
        elif name == "run_end":
            self._run_end = event

    def _emit_log(self, line: str) -> None:
        line = _redact(line)
        try:
            with self._log_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass
        match = _LOG_ITEM_RE.match(line)
        if match:
            self._current_item = match.group(1)
        self.app.state.event_bus.publish("log", {"run_id": self.run_id, "line": line, "id": self._current_item})


def _load_catalog(app: FastAPI) -> dict:
    config: AppConfig = app.state.config
    key = _catalog_fingerprint(config)
    if app.state.catalog_cache is not None and app.state.catalog_cache_key == key:
        return app.state.catalog_cache
    cmd = list(config.engine_cmd or []) + ["--list", "--json"]
    env = _env_for(config)
    try:
        proc = subprocess.run(cmd, cwd=str(config.root), capture_output=True, text=True,
                              encoding="utf-8", timeout=15, env=env, check=False)
    except subprocess.TimeoutExpired:
        raise HTTPException(502, "catalog command timed out")
    except OSError as exc:
        raise HTTPException(502, f"catalog command failed: {exc}")
    if proc.returncode != 0:
        raise HTTPException(502, f"catalog command exited {proc.returncode}: {(proc.stderr or proc.stdout or '').strip()}")
    try:
        data = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise HTTPException(502, f"invalid catalog JSON: {exc}")
    if not isinstance(data, dict):
        raise HTTPException(502, "invalid catalog JSON: expected an object")
    data.setdefault("catalog", [])
    data.setdefault("profiles", [])
    data["param_groups"] = schema.PARAM_GROUPS
    app.state.catalog_cache = data
    app.state.catalog_cache_key = key
    return data


def _require_auth(request: Request) -> str:
    expected: str = request.app.state.config.token
    if not expected:
        raise HTTPException(401, "unauthorized")
    candidates = []
    header = request.headers.get("Authorization", "")
    if header.startswith("Bearer "):
        candidates.append(header[len("Bearer "):].strip())
    if request.headers.get("X-UI-Token"):
        candidates.append(request.headers["X-UI-Token"].strip())
    if _TOKEN_COOKIE in request.cookies:
        candidates.append(request.cookies[_TOKEN_COOKIE])
    if "token" in request.query_params:
        candidates.append(request.query_params["token"])
    if any(secrets.compare_digest(c, expected) for c in candidates if c is not None):
        return expected
    raise HTTPException(401, "unauthorized")


def _cookie_response(response: Response, request: Request) -> Response:
    if "token" in request.query_params:
        response.set_cookie(_TOKEN_COOKIE, request.app.state.config.token,
                            httponly=True, samesite="strict", path="/")
    return response


_LATEST_VERSION_TIMEOUT = 8.0
_LATEST_CACHE_SECONDS = 20


def _fetch_npm_latest(pkg: str, registry: str) -> str:
    """通过 npm registry HTTP 接口查询 latest 标签对应的版本号（无需本机安装 npm）。"""
    base = (registry or "https://registry.npmjs.org").rstrip("/")
    url = f"{base}/{urllib.parse.quote(pkg, safe='@/')}/latest"
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "os-config-web"})
    with urllib.request.urlopen(req, timeout=_LATEST_VERSION_TIMEOUT) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    version = str((data or {}).get("version") or "").strip()
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.\-]+)?", version):
        raise ValueError("registry 返回中缺少有效版本号")
    return version


def _latest_version_targets() -> list[tuple[str, str]]:
    targets: list[tuple[str, str]] = []
    for group in schema.PARAM_GROUPS:
        for f in group["fields"]:
            key = f.get("key", "")
            if f.get("allow_latest") and key.endswith("_VERSION"):
                pkg_key = key[:-len("_VERSION")] + "_PKG"
                if pkg_key in schema.PARAM_KEYS:
                    targets.append((key, pkg_key))
    return targets


_CUSTOM_LIST_MAX_NAME = 40
_CUSTOM_LIST_MAX_DESC = 120


def _custom_lists_path(config: AppConfig) -> Path:
    return config.config_dir / "custom-lists.json"


def _load_custom_lists(config: AppConfig, *, strict: bool = False) -> list[dict]:
    """读取本地自定义清单；页面加载时容忍缺失/损坏，写操作使用 strict=True 防止误覆盖。"""
    path = _custom_lists_path(config)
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


def _save_custom_lists(config: AppConfig, items: list[dict]) -> None:
    path = _custom_lists_path(config)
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


def _validate_list_meta(name, desc) -> tuple[str, str]:
    if not isinstance(name, str):
        raise HTTPException(400, "清单名称必须是字符串")
    clean_name = name.strip()
    if not clean_name or len(clean_name) > _CUSTOM_LIST_MAX_NAME or schema._CONTROL_RE.search(clean_name):
        raise HTTPException(400, f"清单名称需为 1-{_CUSTOM_LIST_MAX_NAME} 个字符，且不能包含控制字符")
    clean_desc = desc.strip() if isinstance(desc, str) else None
    if clean_desc is None or len(clean_desc) > _CUSTOM_LIST_MAX_DESC or schema._CONTROL_RE.search(clean_desc):
        raise HTTPException(400, f"清单说明需不超过 {_CUSTOM_LIST_MAX_DESC} 个字符")
    return clean_name, clean_desc


def _safe_run_id(name: str) -> bool:
    return schema.safe_run_id(name) is not None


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

    @app.get("/")
    @app.get("/index.html")
    def index(request: Request, _=Depends(_require_auth)):
        path = config.static_dir / "index.html"
        if not path.is_file():
            raise HTTPException(404, "not found")
        # 禁用启发式缓存，避免 HTML 与 JS/CSS 新旧版本混用导致事件绑定失败
        resp = FileResponse(path, media_type="text/html; charset=utf-8",
                            headers={"Cache-Control": "no-cache"})
        return _cookie_response(resp, request)

    @app.get("/static/{rel:path}")
    def static_file(rel: str, request: Request, _=Depends(_require_auth)):
        candidate = schema.safe_static_path(config.static_dir, rel)
        if candidate is None or not candidate.is_file():
            raise HTTPException(404, "not found")
        resp = FileResponse(candidate, headers={"Cache-Control": "no-cache"})
        return _cookie_response(resp, request)

    def _custom_profile_entries() -> list[dict]:
        return [{"name": item["name"], "desc": item["desc"], "tools": list(item["tools"]), "custom": True}
                for item in _load_custom_lists(config)]

    @app.get("/api/catalog")
    def api_catalog(request: Request, _=Depends(_require_auth)):
        # 自定义清单合并在缓存副本之外，避免污染内置 catalog 缓存
        catalog = dict(_load_catalog(app))
        catalog["profiles"] = [*catalog.get("profiles", []), *_custom_profile_entries()]
        return _cookie_response(JSONResponse(catalog), request)

    def _validate_list_tools(raw_tools) -> list[str]:
        ids, _ = _catalog_index()
        try:
            pick = schema.validate_pick(raw_tools, ids)
        except schema.ValidationError as exc:
            raise HTTPException(400, str(exc))
        if not pick:
            raise HTTPException(400, "清单至少包含一个工具")
        return pick

    def _builtin_profile_names() -> set[str]:
        data = _load_catalog(app)
        return {p["name"] for p in data.get("profiles", [])
                if isinstance(p, dict) and isinstance(p.get("name"), str)}

    @app.get("/api/lists")
    def api_lists(request: Request, _=Depends(_require_auth)):
        return _cookie_response(JSONResponse({"lists": _load_custom_lists(config)}), request)

    @app.post("/api/lists")
    async def api_create_list(request: Request, _=Depends(_require_auth)):
        body = await _json_body(request)
        clean_name, clean_desc = _validate_list_meta(body.get("name"), body.get("desc", ""))
        pick = _validate_list_tools(body.get("tools"))
        with app.state.lists_lock:
            items = _load_custom_lists(config, strict=True)
            if clean_name in _builtin_profile_names():
                raise HTTPException(409, "不能与内置预设同名：" + clean_name)
            if any(it["name"] == clean_name for it in items):
                raise HTTPException(409, "清单名称已存在：" + clean_name)
            item = {"name": clean_name, "desc": clean_desc, "tools": pick,
                    "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
            items.append(item)
            items.sort(key=lambda x: x["name"])
            _save_custom_lists(config, items)
        return _cookie_response(JSONResponse({"list": item}, status_code=201), request)

    @app.put("/api/lists/{name}")
    async def api_update_list(name: str, request: Request, _=Depends(_require_auth)):
        body = await _json_body(request)
        with app.state.lists_lock:
            items = _load_custom_lists(config, strict=True)
            current = next((it for it in items if it["name"] == name), None)
            if current is None:
                raise HTTPException(404, "清单不存在：" + name)
            next_name, next_desc = _validate_list_meta(
                body.get("name", current["name"]),
                body.get("desc", current["desc"]),
            )
            next_tools = _validate_list_tools(body["tools"]) if "tools" in body else list(current["tools"])
            if next_name != current["name"]:
                if next_name in _builtin_profile_names():
                    raise HTTPException(409, "不能与内置预设同名：" + next_name)
                if any(it["name"] == next_name for it in items):
                    raise HTTPException(409, "清单名称已存在：" + next_name)
            updated = {"name": next_name, "desc": next_desc, "tools": next_tools,
                       "updated": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
            items = [updated if it["name"] == name else it for it in items]
            items.sort(key=lambda x: x["name"])
            _save_custom_lists(config, items)
        return _cookie_response(JSONResponse({"list": updated}), request)

    @app.delete("/api/lists/{name}")
    def api_delete_list(name: str, request: Request, _=Depends(_require_auth)):
        with app.state.lists_lock:
            items = _load_custom_lists(config, strict=True)
            remaining = [it for it in items if it["name"] != name]
            if len(remaining) == len(items):
                raise HTTPException(404, "清单不存在：" + name)
            _save_custom_lists(config, remaining)
        return _cookie_response(JSONResponse({"ok": True}), request)

    def _selection(catalog: dict) -> dict:
        path = config.state_dir / "ui" / "selection.json"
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

    def _merged_params() -> dict[str, str]:
        merged = schema.read_env_file(config.config_dir / "versions.env")
        merged.update(schema.read_env_file(config.config_dir / "user.env"))
        merged.update(schema.read_env_file(config.config_dir / "ui.env"))
        return merged

    @app.get("/api/state")
    def api_state(request: Request, _=Depends(_require_auth)):
        try:
            catalog = _load_catalog(app)
        except HTTPException:
            catalog = {"catalog": [], "profiles": []}
        selection = _selection(catalog)
        merged = _merged_params()
        secrets_present = {k: k in merged for k, spec in schema.PARAM_SPECS.items() if spec["secret"]}
        params = {k: v for k, v in merged.items() if not schema.PARAM_SPECS[k]["secret"]}
        defaults = {k: v for k, v in schema.read_env_file(config.config_dir / "versions.env").items()
                    if not schema.PARAM_SPECS[k]["secret"]}
        defaults.update({k: v for k, v in schema.read_env_file(config.config_dir / "user.env").items()
                         if not schema.PARAM_SPECS[k]["secret"]})
        job = app.state.current_job
        running = bool(getattr(job, "running", True)) if job else False
        current = {"run_id": getattr(job, "run_id", None), "verb": getattr(job, "verb", None),
                   "pick": list(getattr(job, "pick", []) or [])} if job else None
        payload = {
            "selection": selection, "params": params, "defaults": defaults,
            "secrets": secrets_present, "profiles": [*catalog.get("profiles", []), *_custom_profile_entries()],
            "running": running, "current": current, "sudo": _sudo_available(),
        }
        return _cookie_response(JSONResponse(payload), request)

    @app.post("/api/versions/latest")
    async def api_latest_versions(request: Request, _=Depends(_require_auth)):
        # 只读查询远端最新版本：合并页面未保存的参数覆盖（包名/npm 源），但不写入 ui.env
        body = await _json_body(request)
        raw_params = body.get("params") or {}
        if not isinstance(raw_params, dict):
            raise HTTPException(400, "params 必须是对象")
        overrides: dict[str, str] = {}
        for k, v in raw_params.items():
            if k not in schema.PARAM_KEYS or not isinstance(v, str):
                raise HTTPException(400, f"非法参数：{k!r}")
            if not schema.PARAM_SPECS[k]["secret"]:
                overrides[k] = v
        merged = _merged_params()
        merged.update(overrides)
        registry = merged.get("NPM_REGISTRY") or "https://registry.npmjs.org"
        if not schema._valid_url(registry):
            raise HTTPException(400, "NPM_REGISTRY 必须是 http/https 地址")

        pairs = []
        for key, pkg_key in _latest_version_targets():
            pairs.append((key, (merged.get(pkg_key) or "").strip()))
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
                    return key, {"pkg": pkg, "latest": _fetch_npm_latest(pkg, registry), "error": ""}
                except Exception as exc:
                    return key, {"pkg": pkg, "latest": "", "error": str(exc) or type(exc).__name__}

            with ThreadPoolExecutor(max_workers=max(1, len(pairs))) as pool:
                results_map = dict(pool.map(query, pairs))
            app.state.latest_versions_cache = (cache_key, now + _LATEST_CACHE_SECONDS, results_map)

        items = [{
            "key": key,
            "pkg": results_map[key]["pkg"],
            "current": merged.get(key, ""),
            "latest": results_map[key]["latest"],
            "error": results_map[key]["error"],
        } for key, _ in pairs]
        return JSONResponse({"items": items, "registry": registry})

    def _sudo_available() -> bool:
        if os.name == "nt":
            return False
        if shutil.which("sudo") is None:
            return False
        try:
            return subprocess.run(["sudo", "-n", "true"], capture_output=True, timeout=5).returncode == 0
        except (OSError, subprocess.TimeoutExpired):
            return False

    @app.post("/api/sudo/check")
    async def api_sudo(request: Request, _=Depends(_require_auth)):
        await _json_body(request)
        return JSONResponse({"available": _sudo_available(), "sudo": shutil.which("sudo") is not None,
                             "platform": os.name})

    async def _json_body(request: Request) -> dict:
        raw = await request.body()
        if len(raw) > _MAX_BODY_BYTES:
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

    def _catalog_index():
        data = _load_catalog(app)
        ids: set[str] = set()
        deps: dict[str, list[str]] = {}
        for e in data.get("catalog", []):
            if not isinstance(e, dict) or not isinstance(e.get("id"), str):
                continue
            ids.add(e["id"])
            deps[e["id"]] = [p for p in str(e.get("deps") or "").replace(",", " ").split() if p]
        return ids, deps

    def _validate_request(body: dict):
        verb = body.get("verb", "install")
        if verb not in _RUN_VERBS:
            raise HTTPException(400, f"unsupported verb: {verb!r}")
        try:
            ids, _ = _catalog_index()
            pick = schema.validate_pick(body.get("pick"), ids)
            params = body.get("params") or {}
            reset = body.get("reset_params") or []
            schema.validate_params(params, reset)
        except schema.ValidationError as exc:
            raise HTTPException(400, str(exc))
        return verb, pick, params, reset

    @app.post("/api/plan")
    async def api_plan(request: Request, _=Depends(_require_auth)):
        body = await _json_body(request)
        verb, pick, _params, _reset = _validate_request(body)
        _ids, deps = _catalog_index()
        selected = [schema.normalize_adhoc_id(t)[0] if ":" in t else t for t in pick]
        selected_set = set(selected)
        req_by: dict[str, list[str]] = {}
        for sel in selected:
            for dep in deps.get(sel, []):
                req_by.setdefault(dep, []).append(sel)
        cmd = list(config.engine_cmd or []) + [verb if verb in _PLAN_VERBS else "install",
                                               "--dry-run", "--pick", ",".join(pick), "--yes"]
        try:
            logs, events, rc, timed_out = _capture_process(config, cmd, timeout=_PLAN_TIMEOUT)
        except OSError as exc:
            raise HTTPException(502, f"setup command failed: {exc}")
        if timed_out:
            logs.append(f"[ERROR] 生成计划超时（{_PLAN_TIMEOUT:g}s），进程已终止")
            rc = 1
        items = []
        seen = set()
        for ev in events:
            if ev.get("event") != "item_end":
                continue
            ident = ev.get("id")
            if not isinstance(ident, str) or ident in seen:
                continue
            seen.add(ident)
            items.append({"id": ident, "type": ev.get("type", ""), "selected": ident in selected_set,
                          "required_by": req_by.get(ident, []), "status": ev.get("status", ""),
                          "rc": ev.get("rc", rc)})
        return _cookie_response(JSONResponse({"items": items, "logs": logs, "exit": rc}), request)

    @app.post("/api/run")
    async def api_run(request: Request, _=Depends(_require_auth)):
        body = await _json_body(request)
        verb, pick, params, reset = _validate_request(body)
        if verb == "remove" and body.get("confirm") is not True:
            raise HTTPException(400, "remove requires confirm")
        job = RunJob(app, verb=verb, pick=pick, params=params, reset_params=reset,
                     keep_going=bool(body.get("keep_going")), verify_after=bool(body.get("verify_after")),
                     dry_run=bool(body.get("dry_run")), force=bool(body.get("force")),
                     confirm=body.get("confirm") is True)
        try:
            started = job.start()
        except schema.ValidationError as exc:
            raise HTTPException(400, str(exc))
        except OSError as exc:
            raise HTTPException(500, str(exc))
        if not started:
            raise HTTPException(409, "another run is in progress")
        return _cookie_response(JSONResponse({"run_id": job.run_id}, status_code=202), request)

    @app.get("/api/events")
    def api_events(request: Request, run_id: str | None = None, after: int | None = None,
                   _=Depends(_require_auth)):
        if run_id is not None:
            if not _safe_run_id(run_id):
                raise HTTPException(400, "invalid run id")
            run_dir = config.state_dir / "ui" / "runs" / run_id
            if not run_dir.is_dir():
                raise HTTPException(404, "run not found")
        header_after = request.headers.get("Last-Event-ID")
        raw_after = header_after if header_after is not None else after
        try:
            after_id = int(raw_after) if raw_after is not None else None
        except (TypeError, ValueError):
            after_id = None
        subscriber, backlog = app.state.event_bus.subscribe()

        def frame(item):
            eid, name, data = item
            return f"id: {eid}\nevent: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"

        def gen():
            last_id = 0
            try:
                for item in backlog:
                    if after_id is not None and item[0] <= after_id:
                        continue
                    if run_id is not None and item[2].get("run_id") != run_id:
                        continue
                    yield frame(item)
                    last_id = item[0]
                    if run_id is not None and item[1] == "done":
                        return
                if run_id is not None:
                    meta_path = config.state_dir / "ui" / "runs" / run_id / "meta.json"
                    try:
                        meta = json.loads(meta_path.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError):
                        meta = None
                    if isinstance(meta, dict) and meta.get("finished"):
                        yield f"id: {last_id}\nevent: done\ndata: {json.dumps({'run_id': run_id, 'rc': meta.get('rc'), 'verify_rc': meta.get('verify_rc')})}\n\n"
                        return
                while True:
                    try:
                        item = subscriber.get(timeout=15)
                    except queue.Empty:
                        yield ": heartbeat\n\n"
                        continue
                    if run_id is not None and item[2].get("run_id") != run_id:
                        continue
                    yield frame(item)
                    if run_id is not None and item[1] == "done":
                        return
            finally:
                app.state.event_bus.unsubscribe(subscriber)

        return StreamingResponse(gen(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "Connection": "close"})

    @app.head("/api/events")
    def api_events_head(_=Depends(_require_auth)):
        raise HTTPException(405, "HEAD is not supported")

    @app.get("/api/history")
    def api_history_list(request: Request, _=Depends(_require_auth)):
        runs_dir = config.state_dir / "ui" / "runs"
        try:
            candidates = sorted(runs_dir.iterdir())
        except OSError:
            candidates = []
        runs = []
        for rd in candidates:
            if not rd.is_dir() or not _safe_run_id(rd.name):
                continue
            try:
                meta = json.loads((rd / "meta.json").read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if not isinstance(meta, dict):
                continue
            pick = meta.get("pick") if isinstance(meta.get("pick"), list) else []
            runs.append({"run_id": meta.get("run_id") or rd.name, "verb": meta.get("verb", ""),
                         "started": meta.get("started", ""), "finished": meta.get("finished", ""),
                         "rc": meta.get("rc"), "ok": meta.get("ok", 0),
                         "skipped": meta.get("skipped", 0), "failed": meta.get("failed", 0),
                         "pick": [p for p in pick if isinstance(p, str)][:50]})
        runs.sort(key=lambda x: str(x.get("started") or ""), reverse=True)
        return JSONResponse(runs)

    @app.get("/api/history/{run_id}")
    def api_history(run_id: str, request: Request, _=Depends(_require_auth)):
        if not _safe_run_id(run_id):
            raise HTTPException(400, "invalid run id")
        rd = config.state_dir / "ui" / "runs" / run_id
        try:
            meta = json.loads((rd / "meta.json").read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raise HTTPException(404, "run not found")
        events = []
        try:
            lines = (rd / "events.jsonl").read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
        for line in lines:
            line = line.strip()
            if line:
                try:
                    ev = json.loads(line)
                    if isinstance(ev, dict):
                        events.append(ev)
                except json.JSONDecodeError:
                    pass
        try:
            raw = (rd / "run.log").read_bytes()
            log = raw[-_HISTORY_LOG_LIMIT:].decode("utf-8", errors="replace")
        except OSError:
            log = ""
        return JSONResponse({"run_id": run_id, "meta": meta, "events": events, "log": log})

    @app.get("/api/installed")
    def api_installed(request: Request, _=Depends(_require_auth)):
        catalog = _load_catalog(app)
        entries = []
        try:
            text = (config.state_dir / "manifest.conf").read_text(encoding="utf-8", errors="replace")
        except OSError:
            text = ""
        by_id: dict[str, dict] = {}
        for line in text.splitlines():
            parts = line.split("|")
            if len(parts) < 4 or not parts[0]:
                continue
            tool, action, artifact = parts[0], parts[1], parts[2]
            ts = "|".join(parts[3:])
            e = by_id.setdefault(tool, {"id": tool, "action": "", "artifacts": [], "ts": ""})
            e["action"] = action
            e["ts"] = ts
            if artifact and artifact != "-" and artifact not in e["artifacts"]:
                e["artifacts"].append(artifact)
        tools = []
        for item in catalog.get("catalog", []):
            if not isinstance(item, dict) or not item.get("id"):
                continue
            tools.append({"id": item["id"], "desc": str(item.get("desc") or ""),
                          "type": str(item.get("type") or ""), "backend": str(item.get("backend") or ""),
                          "packages": item.get("packages") or "", "action": str(item.get("action") or ""),
                          "artifacts": item.get("artifacts") or [], "sudo": bool(item.get("sudo"))})
        return JSONResponse({"entries": list(by_id.values()), "catalog_tools": tools})

    @app.get("/api/status")
    def api_status(pick: str = "", request: Request = None, _=Depends(_require_auth)):
        tokens = [p.strip() for p in pick.split(",") if p.strip()]
        try:
            ids, _ = _catalog_index()
            pick_tokens = schema.validate_pick(tokens, ids)
        except schema.ValidationError as exc:
            raise HTTPException(400, str(exc))
        cmd = list(config.engine_cmd or []) + ["verify", "--pick", ",".join(pick_tokens), "--keep-going", "--yes"]
        if not app.state.run_lock.acquire(blocking=False):
            raise HTTPException(409, "已有任务在运行，无法检查状态")
        try:
            try:
                logs, events, rc, timed_out = _capture_process(config, cmd, timeout=120)
            except OSError as exc:
                raise HTTPException(502, f"setup command failed: {exc}")
            if timed_out:
                raise HTTPException(504, "verify timed out after 120s")
            items = [{"id": ev.get("id"), "phase": ev.get("phase", "verify"),
                      "status": ev.get("status", ""), "rc": ev.get("rc", rc)}
                     for ev in events if ev.get("event") == "item_end" and isinstance(ev.get("id"), str)]
            return JSONResponse({"items": items, "logs": logs, "exit": rc})
        finally:
            app.state.run_lock.release()

    return app


def main(argv: list[str] | None = None) -> None:
    here = Path(__file__).resolve()
    root = Paths().root
    parser = argparse.ArgumentParser(prog="os-config-ui")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--root", type=Path, default=root)
    parser.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    args = parser.parse_args(argv)
    if args.host not in ("127.0.0.1", "localhost"):
        print("只允许监听本机地址（127.0.0.1 或 localhost）", file=sys.stderr)
        raise SystemExit(2)
    token = os.environ.get("OS_CONFIG_UI_TOKEN", "")
    url = ""
    if not token:
        token = secrets.token_urlsafe(32)
        url = f"http://{args.host}:{args.port}/?token={token}"
        print(url, flush=True)
    cfg = AppConfig(root=args.root, host=args.host, port=args.port, token=token)
    app = create_app(cfg)
    if url and not args.no_open:
        try:
            import webbrowser
            webbrowser.open(url)
        except Exception:
            pass
    import uvicorn
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
