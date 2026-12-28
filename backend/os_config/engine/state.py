"""清单（manifest）、动作状态目录与并发锁。"""

from __future__ import annotations

import os
import shutil
import tempfile
import time
from pathlib import Path


class StateError(RuntimeError):
    pass


class StateManager:
    def __init__(self, state_dir: Path):
        self.state_dir = Path(state_dir)
        self.manifest_file = self.state_dir / "manifest.conf"
        self.lock_dir = self.state_dir / ".lock"
        self.run_backup = self.state_dir / ".manifest.run.bak"
        self._snapshot_owner = False
        self._lock_held = False

    def init(self) -> None:
        self.state_dir.mkdir(parents=True, exist_ok=True)
        os.chmod(self.state_dir, 0o700)
        if not self.manifest_file.exists():
            self.manifest_file.touch(mode=0o600)
        os.chmod(self.manifest_file, 0o600)

    def snapshot(self) -> None:
        self.init()
        if self.run_backup.exists():
            self._snapshot_owner = True
            return
        if self.manifest_file.exists():
            shutil.copy2(self.manifest_file, self.run_backup)
            os.chmod(self.run_backup, 0o600)
        else:
            self.run_backup.touch()
        self._snapshot_owner = True

    def restore_snapshot(self) -> None:
        if not self._snapshot_owner or not self.run_backup.exists():
            return
        shutil.copy2(self.run_backup, self.manifest_file)
        self.run_backup.unlink(missing_ok=True)

    def discard_snapshot(self) -> None:
        if self._snapshot_owner:
            self.run_backup.unlink(missing_ok=True)

    def action_dir(self, name: str) -> Path:
        d = self.state_dir / "actions" / name
        d.mkdir(parents=True, exist_ok=True)
        os.chmod(d, 0o700)
        return d

    def _read_lines(self) -> list[str]:
        self.init()
        return self.manifest_file.read_text(encoding="utf-8").splitlines()

    def record(self, tool: str, action: str, artifacts: list[str] | None = None) -> None:
        self.init()
        self.forget(tool)
        ts = time.strftime("%Y-%m-%dT%H:%M:%S")
        lines = self._read_lines()
        if not artifacts:
            lines.append(f"{tool}|{action}|-|{ts}")
        else:
            for artifact in artifacts:
                lines.append(f"{tool}|{action}|{artifact}|{ts}")
        self.manifest_file.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        os.chmod(self.manifest_file, 0o600)

    def forget(self, tool: str) -> None:
        if not self.manifest_file.exists():
            return
        lines = [ln for ln in self._read_lines() if not ln.startswith(f"{tool}|")]
        self.manifest_file.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
        os.chmod(self.manifest_file, 0o600)

    def has(self, tool: str) -> bool:
        if not self.manifest_file.exists():
            return False
        return any(ln.startswith(f"{tool}|") for ln in self._read_lines())

    def artifacts(self, tool: str) -> list[str]:
        if not self.manifest_file.exists():
            return []
        out = []
        for ln in self._read_lines():
            parts = ln.split("|")
            if len(parts) >= 3 and parts[0] == tool and parts[2] != "-":
                out.append(parts[2])
        return out

    def entries(self) -> list[dict]:
        if not self.manifest_file.exists():
            return []
        entries: dict[str, dict] = {}
        for ln in self._read_lines():
            parts = ln.split("|")
            if len(parts) < 4:
                continue
            tool, action, artifact = parts[0], parts[1], parts[2]
            ts = "|".join(parts[3:])
            if not tool:
                continue
            e = entries.setdefault(tool, {"id": tool, "action": "", "artifacts": [], "ts": ""})
            e["action"] = action
            e["ts"] = ts
            if artifact and artifact != "-" and artifact not in e["artifacts"]:
                e["artifacts"].append(artifact)
        return list(entries.values())

    # -- lock ---------------------------------------------------------------
    def _pid_alive(self, pid: int) -> bool:
        if pid <= 0:
            return False
        if pid == os.getpid():
            return True
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False

    def acquire_lock(self) -> None:
        self.init()
        for _ in range(2):
            try:
                self.lock_dir.mkdir(mode=0o700)
                (self.lock_dir / "pid").write_text(str(os.getpid()), encoding="ascii")
                self._lock_held = True
                return
            except FileExistsError:
                try:
                    raw = (self.lock_dir / "pid").read_text(encoding="utf-8").strip()
                    pid = int(raw)
                except (OSError, ValueError):
                    pid = -1
                if pid > 0 and not self._pid_alive(pid):
                    shutil.rmtree(self.lock_dir, ignore_errors=True)
                    continue
                who = f"pid {pid}" if pid > 0 else "状态未知"
                raise StateError(
                    f"另一个 os-config 正在写入（{who}），已中止；"
                    f"若确认没有其他运行，删除 {self.lock_dir} 后重试"
                ) from None
        raise StateError(f"无法获取写锁：{self.lock_dir}")

    def locked(self) -> bool:
        try:
            return self.lock_dir.is_dir() and (self.lock_dir / "pid").read_text().strip() == str(os.getpid())
        except OSError:
            return False

    def release_lock(self) -> None:
        if self.locked():
            shutil.rmtree(self.lock_dir, ignore_errors=True)
        self._lock_held = False
