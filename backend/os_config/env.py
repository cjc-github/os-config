"""shell 风格 env 文件读取、合并与变量展开。"""

from __future__ import annotations

import os
import re
from pathlib import Path

_QUOTED_RE = re.compile(r"^'((?:[^']|'\\'')*)'(?:\s+#.*)?\s*$", re.S)
_VAR_RE = re.compile(r"\$(?:\{(?P<braced>[A-Za-z_][A-Za-z0-9_]*)(?::-(?P<default>[^}]*))?\}|(?P<plain>[A-Za-z_][A-Za-z0-9_]*))")


def read_env_file(path: Path, allowed: set[str] | None = None) -> dict[str, str]:
    path = Path(path)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return {}
    result: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if allowed is not None and key not in allowed:
            continue
        if value == "":
            result[key] = ""
            continue
        quoted = _QUOTED_RE.fullmatch(value)
        if quoted is None:
            value = re.split(r"\s+#", value, maxsplit=1)[0].strip()
        else:
            value = quoted.group(1).replace("'\\''", "'")
        result[key] = value
    return result


def shell_quote(value: str) -> str:
    return "'" + value.replace("'", "'\\''") + "'"


def load_config_env(config_dir: Path, base: dict[str, str] | None = None) -> dict[str, str]:
    env = dict(os.environ if base is None else base)
    for name in ("versions.env", "user.env", "ui.env"):
        env.update(read_env_file(Path(config_dir) / name))
    return env


def expand_vars(raw: str, env: dict[str, str]) -> str:
    def repl(match: re.Match) -> str:
        name = match.group("braced") or match.group("plain")
        value = env.get(name, "")
        if value == "" and match.group("default") is not None:
            value = match.group("default")
        return value

    return _VAR_RE.sub(repl, raw)
