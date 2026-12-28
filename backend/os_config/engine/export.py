"""export 动词：扫描本机状态导出 deployment JSON。"""

from __future__ import annotations

import json
from pathlib import Path

from .orchestrator import Orchestrator

PARAM_KEYS = [
    "MIRROR_APT_URL", "MIRROR_APT_PORTS_URL", "MIRROR_SKIP_APT", "MIRROR_SKIP_APT_UPDATE",
    "APT_UPGRADE", "PROXY_ENABLED", "PROXY_HOST", "PROXY_PORT", "PROXY_TEST_URL",
    "PROXY_CONNECT_TIMEOUT", "PROXY_MAX_TIME", "NO_PROXY", "GIT_USER_NAME", "GIT_USER_EMAIL",
    "SSH_KEY_TYPE", "JOURNALD_MAX_USE", "NODE_VERSION", "NODE_LTS_MAJOR", "NVM_VERSION", "NPM_REGISTRY",
]


def export_run(rt, output: Path | None = None) -> int:
    out = Path(output) if output else rt.paths.deployments_dir / "exported.json"
    orch = Orchestrator(rt)
    rt.log.section("export：把当前机器状态导出为部署清单")
    installed = []
    config_ids = []
    for tid in rt.tool_order:
        tool = rt.tools[tid]
        if tool.type == "config":
            if rt.state.has(tid):
                config_ids.append(tid)
                installed.append(tid)
        elif orch.backends.is_installed(tool):
            installed.append(tid)
    if not installed:
        rt.warn("未发现已安装的工具或已应用的配置，未生成 profile")
        rt.warn("先执行一次 install，或用 --pick 指定要导出的选择")
        return 1
    rt.info(f"已安装的 catalog 条目：{len(installed) - len(config_ids)} 个包 + {len(config_ids)} 个配置动作")
    ordered = [tid for tid in rt.tool_order if tid in set(installed)]
    out.parent.mkdir(parents=True, exist_ok=True)
    profile_name = out.name[:-5] if out.name.endswith(".json") or out.name.endswith(".conf") else out.name
    params = {k: rt.env[k] for k in PARAM_KEYS if rt.env.get(k)}
    doc = {
        "schema_version": 1,
        "kind": "deployment",
        "name": profile_name,
        "desc": f"由 export 生成（{len(ordered)} 项）",
        "extends": "",
        "tools": ordered,
        "params": params,
    }
    tmp = out.with_name(f".{out.name}.tmp")
    tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(out)
    rt.ok(f"已导出 {len(ordered)} 项 → {out}")
    rt.info("新机器复刻：cp backend/os_config/config/user.env.example backend/os_config/config/user.env（按导出参数核对）")
    rt.info(f"            os-config install --profile {profile_name}")
    for tid in ordered:
        print(f"  {tid:<14} {rt.tools[tid].desc}")
    return 0
