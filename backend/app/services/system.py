"""本机系统状态辅助：sudo 可用性与已安装清单解析。"""

from __future__ import annotations

import os
import shutil
import subprocess


def sudo_available() -> bool:
    if os.name == "nt":
        return False
    if shutil.which("sudo") is None:
        return False
    try:
        return subprocess.run(["sudo", "-n", "true"], capture_output=True, timeout=5).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def installed_summary(state_dir, catalog: dict) -> dict:
    try:
        text = (state_dir / "manifest.conf").read_text(encoding="utf-8", errors="replace")
    except OSError:
        text = ""
    by_id: dict[str, dict] = {}
    for line in text.splitlines():
        parts = line.split("|")
        if len(parts) < 4 or not parts[0]:
            continue
        tool, action, artifact = parts[0], parts[1], parts[2]
        ts = "|".join(parts[3:])
        e = by_id.setdefault(tool, {"id": tool, "action": "", "artifacts": [], "ts": ""})
        e["action"] = action
        e["ts"] = ts
        if artifact and artifact != "-" and artifact not in e["artifacts"]:
            e["artifacts"].append(artifact)
    tools = []
    for item in catalog.get("catalog", []):
        if not isinstance(item, dict) or not item.get("id"):
            continue
        tools.append({"id": item["id"], "desc": str(item.get("desc") or ""),
                      "type": str(item.get("type") or ""), "backend": str(item.get("backend") or ""),
                      "packages": item.get("packages") or "", "action": str(item.get("action") or ""),
                      "artifacts": item.get("artifacts") or [], "sudo": bool(item.get("sudo"))})
    return {"entries": list(by_id.values()), "catalog_tools": tools}
