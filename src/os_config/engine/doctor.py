"""doctor 动词：只读环境体检。"""

from __future__ import annotations

import os
import shutil


def doctor_run(rt) -> int:
    rt.log.section("doctor：环境体检")
    failed = False

    def report(name: str, status: str, detail: str) -> None:
        nonlocal failed
        if status == "ok":
            rt.ok(f"[doctor:{name}] {detail}")
        elif status == "warn":
            rt.warn(f"[doctor:{name}] {detail}")
        else:
            failed = True
            rt.error(f"[doctor:{name}] {detail}")

    if not rt.tool_order:
        report("catalog", "fail", "catalog 条目数为 0")
    else:
        report("catalog", "ok", f"catalog 共 {len(rt.tool_order)} 个条目")
    if not rt.deployment_order:
        report("deployments", "warn", "部署清单为空（只能用 --pick/--all）")
    else:
        report("deployments", "ok", f"部署清单 {len(rt.deployment_order)} 份")

    platform = rt.platform
    if platform.is_windows:
        report("sudo", "ok", "Windows 提权由系统/引擎处理")
    elif platform.is_root():
        report("sudo", "ok", "当前已是 root")
    elif platform.sudo_available():
        report("sudo", "ok", "sudo 免密可用")
    elif platform.command_exists("sudo"):
        report("sudo", "warn", "sudo 存在但免密不可用")
    else:
        report("sudo", "fail", "未安装 sudo")

    try:
        usage = shutil.disk_usage("/")
        free_mb = usage.free // (1024 * 1024)
        if free_mb < 512:
            report("disk", "fail", f"根分区剩余 {free_mb}MB (<512MB)")
        elif free_mb < 2048:
            report("disk", "warn", f"根分区剩余 {free_mb}MB (<2GB)")
        else:
            report("disk", "ok", f"根分区剩余 {free_mb}MB")
    except OSError:
        report("disk", "warn", "无法读取磁盘空间")

    missing = [c for c in ("curl", "git") if not platform.command_exists(c)]
    if missing:
        report("commands", "warn", f"缺少基础命令：{' '.join(missing)}")
    else:
        report("commands", "ok", "基础命令齐全：curl git")

    if platform.is_linux:
        lock_busy = platform.command_exists("fuser") and any(
            os.path.exists(p) and rt.run(["fuser", p], capture=True).returncode == 0
            for p in ("/var/lib/dpkg/lock", "/var/lib/dpkg/lock-frontend")
        )
        if lock_busy:
            report("apt-lock", "fail", "dpkg/apt 锁被占用")
        else:
            report("apt-lock", "ok", "apt 锁空闲")

    if not rt.options.dry_run:
        missing_artifacts = []
        for entry in rt.state.entries():
            for art in entry.get("artifacts", []):
                if not os.path.exists(art):
                    missing_artifacts.append(art)
        if missing_artifacts:
            report("manifest", "warn", f"清单记录的产物已消失：{' '.join(missing_artifacts)}（可尝试 verify --fix）")
        else:
            report("manifest", "ok", "清单记录的产物均存在")
        if rt.state.state_dir.exists() and (rt.state.state_dir.stat().st_mode & 0o777) != 0o700:
            report("state", "warn", f"{rt.state.state_dir} 权限不是 700")
        else:
            report("state", "ok", "状态目录权限正常")
    return 1 if failed else 0
