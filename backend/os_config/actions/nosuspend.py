"""关闭桌面息屏与自动锁屏动作（Linux，尽力而为）。"""

from __future__ import annotations

from pathlib import Path


def _record_original(rt, dir: Path, key: str, val: str) -> None:
    file = dir / "gsettings.orig"
    if file.exists():
        for line in file.read_text(encoding="utf-8").splitlines():
            if line.startswith(f"{key}="):
                return
    with file.open("a", encoding="utf-8") as fh:
        fh.write(f"{key}={val}\n")


def _original(dir: Path, key: str) -> str:
    file = dir / "gsettings.orig"
    if not file.exists():
        return ""
    for line in file.read_text(encoding="utf-8").splitlines():
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1]
    return ""


def apply(rt, tool) -> int:
    tid = tool.id
    applied = ""
    failed = 0
    if rt.platform.command_exists("gsettings") and rt.platform.gnome_session():
        def get(key):
            res = rt.run(["gsettings", "get", *key.split()], capture=True)
            return res.stdout.strip() if res.returncode == 0 else ""
        idle = get("org.gnome.desktop.session idle-delay").replace("uint32", "").strip()
        lock = get("org.gnome.desktop.screensaver lock-enabled")
        sidl = get("org.gnome.desktop.screensaver idle-delay").replace("uint32", "").strip()
        dir = rt.state.action_dir("nosuspend")
        _record_original(rt, dir, "session-idle-delay", idle)
        _record_original(rt, dir, "screensaver-lock-enabled", lock)
        _record_original(rt, dir, "screensaver-idle-delay", sidl)
        if idle != "0" or rt.options.force:
            if not rt.run_step("GNOME session idle-delay=0", ["gsettings", "set", "org.gnome.desktop.session", "idle-delay", "0"]):
                failed += 1
        if lock != "false" or rt.options.force:
            if not rt.run_step("GNOME lock-enabled=false", ["gsettings", "set", "org.gnome.desktop.screensaver", "lock-enabled", "false"]):
                failed += 1
        if sidl != "0" or rt.options.force:
            if not rt.run_step("GNOME screensaver idle-delay=0", ["gsettings", "set", "org.gnome.desktop.screensaver", "idle-delay", "0"]):
                failed += 1
        applied = "gsettings"
    elif rt.platform.command_exists("gsettings") and "GNOME" in rt.env.get("XDG_CURRENT_DESKTOP", ""):
        rt.warn(f"[{tid}] 检测到 GNOME，但当前无可用 D-Bus 会话，跳过 gsettings")
    if not applied and rt.platform.command_exists("xset") and rt.env.get("DISPLAY"):
        for desc, args in [("关闭 X11 Screen Saver", ["xset", "s", "off"]),
                           ("关闭 X11 DPMS", ["xset", "-dpms"]),
                           ("关闭 X11 blanking", ["xset", "s", "noblank"])]:
            if not rt.run_step(desc, args):
                failed += 1
        applied = "xset"
    if not applied:
        rt.info(f"[{tid}] 当前无 GNOME D-Bus 或 X11 DISPLAY，会话级 screen 策略跳过")
        return 0
    if failed:
        rt.error(f"[{tid}] 息屏/锁屏策略有 {failed} 项写入失败（策略：{applied}）")
        return 1
    rt.ok(f"[{tid}] 已关闭息屏与锁屏（策略：{applied}）")
    return 0


def remove(rt, tool) -> int:
    tid = tool.id
    applied = ""
    if rt.platform.command_exists("gsettings") and rt.platform.gnome_session():
        dir = rt.state.action_dir("nosuspend")
        file = dir / "gsettings.orig"
        settings = [
            ("org.gnome.desktop.session idle-delay", "session-idle-delay"),
            ("org.gnome.desktop.screensaver lock-enabled", "screensaver-lock-enabled"),
            ("org.gnome.desktop.screensaver idle-delay", "screensaver-idle-delay"),
        ]
        for spec, key in settings:
            section, name = spec.split()
            val = _original(dir, key) if file.exists() else ""
            if val:
                rt.run(["gsettings", "set", section, name, val])
            else:
                rt.run(["gsettings", "reset", section, name])
        file.unlink(missing_ok=True)
        applied = "gsettings"
    if not applied and rt.platform.command_exists("xset") and rt.env.get("DISPLAY"):
        for args in (["xset", "s", "default"], ["xset", "+dpms"]):
            rt.run(args)
        applied = "xset"
    if not applied:
        rt.info(f"[{tid}] 当前无图形会话，无需还原")
        return 0
    rt.ok(f"[{tid}] 已还原息屏与锁屏策略（策略：{applied}）")
    return 0


def verify(rt, tool) -> int:
    tid = tool.id
    if not rt.platform.command_exists("gsettings") or not rt.platform.gnome_session():
        rt.info(f"[{tid}] 无 GNOME 会话，跳过校验（尽力而为动作）")
        return 0
    def get(*args):
        res = rt.run(["gsettings", "get", *args], capture=True)
        return res.stdout.strip() if res.returncode == 0 else ""
    idle = get("org.gnome.desktop.session", "idle-delay").replace("uint32", "").strip()
    lock = get("org.gnome.desktop.screensaver", "lock-enabled")
    sidl = get("org.gnome.desktop.screensaver", "idle-delay").replace("uint32", "").strip()
    if idle != "0" or lock != "false" or sidl != "0":
        rt.error(f"[{tid}] 息屏/锁屏策略未关闭（idle={idle} lock={lock} sidl={sidl}）")
        return 1
    rt.ok(f"[{tid}] 息屏/锁屏策略校验通过")
    return 0


def status(rt, tool) -> int:
    if not rt.platform.command_exists("gsettings") or not rt.platform.gnome_session():
        print(f"    {tool.id:<22} 无图形会话（策略未生效）")
        return 0
    def get(*args):
        res = rt.run(["gsettings", "get", *args], capture=True)
        return res.stdout.strip() if res.returncode == 0 else ""
    idle = get("org.gnome.desktop.session", "idle-delay").replace("uint32", "").strip()
    lock = get("org.gnome.desktop.screensaver", "lock-enabled")
    print(f"    {tool.id:<22} {'已关闭息屏与锁屏' if idle == '0' and lock == 'false' else f'未关闭（idle={idle} lock={lock}）'}")
    return 0
