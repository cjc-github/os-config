"""配置动作注册表。"""

from __future__ import annotations

from importlib import import_module

_ACTIONS = {
    "git": "os_config.actions.git",
    "proxy": "os_config.actions.proxy",
    "ssh": "os_config.actions.ssh",
    "mirrors": "os_config.actions.mirrors",
    "syslog": "os_config.actions.syslog",
    "nosuspend": "os_config.actions.nosuspend",
    "nodejs": "os_config.actions.nodejs",
}


class ActionError(RuntimeError):
    pass


def get_action(name: str):
    module_path = _ACTIONS.get(name)
    if module_path is None:
        raise ActionError(f"动作脚本不存在：{name}")
    return import_module(module_path)
