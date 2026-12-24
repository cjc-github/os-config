"""APT 镜像源切换动作（Linux）。"""

from __future__ import annotations

import os
import platform as _platform
import re
import shutil
import tempfile
from pathlib import Path

SOURCES = [Path("/etc/apt/sources.list.d/ubuntu.sources"), Path("/etc/apt/sources.list")]


def _defaults(rt):
    env = rt.env
    return (
        env.get("MIRROR_APT_URL") or "https://mirrors.tuna.tsinghua.edu.cn/ubuntu",
        env.get("MIRROR_APT_PORTS_URL") or "https://mirrors.tuna.tsinghua.edu.cn/ubuntu-ports",
        (env.get("MIRROR_SKIP_APT") or "false") == "true",
        (env.get("MIRROR_SKIP_APT_UPDATE") or "false") == "true",
        (env.get("APT_UPGRADE") or "false") == "true",
    )


def _arch(rt) -> str:
    res = rt.run(["dpkg", "--print-architecture"], capture=True)
    if res.returncode == 0 and res.stdout.strip():
        return res.stdout.strip()
    return _platform.machine()


def _url_for_arch(rt) -> str:
    url, ports, *_ = _defaults(rt)
    return ports if _arch(rt) in ("arm64", "armhf", "riscv64", "s390x", "ppc64el") else url


def _origin_re(rt) -> str:
    arch = _arch(rt)
    if arch in ("amd64", "i386", "x86_64"):
        return r"(archive\.ubuntu\.com|security\.ubuntu\.com)"
    if arch in ("arm64", "armhf", "riscv64", "s390x", "ppc64el"):
        return r"ports\.ubuntu\.com"
    return r"ubuntu\.com"


def _existing_sources() -> list[Path]:
    return [p for p in SOURCES if p.is_file()]


def _apt_update(rt, tid: str) -> bool:
    _, _, _, skip_update, _ = _defaults(rt)
    if skip_update:
        rt.info(f"[{tid}] MIRROR_SKIP_APT_UPDATE=true：跳过 apt update")
        return True
    if not rt.require_sudo():
        return False
    if not rt.platform.wait_for_apt_lock():
        rt.error(f"[{tid}] 等待 apt 锁超时")
        return False
    return rt.retry_cmd(2, 10, ["apt-get", "update"], sudo=True)


def _apt_upgrade(rt, tid: str) -> bool:
    _, _, _, skip_update, upgrade = _defaults(rt)
    if not upgrade:
        return True
    if skip_update:
        rt.warn(f"[{tid}] 已跳过 apt update，跳过 apt upgrade（没有可用索引）")
        return True
    return rt.retry_cmd(2, 10, ["apt-get", "-y", "upgrade"], sudo=True,
                        env_extra={"DEBIAN_FRONTEND": "noninteractive"})


def _changed_add(path: Path, item: Path) -> None:
    text = path.read_text(encoding="utf-8") if path.exists() else ""
    if str(item) not in text.splitlines():
        path.write_text(text + str(item) + "\n", encoding="utf-8")


def apply(rt, tool) -> int:
    tid = tool.id
    _, _, skip_apt, _, _ = _defaults(rt)
    url = _url_for_arch(rt)
    origin_re = _origin_re(rt)
    dir = rt.state.action_dir("mirrors")
    changed = False
    if not skip_apt:
        if not rt.require_sudo():
            return 1
        targets = []
        for f in _existing_sources():
            text = rt.run(["cat", str(f)], sudo=True, capture=True).stdout
            if re.search(origin_re, text or "") or rt.options.force:
                targets.append(f)
            else:
                rt.info(f"已是镜像或非海外源，跳过：{f}")
        for f in targets:
            backup = dir / f.name
            if not backup.exists():
                res = rt.run(["cat", str(f)], sudo=True, capture=True)
                if res.returncode != 0:
                    return 1
                backup.write_text(res.stdout, encoding="utf-8")
                os.chmod(backup, 0o600)
            rt.rollback.register(f, sudo=True)
            text = backup.read_text(encoding="utf-8")
            lines = []
            for line in text.splitlines():
                line = re.sub(r"(URIs:\s+)(https?://[^/]+/ubuntu[^ ]*)", lambda m: m.group(1) + url, line)
                line = re.sub(r"(deb(?:-src)?\s+)(https?://[^ ]+ubuntu[^ ]*)", lambda m: m.group(1) + url, line)
                lines.append(line)
            new_text = "\n".join(lines) + "\n"
            tmp = Path(tempfile.mkstemp(prefix="os-config-mirrors-")[1])
            rt.rollback.add_tmpfile(tmp)
            tmp.write_text(new_text, encoding="utf-8")
            if not rt.run_step(f"覆盖 {f}", ["cp", "--", str(tmp), str(f)], sudo=True):
                return 1
            _changed_add(dir / "changed.txt", f)
            rt.ok(f"[{tid}] 已更新：{f} -> {url}")
            changed = True
        if not targets:
            rt.ok(f"[{tid}] APT 源无需更改")
    else:
        rt.info(f"[{tid}] MIRROR_SKIP_APT=true：跳过 APT 源改写（保留现有源配置）")
    if not _apt_update(rt, tid):
        return 1
    if not _apt_upgrade(rt, tid):
        return 1
    rt.ok(f"[{tid}] 完成（changed={int(changed)}）")
    return 0


def remove(rt, tool) -> int:
    tid = tool.id
    dir = rt.state.action_dir("mirrors")
    list_file = dir / "changed.txt"
    if not list_file.exists() or list_file.stat().st_size == 0:
        rt.info(f"[{tid}] 没有本动作记录的换源历史，跳过还原")
        return 0
    if not rt.require_sudo():
        return 1
    rc = 0
    for line in list_file.read_text(encoding="utf-8").splitlines():
        f = Path(line)
        backup = dir / f.name
        if backup.is_file():
            res = rt.run(["cp", "--", str(backup), str(f)], sudo=True)
            if res.returncode == 0:
                rt.ok(f"[{tid}] 已还原：{f} <- {backup.name}")
            else:
                rt.error(f"[{tid}] 还原失败：{f}")
                rc = 1
        else:
            rt.warn(f"[{tid}] 缺少持久备份，跳过：{f}")
    if rc:
        return 1
    shutil.rmtree(dir, ignore_errors=True)
    if not _apt_update(rt, tid):
        return 1
    rt.ok(f"[{tid}] 已还原为换源前的 APT 源")
    return 0


def verify(rt, tool) -> int:
    tid = tool.id
    origin_re = _origin_re(rt)
    sources = _existing_sources()
    if not sources:
        rt.error(f"[{tid}] 未找到 APT 源文件")
        return 1
    rc = 0
    for f in sources:
        text = f.read_text(encoding="utf-8", errors="replace")
        if re.search(origin_re, text):
            rt.error(f"[{tid}] {f} 仍含海外 Ubuntu 源，换源未生效")
            rc = 1
    if rc:
        return 1
    res = rt.run(["apt-get", "check"], sudo=True, capture=True)
    if res.returncode != 0:
        rt.error(f"[{tid}] apt-get check 失败（需提权或 apt update 未执行）")
        return 1
    rt.ok(f"[{tid}] apt-get check 通过")
    return 0


def status(rt, tool) -> int:
    url = _url_for_arch(rt)
    sources = _existing_sources()
    if not sources:
        print(f"    {tool.id:<22} 未找到 APT 源文件")
        return 0
    origin_re = _origin_re(rt)
    overseas = any(re.search(origin_re, f.read_text(encoding="utf-8", errors="replace")) for f in sources)
    if overseas:
        print(f"    {tool.id:<22} 未换源（仍含海外源）")
    else:
        print(f"    {tool.id:<22} 已换源 → {url}")
    return 0
