# os-config 功能清单

## 数据层

- JSON 唯一事实来源：`backend/os_config/deployments/catalog.json` + 内置部署清单 JSON
- Pydantic 严格校验：schema/id/字段类型/backend/track/action/deps/Windows 字段/重复键
- SQLAlchemy 2.0 + SQLite 原子建库：`backend/data/os-config.db`，按源内容哈希自动重建
- 变量展开：`$VAR` / `${VAR}` / `${VAR:-默认值}`；desc/group/artifacts 不加载期展开
- 部署清单继承 `extends`、`@分组`、`backend:包` 内联注册与去重

## 引擎

- 七动词：`install` / `update` / `remove` / `verify` / `status` / `export` / `doctor`
- 依赖闭包拓扑排序、remove 逆序、依赖方提示
- 幂等执行、dry-run、`--fix` 修复后复验、`--keep-going`
- 文件备份/回滚、manifest 快照、并发写锁、JSONL 事件流
- 脱敏日志、固定间隔重试、apt 锁等待、sudo 检测

## 后端与动作

- 后端：apt / npm / snap / winget / builtin
- 配置动作：git、proxy、ssh、mirrors、syslog、nosuspend、nodejs
- 平台适配：Linux（bash/apt/GNOME/X11）、Windows（PowerShell/winget/fnm）
- export：扫描本机已装状态导出 deployment JSON；doctor：只读环境体检

## CLI 与兼容入口

- `os-config` / `os-config-ui` console scripts
- 兼容脚本：`scripts/setup.sh`、`setup.ps1`、`bootstrap.sh/.ps1`、`ui.sh/.ps1`
- 选项：`--profile`、`--pick`、`--all`、`--list --json`、`--dry-run`、`--force`、`--fix`、`--keep-going`、`--no-sudo`、`--yes`、`--output`、`--debug`

## Web UI

- FastAPI，仅监听本机回环地址，一次性 token + HttpOnly cookie
- 工具/参数展示与编辑、计划预览、任务执行、SSE 实时日志、历史回放
- 写入 `ui.env`（0600，备份在 `backend/data/state/ui/env-backups`）
