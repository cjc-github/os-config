"""shell 代理配置动作（Linux ~/.bashrc / Windows PowerShell profile）。"""

from __future__ import annotations

import shlex

from .base import env_bool, env_str, managed_block, sh_quote, strip_block, write_text_atomic

BEGIN = "# >>> os-config proxy begin >>>"
END = "# <<< os-config proxy end <<<"


def _render_block(rt, url: str, no_proxy: str) -> str:
    lines = [BEGIN]
    if rt.platform.is_windows:
        lines += [
            f"$env:HTTP_PROXY = '{url}'",
            f"$env:HTTPS_PROXY = '{url}'",
            f"$env:http_proxy = '{url}'",
            f"$env:https_proxy = '{url}'",
            f"$env:NO_PROXY = '{no_proxy}'",
            f"$env:no_proxy = '{no_proxy}'",
        ]
    else:
        for key in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
            lines.append(f"export {key}={sh_quote(url)}")
        for key in ("NO_PROXY", "no_proxy"):
            lines.append(f"export {key}={sh_quote(no_proxy)}")
    lines.append(END)
    return "\n".join(lines)


def _extract_proxy(rt, text: str) -> str:
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("export HTTPS_PROXY="):
            raw = s.split("=", 1)[1].strip()
            try:
                parts = shlex.split(raw)
                return parts[0] if parts else ""
            except ValueError:
                return raw.strip("'\"")
        if s.startswith("$env:HTTPS_PROXY"):
            raw = s.split("=", 1)[1].strip().strip("'\"")
            return raw
    return ""


def _strip(rt, profile, text: str, tid: str) -> int:
    if BEGIN not in text:
        return 0
    if END not in text:
        rt.error(f"托管块缺少结束标记，拒绝删除：{profile}")
        return 1
    rt.rollback.register(profile)
    new = strip_block(text, BEGIN, END)
    _write_profile(rt, profile, new, tid)
    return 0


def _write_profile(rt, profile, content: str, tid: str) -> None:
    write_text_atomic(profile, content, mode=0o644 if profile.exists() else None)


def apply(rt, tool) -> int:
    tid = tool.id
    profile = rt.platform.shell_profile
    enabled = env_bool(rt, "PROXY_ENABLED", True)
    if not enabled:
        if profile.exists() and BEGIN in profile.read_text(encoding="utf-8", errors="replace"):
            if _strip(rt, profile, profile.read_text(encoding="utf-8", errors="replace"), tid):
                return 1
            rt.ok(f"[{tid}] 代理已禁用，已移除 shell 代理块：{profile}")
        else:
            rt.info(f"[{tid}] 代理未启用，不修改 shell 代理配置")
        return 0
    try:
        host, port, url, source_ip = rt.resolve_proxy_endpoint()
    except RuntimeError as exc:
        rt.error(f"[{tid}] {exc}")
        return 1
    if not rt.ensure_proxy_host_reachable(host, port, source_ip):
        return 1
    no_proxy = env_str(rt, "NO_PROXY", "localhost,127.0.0.1,::1")
    want = _render_block(rt, url, no_proxy)
    text = profile.read_text(encoding="utf-8", errors="replace") if profile.exists() else ""
    cur = managed_block(text, BEGIN, END)
    if cur == want and not rt.options.force:
        rt.info(f"[{tid}] {profile} proxy 块已是最新，跳过（--force 可重写）")
        return 0
    rt.rollback.register(profile)
    if cur:
        if END not in text:
            rt.error(f"托管块缺少结束标记，拒绝重写：{profile}")
            return 1
        text = strip_block(text, BEGIN, END)
    new_text = text
    if new_text and not new_text.endswith("\n"):
        new_text += "\n"
    new_text += "\n" + want + "\n"
    write_text_atomic(profile, new_text)
    rt.ok(f"[{tid}] 已写入 proxy 块（{url}）到 {profile}")
    rt.warn(f"[{tid}] 新 shell 才生效")
    return 0


def remove(rt, tool) -> int:
    tid = tool.id
    profile = rt.platform.shell_profile
    if not profile.exists():
        return 0
    text = profile.read_text(encoding="utf-8", errors="replace")
    if BEGIN not in text:
        rt.info(f"[{tid}] {profile} 无 os-config proxy 块，无需还原")
        return 0
    if _strip(rt, profile, text, tid):
        return 1
    rt.ok(f"[{tid}] 已移除 shell 代理块：{profile}")
    return 0


def verify(rt, tool) -> int:
    tid = tool.id
    profile = rt.platform.shell_profile
    enabled = env_bool(rt, "PROXY_ENABLED", True)
    text = profile.read_text(encoding="utf-8", errors="replace") if profile.exists() else ""
    if not enabled:
        if BEGIN in text:
            rt.error(f"[{tid}] PROXY_ENABLED=false，但 {profile} 仍含 proxy 块")
            return 1
        rt.ok(f"[{tid}] 代理已禁用且无残留块")
        return 0
    if BEGIN not in text:
        rt.error(f"[{tid}] {profile} 缺少 os-config proxy 块")
        return 1
    url = _extract_proxy(rt, managed_block(text, BEGIN, END))
    if not url:
        rt.error(f"[{tid}] proxy 块中未找到 HTTPS_PROXY")
        return 1
    rt.ok(f"[{tid}] proxy 块存在：HTTPS_PROXY={url}")
    if not rt.ensure_proxy_curl_connectivity(url, env_str(rt, "PROXY_TEST_URL", "https://github.com"),
                                             env_str(rt, "PROXY_CONNECT_TIMEOUT", "5"),
                                             env_str(rt, "PROXY_MAX_TIME", "15")):
        return 1
    rt.ok(f"[{tid}] 代理配置校验通过")
    return 0


def status(rt, tool) -> int:
    profile = rt.platform.shell_profile
    text = profile.read_text(encoding="utf-8", errors="replace") if profile.exists() else ""
    if BEGIN in text:
        url = _extract_proxy(rt, managed_block(text, BEGIN, END))
        print(f"    {tool.id:<22} 已写入代理块（{url or '<空>'}）")
    else:
        print(f"    {tool.id:<22} 未写入代理块")
    return 0
