"""SSH 用户密钥生成动作。"""

from __future__ import annotations

import os
from pathlib import Path

from .base import chmod_quiet


def _key_type(rt, tid: str) -> str:
    kind = rt.env.get("SSH_KEY_TYPE") or "ed25519"
    if kind not in ("ed25519", "rsa"):
        rt.error(f"不支持的 SSH_KEY_TYPE={kind}（仅支持 ed25519/rsa）")
        return ""
    return kind


def apply(rt, tool) -> int:
    tid = tool.id
    kind = _key_type(rt, tid)
    if not kind:
        return 2
    passphrase = rt.env.get("SSH_KEY_PASSPHRASE", "")
    if not rt.platform.command_exists("ssh-keygen"):
        rt.error(f"[{tid}] ssh-keygen 不可用；请先安装其依赖 openssh-client")
        return 1
    ssh_dir = rt.platform.home / ".ssh"
    if not rt.run_step(f"创建 {ssh_dir}（0700）", ["mkdir", "-p", "--", str(ssh_dir)]):
        return 1
    chmod_quiet(ssh_dir, 0o700)
    keyfile = ssh_dir / f"id_{kind}"
    if keyfile.exists():
        rt.info(f"[{tid}] 密钥已存在，跳过：{keyfile}")
    else:
        comment = f"{rt.env.get('USER', 'user')}@{os.uname().nodename if hasattr(os, 'uname') else 'host'}"
        args = ["ssh-keygen", "-t", kind, "-N", passphrase, "-C", comment, "-f", str(keyfile)]
        if kind == "rsa":
            args[2:2] = ["-b", "4096"]
        if not rt.run_step(f"ssh-keygen {kind}", args):
            return 1
        try:
            d = rt.state.action_dir("ssh")
            with (d / "created.txt").open("a", encoding="utf-8") as fh:
                fh.write(f"{keyfile}\n{keyfile}.pub\n")
        except OSError:
            keyfile.unlink(missing_ok=True)
            Path(str(keyfile) + ".pub").unlink(missing_ok=True)
            rt.error(f"[{tid}] 无法记录密钥来源，已回滚：{keyfile}")
            return 1
        rt.ok(f"[{tid}] 已生成密钥：{keyfile}")
    chmod_quiet(keyfile, 0o600)
    pub = Path(str(keyfile) + ".pub")
    if pub.exists():
        chmod_quiet(pub, 0o644)
    rt.ok(f"[{tid}] ssh 密钥就绪（type={kind}）")
    return 0


def remove(rt, tool) -> int:
    tid = tool.id
    d = rt.state.action_dir("ssh")
    list_file = d / "created.txt"
    if not list_file.exists() or list_file.stat().st_size == 0:
        rt.info(f"[{tid}] 没有本动作创建的密钥记录，跳过（不删除用户自有密钥）")
        return 0
    rc = 0
    for line in list_file.read_text(encoding="utf-8").splitlines():
        if not line:
            continue
        p = Path(line)
        if p.exists():
            try:
                p.unlink()
                rt.ok(f"[{tid}] 已删除：{p}")
            except OSError:
                rt.error(f"[{tid}] 删除失败：{p}")
                rc = 1
    if rc:
        return 1
    for p in list(d.iterdir()):
        p.unlink(missing_ok=True)
    d.rmdir()
    rt.ok(f"[{tid}] 已清理本动作创建的 SSH 密钥")
    return 0


def verify(rt, tool) -> int:
    tid = tool.id
    kind = _key_type(rt, tid)
    if not kind:
        return 2
    if not rt.platform.command_exists("ssh"):
        rt.error(f"[{tid}] ssh 命令不可用")
        return 1
    keyfile = rt.platform.home / ".ssh" / f"id_{kind}"
    if not keyfile.exists():
        rt.error(f"[{tid}] 未找到私钥：{keyfile}")
        return 1
    mode = oct(keyfile.stat().st_mode & 0o777)[2:]
    if mode != "600":
        rt.error(f"[{tid}] 私钥权限应为 600，实际为 {mode}：{keyfile}")
        return 1
    rt.ok(f"[{tid}] 私钥存在且权限正确（{keyfile}）")
    return 0


def status(rt, tool) -> int:
    kind = rt.env.get("SSH_KEY_TYPE") or "ed25519"
    keyfile = rt.platform.home / ".ssh" / f"id_{kind}"
    if keyfile.exists():
        print(f"    {tool.id:<22} 已生成 {keyfile}")
    else:
        print(f"    {tool.id:<22} 未生成 {keyfile}")
    return 0
