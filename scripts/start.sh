#!/usr/bin/env bash
# os-config 一键启动（Linux/macOS）：转发到跨平台 scripts/start.py。
# 用法: ./scripts/start.sh [--mode dev|prod] [--backend-port 8765] [--frontend-port 5173] [--no-open]
set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$PROJECT_DIR"

if command -v python3 >/dev/null 2>&1; then
    PY="python3"
elif command -v python >/dev/null 2>&1; then
    PY="python"
else
    echo "错误: 未找到 Python，请先安装 Python 3.10+。" >&2
    exit 1
fi

exec "$PY" "$PROJECT_DIR/scripts/start.py" "$@"
