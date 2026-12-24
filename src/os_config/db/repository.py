"""部署 JSON 校验、SQLite 构建与查询（SQLAlchemy 2.0）。"""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from pydantic import ValidationError
from sqlalchemy import create_engine, select
from sqlalchemy.engine import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ..models import (
    SCHEMA_VERSION,
    DeploymentSpec,
    ToolSpec,
    validate_dataset,
)
from .models import (
    Base,
    DeploymentRow,
    DeploymentToolRow,
    MetaRow,
    ToolArtifactRow,
    ToolDepRow,
    ToolRow,
)


class DbError(ValueError):
    pass


class CatalogTool(ToolSpec):
    id: str


@dataclass
class BuiltDb:
    db_file: Path
    tools: int
    deployments: int
    rebuilt: bool = True


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise DbError(f"JSON 键重复：{key}")
        out[key] = value
    return out


def _load_json(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise DbError(f"无法读取部署 JSON：{path}（{exc}）") from None
    try:
        data = json.loads(text, object_pairs_hook=_no_duplicate_keys)
    except DbError as exc:
        raise DbError(f"{path.name}: {exc}") from None
    except json.JSONDecodeError as exc:
        raise DbError(f"部署 JSON 格式错误：{path}（{exc}）") from None
    if not isinstance(data, dict):
        raise DbError(f"部署 JSON 顶层必须是对象：{path}")
    return data


def source_files(source_dir: Path) -> list[Path]:
    source_dir = Path(source_dir)
    if not source_dir.is_dir():
        raise DbError(f"部署目录不存在：{source_dir}")
    files = sorted(p for p in source_dir.glob("*.json") if p.is_file())
    if not files:
        raise DbError(f"部署目录为空：{source_dir}")
    return files


def source_fingerprint(source_dir: Path) -> str:
    h = hashlib.sha256()
    for path in source_files(source_dir):
        h.update(path.name.encode("utf-8"))
        h.update(b"\0")
        h.update(path.read_bytes())
        h.update(b"\0")
    return h.hexdigest()


def load_sources(source_dir: Path) -> tuple[list[CatalogTool], list[DeploymentSpec]]:
    tools: list[tuple[str, ToolSpec]] = []
    deployments: list[DeploymentSpec] = []
    seen_tools: set[str] = set()
    for path in source_files(source_dir):
        data = _load_json(path)
        if data.get("schema_version") != SCHEMA_VERSION:
            raise DbError(f"{path.name}: 不支持的 schema_version={data.get('schema_version')!r}（应为 {SCHEMA_VERSION}）")
        kind = data.get("kind")
        if kind == "catalog":
            unknown = set(data) - {"schema_version", "kind", "tools"}
            if unknown:
                raise DbError(f"{path.name}: catalog 未知字段：{sorted(unknown)[0]}")
            raw_tools = data.get("tools")
            if not isinstance(raw_tools, dict):
                raise DbError(f"{path.name}: catalog.tools 必须是对象")
            for tid, raw in raw_tools.items():
                if tid in seen_tools:
                    raise DbError(f"catalog 工具重复定义：{tid}（{path.name}）")
                seen_tools.add(tid)
                try:
                    spec = ToolSpec.model_validate(raw)
                except ValidationError as exc:
                    msg = exc.errors()[0]["msg"]
                    raise DbError(f"catalog [{tid}] {msg}") from None
                tools.append((tid, spec))
        elif kind == "deployment":
            payload = {k: v for k, v in data.items() if k not in ("schema_version", "kind")}
            payload["source"] = path.name
            try:
                dep = DeploymentSpec.model_validate(payload)
            except ValidationError as exc:
                msg = exc.errors()[0]["msg"]
                raise DbError(f"profile {path.name} {msg}") from None
            deployments.append(dep)
        else:
            raise DbError(f"{path.name}: 未知 kind={kind!r}（应为 catalog/deployment）")
    if not tools:
        raise DbError(f"部署目录没有 catalog：{source_dir}")
    try:
        validate_dataset(tools, deployments)
    except ValueError as exc:
        raise DbError(str(exc)) from None
    catalog = [CatalogTool(id=tid, **spec.model_dump()) for tid, spec in tools]
    return catalog, deployments


def _engine(db_file: Path) -> Engine:
    return create_engine(f"sqlite:///{Path(db_file)}", future=True)


def _is_current(source_dir: Path, db_file: Path) -> bool:
    db_file = Path(db_file)
    if not db_file.is_file():
        return False
    try:
        engine = _engine(db_file)
        try:
            with Session(engine) as session:
                row = session.get(MetaRow, "source_hash")
                if row is None or row.value != source_fingerprint(source_dir):
                    return False
                sv = session.get(MetaRow, "schema_version")
                return sv is not None and sv.value == str(SCHEMA_VERSION)
        finally:
            engine.dispose()
    except (SQLAlchemyError, OSError):
        return False


def build_database(source_dir: Path, db_file: Path) -> BuiltDb:
    source_dir = Path(source_dir)
    db_file = Path(db_file)
    tools, deployments = load_sources(source_dir)
    fingerprint = source_fingerprint(source_dir)
    db_file.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{db_file.name}.", suffix=".tmp", dir=str(db_file.parent))
    os.close(fd)
    tmp = Path(tmp_name)
    try:
        engine = _engine(tmp)
        try:
            Base.metadata.create_all(engine)
            with Session(engine) as session:
                for ord_, tool in enumerate(tools):
                    session.add(ToolRow(
                        ord=ord_, id=tool.id, type=tool.type, backend=tool.backend,
                        packages=tool.packages, version=tool.version, commands=tool.commands,
                        track=tool.track, desc=tool.desc, group_name=tool.group,
                        action=tool.action, sudo=1 if tool.sudo else 0,
                        platforms=" ".join(tool.platforms), win_backend=tool.win_backend,
                        win_packages=tool.win_packages, win_commands=tool.win_commands,
                        win_version=tool.win_version, win_action=tool.win_action,
                    ))
                    for i, dep in enumerate(tool.deps):
                        session.add(ToolDepRow(tool_id=tool.id, kind="linux", ord=i, dep=dep))
                    for i, dep in enumerate(tool.win_deps):
                        session.add(ToolDepRow(tool_id=tool.id, kind="win", ord=i, dep=dep))
                    for i, path in enumerate(tool.artifacts):
                        session.add(ToolArtifactRow(tool_id=tool.id, kind="linux", ord=i, path=path))
                    for i, path in enumerate(tool.win_artifacts):
                        session.add(ToolArtifactRow(tool_id=tool.id, kind="win", ord=i, path=path))
                for ord_, dep in enumerate(deployments):
                    session.add(DeploymentRow(
                        ord=ord_, name=dep.name, desc=dep.desc, extends=dep.extends,
                        params=json.dumps(dep.params, ensure_ascii=False, sort_keys=True),
                    ))
                    for i, token in enumerate(dep.tools):
                        session.add(DeploymentToolRow(deployment=dep.name, ord=i, token=token))
                meta = {
                    "schema_version": str(SCHEMA_VERSION),
                    "source_hash": fingerprint,
                    "built_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                }
                for k, v in meta.items():
                    session.add(MetaRow(key=k, value=v))
                session.commit()
        finally:
            engine.dispose()
        os.replace(tmp, db_file)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return BuiltDb(db_file=db_file, tools=len(tools), deployments=len(deployments))


def ensure_database(source_dir: Path, db_file: Path) -> BuiltDb:
    source_dir = Path(source_dir)
    db_file = Path(db_file)
    if _is_current(source_dir, db_file):
        return BuiltDb(db_file=db_file, tools=0, deployments=0, rebuilt=False)
    return build_database(source_dir, db_file)


def read_tools(db_file: Path) -> list[CatalogTool]:
    engine = _engine(db_file)
    try:
        with Session(engine) as session:
            deps: dict[tuple[str, str], list[str]] = {}
            for row in session.scalars(select(ToolDepRow).order_by(ToolDepRow.tool_id, ToolDepRow.kind, ToolDepRow.ord)):
                deps.setdefault((row.tool_id, row.kind), []).append(row.dep)
            arts: dict[tuple[str, str], list[str]] = {}
            for row in session.scalars(select(ToolArtifactRow).order_by(ToolArtifactRow.tool_id, ToolArtifactRow.kind, ToolArtifactRow.ord)):
                arts.setdefault((row.tool_id, row.kind), []).append(row.path)
            out: list[CatalogTool] = []
            for row in session.scalars(select(ToolRow).order_by(ToolRow.ord)):
                out.append(CatalogTool(
                    id=row.id, type=row.type, backend=row.backend, packages=row.packages,
                    version=row.version, commands=row.commands, track=row.track,
                    deps=deps.get((row.id, "linux"), []), desc=row.desc,
                    group=row.group_name, action=row.action,
                    artifacts=arts.get((row.id, "linux"), []), sudo=bool(row.sudo),
                    platforms=row.platforms.split(), win_backend=row.win_backend,
                    win_packages=row.win_packages, win_commands=row.win_commands,
                    win_version=row.win_version,
                    win_artifacts=arts.get((row.id, "win"), []),
                    win_deps=deps.get((row.id, "win"), []), win_action=row.win_action,
                ))
            return out
    finally:
        engine.dispose()


def read_deployments(db_file: Path) -> list[DeploymentSpec]:
    engine = _engine(db_file)
    try:
        with Session(engine) as session:
            tokens: dict[str, list[str]] = {}
            for row in session.scalars(select(DeploymentToolRow).order_by(DeploymentToolRow.deployment, DeploymentToolRow.ord)):
                tokens.setdefault(row.deployment, []).append(row.token)
            out = []
            for row in session.scalars(select(DeploymentRow).order_by(DeploymentRow.ord)):
                out.append(DeploymentSpec(
                    name=row.name, desc=row.desc, extends=row.extends,
                    tools=tokens.get(row.name, []), params=json.loads(row.params or "{}"),
                ))
            return out
    finally:
        engine.dispose()


def parse_profile_file(path: Path) -> DeploymentSpec:
    data = _load_json(Path(path))
    if data.get("schema_version") != SCHEMA_VERSION:
        raise DbError(f"{Path(path).name}: 不支持的 schema_version={data.get('schema_version')!r}（应为 {SCHEMA_VERSION}）")
    if data.get("kind") != "deployment":
        raise DbError(f"{Path(path).name}: 不是 deployment JSON")
    payload = {k: v for k, v in data.items() if k not in ("schema_version", "kind")}
    payload["source"] = Path(path).name
    try:
        return DeploymentSpec.model_validate(payload)
    except ValidationError as exc:
        raise DbError(f"profile JSON 无法解析：{path}（{exc.errors()[0]['msg']}）") from None
