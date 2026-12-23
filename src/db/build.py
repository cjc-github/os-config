#!/usr/bin/env python3
"""加载 src/deployments/*.json 并生成 SQLite 数据库。"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import core


def _default_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _force_utf8_stdio() -> None:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass


def main(argv: list[str] | None = None) -> int:
    _force_utf8_stdio()
    root = _default_root()
    parser = argparse.ArgumentParser(description="os-config deployment DB builder")
    parser.add_argument("--source-dir", type=Path, default=root / "src" / "deployments")
    parser.add_argument("--db", type=Path, default=root / "var" / "db" / "os-config.db")
    parser.add_argument("--ensure", action="store_true",
                        help="only rebuild when missing or source JSON changed")
    parser.add_argument("--check", action="store_true",
                        help="validate JSON only, do not write DB")
    parser.add_argument("--quiet", action="store_true")
    parser.add_argument("--catalog-only", action="store_true",
                        help="validate/build catalog only (ignore deployment files)")
    args = parser.parse_args(argv)

    try:
        if args.check:
            tools, deployments = core.load_sources(args.source_dir)
            if not args.quiet:
                print(f"ok: {len(tools)} tools, {len(deployments)} deployments")
            return 0
        if args.ensure and not args.catalog_only:
            rebuilt = core.ensure_db(args.source_dir, args.db)
            if not rebuilt:
                if not args.quiet:
                    print(f"up-to-date: {args.db}")
                return 0
            if not args.quiet:
                print(f"rebuilt: {args.db}")
            return 0
        result = core.build_db(args.source_dir, args.db, catalog_only=args.catalog_only)
        if not args.quiet:
            print(f"built: {result['db']} ({result['tools']} tools, {result['deployments']} deployments)")
        return 0
    except core.DbError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except (OSError, sqlite3.Error) as exc:  # noqa: F821
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
