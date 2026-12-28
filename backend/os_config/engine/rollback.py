"""文件备份、回滚与临时文件清理。"""

from __future__ import annotations

import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path


@dataclass
class _Entry:
    path: Path
    backup: Path | None
    sudo: bool


class RollbackManager:
    def __init__(self, work_dir: Path):
        self.work_dir = Path(work_dir)
        self.entries: list[_Entry] = []
        self.tmpfiles: list[Path] = []
        self.performed = False

    def register(self, path: Path | str, sudo: bool = False) -> Path:
        path = Path(path).expanduser()
        if any(e.path == path for e in self.entries):
            return path
        exists = path.exists()
        if sudo and not os.access(path if exists else path.parent, os.W_OK):
            check = subprocess.run(["sudo", "test", "-e", str(path)])
            exists = check.returncode == 0
        backup = None
        if exists:
            self.work_dir.mkdir(parents=True, exist_ok=True)
            backup = self.work_dir / f"rb.{len(self.entries)}.{path.name}"
            if sudo and not os.access(path, os.R_OK):
                subprocess.run(["sudo", "cat", str(path)], check=True, stdout=backup.open("wb"))
            else:
                shutil.copy2(path, backup)
        self.entries.append(_Entry(path=path, backup=backup, sudo=sudo))
        return path

    def add_tmpfile(self, path: Path) -> None:
        self.tmpfiles.append(Path(path))

    def rollback(self) -> None:
        self.performed = True
        for entry in reversed(self.entries):
            try:
                if entry.backup is not None:
                    if entry.sudo and not os.access(entry.path.parent, os.W_OK):
                        subprocess.run(["sudo", "cp", str(entry.backup), str(entry.path)], check=False)
                    else:
                        shutil.copy2(entry.backup, entry.path)
                else:
                    if entry.path.exists():
                        if entry.sudo and not os.access(entry.path.parent, os.W_OK):
                            subprocess.run(["sudo", "rm", "-f", str(entry.path)], check=False)
                        else:
                            entry.path.unlink(missing_ok=True)
            except OSError:
                pass
        self.cleanup_tmpfiles()
        self.entries.clear()

    def cleanup_tmpfiles(self) -> None:
        for f in self.tmpfiles:
            try:
                f.unlink(missing_ok=True)
            except OSError:
                pass
        self.tmpfiles.clear()
