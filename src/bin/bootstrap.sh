#!/usr/bin/env bash
# bootstrap.sh —— 从 src/deployments/*.json 校验并生成 var/db/os-config.db
# git clone 后执行一次；setup.sh/ui.sh 也会自动检测并重建过期数据库。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"

PY=""
for c in python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sqlite3' >/dev/null 2>&1; then
    PY="$c"; break
  fi
done
if [[ -z "$PY" ]] && command -v py >/dev/null 2>&1 && py -3 -c 'import sqlite3' >/dev/null 2>&1; then
  PY="py -3"
fi
if [[ -z "$PY" ]]; then
  printf '错误: 需要 Python 3（含 sqlite3）来生成部署数据库\n' >&2
  exit 1
fi

# shellcheck disable=SC2086
exec $PY "$ROOT/src/db/build.py" \
  --source-dir "$ROOT/src/deployments" \
  --db "$ROOT/var/db/os-config.db" "$@"
