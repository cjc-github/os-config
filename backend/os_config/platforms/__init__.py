"""平台探测。"""

from __future__ import annotations

import os
import sys

from .base import Platform


def current_platform(env: dict[str, str] | None = None) -> Platform:
    if os.name == "nt" or sys.platform.startswith("win"):
        from .windows import WindowsPlatform
        return WindowsPlatform(env)
    from .linux import LinuxPlatform
    return LinuxPlatform(env)


__all__ = ["Platform", "current_platform"]
