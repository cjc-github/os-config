# os-config

声明式的开发环境初始化与部署工具：用 **JSON 部署清单** 声明工具与配方，用 **Python 单体应用** 提供 CLI 与本机 Web UI。

```text
src/os_config/deployments/*.json
        │  Pydantic 校验 + SQLAlchemy 建库
        ▼
var/db/os-config.db (SQLite)
        │
        ├── CLI：os-config / src/bin/setup.sh（Click）
        ├── 引擎：install / update / remove / verify / status / export / doctor
        ├── 动作：git / proxy / ssh / mirrors / syslog / nosuspend / nodejs
        └── Web UI：FastAPI + 原生前端
```

## 快速开始

要求 Python 3.10+。

```bash
python3 -m pip install -e .                         # 安装包与依赖（Click/Pydantic/SQLAlchemy/FastAPI）
./src/bin/bootstrap.sh                              # 校验 src/os_config/deployments/*.json 并生成 SQLite
./src/bin/setup.sh --list                            # 查看工具目录与部署清单
./src/bin/setup.sh --dry-run                         # 默认 profile=default，只打印计划
./src/bin/setup.sh install --profile minimal         # 真正安装
```

安装后也可以直接使用 console script：

```bash
os-config --list
os-config install --profile dev
os-config-ui --port 8765
```

`src/bin/setup.sh` / `setup.ps1` / `bootstrap.sh` / `ui.sh` 是兼容入口，内部都转发到 Python 包 `os_config`；Windows 与 Linux 共用同一份 Python 引擎和平台适配器。

打开本机 Web UI：

```bash
./src/bin/ui.sh                       # 启动并自动打开浏览器
./src/bin/ui.sh --no-open --port 8765 # 只打印地址
```

## 项目架构

```text
pyproject.toml
src/
  os_config/
    cli.py             Click 命令行入口（七动词 + bootstrap）
    models.py          Pydantic 数据契约（ToolSpec / DeploymentSpec）
    paths.py           包资源与 var/ 运行目录
    env.py             env 文件读取、合并、变量展开
    db/
      models.py        SQLAlchemy 2.0 ORM 表结构
      repository.py    JSON 校验 → SQLite 原子构建与查询
      build.py         db build 命令行
    engine/
      runtime.py       配置、平台、日志、状态、回滚、代理辅助的统一上下文
      orchestrator.py  七动词编排器、dry-run、--fix、--keep-going、回滚
      backends.py      apt / npm / snap / winget / builtin 适配器
      graph.py         依赖闭包/拓扑/循环检测
      state.py         manifest.conf、state/actions/、并发锁
      rollback.py      文件备份/恢复/临时文件清理
      events.py        JSONL 事件流
      logging.py       终端 + 文件日志（脱敏）
      export.py        export 动词
      doctor.py        doctor 环境体检
    actions/           git/proxy/ssh/mirrors/syslog/nosuspend/nodejs
    platforms/         linux.py / windows.py 平台差异
    web/
      app.py           FastAPI API + SSE + RunJob 编排
      schema.py        参数白名单、pick/path 校验
      static/          index.html / app.js / style.css
    deployments/       唯一数据源：catalog.json + 部署清单 JSON
    config/            versions.env / user.env.example（本地 user.env/ui.env 被 gitignore）
  demos/               独立网页 Demo
tests/                 pytest + Node 测试
docs/                  设计与功能文档
src/bin/               兼容启动脚本
var/                   运行态（SQLite、日志、state，gitignore）
```

## 数据层

`src/os_config/deployments/` 是唯一事实来源：

- `catalog.json`：104 个工具/动作条目（字段：`type/backend/packages/version/commands/track/deps/desc/group/action/artifacts/sudo/platforms/win_*`）
- `minimal.json` / `default.json` / `dev.json` / `ai.json`：内置部署清单（`name/desc/extends/tools/params`）

Pydantic 在构建时严格校验 schema、id、字段类型、backend/track/action、deps 引用与 Windows 字段完整性；SQLAlchemy 将结果原子写入 `var/db/os-config.db`。JSON 变更后再次运行 CLI/UI/`bootstrap` 会自动检测并重建，失败不会破坏旧库。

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

配置文件位于 `src/os_config/config/`：`versions.env` 放版本默认值，`user.env` 放本机参数（从 `user.env.example` 复制），Web UI 修改的参数写入 `ui.env`；后者优先级更高且不会提交到 git。

## 动作与平台

- 配置动作是 Python 模块（`src/os_config/actions/`），统一实现 `apply/remove/verify/status`，包括 git、proxy、ssh、mirrors、syslog、nosuspend、nodejs。
- 平台差异集中在 `src/os_config/platforms/`：Linux 用 `.bashrc`/apt/gsettings，Windows 用 PowerShell profile/winget/fnm；动作通过 `Runtime` 的 `platform` 与命令适配层执行。
- 状态层写 `var/state/manifest.conf`（`tool|action|artifact|timestamp`）、动作持久记录 `var/state/actions/<name>/`、写操作使用 `var/state/.lock` 独占锁；失败自动回滚本次改动的文件。

## Web UI

`src/bin/ui.sh` 启动 FastAPI 服务，仅监听 `127.0.0.1`，使用一次性 token（`/?token=...`）与 HttpOnly cookie 鉴权。

界面要点：

- 工具清单按中文分组折叠（默认展开含已选工具的分组），支持「全部 / 已选 / 已安装」筛选、中文组名搜索与组内三态全选；内联包收纳在折叠面板中。
- 「清单」下拉框分组展示内置预设（只读）与「我的清单」，切换即可载入对应工具勾选；点右侧「管理清单」可打开管理弹窗，把当前勾选保存为新清单（支持内联包）、应用某份清单、改名称/说明、用当前勾选覆盖工具或删除（二次点击确认）。自定义清单保存在配置目录 `custom-lists.json`（默认 `src/os_config/config/custom-lists.json`，已加入 `.gitignore`），不影响内置预设与 `ui.env`。
- 卸载统一走顶栏「卸载」动词与主选择（切换后执行按钮变为红色危险样式），在确认弹窗中列出产物；状态/校验统一走顶栏动词下拉，sudo 徽标可点击重新检测。
- 大模型 CLI 的版本参数支持「最新版本 / 指定版本」分段切换：选最新版本时按 `latest` 跟随最新（升级已装版本请用「更新」动词或强制重装），选指定版本时锁定到具体版本号。选中这些工具时参数面板右上角提供「获取最新版本」按钮，通过 `POST /api/versions/latest` 并发查询 npm 源最新版本（只读查询不写 `ui.env`，跟随页面上的包名与 npm 源参数），并在各参数下方显示最新版本号、支持一键填入指定最新版本。
- 历史记录按本地日期分组、组内时间倒序，显示成败徽标、统计与包摘要；回看历史时结果页顶部有提示条与「退出回看」按钮；日志支持关键字过滤（复制/下载跟随过滤结果）。

HTTP 接口：

- `GET /api/catalog`、`/api/state`、`/api/installed`、`/api/status`
- `POST /api/plan`、`/api/run`、`/api/sudo/check`、`POST /api/versions/latest`
- `GET /api/lists`、`POST /api/lists`、`PUT /api/lists/{name}`、`DELETE /api/lists/{name}`（自定义清单存于 `custom-lists.json`）
- `GET /api/events`（SSE 实时日志/事件）、`/api/history`
- 静态页面与原生前端无构建步骤；运行记录在 `var/state/ui/runs/<run_id>/`。

## 开发与测试

```bash
python3 -m pip install -e ".[dev]"
python3 -m pytest -q                                      # 模型/数据层/引擎/动作/CLI/Web
node --test tests/test_app_js.js tests/test_demos.js      # 前端与 Demo 数据
python3 -m compileall -q src/os_config
```

CI（`.github/workflows/ci.yml`）：Ubuntu 跑完整 pytest + Node 测试 + 静态检查；Windows 跑数据层/CLI 基础用例与 PowerShell 兼容入口。
