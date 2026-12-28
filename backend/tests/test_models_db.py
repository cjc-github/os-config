from __future__ import annotations

import json
from pathlib import Path

import pytest

from os_config.db import (
    DbError,
    build_database,
    ensure_database,
    load_sources,
    parse_profile_file,
    read_deployments,
    read_tools,
)
from os_config.models import ToolSpec, validate_dataset


def write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


def test_build_db_roundtrip(tmp_path):
    src = tmp_path / "deployments"
    src.mkdir()
    write_json(src / "catalog.json", {
        "schema_version": 1, "kind": "catalog", "tools": {
            "ca-certificates": {"type": "package", "backend": "apt",
                                "packages": "ca-certificates", "platforms": ["linux", "win"],
                                "win_backend": "builtin"},
            "curl": {"type": "package", "backend": "apt", "packages": "curl",
                     "commands": "curl", "deps": ["ca-certificates"],
                     "platforms": ["linux", "win"], "win_backend": "builtin"},
            "git": {"type": "config", "action": "git", "deps": ["curl"],
                    "artifacts": ["~/.gitconfig", "~/.config/git/config"],
                    "platforms": ["linux", "win"]},
        },
    })
    write_json(src / "minimal.json", {
        "schema_version": 1, "kind": "deployment", "name": "minimal",
        "desc": "min", "extends": "", "tools": ["@core", "git"],
    })
    write_json(src / "core.json", {
        "schema_version": 1, "kind": "deployment", "name": "core",
        "desc": "core", "extends": "minimal", "tools": ["curl"],
    })
    # add group? catalog tools need group core for @core; set on ca-certificates/curl below
    # rewrite catalog with groups
    cat = json.loads((src / "catalog.json").read_text())
    cat["tools"]["ca-certificates"]["group"] = "core"
    cat["tools"]["curl"]["group"] = "core"
    write_json(src / "catalog.json", cat)

    db = tmp_path / "data" / "db.sqlite"
    result = build_database(src, db)
    assert result.tools == 3
    assert result.deployments == 2
    tools = {t.id: t for t in read_tools(db)}
    assert [t.id for t in read_tools(db)] == ["ca-certificates", "curl", "git"]
    assert tools["git"].artifacts == ["~/.gitconfig", "~/.config/git/config"]
    assert tools["curl"].deps == ["ca-certificates"]
    assert tools["ca-certificates"].sudo is False
    deps = read_deployments(db)
    # 部署顺序按 JSON 文件名排序：core.json 在 minimal.json 前
    assert [d.name for d in deps] == ["core", "minimal"]
    assert deps[1].tools == ["@core", "git"]


def test_ensure_rebuilds_only_when_source_changes(tmp_path):
    src = tmp_path / "deployments"
    src.mkdir()
    write_json(src / "catalog.json", {
        "schema_version": 1, "kind": "catalog", "tools": {
            "curl": {"type": "package", "backend": "apt", "packages": "curl"},
        },
    })
    db = tmp_path / "db.sqlite"
    assert ensure_database(src, db).rebuilt is True
    assert ensure_database(src, db).rebuilt is False
    write_json(src / "extra.json", {
        "schema_version": 1, "kind": "deployment", "name": "x", "tools": ["curl"],
    })
    assert ensure_database(src, db).rebuilt is True
    assert [d.name for d in read_deployments(db)] == ["x"]


def test_invalid_catalog_rejected(tmp_path):
    src = tmp_path / "deployments"
    src.mkdir()
    cases = [
        {"Bad": {"type": "package", "backend": "apt", "packages": "x"}},
        {"x": {"type": "package", "backend": "brew", "packages": "x"}},
        {"x": {"type": "package", "backend": "apt"}},
        {"x": {"type": "package", "backend": "apt", "packages": "x", "bogus": 1}},
        {"x": {"type": "package", "backend": "apt", "packages": "x", "track": "pin"}},
        {"x": {"type": "config"}},
        {"x": {"type": "config", "action": "../evil"}},
        {"x": {"type": "package", "backend": "apt", "packages": "x", "deps": ["nope"]}},
        {"x": {"type": "package", "backend": "winget", "packages": "X",
               "platforms": ["linux", "win"]}},
    ]
    db = tmp_path / "db.sqlite"
    for tools in cases:
        with pytest.raises(DbError):
            write_json(src / "catalog.json", {
                "schema_version": 1, "kind": "catalog", "tools": tools,
            })
            build_database(src, db)
    assert not db.exists()


def test_duplicate_json_keys_and_deployments_rejected(tmp_path):
    src = tmp_path / "deployments"
    src.mkdir()
    (src / "catalog.json").write_text(
        '{"schema_version":1,"kind":"catalog","tools":{"x":{"type":"package","backend":"apt","packages":"x"},"x":{"type":"package","backend":"apt","packages":"y"}}}',
        encoding="utf-8",
    )
    with pytest.raises(DbError):
        load_sources(src)
    write_json(src / "catalog.json", {
        "schema_version": 1, "kind": "catalog", "tools": {
            "x": {"type": "package", "backend": "apt", "packages": "x"},
        },
    })
    write_json(src / "a.json", {"schema_version": 1, "kind": "deployment", "name": "dup", "tools": ["x"]})
    write_json(src / "b.json", {"schema_version": 1, "kind": "deployment", "name": "dup", "tools": ["x"]})
    with pytest.raises(DbError):
        load_sources(src)


def test_parse_profile_file(tmp_path):
    p = tmp_path / "exported.json"
    write_json(p, {
        "schema_version": 1, "kind": "deployment", "name": "exported",
        "desc": "e", "tools": ["git", "curl"], "params": {"A": "b"},
    })
    dep = parse_profile_file(p)
    assert dep.name == "exported"
    assert dep.tools == ["git", "curl"]
    assert dep.params == {"A": "b"}
    write_json(p, {"schema_version": 1, "kind": "catalog", "tools": {}})
    with pytest.raises(DbError):
        parse_profile_file(p)
