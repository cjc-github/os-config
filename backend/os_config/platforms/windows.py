"""Windows 平台适配。"""

from __future__ import annotations

from pathlib import Path

from .base import Platform


class WindowsPlatform(Platform):
    name = "win"
    is_windows = True

    def __init__(self, env: dict[str, str] | None = None):
        super().__init__(env)
        userprofile = self.env.get("USERPROFILE")
        if userprofile:
            self.home = Path(userprofile)

    @property
    def shell_profile(self) -> Path:
        return self.home / "Documents" / "WindowsPowerShell" / "Microsoft.PowerShell_profile.ps1"

    def is_root(self) -> bool:
        return False

    def require_sudo(self) -> bool:
        return False

    def detect_ipv4(self) -> str:
        return ""

    def ping_host(self, host: str, timeout: int = 2) -> bool:
        return True
