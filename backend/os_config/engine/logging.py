"""终端 + 文件日志（带脱敏）。"""

from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

_REDACT_PATTERNS = (
    (re.compile(r"((?:sk-|token|password|passphrase|api[_-]?key|secret)=)[^\s]+", re.I), r"\1****"),
    (re.compile(r"(^|[^A-Za-z0-9_-])(sk-[A-Za-z0-9_-]{8,})"), r"\1sk-****"),
    (re.compile(r"(^|[^A-Za-z0-9_-])(gh[pousr]_[A-Za-z0-9]{16,}|github_pat_[A-Za-z0-9_]{16,})"), r"\1****"),
    (re.compile(r"(Authorization:\s*Bearer\s+)[^\s]+", re.I), r"\1****"),
    (re.compile(r"(https?://)[^/@\s]+:[^/@\s]+@"), r"\1****:****@"),
)


def redact(text: str) -> str:
    for pattern, repl in _REDACT_PATTERNS:
        text = pattern.sub(repl, text)
    return text


class Logger:
    def __init__(self, log_file: Path | None = None, debug: bool = False):
        self.log_file = Path(log_file) if log_file else None
        self.debug_enabled = debug
        if self.log_file:
            try:
                self.log_file.parent.mkdir(parents=True, exist_ok=True)
                self.log_file.touch(mode=0o600, exist_ok=True)
            except OSError:
                self.log_file = None

    def _emit(self, level: str, message: str) -> None:
        line = f"[{level}] {message}"
        print(line, flush=True)
        if self.log_file:
            try:
                ts = datetime.now().strftime("%H:%M:%S")
                with self.log_file.open("a", encoding="utf-8") as fh:
                    fh.write(redact(f"[{ts}] {line}") + "\n")
            except OSError:
                pass

    def info(self, msg: str) -> None: self._emit("INFO", msg)
    def ok(self, msg: str) -> None: self._emit("OK", msg)
    def warn(self, msg: str) -> None: self._emit("WARN", msg)
    def error(self, msg: str) -> None: self._emit("ERROR", msg)
    def command(self, msg: str) -> None: self._emit("INFO", f"  $ {msg}")
    def section(self, title: str) -> None: self._emit("INFO", f"=== {title} ===")
    def debug(self, msg: str) -> None:
        if self.debug_enabled:
            self._emit("DEBUG", msg)
