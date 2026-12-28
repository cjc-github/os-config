#!/usr/bin/env bash
# ui.sh —— 兼容入口：启动 FastAPI 本机 Web UI
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
export PYTHONPATH="$ROOT/backend:$ROOT${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m os_config.web.app "$@"
