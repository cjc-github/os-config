"""引擎运行时：配置、数据库、平台、日志、状态与回滚的统一上下文。"""

from __future__ import annotations

import os
import re
import shlex
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from ..db import (
    CatalogTool,
    DbError,
    ensure_database,
    read_deployments,
    read_tools,
)
from ..env import expand_vars, load_config_env
from ..models import DeploymentSpec
from ..paths import Paths
from ..platforms import Platform, current_platform
from .events import EventEmitter
from .logging import Logger
from .rollback import RollbackManager
from .state import StateError, StateManager


class RuntimeError_(RuntimeError):
    """引擎运行时错误。"""


@dataclass
class RuntimeOptions:
    dry_run: bool = False
    force: bool = False
    no_sudo: bool = False
    assume_yes: bool = False
    keep_going: bool = False
    fix: bool = False
    debug: bool = False


_HOST_RE = re.compile(r"^(?:[A-Za-z0-9._-]+|\[[0-9A-Fa-f:]+\])$")
_IPV4_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$")


class Runtime:
    def __init__(
        self,
        paths: Paths | None = None,
        options: RuntimeOptions | None = None,
        env: dict[str, str] | None = None,
        platform: Platform | None = None,
        ensure_db: bool = True,
        log_file: Path | None = None,
    ):
        self.paths = paths or Paths()
        self.options = options or RuntimeOptions()
        raw_env = dict(os.environ if env is None else env)
        cfg_env = load_config_env(self.paths.config_dir, base={})
        merged = dict(raw_env)
        merged.update(cfg_env)
        merged.update(raw_env)
        self.env = merged
        self.platform = platform or current_platform(self.env)
        self.log_file = log_file
        if log_file is None and not self.options.dry_run:
            self.paths.logs_dir.mkdir(parents=True, exist_ok=True)
            self.log_file = self.paths.logs_dir / f"setup-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}.log"
        self.log = Logger(self.log_file, self.options.debug)
        self.events = EventEmitter(Path(self.env["OS_CONFIG_EVENTS"]) if self.env.get("OS_CONFIG_EVENTS") else None)
        self.state = StateManager(self.paths.state_dir)
        self.rollback = RollbackManager(self.paths.state_dir / "rollback")
        self.tools: dict[str, CatalogTool] = {}
        self.tool_order: list[str] = []
        self.deployments: dict[str, DeploymentSpec] = {}
        self.deployment_order: list[str] = []
        self._adhoc_tried: set[str] = set()
        if ensure_db:
            self.load_data()

    # -- data ---------------------------------------------------------------
    def load_data(self) -> None:
        try:
            ensure_database(self.paths.deployments_dir, self.paths.db_file)
            raw_tools = read_tools(self.paths.db_file)
            deployments = read_deployments(self.paths.db_file)
        except (DbError, OSError) as exc:
            raise RuntimeError_(f"部署 JSON 加载/数据库生成失败：{exc}") from None
        self.tools = {}
        self.tool_order = []
        for tool in raw_tools:
            resolved = self._resolve_tool(tool)
            self.tools[resolved.id] = resolved
            self.tool_order.append(resolved.id)
        self.deployments = {d.name: d for d in deployments}
        self.deployment_order = [d.name for d in deployments]
        self._validate_catalog()

    def _resolve_tool(self, tool: CatalogTool) -> CatalogTool:
        # desc/group/artifacts/win_artifacts 不做变量展开（与旧引擎一致）
        def ex(value: str) -> str:
            return expand_vars(value, self.env)

        updated = {
            "backend": ex(tool.backend),
            "packages": ex(tool.packages),
            "version": ex(tool.version),
            "commands": ex(tool.commands),
            "track": ex(tool.track),
            "action": ex(tool.action),
            "deps": [ex(d) for d in tool.deps],
            "platforms": [ex(p) for p in tool.platforms],
            "win_backend": ex(tool.win_backend),
            "win_packages": ex(tool.win_packages),
            "win_commands": ex(tool.win_commands),
            "win_version": ex(tool.win_version),
            "win_deps": [ex(d) for d in tool.win_deps],
            "win_action": ex(tool.win_action),
        }
        # 版本值写为 latest 表示跟随最新而非锁定具体版本号：归一化为 track=latest，
        # 避免后端把 "latest" 字符串与 --version 输出的实际版本号比较导致状态/校验误判。
        if updated["track"] == "pin" and updated["version"].strip().lower() == "latest":
            updated["track"] = "latest"
            updated["version"] = ""
        return tool.model_copy(update=updated)

    def _validate_catalog(self) -> None:
        for tid in self.tool_order:
            tool = self.tools[tid]
            if tool.track == "pin" and not tool.version:
                raise RuntimeError_(f"catalog [{tid}] track=pin 但缺少 version")
            for dep in tool.deps + tool.win_deps:
                if dep not in self.tools:
                    raise RuntimeError_(f"catalog [{tid}] 依赖未定义的工具：{dep}")

    def register_adhoc(self, backend: str, spec: str) -> str:
        if backend not in ("apt", "npm", "snap", "winget", "builtin"):
            raise RuntimeError_(f"非法后端：{backend}")
        if not spec or spec.startswith("-") or not re.fullmatch(r"[A-Za-z0-9@][A-Za-z0-9._+/@=:~-]*", spec):
            raise RuntimeError_(f"非法的内联工具包名：{spec!r}")
        ident = re.sub(r"[^a-z0-9_-]", "-", spec.lower()).strip("-")
        if not ident:
            raise RuntimeError_(f"无法从内联标识生成工具 id：{spec!r}")
        if ident in self.tools:
            existing = self.tools[ident]
            if existing.type == "package" and existing.backend == backend and existing.packages == spec:
                return ident
            raise RuntimeError_(f"临时工具 {ident} 与已有 catalog 条目冲突")
        cross = backend in ("winget", "builtin", "npm")
        tool = CatalogTool(
            id=ident, type="package", backend=backend, packages=spec, commands="",
            track="latest", deps=[], desc=f"profile 内联：{backend}:{spec}",
            group="adhoc", action="", artifacts=[], sudo=False,
            platforms=["linux", "win"] if cross else ["linux"],
            win_backend=backend if cross else "",
            win_packages=spec if cross else "",
            win_commands="", win_version="", win_artifacts=[], win_deps=[], win_action="",
        )
        self.tools[ident] = tool
        self.tool_order.append(ident)
        return ident

    def find_deployment(self, name: str) -> DeploymentSpec:
        if name not in self.deployments:
            raise RuntimeError_(f"未知 profile：{name}")
        return self.deployments[name]

    def deployment_tokens(self, name: str) -> list[str]:
        chain: list[str] = []
        cur = name
        guard = 0
        while cur:
            if cur not in self.deployments:
                raise RuntimeError_(f"profile {name} 的 extends 指向未知 profile：{cur}")
            chain.insert(0, cur)
            cur = self.deployments[cur].extends
            guard += 1
            if guard > 32:
                raise RuntimeError_(f"profile {name} 的 extends 存在循环")
        seen: set[str] = set()
        out: list[str] = []
        for p in chain:
            for token in self.deployments[p].tools:
                if token not in seen:
                    seen.add(token)
                    out.append(token)
        return out

    def resolve_deployment(self, name: str) -> list[str]:
        tokens = self.deployment_tokens(name)
        return self.resolve_tokens(tokens, name)

    def resolve_tokens(self, tokens: list[str], context: str = "cli") -> list[str]:
        selected: list[str] = []
        seen: set[str] = set()
        def add(ident: str) -> None:
            if ident not in seen:
                seen.add(ident)
                selected.append(ident)
        for token in tokens:
            token = token.strip()
            if not token:
                continue
            if token.startswith("@"):
                group = token[1:]
                matched = [tid for tid in self.tool_order if self.tools[tid].group == group]
                if not matched:
                    raise RuntimeError_(f"profile [{context}] 引用了空分组：{token}")
                for tid in matched:
                    add(tid)
            elif ":" in token:
                backend, spec = token.split(":", 1)
                add(self.register_adhoc(backend, spec))
            else:
                if token not in self.tools:
                    raise RuntimeError_(f"profile [{context}] 引用了未知工具：{token}")
                add(token)
        if not selected:
            raise RuntimeError_(f"profile [{context}] 未选择任何工具")
        return selected

    # -- effective fields ---------------------------------------------------
    def platform_field(self, tool: CatalogTool, field: str):
        if self.platform.is_windows:
            win_field = f"win_{field}"
            if hasattr(tool, win_field):
                val = getattr(tool, win_field)
                if field in ("backend", "packages", "commands", "version", "action"):
                    if val:
                        return val
        return getattr(tool, field)

    def platform_ok(self, tool: CatalogTool) -> bool:
        return self.platform.name in tool.platforms

    def needs_sudo(self, tool: CatalogTool) -> bool:
        if tool.type == "package":
            return self.effective_backend(tool) in ("apt", "snap")
        return tool.sudo

    def effective_backend(self, tool: CatalogTool) -> str:
        return self.platform_field(tool, "backend")

    def effective_packages(self, tool: CatalogTool) -> str:
        return self.platform_field(tool, "packages")

    def effective_commands(self, tool: CatalogTool) -> str:
        return self.platform_field(tool, "commands")

    def effective_version(self, tool: CatalogTool) -> str:
        return self.platform_field(tool, "version")

    def effective_action(self, tool: CatalogTool) -> str:
        return self.platform_field(tool, "action")

    def artifact_paths(self, tool: CatalogTool) -> list[str]:
        raw = tool.win_artifacts if (self.platform.is_windows and tool.win_artifacts) else tool.artifacts
        out: list[str] = []
        for item in raw:
            item = item.replace("${PSPROFILE}", str(self.platform.shell_profile))
            item = expand_vars(item, self.env)
            if item.startswith("~"):
                item = str(self.platform.home) + item[1:]
            out.append(item)
        return out

    def tool_deps(self, tool: CatalogTool) -> list[str]:
        deps = list(tool.deps)
        if self.platform.is_windows:
            for dep in tool.win_deps:
                if dep not in deps:
                    deps.append(dep)
        return [d for d in deps if d in self.tools]

    # -- logging/process ----------------------------------------------------
    def info(self, msg: str) -> None: self.log.info(msg)
    def ok(self, msg: str) -> None: self.log.ok(msg)
    def warn(self, msg: str) -> None: self.log.warn(msg)
    def error(self, msg: str) -> None: self.log.error(msg)
    def debug(self, msg: str) -> None: self.log.debug(msg)

    def run(
        self,
        args: list[str],
        *,
        capture: bool = False,
        sudo: bool = False,
        env_extra: dict[str, str] | None = None,
        input_text: str | None = None,
        timeout: float | None = None,
    ) -> subprocess.CompletedProcess:
        cmd = list(args)
        if sudo and not self.platform.is_root():
            cmd = ["sudo", *cmd]
        env = dict(self.env)
        if env_extra:
            env.update(env_extra)
        self.log.command(shlex.join(cmd))
        try:
            return subprocess.run(
                cmd,
                text=True,
                capture_output=capture,
                input=input_text,
                env=env,
                timeout=timeout,
            )
        except FileNotFoundError:
            return subprocess.CompletedProcess(cmd, 127, "" if capture else None, f"command not found: {cmd[0]}" if capture else None)
        except subprocess.TimeoutExpired as exc:
            return subprocess.CompletedProcess(cmd, 124, exc.stdout or "", exc.stderr or "")

    def run_step(self, desc: str, args: list[str], *, sudo: bool = False,
                 capture: bool = False, env_extra: dict[str, str] | None = None) -> bool:
        self.info(f"  ▸ {desc}")
        res = self.run(args, capture=capture, sudo=sudo, env_extra=env_extra)
        if res.returncode == 0:
            self.ok(f"  ✓ {desc}")
            return True
        self.error(f"  ✗ {desc} (exit={res.returncode})")
        return False

    def retry(self, attempts: int, delay: float, fn) -> bool:
        rc = False
        for i in range(1, attempts + 1):
            self.debug(f"[retry {i}/{attempts}]")
            if fn():
                if i > 1:
                    self.info(f"  第 {i} 次尝试成功")
                return True
            if i < attempts:
                self.warn(f"  第 {i}/{attempts} 次失败，{delay}s 后重试")
                time.sleep(delay)
        self.error(f"重试 {attempts} 次后仍失败")
        return False

    def retry_cmd(self, attempts: int, delay: float, args: list[str], *, sudo: bool = False, env_extra: dict[str, str] | None = None) -> bool:
        def once() -> bool:
            return self.run(args, sudo=sudo, env_extra=env_extra).returncode == 0
        return self.retry(attempts, delay, once)

    def confirm(self, prompt: str) -> bool:
        if self.options.assume_yes:
            return True
        try:
            ans = input(f"{prompt} [y/N] ")
        except EOFError:
            return False
        return ans.strip().lower() in ("y", "yes")

    def require_sudo(self) -> bool:
        if self.options.no_sudo:
            self.warn("--no-sudo：跳过需要提权的操作")
            return False
        if not self.platform.command_exists("sudo") and not self.platform.is_root():
            self.error("系统未安装 sudo")
            return False
        if self.platform.sudo_available():
            return True
        if os.isatty(0) and os.isatty(1):
            self.info("需要 sudo 权限，请按提示输入密码")
            return subprocess.run(["sudo", "-v"], env=self.env).returncode == 0
        self.error("sudo 凭据不可用；非交互运行请预先执行 sudo -v，或用 --no-sudo 跳过特权工具")
        return False

    # -- proxy helpers ------------------------------------------------------
    def resolve_proxy_endpoint(self) -> tuple[str, str, str, str]:
        host = self.env.get("PROXY_HOST", "")
        port = self.env.get("PROXY_PORT", "")
        source_ip = ""
        if not host:
            current = self.platform.detect_ipv4()
            if not current:
                raise RuntimeError_("无法检测当前 IPv4；请显式设置 PROXY_HOST")
            host = current.rsplit(".", 1)[0] + ".1"
            source_ip = current
        if not port:
            port = "7890"
        if not port.isdigit() or not (1 <= int(port) <= 65535):
            raise RuntimeError_(f"PROXY_PORT 必须是 1-65535 的端口号（当前：{port}）")
        if host.startswith("-") or not _HOST_RE.fullmatch(host):
            raise RuntimeError_("PROXY_HOST 必须是主机名、IP，或带方括号的 IPv6 地址")
        return host, port, f"http://{host}:{port}", source_ip

    def ensure_proxy_host_reachable(self, host: str, port: str, source_ip: str = "") -> bool:
        target = host.strip("[]")
        if not self.platform.command_exists("ping"):
            self.error("缺少 ping 命令，无法检查代理主机连通性；请安装 iputils-ping")
            return False
        res = self.run(["ping", "-c", "1", "-W", "2", target], capture=True)
        if res.returncode == 0:
            self.ok(f"代理主机连通性正常：ping {host}")
            return True
        self.error(f"代理主机 {host} ping 不通，请检查网络/防火墙/ICMP 或端口 {port} 是否放行")
        if source_ip:
            self.error(f"预期路由源地址为 {source_ip}")
        return False

    def ensure_proxy_curl_connectivity(self, proxy_url: str, test_url: str = "", connect_timeout: str = "", max_time: str = "") -> bool:
        test_url = test_url or self.env.get("PROXY_TEST_URL") or "https://github.com"
        connect_timeout = connect_timeout or self.env.get("PROXY_CONNECT_TIMEOUT") or "5"
        max_time = max_time or self.env.get("PROXY_MAX_TIME") or "15"
        if not self.platform.command_exists("curl"):
            self.error("缺少 curl 命令，无法执行代理真实访问验证")
            return False
        if not proxy_url or not connect_timeout.isdigit() or int(connect_timeout) < 1 or not max_time.isdigit() or int(max_time) < 1:
            self.error(f"curl 代理验证参数无效（proxy={proxy_url or '<空>'} connect-timeout={connect_timeout} max-time={max_time}）")
            return False
        self.info(f"使用 curl 通过代理访问：{test_url}")
        res = self.run([
            "curl", "-fsSL", "-x", proxy_url,
            "--connect-timeout", connect_timeout, "--max-time", max_time,
            "-o", os.devnull, "--", test_url,
        ], capture=True)
        if res.returncode == 0:
            self.ok(f"curl 代理访问验证通过：{test_url}")
            return True
        self.error(f"curl 代理访问验证失败：无法通过 {proxy_url} 访问 {test_url}")
        return False
