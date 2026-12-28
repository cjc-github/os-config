"""运行任务编排、子进程执行与计划捕获服务。"""

from __future__ import annotations

import json
import os
import re
import secrets
import signal
import subprocess
import tempfile
import threading
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI

from backend.config import schema
from backend.config.security import _ANSI_RE, redact
from backend.config.settings import AppConfig, RUN_VERBS as _RUN_VERBS
from backend.services.catalog import env_for, load_catalog

_LOG_ITEM_RE = re.compile(r"^\[(?:INFO|OK|WARN|ERROR|DEBUG)\]\s+\[([A-Za-z0-9][A-Za-z0-9_-]*)\]")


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


def _capture_process(config: AppConfig, cmd: list[str], timeout: float | None = None):
    with tempfile.TemporaryDirectory(prefix="os-config-capture-") as tmp:
        events_path = Path(tmp) / "events.jsonl"
        env = env_for(config)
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
        logs = [redact(_ANSI_RE.sub("", line)) for line in (out or "").splitlines()]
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
        data = load_catalog(self.app)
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
        env = env_for(self.config)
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
        line = redact(line)
        try:
            with self._log_path.open("a", encoding="utf-8") as fh:
                fh.write(line + "\n")
        except OSError:
            pass
        match = _LOG_ITEM_RE.match(line)
        if match:
            self._current_item = match.group(1)
        self.app.state.event_bus.publish("log", {"run_id": self.run_id, "line": line, "id": self._current_item})
