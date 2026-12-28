"""动作公共辅助。"""

from __future__ import annotations

import os
import shlex
from pathlib import Path


def home(rt) -> Path:
    return rt.platform.home


def env_bool(rt, key: str, default: bool) -> bool:
    val = rt.env.get(key, "")
    if val == "":
        return default
    return val == "true"


def env_str(rt, key: str, default: str = "") -> str:
    return rt.env.get(key, "") or default


def git_config_get(rt, key: str) -> str:
    res = rt.run(["git", "config", "--global", "--get", key], capture=True)
    return res.stdout.strip() if res.returncode == 0 else ""


def git_global_config_path(rt) -> Path:
    primary = home(rt) / ".gitconfig"
    xdg = Path(rt.env.get("XDG_CONFIG_HOME") or (home(rt) / ".config")) / "git" / "config"
    if not primary.exists() and xdg.is_file():
        return xdg
    return primary


def chmod_quiet(path: Path, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def write_text_atomic(path: Path, text: str, mode: int | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp.{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    if mode is not None:
        chmod_quiet(tmp, mode)
    os.replace(tmp, path)


def managed_block(text: str, begin: str, end: str) -> str:
    lines = text.splitlines()
    out: list[str] = []
    inside = False
    for line in lines:
        if not inside:
            if begin in line:
                inside = True
                out.append(line)
        else:
            out.append(line)
            if end in line:
                break
    return "\n".join(out)


def strip_block(text: str, begin: str, end: str) -> str:
    lines = text.splitlines()
    out: list[str] = []
    inside = False
    for line in lines:
        if begin in line:
            inside = True
            continue
        if inside:
            if end in line:
                inside = False
            continue
        out.append(line)
    result = "\n".join(out)
    if text.endswith("\n") and result and not result.endswith("\n"):
        result += "\n"
    return result


def sh_quote(value: str) -> str:
    return shlex.quote(value)
