#!/usr/bin/env python3
"""构建/校验部署 SQLite 数据库。"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from ..paths import Paths
from .repository import DbError, build_database, ensure_database, load_sources


def main(argv: list[str] | None = None) -> int:
    paths = Paths()
    parser = argparse.ArgumentParser(description="os-config deployment DB builder")
    parser.add_argument("--source-dir", type=Path, default=paths.deployments_dir)
    parser.add_argument("--db", type=Path, default=paths.db_file)
    parser.add_argument("--ensure", action="store_true")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args(argv)
    try:
        if args.check:
            tools, deployments = load_sources(args.source_dir)
            if not args.quiet:
                print(f"ok: {len(tools)} tools, {len(deployments)} deployments")
            return 0
        if args.ensure:
            result = ensure_database(args.source_dir, args.db)
            if not args.quiet:
                print(("up-to-date: " if not result.rebuilt else "rebuilt: ") + str(args.db))
            return 0
        result = build_database(args.source_dir, args.db)
        if not args.quiet:
            print(f"built: {result.db_file} ({result.tools} tools, {result.deployments} deployments)")
        return 0
    except (DbError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
