"""Node.js 版本管理器与 npm 配置动作（Linux nvm / Windows fnm）。"""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path


def _defaults(rt, tid: str) -> dict | None:
    nvm_version = rt.env.get("NVM_VERSION") or "v0.40.1"
    major = rt.env.get("NODE_LTS_MAJOR") or "22"
    node_version = rt.env.get("NODE_VERSION") or ""
    registry = rt.env.get("NPM_REGISTRY") or ""
    if not major.isdigit():
        rt.error("NODE_LTS_MAJOR 必须是数字")
        return None
    if node_version and not re.fullmatch(r"v?[0-9]+\.[0-9]+\.[0-9]+", node_version):
        rt.error("NODE_VERSION 必须为空或完整版本号（如 22.18.0）")
        return None
    return {"nvm": nvm_version, "major": major, "node": node_version, "registry": registry}


def _nvm_dir(rt) -> Path:
    return rt.platform.home / ".nvm"


def _nvm_run(rt, command: str, capture: bool = False):
    nvm_dir = _nvm_dir(rt)
    script = f'. "$NVM_DIR/nvm.sh" && {command}'
    return rt.run(["bash", "-c", script], capture=capture,
                  env_extra={"NVM_DIR": str(nvm_dir)})


def _node_path_env(rt) -> dict[str, str]:
    base = _nvm_dir(rt) / "versions" / "node"
    paths: list[str] = []
    if base.is_dir():
        versions = sorted((p for p in base.iterdir() if (p / "bin").is_dir()), key=lambda p: p.name, reverse=True)
        paths = [str(p / "bin") for p in versions]
    old_path = rt.env.get("PATH", "")
    return {"PATH": os.pathsep.join(paths + [old_path]) if paths else old_path, "NVM_DIR": str(_nvm_dir(rt))}


def _node_cmd(rt, args: list[str], capture: bool = False):
    return rt.run(args, capture=capture, env_extra=_node_path_env(rt))


def _npmrc_path(rt) -> Path:
    res = _node_cmd(rt, ["npm", "config", "get", "userconfig"], capture=True)
    p = res.stdout.strip() if res.returncode == 0 else ""
    if p and p not in ("undefined", "null"):
        return Path(p)
    return rt.platform.home / ".npmrc"


def _npmrc_get(file: Path, key: str) -> str:
    if not file.is_file():
        return ""
    for line in file.read_text(encoding="utf-8", errors="replace").splitlines():
        line = line.split(";", 1)[0].strip()
        if line.startswith(f"{key}="):
            return line.split("=", 1)[1]
    return ""


def _npmrc_write_key(file: Path, key: str, val: str) -> bool:
    try:
        lines = file.read_text(encoding="utf-8", errors="replace").splitlines() if file.is_file() else []
        kept = [ln for ln in lines if not ln.startswith(f"{key}=")]
        if val:
            kept.append(f"{key}={val}")
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text("\n".join(kept) + ("\n" if kept else ""), encoding="utf-8")
        return True
    except OSError:
        return False


NPM_KEYS = ["registry", "audit", "fund", "prefer-offline", "fetch-timeout", "fetch-retry-maxtimeout"]


def _record_originals(rt, dir: Path) -> None:
    npmrc = _npmrc_path(rt)
    orig = dir / "npmrc.orig"
    existing_keys = set()
    if orig.exists():
        for line in orig.read_text(encoding="utf-8").splitlines():
            if "=" in line:
                existing_keys.add(line.split("=", 1)[0])
    with orig.open("a", encoding="utf-8") as fh:
        for key in NPM_KEYS:
            if key not in existing_keys:
                fh.write(f"{key}={_npmrc_get(npmrc, key)}\n")
    (dir / "npmrc.path").write_text(str(npmrc), encoding="utf-8")


def _restore_npmrc(rt, dir: Path) -> bool:
    orig = dir / "npmrc.orig"
    if not orig.exists():
        return True
    path_file = dir / "npmrc.path"
    npmrc = Path(path_file.read_text(encoding="utf-8").strip()) if path_file.exists() and path_file.read_text().strip() else _npmrc_path(rt)
    ok = True
    for line in orig.read_text(encoding="utf-8").splitlines():
        if not line or "=" not in line:
            continue
        key, val = line.split("=", 1)
        if not _npmrc_write_key(npmrc, key, val):
            ok = False
    if ok:
        orig.unlink(missing_ok=True)
        path_file.unlink(missing_ok=True)
        rt.ok(f"[nodejs] 已还原 npm 配置")
    return ok


def _set_npm_if_different(rt, key: str, val: str) -> bool:
    res = _node_cmd(rt, ["npm", "config", "get", key], capture=True)
    cur = res.stdout.strip() if res.returncode == 0 else ""
    if cur != val or rt.options.force:
        rt.info(f"  ▸ npm config set {key} {val}")
        res = _node_cmd(rt, ["npm", "config", "set", key, val])
        if res.returncode == 0:
            rt.ok(f"  ✓ npm config set {key} {val}")
            return True
        rt.error(f"  ✗ npm config set {key} {val} (exit={res.returncode})")
        return False
    rt.debug(f"[nodejs] npm config {key} 已是 {val}，跳过")
    return True


def _apply_windows(rt, tool, cfg: dict) -> int:
    tid = tool.id
    if not rt.platform.command_exists("fnm"):
        rt.error(f"[{tid}] 缺少 fnm，请先通过 winget 安装 Schniz.fnm")
        return 1
    spec = cfg["node"].lstrip("v") if cfg["node"] else cfg["major"]
    if rt.run(["fnm", "install", spec]).returncode != 0:
        rt.error(f"[{tid}] fnm install {spec} 失败")
        return 1
    rt.run(["fnm", "default", spec])
    dir = rt.state.action_dir("nodejs")
    _record_originals(rt, dir)
    values = {"registry": cfg["registry"], "audit": "false", "fund": "false",
              "prefer-offline": "true", "fetch-timeout": "120000", "fetch-retry-maxtimeout": "120000"}
    if not rt.platform.command_exists("npm"):
        rt.error(f"[{tid}] npm 不可用")
        return 1
    for key in NPM_KEYS:
        if values[key] and not _set_npm_if_different(rt, key, values[key]):
            return 1
    return 0


def apply(rt, tool) -> int:
    tid = tool.id
    cfg = _defaults(rt, tid)
    if cfg is None:
        return 2
    if rt.platform.is_windows:
        return _apply_windows(rt, tool, cfg)
    nvm_dir = _nvm_dir(rt)
    nvm_sh = nvm_dir / "nvm.sh"
    installed = ""
    if nvm_sh.is_file():
        res = _nvm_run(rt, "nvm --version", capture=True)
        installed = res.stdout.strip().lstrip("v") if res.returncode == 0 else ""
    wanted_nvm = cfg["nvm"].lstrip("v")
    if installed != wanted_nvm or rt.options.force:
        url = f"https://raw.githubusercontent.com/nvm-sh/nvm/{cfg['nvm']}/install.sh"
        fd, installer = tempfile.mkstemp(prefix="os-config-nvm-install-")
        os.close(fd)
        tmp = Path(installer)
        rt.rollback.add_tmpfile(tmp)
        if not rt.retry_cmd(3, 2, ["curl", "-fL#", "-o", str(tmp), url]):
            return 1
        res = rt.run(["bash", str(tmp)], env_extra={"PROFILE": "/dev/null"})
        if res.returncode != 0:
            rt.error(f"[{tid}] 运行 nvm 安装脚本失败")
            return 1
        tmp.unlink(missing_ok=True)
    if not nvm_sh.is_file():
        rt.error(f"[{tid}] nvm 安装后 {nvm_sh} 仍不存在")
        return 1
    if cfg["node"]:
        node_wanted = cfg["node"].lstrip("v")
    else:
        res = _nvm_run(rt, f"nvm version-remote {cfg['major']}", capture=True)
        node_wanted = res.stdout.strip().lstrip("v") if res.returncode == 0 else ""
    if not node_wanted or node_wanted == "N/A":
        rt.error(f"[{tid}] 无法解析目标 Node.js 版本（NODE_VERSION={cfg['node'] or '<空>'} NODE_LTS_MAJOR={cfg['major']}）")
        return 1
    rt.info(f"[{tid}] 目标 Node.js 版本：{node_wanted}")
    current = ""
    res = _node_cmd(rt, ["node", "--version"], capture=True)
    if res.returncode == 0:
        current = res.stdout.strip().lstrip("v")
    if current != node_wanted or rt.options.force:
        if not rt.retry(3, 5, lambda: _nvm_run(rt, f"nvm install {node_wanted}").returncode == 0):
            return 1
    rt.info(f"  ▸ nvm alias default {node_wanted}")
    if _nvm_run(rt, f"nvm alias default {node_wanted}").returncode != 0:
        rt.error(f"  ✗ nvm alias default {node_wanted}")
        return 1
    rt.ok(f"  ✓ nvm alias default {node_wanted}")
    _nvm_run(rt, f"nvm use --silent {node_wanted}")
    if not rt.platform.command_exists("node") and not (_nvm_dir(rt) / "versions" / "node").is_dir():
        rt.error(f"[{tid}] node 不可用")
        return 1
    dir = rt.state.action_dir("nodejs")
    _record_originals(rt, dir)
    values = {"registry": cfg["registry"], "audit": "false", "fund": "false",
              "prefer-offline": "true", "fetch-timeout": "120000", "fetch-retry-maxtimeout": "120000"}
    for key in NPM_KEYS:
        if key == "registry" and not values[key]:
            continue
        if not _set_npm_if_different(rt, key, values[key]):
            return 1
    rt.ok(f"[{tid}] nodejs 完成")
    return 0


def remove(rt, tool) -> int:
    tid = tool.id
    if rt.platform.is_windows:
        return 0
    nvm_dir = _nvm_dir(rt)
    if nvm_dir.exists():
        if not rt.options.force and not rt.confirm(f"[{tid}] 删除 {nvm_dir} 会一并删除其中的 Node 与全局包，确认？"):
            rt.warn(f"[{tid}] 已取消；如需强制删除请加 --force")
            return 100
        # 先还原 npm 配置，再删目录
        dir = rt.state.action_dir("nodejs")
        if not _restore_npmrc(rt, dir):
            return 1
        if not rt.run_step(f"删除 {nvm_dir}", ["rm", "-rf", "--", str(nvm_dir)]):
            return 1
        rt.ok(f"[{tid}] 已移除 nvm/Node（{nvm_dir}）")
    else:
        dir = rt.state.action_dir("nodejs")
        if not _restore_npmrc(rt, dir):
            return 1
        rt.info(f"[{tid}] {nvm_dir} 不存在，无需删除")
    return 0


def verify(rt, tool) -> int:
    tid = tool.id
    cfg = _defaults(rt, tid)
    if cfg is None:
        return 2
    rc = 0
    res = _node_cmd(rt, ["node", "--version"], capture=True)
    if res.returncode != 0:
        rt.error(f"[{tid}] node 不可用")
        rc = 1
    else:
        actual = res.stdout.strip().lstrip("v")
        if cfg["node"] and actual != cfg["node"].lstrip("v"):
            rt.error(f"[{tid}] Node.js 版本 {actual} 与锁定版本 {cfg['node'].lstrip('v')} 不一致")
            rc = 1
        elif not cfg["node"] and actual.split(".")[0] != cfg["major"]:
            rt.error(f"[{tid}] Node.js 主版本 {actual.split('.')[0]} 与 NODE_LTS_MAJOR={cfg['major']} 不一致")
            rc = 1
    res = _node_cmd(rt, ["npm", "--version"], capture=True)
    if res.returncode != 0:
        rt.error(f"[{tid}] npm 不可用")
        rc = 1
    if cfg["registry"]:
        res = _node_cmd(rt, ["npm", "config", "get", "registry"], capture=True)
        cur = res.stdout.strip() if res.returncode == 0 else ""
        if cur != cfg["registry"]:
            rt.error(f"[{tid}] npm registry 不匹配：{cur or '<空>'} != {cfg['registry']}")
            rc = 1
    if rc == 0:
        rt.ok(f"[{tid}] nodejs 校验通过")
    return 1 if rc else 0


def status(rt, tool) -> int:
    nvm_dir = _nvm_dir(rt)
    if not nvm_dir.is_dir():
        print(f"    {tool.id:<22} 未安装（无 {nvm_dir}）")
        return 0
    res = _node_cmd(rt, ["node", "--version"], capture=True)
    v = res.stdout.strip() if res.returncode == 0 else "?"
    print(f"    {tool.id:<22} 已安装（node={v}）")
    return 0
