# os-config 项目设计

## 1. 目标与边界

`os-config` 是一个声明式开发环境初始化与部署工具：

- 用 `backend/os_config/deployments/*.json` 描述工具目录与部署清单（唯一事实来源）。
- 通过 Pydantic 严格校验，SQLAlchemy 生成 SQLite 读模型 `backend/data/os-config.db`。
- 用 Python 单体引擎执行七动词：`install` / `update` / `remove` / `verify` / `status` / `export` / `doctor`。
- 通过 Click 提供 CLI，通过 FastAPI 提供只监听本机的 Web UI。
- 平台差异集中在 `platforms/` 与动作实现中，Linux 与 Windows 共用同一套编排逻辑。

## 2. 目录结构

```text
backend/
  app.py                  FastAPI 应用工厂与 uvicorn 入口
  api/                    Web HTTP 路由
  services/               Web 业务编排（runner / SSE / 清单 / 版本 / 系统）
  config/                 Web 配置、鉴权与参数校验
  os_config/              引擎与 CLI 包（import os_config）
    cli.py                Click CLI
    models.py             Pydantic 数据模型
    paths.py / env.py     路径与 env 配置加载
    db/
      models.py           SQLAlchemy ORM
      repository.py       校验、原子建库、查询
      build.py            python -m os_config.db.build
    engine/
      runtime.py          运行时上下文（配置/平台/日志/状态/回滚/代理）
      orchestrator.py     编排器
      graph.py / state.py / rollback.py / events.py / logging.py
      backends.py         apt/npm/snap/winget/builtin
      export.py / doctor.py
    actions/              git/proxy/ssh/mirrors/syslog/nosuspend/nodejs
    platforms/            linux.py / windows.py
    web/                  兼容薄层（转发到 backend.*）
    deployments/          部署 JSON
    config/               versions.env / user.env.example
  tests/                  全部 Python pytest 测试
frontend/
  src/                    Vue 3 + TypeScript 前端源码
  demos/                  独立网页 Demo
  tests/                  Node Demo 测试
scripts/                  start.* 一键启动与 setup / bootstrap / ui 兼容入口脚本
backend/data/             运行态数据（SQLite 与 state，gitignore）
backend/logs/             运行日志（gitignore）
```

## 3. 数据层：JSON → SQLite

- 源文件：`catalog.json`（`kind=catalog`）与 `*.json` 部署清单（`kind=deployment`），顶层均含 `schema_version=1`。
- 校验：`ToolSpec` / `DeploymentSpec` 使用 Pydantic `extra="forbid"`，校验控制字符、id、action、backend、platforms、win_* 一致性、track=pin 版本；`validate_dataset` 校验重复 id/名称与依赖引用。
- 存储：SQLAlchemy 2.0 ORM 表 `meta`、`tools`、`tool_deps`、`tool_artifacts`、`deployments`、`deployment_tools`；先写临时 SQLite 再 `os.replace` 原子替换。
- 同步：`meta.source_hash` 记录部署 JSON 内容哈希，`ensure_database` 在源变更/库缺失/版本不符时重建；失败保留旧库。
- 变量展开：数据库保存原始模板，`Runtime` 加载时按 `versions.env → user.env → ui.env → 进程环境` 展开；`desc/group/artifacts/win_artifacts` 不做加载期展开。

## 4. 执行层

`Orchestrator.run(verb, selected)`：

1. 根据依赖闭包做拓扑排序（`graph.build_graph`），`remove` 逆序并提示依赖方。
2. 写动词（含 `verify --fix`，非 dry-run）获取 `backend/data/state/.lock` 并创建 manifest 快照。
3. 逐项执行：平台门 → `--no-sudo` 门 → dry-run 短路 → package 后端或 config 动作 → 记录 state。
4. 失败默认中止并回滚本次文件改动与 manifest；`--keep-going` 保留成功项继续执行。
5. 过程事件写入 JSONL（`OS_CONFIG_EVENTS`），供 Web UI 实时展示。

后端适配器：`apt` / `npm` / `snap` / `winget` / `builtin`；配置动作模块统一接口 `apply/remove/verify/status`。

## 5. 状态与回滚

- manifest：`backend/data/state/manifest.conf`，行格式 `tool|action|artifact|timestamp`。
- 动作私有状态：`backend/data/state/actions/<name>/`（如 git 代理原值、mirrors 源备份、nodejs npmrc 原值）。
- 回滚：`RollbackManager` 在写受管文件前备份；失败时恢复原文件/删除新建文件并清理临时文件。
- 并发：`StateManager` 用原子 mkdir 锁目录，残留锁按 pid 探测后清理，只释放自己持有的锁。

## 6. 平台与动作

- `platforms/linux.py`：`.bashrc`、apt 锁等待、`ip`/`hostname`/`ping`。
- `platforms/windows.py`：PowerShell profile、Windows 命令适配。
- 动作：`git`（身份/代理原值还原）、`proxy`（托管块读写/禁用清理）、`ssh`（密钥生成与权限）、`mirrors`（APT 源备份/还原）、`syslog`（journald/oslogs/bat）、`nosuspend`（GNOME/X11）、`nodejs`（nvm/fnm 与 npmrc 还原）。

## 7. Web UI

`backend.app.main` 是 FastAPI 应用（`os_config.web.app` 为转发兼容层）：

- 鉴权：query/header/cookie token，`secrets.compare_digest`；根路径带 token 时写入 HttpOnly+SameSite=Strict cookie。
- 目录与状态直接读取 Python 数据层；计划/运行通过子进程调用同一 CLI（`OS_CONFIG_EVENTS` 采集事件）。
- `EventBus` 保存事件环形缓冲并向 SSE 订阅者广播；`RunJob` 负责锁、写入 `ui.env`、执行 `install` 后的 `verify` 阶段与持久化 `meta.json/run.log/events.jsonl`。
- 端点：`/api/catalog`、`/api/state`、`/api/installed`、`/api/status`、`/api/plan`、`/api/run`、`/api/events`、`/api/history`、`/api/sudo/check`。

## 8. 扩展

- 加工具：编辑 `backend/os_config/deployments/catalog.json` 的 tools，运行 `./scripts/bootstrap.sh`。
- 加部署清单：在 `deployments/` 新增 `kind=deployment` 的 JSON。
- 加配置动作：在 `backend/os_config/actions/` 实现 `apply/remove/verify/status`，在 `actions/__init__.py` 注册，并新增 catalog config 条目。
- 加后端：在 `engine/backends.py` 实现 `_<backend>_<verb>` 并加入 `SUPPORTED`，同步 `models.py` 白名单。
