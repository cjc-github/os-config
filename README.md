# os-config

声明式的开发环境初始化与部署工具：用 **JSON 部署清单** 声明工具与配方，采用前后端分离架构（`backend/` FastAPI + `frontend/` Vue 3），共用同一套 Python 引擎与 CLI。

```text
backend/os_config/deployments/*.json
        │  Pydantic 校验 + SQLAlchemy 建库
        ▼
backend/data/os-config.db (SQLite)
        │
        ├── CLI：os-config / scripts/setup.sh（Click）
        ├── 引擎：install / update / remove / verify / status / export / doctor
        ├── 动作：git / proxy / ssh / mirrors / syslog / nosuspend / nodejs
        └── Web：backend/（FastAPI + SSE） ◄── HTTP / SSE ── frontend/（Vue 3 + Vite + Pinia）
```

## 快速开始

要求 Python 3.10+；Web 前端开发与构建要求 Node.js 20.19+（或 22.12+）。

```bash
cd backend && python3 -m pip install -e ".[dev]"   # 在 backend/ 下安装包与依赖（pyproject.toml 位于 backend/）
cd ..                                               # 回到仓库根目录执行兼容脚本
./scripts/bootstrap.sh                              # 校验 backend/os_config/deployments/*.json 并生成 SQLite
./scripts/setup.sh --list                            # 查看工具目录与部署清单
./scripts/setup.sh --dry-run                         # 默认 profile=default，只打印计划
./scripts/setup.sh install --profile minimal         # 真正安装
```

安装后也可以直接使用 console script：

```bash
os-config --list
os-config install --profile dev
```

`scripts/setup.sh` / `setup.ps1` / `bootstrap.sh` / `ui.sh` 是兼容入口，内部都转发到 Python 包 `os_config`；Windows 与 Linux 共用同一份 Python 引擎和平台适配器。

启动本机 Web UI（首次使用前端前需先在 `frontend/` 下执行 `npm ci`）：

```bash
./scripts/start.sh                          # 开发模式：后端(8765) + Vite 开发服务器(5173，/api 代理到后端)
./scripts/start.sh --mode prod              # 生产模式：先 npm run build，再由后端单端口托管 frontend/dist
./scripts/start.sh --mode prod --no-build   # 生产模式跳过构建（要求 frontend/dist 已存在）

# 兼容入口（等价于生产单端口模式，不自动执行前端构建）
./scripts/ui.sh                       # 启动并自动打开浏览器（需已构建 frontend/dist）
./scripts/ui.sh --no-open --port 8765 # 只打印地址
os-config-ui --port 8765              # pip 安装后的 console script 入口
```

所有启动方式都会打印带一次性 `?token=...` 的访问地址，首次打开后通过 HttpOnly Cookie 鉴权（与端口无关，因此 Vite 跨端口代理 `/api` 与 SSE 无需额外处理）。

## 项目架构

参考前后端分离工程布局，顶层拆分为 `backend/`、`frontend/`、`scripts/`：

```text
backend/                 Python 后端（Web 服务 + 引擎/CLI + 打包配置 + 全部 Python 测试）
  pyproject.toml         Python 打包与依赖配置（在 backend/ 下执行 pip install -e . / pytest）
  app.py                 create_app 工厂、SPA/静态产物托管、token Cookie 下发、uvicorn 入口
  api/                   HTTP 路由层（catalog / lists / versions / system / runs，统一 /api + 鉴权）
  services/              业务编排层（运行任务 runner、SSE 事件总线、清单、版本、系统状态）
  config/                Web 配置（settings / security 鉴权 / schema 参数校验）
  os_config/             引擎与 CLI 包（源码目录调整，import os_config 包名不变）
    cli.py               Click 命令行入口（七动词 + bootstrap）
    models.py            Pydantic 数据契约（ToolSpec / DeploymentSpec）
    paths.py / env.py    路径解析与 env 文件加载/合并/变量展开
    db/                  SQLAlchemy 2.0 ORM、JSON 校验 → SQLite 原子构建与查询
    engine/              七动词编排、backends、graph、state、rollback、events、logging、export、doctor
    actions/             git/proxy/ssh/mirrors/syslog/nosuspend/nodejs
    platforms/           linux.py / windows.py 平台差异
    web/                 兼容薄层（转发到 backend.app 与 backend.config.schema）
    deployments/         唯一数据源：catalog.json + 部署清单 JSON
    config/              versions.env / user.env.example（本地 user.env/ui.env/custom-lists.json 被 gitignore）
  tests/                 全部 Python pytest 用例（引擎 / 数据层 / 动作 / CLI / Web API）
frontend/                Web 前端工程（Vue 3 + TypeScript + Vite + Pinia）
  src/
    api/                 fetch 封装（同源 Cookie、X-UI-Token、URL token 清理）
    stores/              Pinia 状态（catalog / run / ui / toast）
    components/          组件（TopBar / ToolListPanel / ParamsPanel / RunPanel / 弹窗等）
    utils/               日志缓冲（LogBuffer）与格式化纯函数
    styles/              全局样式
    types.ts             与后端 API 对齐的 TS 类型
  demos/                 独立网页 Demo
  tests/                 Node 测试（test_demos.cjs）
  vite.config.ts         Vite 配置（/api 开发代理由 VITE_DEV_PROXY_TARGET 指定）
scripts/
  start.py               跨平台启动器（--mode dev|prod，管理子进程组与清理）
  start.sh / start.ps1   Linux/macOS 与 Windows 启动包装脚本
  setup.sh / .ps1 等     兼容入口脚本（setup / bootstrap / ui）
docs/                    设计与功能文档
backend/data/            运行态数据（SQLite 与 state，gitignore）
backend/logs/            运行日志（gitignore）
```

## 数据层

`backend/os_config/deployments/` 是唯一事实来源：

- `catalog.json`：104 个工具/动作条目（字段：`type/backend/packages/version/commands/track/deps/desc/group/action/artifacts/sudo/platforms/win_*`）
- `minimal.json` / `default.json` / `dev.json` / `ai.json`：内置部署清单（`name/desc/extends/tools/params`）

Pydantic 在构建时严格校验 schema、id、字段类型、backend/track/action、deps 引用与 Windows 字段完整性；SQLAlchemy 将结果原子写入 `backend/data/os-config.db`。JSON 变更后再次运行 CLI/UI/`bootstrap` 会自动检测并重建，失败不会破坏旧库。

```json
{
  "schema_version": 1,
  "kind": "deployment",
  "name": "default",
  "desc": "默认环境",
  "extends": "minimal",
  "tools": ["@archive", "proxy", "nodejs", "@ai"]
}
```

## 动词与参数

| 动词 | 语义 |
|---|---|
| `install` | 安装/应用（依赖闭包、幂等） |
| `update` | 更新/重跑 |
| `remove` | 逆序卸载/还原配置 |
| `verify` | 校验；`--fix` 未通过时 apply 后复验 |
| `status` | 查看状态 |
| `export` | 扫描本机已装状态导出 deployment JSON |
| `doctor` | 只读环境体检 |

常用选项：`--profile <名>`、`--pick a,b,@组,apt:jq`、`--all`、`--list [--json]`、`--dry-run`、`--force`、`--fix`、`--keep-going`、`--no-sudo`、`--yes`、`--output <路径>`、`--debug`。

配置文件位于 `backend/os_config/config/`：`versions.env` 放版本默认值，`user.env` 放本机参数（从 `user.env.example` 复制），Web UI 修改的参数写入 `ui.env`；后者优先级更高且不会提交到 git。

## 动作与平台

- 配置动作是 Python 模块（`backend/os_config/actions/`），统一实现 `apply/remove/verify/status`，包括 git、proxy、ssh、mirrors、syslog、nosuspend、nodejs。
- 平台差异集中在 `backend/os_config/platforms/`：Linux 用 `.bashrc`/apt/gsettings，Windows 用 PowerShell profile/winget/fnm；动作通过 `Runtime` 的 `platform` 与命令适配层执行。
- 状态层写 `backend/data/state/manifest.conf`（`tool|action|artifact|timestamp`）、动作持久记录 `backend/data/state/actions/<name>/`、写操作使用 `backend/data/state/.lock` 独占锁；失败自动回滚本次改动的文件。

## Web UI

`backend/` 提供 FastAPI 服务，仅监听 `127.0.0.1`，使用一次性 token（`/?token=...`）与 HttpOnly cookie 鉴权；开发模式下 Vite 将 `/api` 请求代理到后端端口。

界面要点：

- 工具清单按中文分组折叠（默认展开含已选工具的分组），支持「全部 / 已选 / 已安装」筛选、中文组名搜索与组内三态全选；内联包收纳在折叠面板中。
- 「清单」下拉框分组展示内置预设（只读）与「我的清单」，切换即可载入对应工具勾选；点右侧「管理清单」可打开管理弹窗，把当前勾选保存为新清单（支持内联包）、应用某份清单、改名称/说明、用当前勾选覆盖工具或删除（二次点击确认）。自定义清单保存在配置目录 `custom-lists.json`（默认 `backend/os_config/config/custom-lists.json`，已加入 `.gitignore`），不影响内置预设与 `ui.env`。
- 卸载统一走顶栏「卸载」动词与主选择（切换后执行按钮变为红色危险样式），在确认弹窗中列出产物；状态/校验统一走顶栏动词下拉，sudo 徽标可点击重新检测。
- 大模型 CLI 的版本参数支持「最新版本 / 指定版本」分段切换：选最新版本时按 `latest` 跟随最新（升级已装版本请用「更新」动词或强制重装），选指定版本时锁定到具体版本号。选中这些工具时参数面板右上角提供「获取最新版本」按钮，通过 `POST /api/versions/latest` 并发查询 npm 源最新版本（只读查询不写 `ui.env`，跟随页面上的包名与 npm 源参数），并在各参数下方显示最新版本号、支持一键填入指定最新版本。
- 历史记录按本地日期分组、组内时间倒序，显示成败徽标、统计与包摘要；回看历史时结果页顶部有提示条与「退出回看」按钮；日志支持关键字过滤（复制/下载跟随过滤结果）。

HTTP 接口：

- `GET /api/health`（轻量健康检查，供启动探针使用）、`GET /api/catalog`、`/api/state`、`/api/installed`、`/api/status`
- `POST /api/plan`、`/api/run`、`/api/sudo/check`、`POST /api/versions/latest`
- `GET /api/lists`、`POST /api/lists`、`PUT /api/lists/{name}`、`DELETE /api/lists/{name}`（自定义清单存于 `custom-lists.json`）
- `GET /api/events`（SSE 实时日志/事件）、`/api/history`
- 前端构建产物输出到 `frontend/dist/`（被 gitignore），生产模式由后端托管；运行记录在 `backend/data/state/ui/runs/<run_id>/`。

## 开发与测试

```bash
(cd backend && python3 -m pip install -e ".[dev]" && python3 -m pytest -q)   # 模型/数据层/引擎/动作/CLI/后端 API
node --test frontend/tests/test_demos.cjs                                    # Demo 数据测试
python3 -m compileall -q backend scripts

cd frontend
npm ci
npm run dev                                               # 单独启动 Vite（默认代理 http://127.0.0.1:8765）
npm run typecheck                                         # vue-tsc 类型检查
npm test                                                  # Vitest 组件与工具函数单测
npm run build                                             # vue-tsc + vite build 产出 dist/
```

`npm run dev` 默认把 `/api` 代理到 `http://127.0.0.1:8765`，可通过环境变量 `VITE_DEV_PROXY_TARGET` 修改目标后端地址。

CI（`.github/workflows/ci.yml`）：Ubuntu 跑完整 pytest + 前端 `npm ci` / typecheck / Vitest / build + Node Demo 测试与静态检查；Windows 跑数据层/CLI 基础用例与 PowerShell 兼容入口。
