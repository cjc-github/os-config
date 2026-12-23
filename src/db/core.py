"""部署 JSON 的校验、SQLite 构建与查询。

JSON 是唯一事实来源，SQLite 是每次 clone/变更后的构建产物。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import tempfile
from datetime import datetime, timezone
from pathlib import Path

SCHEMA_VERSION = 1
DB_SCHEMA_PATH = Path(__file__).with_name("schema.sql")

_TOOL_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")
_ACTION_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]*$")
_BAD_CHARS = ("\x00", "\x1f", "\n", "\r")

_VALID_BACKENDS = {"apt", "npm", "snap", "winget", "builtin"}
_WIN_BACKENDS = {"winget", "builtin", "npm"}

_TOOL_DEFAULTS = {
    "backend": "",
    "packages": "",
    "version": "",
    "commands": "",
    "track": "latest",
    "deps": [],
    "desc": "",
    "group": "misc",
    "action": "",
    "artifacts": [],
    "sudo": False,
    "platforms": ["linux"],
    "win_backend": "",
    "win_packages": "",
    "win_commands": "",
    "win_version": "",
    "win_artifacts": [],
    "win_deps": [],
    "win_action": "",
}
_TOOL_FIELDS = {"type", *(_TOOL_DEFAULTS.keys())}
_WIN_FIELDS = {"win_backend", "win_packages", "win_commands", "win_version", "win_artifacts", "win_deps", "win_action"}
_LIST_FIELDS = {"deps", "artifacts", "platforms", "win_artifacts", "win_deps"}
_STR_FIELDS = _TOOL_FIELDS - _LIST_FIELDS - {"sudo"}
_DEPLOYMENT_FIELDS = {"schema_version", "kind", "name", "desc", "extends", "tools", "params"}
_CATALOG_FIELDS = {"schema_version", "kind", "tools"}


class DbError(ValueError):
    """部署源数据非法或数据库读写失败。"""


def _check_str(value, what: str, *, allow_empty: bool = True) -> str:
    if not isinstance(value, str):
        raise DbError(f"{what} 必须是字符串")
    if not allow_empty and value == "":
        raise DbError(f"{what} 不能为空")
    for ch in _BAD_CHARS:
        if ch in value:
            raise DbError(f"{what} 不能包含控制字符 {ch!r}")
    return value


def _check_str_list(value, what: str) -> list[str]:
    if not isinstance(value, list):
        raise DbError(f"{what} 必须是字符串数组")
    out = []
    for item in value:
        out.append(_check_str(item, what, allow_empty=False))
    return out


def _normalize_tool(tool_id: str, raw: dict) -> dict:
    if not isinstance(tool_id, str) or not _TOOL_ID_RE.fullmatch(tool_id):
        raise DbError(f"catalog 非法工具标识：{tool_id!r}")
    if not isinstance(raw, dict):
        raise DbError(f"catalog [{tool_id}] 必须是对象")
    unknown = set(raw) - _TOOL_FIELDS
    if unknown:
        raise DbError(f"catalog [{tool_id}] 未知字段：{sorted(unknown)[0]}")
    if "type" not in raw:
        raise DbError(f"catalog [{tool_id}] 缺少 type")
    tool = {"id": tool_id}
    for key, default in _TOOL_DEFAULTS.items():
        value = raw.get(key, default)
        if key in _LIST_FIELDS:
            if isinstance(value, tuple):
                value = list(value)
            value = _check_str_list(value, f"catalog [{tool_id}].{key}")
        elif key == "sudo":
            if isinstance(value, bool):
                value = value
            elif isinstance(value, int) and value in (0, 1):
                value = bool(value)
            else:
                raise DbError(f"catalog [{tool_id}].sudo 必须是布尔值")
        else:
            value = _check_str(value, f"catalog [{tool_id}].{key}")
        tool[key] = value
    tool["type"] = _check_str(raw["type"], f"catalog [{tool_id}].type", allow_empty=False)
    for p in tool["platforms"]:
        if p not in ("linux", "win"):
            raise DbError(f"catalog [{tool_id}] platforms 非法：{p}（应为 linux/win/linux,win）")
    if len(set(tool["platforms"])) != len(tool["platforms"]):
        raise DbError(f"catalog [{tool_id}] platforms 含重复值")
    return tool


def _validate_tools(tools: list[dict]) -> None:
    by_id = {t["id"]: t for t in tools}
    for tool in tools:
        tid = tool["id"]
        typ = tool["type"]
        if typ == "package":
            if tool["backend"] not in _VALID_BACKENDS:
                raise DbError(
                    f"catalog [{tid}] backend 非法：{tool['backend'] or '<空>'}（应为 apt/npm/snap/winget/builtin）")
            if not tool["packages"]:
                raise DbError(f"catalog [{tid}] 缺少 packages")
        elif typ == "config":
            if not tool["action"]:
                raise DbError(f"catalog [{tid}] 缺少 action")
            if not _ACTION_RE.fullmatch(tool["action"]):
                raise DbError(f"catalog [{tid}] action 非法：{tool['action']}（仅允许小写字母、数字、_、-）")
        else:
            raise DbError(f"catalog [{tid}] type 非法：{typ or '<空>'}（应为 package/config）")

        if tool["track"] not in ("latest", "pin"):
            raise DbError(f"catalog [{tid}] track 非法：{tool['track']}")
        if tool["track"] == "pin" and not tool["version"]:
            raise DbError(f"catalog [{tid}] track=pin 但缺少 version")

        for dep in tool["deps"]:
            if dep not in by_id:
                raise DbError(f"catalog [{tid}] 依赖未定义的工具：{dep}")
        for dep in tool["win_deps"]:
            if dep not in by_id:
                raise DbError(f"catalog [{tid}] win_deps 依赖未定义的工具：{dep}")

        if tool["win_backend"] and tool["win_backend"] not in _WIN_BACKENDS:
            raise DbError(f"catalog [{tid}] win_backend 非法：{tool['win_backend']}（应为 winget/builtin/npm）")
        if tool["win_action"] and not _ACTION_RE.fullmatch(tool["win_action"]):
            raise DbError(f"catalog [{tid}] win_action 非法：{tool['win_action']}（仅允许小写字母、数字、_、-）")

        if typ == "package" and "win" in tool["platforms"]:
            eff = tool["win_backend"] or tool["backend"]
            if eff not in _WIN_BACKENDS:
                raise DbError(
                    f"catalog [{tid}] platforms 含 win 且有效 backend={eff or '<空>'}，缺少 win_backend")
            if eff == "winget":
                if tool["win_backend"] != "winget":
                    raise DbError(f"catalog [{tid}] platforms 含 win 且有效 backend=winget，缺少 win_backend")
                if not tool["win_packages"]:
                    raise DbError(f"catalog [{tid}] 声明了 win_backend=winget 但缺少 win_packages")
            elif eff == "builtin" and tool["win_backend"] != "builtin":
                raise DbError(f"catalog [{tid}] platforms 含 win 且有效 backend=builtin，缺少 win_backend=builtin")


def _normalize_deployment(raw: dict, source_name: str) -> dict:
    if not isinstance(raw, dict):
        raise DbError(f"deployment 文件 {source_name} 必须是对象")
    unknown = set(raw) - _DEPLOYMENT_FIELDS
    if unknown:
        raise DbError(f"deployment {source_name} 未知字段：{sorted(unknown)[0]}")
    name = raw.get("name")
    if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
        raise DbError(f"profile 名称非法：{source_name}（{name!r}）")
    desc = _check_str(raw.get("desc", ""), f"profile [{name}].desc")
    extends = _check_str(raw.get("extends", ""), f"profile [{name}].extends")
    tools = raw.get("tools", [])
    if not isinstance(tools, list):
        raise DbError(f"profile [{name}].tools 必须是字符串数组")
    tools = [_check_str(t, f"profile [{name}].tools", allow_empty=False) for t in tools]
    params = raw.get("params", {})
    if not isinstance(params, dict):
        raise DbError(f"profile [{name}].params 必须是对象")
    norm_params = {}
    for k, v in params.items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise DbError(f"profile [{name}].params 必须是字符串映射")
        norm_params[k] = v
    return {
        "name": name,
        "desc": desc,
        "extends": extends,
        "tools": tools,
        "params": norm_params,
        "source": source_name,
    }


def _load_json_file(path: Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise DbError(f"无法读取部署 JSON：{path}（{exc}）") from None
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DbError(f"部署 JSON 格式错误：{path}（{exc}）") from None
    if not isinstance(data, dict):
        raise DbError(f"部署 JSON 顶层必须是对象：{path}")
    return data


def list_json_files(source_dir: Path) -> list[Path]:
    source_dir = Path(source_dir)
    if not source_dir.is_dir():
        raise DbError(f"部署目录不存在：{source_dir}")
    files = sorted(p for p in source_dir.glob("*.json") if p.is_file())
    if not files:
        raise DbError(f"部署目录为空：{source_dir}")
    return files


def source_fingerprint(source_dir: Path) -> str:
    h = hashlib.sha256()
    for path in list_json_files(source_dir):
        h.update(path.name.encode("utf-8"))
        h.update(b"\0")
        h.update(path.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def load_sources(source_dir: Path, catalog_only: bool = False) -> tuple[list[dict], list[dict]]:
    tools: list[dict] = []
    deployments: list[dict] = []
    seen_tools: set[str] = set()
    seen_deployments: set[str] = set()
    for path in list_json_files(source_dir):
        data = _load_json_file(path)
        version = data.get("schema_version")
        if version != SCHEMA_VERSION:
            raise DbError(f"{path.name}: 不支持的 schema_version={version!r}（应为 {SCHEMA_VERSION}）")
        kind = data.get("kind")
        if kind == "catalog":
            unknown = set(data) - _CATALOG_FIELDS
            if unknown:
                raise DbError(f"{path.name}: catalog 未知字段：{sorted(unknown)[0]}")
            raw_tools = data.get("tools")
            if not isinstance(raw_tools, dict):
                raise DbError(f"{path.name}: catalog.tools 必须是对象")
            for tid, raw in raw_tools.items():
                if tid in seen_tools:
                    raise DbError(f"catalog 工具重复定义：{tid}（{path.name}）")
                seen_tools.add(tid)
                tools.append(_normalize_tool(tid, raw))
        elif kind == "deployment":
            if catalog_only:
                continue
            dep = _normalize_deployment(data, path.name)
            if dep["name"] in seen_deployments:
                raise DbError(f"profile 重名：{dep['name']}（{path.name}）")
            seen_deployments.add(dep["name"])
            deployments.append(dep)
        else:
            raise DbError(f"{path.name}: 未知 kind={kind!r}（应为 catalog/deployment）")
    if not tools:
        raise DbError(f"部署目录没有 catalog：{source_dir}")
    _validate_tools(tools)
    return tools, deployments


def parse_profile_file(path: Path) -> dict:
    data = _load_json_file(Path(path))
    if data.get("schema_version") != SCHEMA_VERSION:
        raise DbError(f"{Path(path).name}: 不支持的 schema_version={data.get('schema_version')!r}（应为 {SCHEMA_VERSION}）")
    if data.get("kind") != "deployment":
        raise DbError(f"{Path(path).name}: 不是 deployment JSON")
    dep = _normalize_deployment(data, Path(path).name)
    return dep


def _db_is_current(db_path: Path, source_dir: Path) -> bool:
    if not db_path.is_file():
        return False
    try:
        conn = sqlite3.connect(str(db_path))
    except sqlite3.Error:
        return False
    try:
        row = conn.execute("SELECT value FROM meta WHERE key = 'source_hash'").fetchone()
        ver = conn.execute("PRAGMA user_version").fetchone()
        return bool(row) and row[0] == source_fingerprint(source_dir) and ver and ver[0] == SCHEMA_VERSION
    except sqlite3.Error:
        return False
    finally:
        conn.close()


def ensure_db(source_dir: Path, db_path: Path) -> bool:
    """确保数据库存在且与源 JSON 同步；返回是否发生了重建。"""
    source_dir = Path(source_dir)
    db_path = Path(db_path)
    if _db_is_current(db_path, source_dir):
        return False
    build_db(source_dir, db_path)
    return True


def build_db(source_dir: Path, db_path: Path, catalog_only: bool = False) -> dict:
    source_dir = Path(source_dir)
    db_path = Path(db_path)
    tools, deployments = load_sources(source_dir, catalog_only=catalog_only)
    fingerprint = source_fingerprint(source_dir)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    schema = DB_SCHEMA_PATH.read_text(encoding="utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{db_path.name}.", suffix=".tmp", dir=str(db_path.parent))
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        conn = sqlite3.connect(str(tmp))
        try:
            conn.executescript(schema)
            for ord_, tool in enumerate(tools):
                conn.execute(
                    "INSERT INTO tools (ord, id, type, backend, packages, version, commands, track, "
                    "desc, group_name, action, sudo, platforms, win_backend, win_packages, "
                    "win_commands, win_version, win_action) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        ord_, tool["id"], tool["type"], tool["backend"], tool["packages"],
                        tool["version"], tool["commands"], tool["track"], tool["desc"],
                        tool["group"], tool["action"], 1 if tool["sudo"] else 0,
                        " ".join(tool["platforms"]), tool["win_backend"], tool["win_packages"],
                        tool["win_commands"], tool["win_version"], tool["win_action"],
                    ),
                )
                for i, dep in enumerate(tool["deps"]):
                    conn.execute("INSERT INTO tool_deps (tool_id, kind, ord, dep) VALUES (?,?,?,?)",
                                 (tool["id"], "linux", i, dep))
                for i, dep in enumerate(tool["win_deps"]):
                    conn.execute("INSERT INTO tool_deps (tool_id, kind, ord, dep) VALUES (?,?,?,?)",
                                 (tool["id"], "win", i, dep))
                for i, path in enumerate(tool["artifacts"]):
                    conn.execute("INSERT INTO tool_artifacts (tool_id, kind, ord, path) VALUES (?,?,?,?)",
                                 (tool["id"], "linux", i, path))
                for i, path in enumerate(tool["win_artifacts"]):
                    conn.execute("INSERT INTO tool_artifacts (tool_id, kind, ord, path) VALUES (?,?,?,?)",
                                 (tool["id"], "win", i, path))
            for ord_, dep in enumerate(deployments):
                conn.execute(
                    "INSERT INTO deployments (ord, name, desc, extends, params) VALUES (?,?,?,?,?)",
                    (ord_, dep["name"], dep["desc"], dep["extends"],
                     json.dumps(dep["params"], ensure_ascii=False, sort_keys=True)),
                )
                for i, token in enumerate(dep["tools"]):
                    conn.execute(
                        "INSERT INTO deployment_tools (deployment, ord, token) VALUES (?,?,?)",
                        (dep["name"], i, token),
                    )
            meta = {
                "schema_version": str(SCHEMA_VERSION),
                "source_hash": fingerprint,
                "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            }
            conn.executemany("INSERT INTO meta (key, value) VALUES (?, ?)", meta.items())
            conn.commit()
        finally:
            conn.close()
        os.replace(tmp, db_path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return {"tools": len(tools), "deployments": len(deployments), "db": str(db_path), "rebuilt": True}


def _read_children(conn: sqlite3.Connection, table: str, kind_col: bool) -> dict[tuple[str, str], list[str]]:
    result: dict[tuple[str, str], list[str]] = {}
    if kind_col:
        rows = conn.execute(f"SELECT tool_id, kind, { 'dep' if table == 'tool_deps' else 'path' } FROM {table} ORDER BY tool_id, kind, ord")
    else:
        rows = conn.execute(f"SELECT tool_id, 'linux', { 'dep' if table == 'tool_deps' else 'path' } FROM {table} ORDER BY tool_id, ord")
    for tool_id, kind, value in rows:
        result.setdefault((tool_id, kind), []).append(value)
    return result


def read_tools(db_path: Path) -> list[dict]:
    conn = sqlite3.connect(str(Path(db_path)))
    conn.row_factory = sqlite3.Row
    try:
        deps = _read_children(conn, "tool_deps", True)
        arts = _read_children(conn, "tool_artifacts", True)
        rows = conn.execute("SELECT * FROM tools ORDER BY ord").fetchall()
        out = []
        for r in rows:
            tid = r["id"]
            out.append({
                "id": tid,
                "type": r["type"],
                "backend": r["backend"],
                "packages": r["packages"],
                "version": r["version"],
                "commands": r["commands"],
                "track": r["track"],
                "deps": " ".join(deps.get((tid, "linux"), [])),
                "desc": r["desc"],
                "group": r["group_name"],
                "action": r["action"],
                "artifacts": " ".join(arts.get((tid, "linux"), [])),
                "sudo": r["sudo"],
                "platforms": r["platforms"],
                "win_backend": r["win_backend"],
                "win_packages": r["win_packages"],
                "win_commands": r["win_commands"],
                "win_version": r["win_version"],
                "win_artifacts": " ".join(arts.get((tid, "win"), [])),
                "win_deps": " ".join(deps.get((tid, "win"), [])),
                "win_action": r["win_action"],
            })
        return out
    finally:
        conn.close()


def read_deployments(db_path: Path) -> list[dict]:
    conn = sqlite3.connect(str(Path(db_path)))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute("SELECT * FROM deployments ORDER BY ord").fetchall()
        tokens: dict[str, list[str]] = {}
        for t in conn.execute("SELECT deployment, token FROM deployment_tools ORDER BY deployment, ord"):
            tokens.setdefault(t["deployment"], []).append(t["token"])
        out = []
        for r in rows:
            name = r["name"]
            out.append({
                "name": name,
                "desc": r["desc"],
                "extends": r["extends"],
                "tools": ", ".join(tokens.get(name, [])),
                "params": json.loads(r["params"] or "{}"),
            })
        return out
    finally:
        conn.close()
