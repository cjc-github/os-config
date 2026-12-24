"""git 身份与代理配置动作。"""

from __future__ import annotations

from collections.abc import Callable

from .base import env_bool, git_config_get, git_global_config_path

apply: Callable
remove: Callable
verify: Callable
status: Callable


def _restore_proxy(rt, tool_id: str, require_record: bool) -> int:
    if not rt.platform.command_exists("git"):
        rt.info(f"[{tool_id}] git 不可用，无需还原代理键")
        return 0
    dir = rt.state.state_dir / "actions" / "git"
    if require_record and not dir.is_dir():
        return 0
    rc = 0
    for key in ("http.proxy", "https.proxy"):
        orig = dir / f"{key}.orig"
        if orig.is_file():
            val = orig.read_text(encoding="utf-8").rstrip("\n")
            if not rt.run_step(f"git config 还原 {key}", ["git", "config", "--global", key, val]):
                rc = 1
        else:
            cur = git_config_get(rt, key)
            if cur:
                if not rt.run_step(f"git config --unset {key}", ["git", "config", "--global", "--unset", key]):
                    rc = 1
    if rc:
        rt.error(f"[{tool_id}] 部分 git 代理键移除失败")
        return 1
    try:
        for p in list(dir.iterdir()):
            p.unlink(missing_ok=True)
        dir.rmdir()
    except OSError:
        pass
    return 0


def apply(rt, tool) -> int:
    tid = tool.id
    if not rt.platform.command_exists("git"):
        rt.error(f"[{tid}] git 不可用；请先安装其依赖 git-cli")
        return 1
    name = rt.env.get("GIT_USER_NAME", "")
    email = rt.env.get("GIT_USER_EMAIL", "")
    if name:
        cur = git_config_get(rt, "user.name")
        if cur != name or rt.options.force:
            rt.rollback.register(git_global_config_path(rt))
            if not rt.run_step("git config user.name", ["git", "config", "--global", "user.name", name]):
                return 1
        else:
            rt.info(f"[{tid}] user.name 已是预期值，跳过")
    else:
        rt.warn(f"[{tid}] GIT_USER_NAME 未设置：跳过 git 全局 user.name 配置")
    if email:
        cur = git_config_get(rt, "user.email")
        if cur != email or rt.options.force:
            rt.rollback.register(git_global_config_path(rt))
            if not rt.run_step("git config user.email", ["git", "config", "--global", "user.email", email]):
                return 1
        else:
            rt.info(f"[{tid}] user.email 已是预期值，跳过")
    else:
        rt.warn(f"[{tid}] GIT_USER_EMAIL 未设置：跳过 git 全局 user.email 配置")

    if not env_bool(rt, "PROXY_ENABLED", True):
        _restore_proxy(rt, tid, require_record=True)
        rt.info(f"[{tid}] 代理未启用，已清理本工具配置的 git 代理键")
        return 0

    try:
        host, port, url, source_ip = rt.resolve_proxy_endpoint()
    except RuntimeError as exc:
        rt.error(f"[{tid}] {exc}")
        return 1
    if source_ip:
        rt.info(f"[{tid}] 自动使用代理主机 {host}（来自 {source_ip}）")
    if not rt.ensure_proxy_host_reachable(host, port, source_ip):
        return 1

    dir = rt.state.action_dir("git")
    for key in ("http.proxy", "https.proxy"):
        cur = git_config_get(rt, key)
        if cur != url or rt.options.force:
            orig = dir / f"{key}.orig"
            if not orig.exists() and cur:
                orig.write_text(cur + "\n", encoding="utf-8")
            rt.rollback.register(git_global_config_path(rt))
            if not rt.run_step(f"git config {key}", ["git", "config", "--global", key, url]):
                return 1
        else:
            rt.info(f"[{tid}] {key} 已是预期值，跳过")
    rt.ok(f"[{tid}] git 配置完成（代理 {url}）")
    return 0


def remove(rt, tool) -> int:
    rc = _restore_proxy(rt, tool.id, require_record=False)
    if rc:
        return rc
    rt.ok(f"[{tool.id}] 已还原 git 代理配置（保留 user.name/user.email）")
    return 0


def verify(rt, tool) -> int:
    tid = tool.id
    if not rt.platform.command_exists("git"):
        rt.error(f"[{tid}] git 不可用")
        return 1
    rc = 0
    name = rt.env.get("GIT_USER_NAME", "")
    email = rt.env.get("GIT_USER_EMAIL", "")
    if name:
        cur = git_config_get(rt, "user.name")
        if cur != name:
            rt.error(f"[{tid}] user.name 不匹配：{cur or '<空>'} != {name}")
            rc = 1
    if email:
        cur = git_config_get(rt, "user.email")
        if cur != email:
            rt.error(f"[{tid}] user.email 不匹配：{cur or '<空>'} != {email}")
            rc = 1
    if not env_bool(rt, "PROXY_ENABLED", True):
        return rc
    try:
        _, _, url, _ = rt.resolve_proxy_endpoint()
    except RuntimeError:
        rt.warn(f"[{tid}] 无法推导代理地址，跳过代理键校验")
        return rc
    for key in ("http.proxy", "https.proxy"):
        cur = git_config_get(rt, key)
        if cur != url:
            rt.error(f"[{tid}] {key} 不匹配：{cur or '<空>'} != {url}")
            rc = 1
    if rc == 0:
        rt.ok(f"[{tid}] git 配置校验通过")
    return 1 if rc else 0


def status(rt, tool) -> int:
    name = git_config_get(rt, "user.name")
    email = git_config_get(rt, "user.email")
    proxy = git_config_get(rt, "http.proxy")
    parts = []
    if name: parts.append(f"name={name}")
    if email: parts.append(f"email={email}")
    if proxy: parts.append(f"proxy={proxy}")
    print(f"    {tool.id:<22} {' '.join(parts) if parts else '未配置'}")
    return 0
