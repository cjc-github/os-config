"""journald 限容 + oslogs 别名 + bat 软链动作（Linux）。"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path

DROPIN = Path("/etc/systemd/journald.conf.d/99-os-config.conf")
ALIAS_BEGIN = "# >>> os-config oslogs >>>"
ALIAS_END = "# <<< os-config oslogs <<<"


def _validate(rt, tid: str) -> bool:
    value = rt.env.get("JOURNALD_MAX_USE") or "200M"
    if not re.fullmatch(r"[1-9][0-9]*[KMGTP]?", value):
        rt.error(f"JOURNALD_MAX_USE 格式无效：{value}（示例：200M、2G）")
        return False
    return True


def _strip_aliases(rt, profile: Path) -> bool:
    if not profile.exists():
        return True
    text = profile.read_text(encoding="utf-8", errors="replace")
    if ALIAS_BEGIN not in text:
        return True
    if ALIAS_END not in text:
        rt.error(f"oslogs 托管块缺少结束标记，拒绝删除：{profile}")
        return False
    rt.rollback.register(profile)
    lines = []
    inside = False
    for line in text.splitlines():
        if ALIAS_BEGIN in line:
            inside = True
            continue
        if inside:
            if ALIAS_END in line:
                inside = False
            continue
        lines.append(line)
    profile.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")
    return True


def apply(rt, tool) -> int:
    tid = tool.id
    if not rt.platform.is_linux:
        rt.warn(f"[{tid}] 仅支持 Linux，跳过")
        return 100
    if not _validate(rt, tid):
        return 2
    if not rt.require_sudo():
        return 1
    max_use = rt.env.get("JOURNALD_MAX_USE") or "200M"
    profile = rt.platform.shell_profile
    bat_link = rt.platform.home / ".local" / "bin" / "bat"
    if rt.platform.command_exists("batcat") and not rt.platform.command_exists("bat"):
        bat_bin = rt.run(["sh", "-c", "command -v batcat"], capture=True).stdout.strip()
        if bat_bin:
            rt.run_step("创建 bat 软链目录", ["install", "-d", "-m", "0755", str(bat_link.parent)])
            rt.run_step("创建软链", ["ln", "-sf", bat_bin, str(bat_link)])
    elif not rt.platform.command_exists("batcat"):
        rt.warn(f"[{tid}] 未找到 bat/batcat，跳过软链")
    content = f"[Journal]\nStorage=persistent\nSystemMaxUse={max_use}\nForwardToSyslog=no\n"
    existing = rt.run(["cat", str(DROPIN)], sudo=True, capture=True)
    same = existing.returncode == 0 and existing.stdout == content and not rt.options.force
    changed = False
    if same:
        rt.info(f"[{tid}] journald drop-in 已是预期值")
    else:
        rt.rollback.register(DROPIN, sudo=True)
        rt.run_step("创建 journald drop-in 目录", ["install", "-d", "-m", "0755", str(DROPIN.parent)], sudo=True)
        fd, tmp = tempfile.mkstemp(prefix="os-config-journald-")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        rt.rollback.add_tmpfile(Path(tmp))
        if not rt.run_step("写入 journald drop-in", ["install", "-m", "0644", tmp, str(DROPIN)], sudo=True):
            return 1
        changed = True
    old_rule = Path("/etc/logrotate.d/99-os-config")
    if rt.run(["test", "-e", str(old_rule)], sudo=True).returncode == 0:
        rt.rollback.register(old_rule, sudo=True)
        rt.run_step("移除旧版 logrotate 规则", ["rm", "-f", "--", str(old_rule)], sudo=True)
    if not rt.run_step("校验 logrotate 全局配置", ["logrotate", "--debug", "/etc/logrotate.conf"], sudo=True):
        return 1
    text = profile.read_text(encoding="utf-8", errors="replace") if profile.exists() else ""
    if ALIAS_BEGIN in text and not rt.options.force:
        rt.info(f"[{tid}] {profile} 已含 oslogs 别名，跳过重写")
    else:
        if ALIAS_BEGIN in text:
            if not _strip_aliases(rt, profile):
                return 1
        else:
            rt.rollback.register(profile)
            profile.parent.mkdir(parents=True, exist_ok=True)
            if not profile.exists():
                profile.touch()
        block = "\n".join([
            "", ALIAS_BEGIN,
            "alias oslogs-system='journalctl -p err -e --no-pager | tail -n 200'",
            "alias oslogs-auth='sudo tail -n 200 /var/log/auth.log 2>/dev/null || sudo journalctl -u systemd-logind -e --no-pager | tail -n 200'",
            "alias oslogs-apt='sudo tail -n 200 /var/log/apt/history.log 2>/dev/null'",
            "alias oslogs-syslog='sudo journalctl -e --no-pager | tail -n 200'",
            "alias oslogs='oslogs-system && echo \"---auth---\" && oslogs-auth && echo \"---apt---\" && oslogs-apt'",
            ALIAS_END,
        ]) + "\n"
        with profile.open("a", encoding="utf-8") as fh:
            fh.write(block)
        rt.ok(f"[{tid}] oslogs 别名已写入 {profile}（新 shell 生效）")
    if changed:
        rt.run_step("重启 systemd-journald", ["systemctl", "restart", "systemd-journald"], sudo=True)
    rt.ok(f"[{tid}] journald 限容与日志别名配置完成")
    return 0


def remove(rt, tool) -> int:
    tid = tool.id
    profile = rt.platform.shell_profile
    rc = 0
    have_sudo = rt.require_sudo()
    if have_sudo:
        if rt.run(["test", "-e", str(DROPIN)], sudo=True).returncode == 0:
            rt.rollback.register(DROPIN, sudo=True)
            rt.run_step("删除 journald drop-in", ["rm", "-f", "--", str(DROPIN)], sudo=True)
            rt.run(["systemctl", "restart", "systemd-journald"], sudo=True)
    else:
        rt.warn(f"[{tid}] 无 sudo 权限，跳过删除 journald drop-in")
    if profile.exists() and ALIAS_BEGIN in profile.read_text(encoding="utf-8", errors="replace"):
        if not _strip_aliases(rt, profile):
            return 1
        rt.ok(f"[{tid}] 已移除 oslogs 别名块")
    bat_link = rt.platform.home / ".local" / "bin" / "bat"
    if bat_link.is_symlink() and bat_link.resolve().name == "batcat":
        try:
            bat_link.unlink()
            rt.ok(f"[{tid}] 已移除软链：{bat_link}")
        except OSError:
            rc = 1
    if rc:
        return 1
    if not have_sudo:
        rt.warn(f"[{tid}] 用户级配置已还原；journald drop-in 仍需 sudo")
        return 100
    rt.ok(f"[{tid}] 日志配置已还原")
    return 0


def verify(rt, tool) -> int:
    tid = tool.id
    if not _validate(rt, tid):
        return 2
    max_use = rt.env.get("JOURNALD_MAX_USE") or "200M"
    profile = rt.platform.shell_profile
    rc = 0
    res = rt.run(["cat", str(DROPIN)], sudo=True, capture=True)
    if res.returncode != 0:
        rt.error(f"[{tid}] 缺少 journald drop-in：{DROPIN}（需 sudo 权限读取）")
        rc = 1
    else:
        text = res.stdout
        if f"Storage=persistent" not in text or f"SystemMaxUse={max_use}" not in text:
            rt.error(f"[{tid}] journald drop-in 内容不符预期：{DROPIN}")
            rc = 1
    if not (profile.exists() and ALIAS_BEGIN in profile.read_text(encoding="utf-8", errors="replace")):
        rt.error(f"[{tid}] ~/.bashrc 缺少 oslogs 别名块")
        rc = 1
    bat_link = rt.platform.home / ".local" / "bin" / "bat"
    if bat_link.is_symlink():
        if bat_link.resolve().name != "batcat":
            rt.error(f"[{tid}] bat 软链指向异常（应为 batcat）")
            rc = 1
    elif not rt.platform.command_exists("bat"):
        rt.warn(f"[{tid}] 缺少 bat 软链（bat/batcat 均不可用时属正常）：{bat_link}")
    if rc:
        return 1
    rt.ok(f"[{tid}] 日志配置校验通过")
    return 0


def status(rt, tool) -> int:
    profile = rt.platform.shell_profile
    dropin = "有" if rt.run(["test", "-f", str(DROPIN)], sudo=True).returncode == 0 else "无"
    alias = "有" if profile.exists() and ALIAS_BEGIN in profile.read_text(encoding="utf-8", errors="replace") else "无"
    link = rt.platform.home / ".local" / "bin" / "bat"
    link_state = "有" if link.is_symlink() else "无"
    print(f"    {tool.id:<22} drop-in={dropin} 别名={alias} 软链={link_state}")
    return 0
