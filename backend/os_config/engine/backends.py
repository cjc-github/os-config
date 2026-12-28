"""包管理后端适配器（apt / npm / snap / winget / builtin）。"""

from __future__ import annotations

import os
import re
import shlex
import shutil
from pathlib import Path

SUPPORTED = {"apt", "npm", "snap", "winget", "builtin"}


class BackendError(RuntimeError):
    pass


def _semver(text: str) -> str:
    m = re.search(r"[0-9]+\.[0-9]+\.[0-9]+", text or "")
    return m.group(0) if m else ""


class Backends:
    def __init__(self, rt):
        self.rt = rt

    # -- helpers ------------------------------------------------------------
    def _pkg_list(self, tool) -> list[str]:
        return [p for p in self.rt.effective_packages(tool).split() if p]

    def _commands(self, tool) -> list[str]:
        return [c for c in self.rt.effective_commands(tool).split() if c]

    def _npm_env(self) -> dict[str, str]:
        from ..actions.nodejs import _node_path_env
        return _node_path_env(self.rt)

    def _cmd_exists(self, name: str, env_extra: dict[str, str] | None = None) -> bool:
        env = dict(self.rt.env)
        if env_extra:
            env.update(env_extra)
        return shutil.which(name, path=env.get("PATH")) is not None

    def _resolve_bin(self, name: str, env_extra: dict[str, str] | None = None) -> str:
        env = dict(self.rt.env)
        if env_extra:
            env.update(env_extra)
        return shutil.which(name, path=env.get("PATH")) or ""

    def _npm_prefix_bin(self) -> str:
        res = self.rt.run(["npm", "config", "get", "prefix"], capture=True, env_extra=self._npm_env())
        prefix = res.stdout.strip() if res.returncode == 0 else ""
        return f"{prefix}/bin" if prefix else ""

    def commands_verify(self, tool) -> bool:
        rc = True
        for c in self._commands(tool):
            if self._cmd_exists(c):
                self.rt.debug(f"[{tool.id}] 命令可用：{c}")
            else:
                self.rt.error(f"[{tool.id}] 命令不可用：{c}")
                rc = False
        return rc

    def is_installed(self, tool) -> bool:
        backend = self.rt.effective_backend(tool)
        if backend == "apt":
            return any(self._apt_installed(p) for p in self._pkg_list(tool))
        if backend == "npm":
            return self._npm_tool_state(tool)
        if backend == "snap":
            return any(self._snap_installed(p) for p in self._pkg_list(tool))
        if backend == "builtin":
            return all(self._cmd_exists(c) for c in self._commands(tool))
        if backend == "winget":
            return all(self._winget_installed(p) for p in self._pkg_list(tool))
        return False

    # -- dispatch -----------------------------------------------------------
    def dispatch(self, verb: str, tool) -> int:
        backend = self.rt.effective_backend(tool)
        if backend not in SUPPORTED:
            self.rt.error(f"[{tool.id}] 不支持的 backend：{backend or '<空>'}")
            return 2
        fn = getattr(self, f"_{backend}_{verb}", None)
        if fn is None:
            self.rt.error(f"[{tool.id}] backend {backend} 不支持动词 {verb}")
            return 2
        return fn(tool)

    # -- apt ----------------------------------------------------------------
    def _apt_installed(self, pkg: str) -> bool:
        res = self.rt.run(["dpkg-query", "-W", "-f=${Status}", pkg], capture=True)
        return res.returncode == 0 and res.stdout.strip() == "install ok installed"

    def _apt_version(self, pkg: str) -> str:
        res = self.rt.run(["dpkg-query", "-W", "-f=${Version}", pkg], capture=True)
        return res.stdout.strip() if res.returncode == 0 else ""

    def _apt_install_impl(self, tool, only_missing: bool) -> int:
        if not (self.rt.platform.command_exists("apt-get") and self.rt.platform.command_exists("dpkg-query")):
            self.rt.error("后端缺少命令：apt-get/dpkg-query")
            return 1
        pin = tool.track == "pin" and bool(tool.version)
        targets = []
        for pkg in self._pkg_list(tool):
            if only_missing:
                if pin and self._apt_version(pkg) == tool.version:
                    continue
                if not pin and self._apt_installed(pkg):
                    continue
            targets.append(f"{pkg}={tool.version}" if pin else pkg)
        if not targets:
            self.rt.info(f"[{tool.id}] apt 包已安装：{self.rt.effective_packages(tool)}")
            return 0
        if not self.rt.require_sudo():
            return 1
        if not self.rt.platform.wait_for_apt_lock():
            self.rt.error("等待 apt 锁超时")
            return 1
        args = ["apt-get", "-y", "install", *targets]
        if not self.rt.run_step(f"apt-get install {' '.join(targets)}", args, sudo=True,
                                env_extra={"DEBIAN_FRONTEND": "noninteractive"}):
            return 1
        return 0

    def _apt_install(self, tool) -> int:
        return self._apt_install_impl(tool, True)

    def _apt_update(self, tool) -> int:
        return self._apt_install_impl(tool, False)

    def _apt_remove(self, tool) -> int:
        if not self.rt.require_sudo():
            return 1
        if not self.rt.platform.wait_for_apt_lock():
            return 1
        pkgs = self._pkg_list(tool)
        return 0 if self.rt.run_step(f"apt-get remove {' '.join(pkgs)}", ["apt-get", "-y", "remove", *pkgs], sudo=True,
                                     env_extra={"DEBIAN_FRONTEND": "noninteractive"}) else 1

    def _apt_verify(self, tool) -> int:
        rc = 0
        for pkg in self._pkg_list(tool):
            if not self._apt_installed(pkg):
                self.rt.error(f"[{tool.id}] 未安装：{pkg}")
                rc = 1
                continue
            if tool.track == "pin" and tool.version:
                have = self._apt_version(pkg)
                if have != tool.version:
                    self.rt.error(f"[{tool.id}] 版本不符：{pkg} 期望 {tool.version}，实际 {have or '<未知>'}")
                    rc = 1
        if rc:
            return 1
        return 0 if self.commands_verify(tool) else 1

    def _apt_status(self, tool) -> int:
        for pkg in self._pkg_list(tool):
            if self._apt_installed(pkg):
                print(f"    {pkg:<22} 已安装 {self._apt_version(pkg)}")
            else:
                print(f"    {pkg:<22} 未安装")
        return 0

    # -- npm ----------------------------------------------------------------
    def _npm_tool_state(self, tool) -> bool:
        env = self._npm_env()
        for c in self._commands(tool):
            if not self._cmd_exists(c, env):
                return False
        if tool.track == "pin" and tool.version:
            c = self._commands(tool)[0] if self._commands(tool) else ""
            if not c:
                return False
            bin = self._resolve_bin(c, env) or ""
            if not bin and self._npm_prefix_bin():
                candidate = Path(self._npm_prefix_bin()) / c
                bin = str(candidate) if candidate.exists() else ""
            if not bin:
                return False
            res = self.rt.run([bin, "--version"], capture=True, env_extra=env)
            v = _semver(res.stdout if res.returncode == 0 else "")
            if v != tool.version:
                return False
        return True

    def _npm_selfcheck(self, tool) -> bool:
        env = self._npm_env()
        prefix_bin = self._npm_prefix_bin()
        for c in self._commands(tool):
            bin = self._resolve_bin(c, env)
            if not bin and prefix_bin:
                cand = Path(prefix_bin) / c
                bin = str(cand) if cand.exists() else ""
            if not bin:
                self.rt.error(f"[{tool.id}] 安装后命令仍不可用：{c}（prefix/bin={prefix_bin}，请检查 PATH）")
                return False
            res = self.rt.run([bin, "--version"], capture=True, env_extra=env)
            out = (res.stdout or res.stderr or "").strip().splitlines()
            if not out or not out[0]:
                self.rt.error(f"[{tool.id}] {c} --version 无输出，安装可能不完整")
                return False
            self.rt.debug(f"[{tool.id}] 自检 {c} -> {out[0]}")
        return True

    def _npm_install_impl(self, tool, force: bool) -> int:
        env = self._npm_env()
        if not self._cmd_exists("node", env) or not self._cmd_exists("npm", env):
            self.rt.error(f"[{tool.id}] node/npm 不可用；请先安装其依赖 nodejs")
            return 1
        if not force and self._npm_tool_state(tool):
            self.rt.info(f"[{tool.id}] 已安装且版本匹配，跳过（--force 可重装）")
            return 0
        pkg = self.rt.effective_packages(tool)
        ver = tool.version if (tool.track == "pin" and tool.version) else "latest"
        args = ["npm", "install", "-g", "--loglevel=info", "--foreground-scripts",
                "--no-audit", "--no-fund", "--prefer-offline",
                "--fetch-timeout=120000", "--fetch-retry-maxtimeout=120000"]
        registry = self.rt.env.get("NPM_REGISTRY", "")
        if registry:
            args.append(f"--registry={registry}")
        args.append(f"{pkg}@{ver}")
        if not self.rt.run_step(f"npm install -g {pkg}@{ver}", args):
            return 1
        return 0 if self._npm_selfcheck(tool) else 1

    def _npm_install(self, tool) -> int:
        return self._npm_install_impl(tool, False)

    def _npm_update(self, tool) -> int:
        return self._npm_install_impl(tool, True)

    def _npm_remove(self, tool) -> int:
        env = self._npm_env()
        if not self._cmd_exists("npm", env):
            self.rt.error(f"[{tool.id}] npm 不可用，无法卸载")
            return 1
        pkg = self.rt.effective_packages(tool)
        return 0 if self.rt.run_step(f"npm uninstall -g {pkg}", ["npm", "uninstall", "-g", pkg]) else 1

    def _npm_verify(self, tool) -> int:
        if not self._npm_tool_state(tool):
            self.rt.error(f"[{tool.id}] npm 工具状态不符合预期")
            return 1
        return 0 if self.commands_verify(tool) else 1

    def _npm_status(self, tool) -> int:
        env = self._npm_env()
        for c in self._commands(tool):
            bin = self._resolve_bin(c, env)
            if bin:
                res = self.rt.run([bin, "--version"], capture=True, env_extra=env)
                out = res.stdout.strip().splitlines()[0] if res.returncode == 0 and res.stdout.strip() else "?"
                print(f"    {c:<22} 已安装 {out}")
            else:
                print(f"    {c:<22} 未安装")
        return 0

    # -- snap ---------------------------------------------------------------
    def _snap_installed(self, pkg: str) -> bool:
        return self.rt.run(["snap", "list", pkg], capture=True).returncode == 0

    def _snap_install(self, tool) -> int:
        if not self.rt.platform.command_exists("snap"):
            self.rt.error("后端缺少命令：snap")
            return 1
        missing = [p for p in self._pkg_list(tool) if not self._snap_installed(p)]
        if not missing:
            self.rt.info(f"[{tool.id}] snap 包已安装：{self.rt.effective_packages(tool)}")
            return 0
        if not self.rt.require_sudo():
            return 1
        return 0 if self.rt.run_step(f"snap install {' '.join(missing)}", ["snap", "install", *missing], sudo=True) else 1

    def _snap_update(self, tool) -> int:
        if not self.rt.platform.command_exists("snap"):
            self.rt.error("后端缺少命令：snap")
            return 1
        any_ = False
        missing = []
        for pkg in self._pkg_list(tool):
            if self._snap_installed(pkg):
                if not self.rt.require_sudo():
                    return 1
                if not self.rt.run_step(f"snap refresh {pkg}", ["snap", "refresh", pkg], sudo=True):
                    return 1
                any_ = True
            else:
                missing.append(pkg)
        if missing:
            if not self.rt.require_sudo():
                return 1
            if not self.rt.run_step(f"snap install {' '.join(missing)}", ["snap", "install", *missing], sudo=True):
                return 1
            any_ = True
        return 0

    def _snap_remove(self, tool) -> int:
        if not self.rt.require_sudo():
            return 1
        pkgs = self._pkg_list(tool)
        return 0 if self.rt.run_step(f"snap remove {' '.join(pkgs)}", ["snap", "remove", *pkgs], sudo=True) else 1

    def _snap_verify(self, tool) -> int:
        for pkg in self._pkg_list(tool):
            if not self._snap_installed(pkg):
                self.rt.error(f"[{tool.id}] 未安装：{pkg}")
                return 1
        return 0 if self.commands_verify(tool) else 1

    def _snap_status(self, tool) -> int:
        for pkg in self._pkg_list(tool):
            print(f"    {pkg:<22} {'已安装' if self._snap_installed(pkg) else '未安装'}")
        return 0

    # -- winget / builtin (Windows) -----------------------------------------
    def _winget_installed(self, pkg: str) -> bool:
        return self.rt.run(["winget.exe", "list", "--exact", "--id", pkg], capture=True).returncode == 0

    def _winget_install(self, tool) -> int:
        if not self.rt.platform.command_exists("winget"):
            self.rt.error("后端缺少命令：winget")
            return 1
        missing = [p for p in self._pkg_list(tool) if not self._winget_installed(p)]
        if not missing:
            self.rt.info(f"[{tool.id}] winget 包已安装：{self.rt.effective_packages(tool)}")
            return 0
        for pkg in missing:
            if not self.rt.run_step(f"winget install {pkg}", ["winget.exe", "install", "--exact", "--id", pkg,
                                                              "--silent", "--accept-source-agreements", "--accept-package-agreements"]):
                return 1
        return 0

    def _winget_update(self, tool) -> int:
        return self._winget_install(tool)

    def _winget_remove(self, tool) -> int:
        for pkg in self._pkg_list(tool):
            if not self.rt.run_step(f"winget uninstall {pkg}", ["winget.exe", "uninstall", "--exact", "--id", pkg]):
                return 1
        return 0

    def _winget_verify(self, tool) -> int:
        for pkg in self._pkg_list(tool):
            if not self._winget_installed(pkg):
                self.rt.error(f"[{tool.id}] 未安装：{pkg}")
                return 1
        return 0 if self.commands_verify(tool) else 1

    def _winget_status(self, tool) -> int:
        for pkg in self._pkg_list(tool):
            print(f"    {pkg:<22} {'已安装' if self._winget_installed(pkg) else '未安装'}")
        return 0

    def _builtin_install(self, tool) -> int:
        return 0

    def _builtin_update(self, tool) -> int:
        return 0

    def _builtin_remove(self, tool) -> int:
        return 0

    def _builtin_verify(self, tool) -> int:
        return 0 if self.commands_verify(tool) else 1

    def _builtin_status(self, tool) -> int:
        print(f"    {tool.id:<22} 系统内置")
        return 0
