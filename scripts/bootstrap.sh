#!/usr/bin/env bash
# bootstrap.sh —— 兼容入口：从 JSON 生成 SQLite
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PYTHONPATH="$ROOT/backend:$ROOT${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m os_config.db.build "$@"
