#!/usr/bin/env python3
"""从 SQLite（或单个 deployment JSON）导出给引擎使用的数据。"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core


TOOL_FIELDS = [
    "id", "type", "backend", "packages", "version", "commands", "track",
    "deps", "desc", "group", "action", "artifacts", "sudo", "platforms",
    "win_backend", "win_packages", "win_commands", "win_version",
    "win_artifacts", "win_deps", "win_action",
]
DEPLOYMENT_FIELDS = ["name", "desc", "extends", "tools"]


def _print_bash(fields: list[str], row: dict) -> None:
    vals = []
    for f in fields:
        v = row.get(f, "")
        if f == "sudo":
            v = "1" if v else "0"
        vals.append(str(v))
    sys.stdout.write("\x1f".join(vals) + "\n")


def _force_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdio()
    parser = argparse.ArgumentParser(description="os-config deployment DB query")
    parser.add_argument("--db", type=Path)
    parser.add_argument("--table", choices=["tools", "deployments"])
    parser.add_argument("--profile-file", type=Path)
    parser.add_argument("--format", choices=["bash", "json"], default="json")
    args = parser.parse_args(argv)

    try:
        if args.profile_file is not None:
            dep = core.parse_profile_file(args.profile_file)
            row = {
                "name": dep["name"],
                "desc": dep["desc"],
                "extends": dep["extends"],
                "tools": ", ".join(dep["tools"]),
            }
            if args.format == "bash":
                _print_bash(DEPLOYMENT_FIELDS, row)
            else:
                print(json.dumps(row, ensure_ascii=False))
            return 0
        if args.db is None or args.table is None:
            parser.error("--db and --table are required unless --profile-file is given")
        if args.table == "tools":
            rows = core.read_tools(args.db)
            fields = TOOL_FIELDS
        else:
            rows = core.read_deployments(args.db)
            fields = DEPLOYMENT_FIELDS
        if args.format == "bash":
            for row in rows:
                _print_bash(fields, row)
        else:
            out = [{f: row.get(f, "") for f in fields} for row in rows]
            print(json.dumps(out, ensure_ascii=False))
        return 0
    except (core.DbError, OSError, sqlite3.Error) as exc:  # noqa: F821
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
