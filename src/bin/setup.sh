#!/usr/bin/env bash
# setup.sh —— 兼容入口：转发到 Python 包 os_config
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
export PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m os_config "$@"
