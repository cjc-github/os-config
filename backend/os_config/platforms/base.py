"""跨平台适配器基类。"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path


class Platform:
    name = "base"
    is_windows = False
    is_linux = False

    def __init__(self, env: dict[str, str] | None = None):
        self.env = dict(os.environ if env is None else env)
        self.home = Path(self.env.get("HOME") or self.env.get("USERPROFILE") or Path.home())

    def command_exists(self, name: str) -> bool:
        return shutil.which(name, path=self.env.get("PATH")) is not None

    @property
    def shell_profile(self) -> Path:
        return self.home / ".bashrc"

    def is_root(self) -> bool:
        return hasattr(os, "geteuid") and os.geteuid() == 0

    def sudo_available(self) -> bool:
        if self.is_root():
            return True
        if not self.command_exists("sudo"):
            return False
        return subprocess.run(
            ["sudo", "-n", "true"],
            capture_output=True,
            env=self.env,
        ).returncode == 0

    def require_sudo(self) -> bool:
        if self.is_root() or self.sudo_available():
            return True
        if os.isatty(0):
            return subprocess.run(["sudo", "-v"], env=self.env).returncode == 0
        return False

    def wait_for_apt_lock(self, timeout: float = 60.0) -> bool:
        return True

    def ping_host(self, host: str, timeout: int = 2) -> bool:
        if not self.command_exists("ping"):
            return True
        return subprocess.run(
            ["ping", "-c", "1", "-W", str(timeout), host],
            capture_output=True,
            env=self.env,
        ).returncode == 0

    def detect_ipv4(self) -> str:
        if self.command_exists("ip"):
            p = subprocess.run(["ip", "-4", "route", "get", "1.1.1.1"], capture_output=True, text=True, env=self.env)
            if p.returncode == 0:
                parts = p.stdout.split()
                if "src" in parts:
                    return parts[parts.index("src") + 1]
        if self.command_exists("hostname"):
            p = subprocess.run(["hostname", "-I"], capture_output=True, text=True, env=self.env)
            if p.returncode == 0 and p.stdout.strip():
                return p.stdout.split()[0]
        return ""
