#!/usr/bin/env bash
# 根目录快捷入口：转发到 scripts/start.sh（参考 playbox 项目布局）。
# 用法: ./start.sh [--mode dev|prod] [--backend-port 8765] [--frontend-port 5173] [--no-open]
exec "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/scripts/start.sh" "$@"
