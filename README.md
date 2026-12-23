# os-config

声明式的开发环境初始化脚本：用**清单（profile）**选择要装什么，用**五动词**驱动软件与配置的完整生命周期，并提供 `export` / `doctor` 辅助动词（共七动词）。

```text
选择清单  →  依赖闭包  →  install / update / remove / verify / status
```

> 当前实现的引擎：**Ubuntu 22.04 / 24.04**（amd64 与 arm64 自动区分镜像源）
> 与 **Windows 10/11**（PowerShell 5.1+，`src/bin/setup.ps1`）。
> 两个引擎与 Web UI 共用同一份 `src/deployments/*.json` 部署数据（生成 `var/db/os-config.db`），平台差异只体现在后端与动作实现里。

## 快速开始

```bash
cp src/config/user.env.example src/config/user.env   # 可选：本机参数
./src/bin/bootstrap.sh                               # 加载 src/deployments/*.json → var/db/os-config.db
./src/bin/setup.sh --list                            # 看 catalog 工具与可用 profile
./src/bin/setup.sh --dry-run                         # 默认 profile=default，只打印计划
./src/bin/setup.sh install --profile minimal         # 真正安装
```

> 需要 Python 3.10+（含标准库 `sqlite3`）：CLI 数据层、Web UI 与 JSON 校验/建库共用。

定向执行：

```bash
./src/bin/setup.sh install --pick git,ssh,proxy      # 临时指定，不用 profile
./src/bin/setup.sh install --pick @archive,apt:jq    # 支持 @分组 与 后端:包 内联
./src/bin/setup.sh verify  --profile dev
./src/bin/setup.sh remove  --pick apt:jq
./src/bin/setup.sh status  --pick nodejs,claude
./src/tests/run.sh                               # 回归测试
```

## 三个概念

### 1. deployments JSON + SQLite —— 声明“有什么、怎么部署”

`src/deployments/` 是唯一事实来源：

- `catalog.json`：工具目录（工具 id、安装后端/动作、依赖、平台差异字段等）
- `minimal.json` / `default.json` / `dev.json` / `ai.json`：内置部署清单（profile）

`src/db/build.py` 会严格校验这些 JSON，再用 Python 标准库 `sqlite3` 原子生成 `var/db/os-config.db`。`git clone` 后执行 `./src/bin/bootstrap.sh`；未执行时 `setup.sh` / `ui.sh` 也会检测数据库缺失或 JSON 变更并自动重建。

```json
{
  "schema_version": 1,
  "kind": "catalog",
  "tools": {
    "cmake": {
      "type": "package",
      "backend": "apt",
      "packages": "cmake",
      "commands": "cmake",
      "group": "development",
      "desc": "CMake 构建工具"
    },
    "git": {
      "type": "config",
      "action": "git",
      "deps": ["git-cli"],
      "artifacts": ["~/.gitconfig"],
      "group": "config",
      "desc": "配置 git 身份与代理"
    }
  }
}
```

- `type=package`：交给后端适配器（`apt` / `npm` / `snap`，Windows 侧 `winget` / `builtin` / `npm`）。
- `type=config`：交给配置动作脚本（`action=<名字>` → `src/engine/actions/<名字>.sh`），并用 `artifacts` 声明它写出的文件，供 `status` 与 `remove` 使用。
- 字段值支持 `$VAR`、`${VAR}`、`${VAR:-默认值}` 展开（`desc` / `group` 是文案，不展开），例如 `packages: "${CLAUDE_CODE_PKG:-@anthropic-ai/claude-code}"`。
- JSON 校验在构建数据库时完成：非法 schema / id、未知字段、重复工具或部署名、非法 backend/track、缺失的 packages/action、指向不存在工具的 `deps`、Windows 平台字段缺失，都会直接报错并保留旧数据库不做半成品写入。

### 2. deployment —— 声明“要什么”

每份 `src/deployments/<name>.json` 是一份部署清单，可以继承：

```json
{
  "schema_version": 1,
  "kind": "deployment",
  "name": "default",
  "desc": "默认环境：最小集 + 归档/传输 + 代理 + Node + AI CLI + 日志",
  "extends": "minimal",
  "tools": ["@archive", "@transfer", "proxy", "nodejs", "@ai", "syslog", "nosuspend"]
}
```

- `tools` 支持三种写法：工具 id、`@分组`、`后端:包`（内联注册，无需改 catalog）。内联 id 的规则（包名转小写、非法字符换 `-`、去掉首尾 `-`）在 CLI、引擎与 Web UI 三处保持一致。
- `extends` 会先并入父清单的全部工具，再追加自己的（按顺序去重）。
- 内置四份清单：`minimal` → `default` → `dev` 逐层扩展，`ai` 单独一套。
- `export` 导出的 `src/deployments/exported.json` 也是同样的 deployment JSON 格式。

### 3. 七动词 —— 声明“做什么”

| 动词 | 语义 | 顺序 | 读写 |
|---|---|---|---|
| `install` | 安装/应用（已装即跳过，幂等） | 依赖闭包，依赖优先 | 写 |
| `update` | 更新到目标版本（配置类等价 install） | 依赖优先 | 写 |
| `remove` | 卸载/还原配置 | **逆序**，被依赖者先删 | 写 |
| `verify` | 校验，不修改；`--fix` 时未通过会自动 apply 后复验 | 依赖优先 | 读（`--fix` 为写） |
| `status` | 展示当前状态 | 依赖优先 | 读 |
| `export` | 扫描本机已装包与已应用配置，导出为 profile | 不需要选择 | 读 |
| `doctor` | 环境体检（sudo/磁盘/apt 锁/网络/清单一致性） | 不需要选择 | 读 |

`type=config` 的动作按约定实现 `action_<名字>_apply|remove|verify|status` 四个动词（status 只读，输出一行摘要；缺失时才回退为通用状态输出）。

写动词会取 `var/state/.lock` 独占锁，避免两个运行互相踩清单快照；残留锁（持有者已退出）会被自动清理。

## 命令行参数

| 参数 | 说明 |
|---|---|
| `--profile <名>` | 使用 `src/deployments/` 中的部署清单 |
| `--pick <a,b,@组,apt:jq>` | 临时指定选择 |
| `--all` | 选择 catalog 中全部工具 |
| `--list` | 列出 catalog 工具与部署清单，然后退出 |
| `--json` | 与 `--list` 连用，输出 JSON（供 Web UI 读取） |
| `--dry-run` | 只打印计划，不写盘 |
| `--force` | 忽略幂等判断，强制重做 |
| `--fix` | 与 `verify` 连用：校验未通过时自动 apply 修复后复验 |
| `--keep-going` | 单项失败不中断，跑完再汇总 |
| `--no-sudo` | 跳过需要提权的项 |
| `--yes` | 非交互确认（自动回答 y） |
| `--output <路径>` | 与 `export` 连用，指定导出的 profile 路径 |
| `--debug` | 调试日志 |

`--profile`、`--pick`、`--all` **三选一**，同时给出会报错（退出码 2）。不加选择时默认 `--profile default`；`export` 与 `doctor` 不需要选择。`--fix` 只能配 `verify`，`--output` 只能配 `export`，用错组合同样报错退出 2。

## 换机器复刻

```bash
# 旧机器
./src/bin/setup.sh export                        # → src/deployments/exported.json
# 把 src/config/user.env 与 src/deployments/exported.json 拷到新机器（参数按导出 params 核对）

# 新机器
./src/bin/bootstrap.sh                           # 加载 JSON 生成 var/db/os-config.db
./src/bin/setup.sh doctor                        # 先体检，确认 sudo/磁盘/网络都正常
./src/bin/setup.sh install --profile exported    # 按导出清单安装
./src/bin/setup.sh verify --fix --profile exported   # 兜底：校验并自动修复偏差
```

`export` 会扫描 catalog，把实际已安装的 package 与清单里已记录的 config 写成一份 deployment JSON（默认 `src/deployments/exported.json`，已 gitignore）；生效参数写在 JSON 的 `params` 字段里，供新机器核对 `src/config/user.env`。

## 重要默认值

配置写在 `src/config/user.env`（从 `src/config/user.env.example` 复制）；`src/config/versions.env` 放版本与 npm 源默认值。模板里列出的每个键都真的会被引擎读取。

- `MIRROR_APT_URL` / `MIRROR_APT_PORTS_URL`：默认清华 TUNA；amd64 用前者，arm64/riscv64 等用 `-ports`。换源前会把原文件持久备份到 `var/state/actions/mirrors/`，因此 `remove mirrors` 可跨运行还原。
- `MIRROR_SKIP_APT=true`：不改写 APT 源（公司内网等已自备源的环境用）。
- `MIRROR_SKIP_APT_UPDATE=true`：不执行 `apt update`（完全离线环境）。
- `APT_UPGRADE=true`：换源并 `apt update` 之后追加一次系统全量 `apt-get upgrade`；跳过 `apt update` 时不执行。
- `PROXY_ENABLED=true`：默认写入 shell 与 Git 代理。`PROXY_HOST` 留空时取当前 IPv4 并把最后一段替换为 `1`，`PROXY_PORT` 留空时用 `7890`。写入前 ping 代理主机，验证阶段用 `curl -x` 真实访问 `PROXY_TEST_URL`（默认 `https://github.com`），超时取 `PROXY_CONNECT_TIMEOUT`（默认 5s）与 `PROXY_MAX_TIME`（默认 15s）。`NO_PROXY` 默认 `localhost,127.0.0.1,::1`。
- `GIT_USER_NAME` / `GIT_USER_EMAIL`：任一为空则跳过对应项并给出 `git config --global` 提示；`verify` 阶段会校验这两项是否与期望一致。
- `SSH_KEY_TYPE=ed25519`：默认非交互生成 ed25519 密钥。SSH **服务端**不由本文件控制——`openssh-server` 是 catalog 条目，用 `--pick openssh-server` 或写进 profile 启用（旧配置里的 `SSH_INSTALL_SERVER` 已废弃，加载时会提示）。
- `NODE_VERSION=`：留空时装 `NODE_LTS_MAJOR` 下的最新版本，填写完整版本则精确锁定。`NVM_VERSION` 指定 nvm 自身版本，`NPM_REGISTRY` 指定 npm 源。
- `CLAUDE_CODE_PKG` / `CLAUDE_CODE_VERSION`：Claude Code 的 npm 包名与锁定版本；Codex（`CODEX_*`）、OpenCode（`OPENCODE_*`）、Gemini（`GEMINI_*`）、Qwen（`QWEN_CODE_*`）、Copilot（`COPILOT_*`）、iFlow（`IFLOW_*`）同理。默认值写在 `src/config/versions.env`，要临时换版本可在 Web UI 的对应工具参数里改。
  这些版本键**不能留空**：留空会回落到 `src/config/versions.env` 里的默认锁定版本（catalog 里用 `${XXX_VERSION:-默认}` 兜底）。若彻底留空会让 catalog 加载失败——所有动词一并不可用，所以 Web UI 会直接拒绝保存空版本。
- `JOURNALD_MAX_USE=200M`：journald 持久化上限。

## 安全性与失败处理

- 需要 sudo 时优先 `sudo -n`，交互终端则 `sudo -v`；非交互环境需预先准备凭据，或用 `--no-sudo` 跳过。
- 受管文件改写前 `register_rollback`：原文件存在则备份、不存在则记录为新建；失败时统一回滚，临时文件一并清理。
- 每个配置动作都满足 apply/remove 对称：apply 改了系统设置或用户配置（gsettings、npm config）会先记录原值，remove 按原值还原；apply 建的每个产物 verify 都会检查；没法完全还原时如实报 skipped 而不是成功。
- 每次运行有独立日志，目录/文件权限收紧为 `700/600`，token、密码、Bearer Authorization、URL 凭据在落盘前脱敏。
- apt/dpkg 操作前 `wait_for_apt_lock`；重试由 `with_retry` 统一处理。
- npm 全局安装失败且输出含 `ENOTEMPTY` 时，只清理 `.<package>-*` 隐藏 rename 残留并重试一次，不动正式包目录。
- `--keep-going` 时单项失败不触发回滚、最终仍返回非零；否则首个失败即回滚。
- 写动词（含 `verify --fix`）取 `var/state/.lock` 独占锁：并发运行会直接报错而不是互相覆盖清单；残留锁按 pid 探测后自动清理，只释放自己持有的锁。
- `doctor` 是纯只读体检，不改任何东西；它会把"清单记录的产物已消失"判为需关注并提示用 `verify --fix` 收敛。

## Web UI

`src/bin/ui.sh` 在本机启动一个只监听 `127.0.0.1` 的网页界面：勾选工具、修改参数、预览计划，并查看逐行日志与每项结果。

```bash
./src/bin/ui.sh                       # 启动并自动打开浏览器
./src/bin/ui.sh --no-open --port 8765 # 只打印地址，指定端口
./src/bin/ui.sh --help
```

- 依赖 `python3` >= 3.10（启动时校验版本），只用标准库；`--host` 仅接受 `127.0.0.1` 或 `localhost`。
- 工具清单按 catalog 分组展示，每组标题右侧有「全选 / 全不选」切换按钮，只作用于当前搜索过滤后可见的条目，运行中自动禁用。
- 顶栏「执行动词」下拉框覆盖引擎五个**与选择相关**的动词：安装 / 更新 / 卸载 / 校验 / 状态；选「卸载」会先弹确认框。工具面板里的「卸载所选」仍按已安装清单逐项确认。`export` 与 `doctor` 不需要选择，目前只在命令行提供。
- 「预览计划」按当前动词生成依赖闭包计划；只读动词（校验/状态）没有 dry-run 短路，预览一律改用安装动词生成，不会真的去跑校验。
- 首次启动若需要 sudo，会先执行 `sudo -v` 预授权，之后每 50 秒刷新凭据；授权失败只让需要提权的动作不可用，不影响页面启动。（Windows 没有 sudo 预授权，顶栏不显示该徽标，提权由引擎在需要时走 UAC。）
- 每次启动生成一次性 token，终端打印 `http://127.0.0.1:<port>/?token=...`；未带 token 的请求一律返回 401。
- 页面修改的参数写入 `src/config/ui.env`（权限 0600），优先级高于 `src/config/user.env`，不会覆盖 `user.env`；口令类字段不回显明文。字段旁的“恢复默认”会清除该项覆盖，删除 `src/config/ui.env` 可整体还原。
- 参数面板按所选工具分组，覆盖 `src/config/user.env` 与 `src/config/versions.env` 里所有会被引擎读取的键（镜像源与换源开关、代理与超时、Git 身份、SSH 密钥、journald 限容、Node/nvm/npm、AI CLI 的包名与版本）。
- 运行记录在 `var/state/ui/runs/<run_id>/`（`run.log`、`events.jsonl`、`meta.json`），服务日志在 `var/state/ui/server.log`；这些路径均被 `.gitignore` 忽略。
- 安全边界：只绑定本机回环地址，无远程访问；token 经环境变量传给服务，不出现在进程参数中。

## 目录结构

```text
src/                      项目源码与数据
  bin/                    可执行入口
    setup.sh              唯一入口（七动词）
    setup.ps1             Windows 引擎入口（动词与选择参数同 setup.sh）
    ui.sh                 Web UI 启动器（Linux，本机回环 + 一次性 token）
    ui.ps1                Web UI 启动器（Windows 原生）
    bootstrap.sh          加载部署 JSON → 生成 SQLite（Linux）
    bootstrap.ps1         Windows 对应入口
  db/                     数据层构建与查询
    schema.sql            SQLite 表结构
    core.py               JSON 校验、建库、查询
    build.py              构建/校验命令行入口
    query.py              引擎/UI 数据导出
  engine/                 配置引擎
    lib/*.sh              catalog/deployment/graph/后端/状态/回滚/日志/编排等 Bash 库
    actions/*.sh          配置动作：mirrors/proxy/git/ssh/syslog/nosuspend/nodejs
    lib-win/*.ps1         Windows 引擎库（lib/*.sh 的逐函数移植）
    actions-win/*.ps1     Windows 配置动作：proxy/git/ssh/nodejs
  ui/                     Web UI 服务与静态资源（Python 标准库）
    server.py             HTTP/SSE 服务、运行编排（按平台选 src/bin/setup.sh 或 src/bin/setup.ps1）
    schema.py             参数白名单、adhoc id、路径与文件名校验
    static/               index.html / app.js / style.css
  deployments/            JSON 源数据（唯一事实来源）
    catalog.json          工具目录
    minimal.json / default.json / dev.json / ai.json   内置部署清单
    exported.json         export 生成（gitignore）
  config/                 参数模板与默认版本：user.env.example、versions.env
  demos/                  独立网页 Demo（card-game-demo / yezixi-demo，不依赖引擎）
  tests/                  回归测试：run.sh（Bash）、test_ui_server.py、test_db.py、test_app_js.js、test_demos.js
var/                      运行时数据（gitignore）
  db/os-config.db         JSON 生成的 SQLite 数据库
  logs/                   运行日志
  state/                  清单、每动作持久备份与 .lock
docs/                     设计文档与功能清单：DESIGN.md、FEATURES.md
.github/workflows/ci.yml  CI：ubuntu 全套，windows 跑 Windows 引擎用例
```

deployments/catalog.json 的条目用 `platforms`（如 `["linux","win"]`）标注适用平台，并用 `win_backend` /
`win_packages` / `win_commands` / `win_artifacts` 描述 Windows 侧的差异
（例如 `dnsutils` 在 Linux 上装 `dnsutils` 验 `dig`，在 Windows 上验 `nslookup`）。
未声明 `platforms` 的条目默认 `["linux"]`，Windows 引擎会打印"不适用于当前平台"后跳过。

## 自测

```bash
./src/tests/run.sh            # Bash 回归用例，断言 catalog/profile/graph/state/rollback/后端/引擎/动作/并发锁/export/doctor/Web UI
./src/tests/run.sh graph      # 只跑显示名或用例函数名里含 graph 的用例
python3 -m unittest src/tests/test_ui_server.py src/tests/test_db.py -v   # Web UI + 数据层用例
node --test src/tests/test_app_js.js src/tests/test_demos.js      # 前端与 Demo 数据用例
```

过滤条件匹配不到任何用例时返回非零，不会出现“跑了 0 个用例却显示通过”。

Windows 引擎同样有回归覆盖：`export 产物可被 profile 解析器读回`、
`export 产物不破坏同目录其它部署清单`、`Windows 导出的部署清单可读回`、
`Windows 命令探测不把别名当已安装`、`Windows list --json 的 artifacts 展开`、
`Windows rollback 事件带 restored 列表`、`Windows catalog 缺 win_backend 报错可读`、
`Windows config 动作真的被分派`、`Windows 空口令下 ssh-keygen 可用`、
`Windows 原生调用保留空参数`、`Windows winget 安装真的传参数`、
`Windows winget 索引按表头解析`、`Windows npm ENOTEMPTY 重试`、
`Windows proxy 动作全生命周期`、`Windows git 动作全生命周期`、
`Windows nodejs 动作全生命周期`、`Windows 非交互提权明确报错`。
上述用例在环境里找不到 `powershell`/`pwsh` 时自动记为跳过（仍留一条通过断言，
避免零断言被误判成失败）；winget / npm 两个安装后端用 `global:winget.exe` /
`global:npm` 函数遮蔽外部命令来记录真实入参，不真的装任何软件。
Bash 侧对应新增 `内联条目不被平台门跳过`（--pick backend:pkg 的临时条目曾被
平台门静默跳过，两个引擎同病）。

少数 Bash 用例断言 POSIX 权限位（600/700）、依赖符号链接或需要原生
python3/node，在 Windows 的 Git Bash 上必然失败——那是环境差异而非缺陷，
套件会按平台把它们记为 `skip` 并在总计里单独计数，不会染红。

CI（`.github/workflows/ci.yml`）：ubuntu 跑全套 + Web UI 服务端 + 前端/Demo + 静态语法检查；
windows 跑 Windows 引擎用例。

测试全部在临时目录中进行：`HOME`、`STATE_DIR`、`PATH` 都被重定向，`apt-get`/`snap`/`npm`/`sudo`/`fuser`/`ping`/`ip` 均为 fake，不会改动宿主机 `/etc`。

真实 APT、systemd、网络下载仍建议在干净的 Ubuntu 22.04 / 24.04 虚拟机或容器中做一次集成验证。
