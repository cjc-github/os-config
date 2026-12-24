"""Linux 平台适配。"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from .base import Platform


class LinuxPlatform(Platform):
    name = "linux"
    is_linux = True

    @property
    def shell_profile(self) -> Path:
        return self.home / ".bashrc"

    def wait_for_apt_lock(self, timeout: float = 60.0) -> bool:
        locks = [
            "/var/lib/dpkg/lock-frontend",
            "/var/lib/dpkg/lock",
            "/var/lib/apt/lists/lock",
            "/var/cache/apt/archives/lock",
        ]
        if not any(Path(p).exists() for p in locks):
            return True
        import time
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            busy = False
            if self.command_exists("fuser"):
                for lock in locks:
                    if Path(lock).exists() and subprocess.run(
                        ["fuser", lock], capture_output=True, env=self.env
                    ).returncode == 0:
                        busy = True
                        break
            if not busy:
                return True
            time.sleep(2)
        return False

    def privacy_supports_x11(self) -> bool:
        return bool(self.env.get("DISPLAY"))

    def gnome_session(self) -> bool:
        return "GNOME" in self.env.get("XDG_CURRENT_DESKTOP", "") and bool(self.env.get("DBUS_SESSION_BUS_ADDRESS"))
