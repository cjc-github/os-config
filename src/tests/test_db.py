import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from db import core


def write_catalog(dir_path: Path, tools: dict, name: str = "catalog.json") -> None:
    (dir_path / name).write_text(json.dumps({
        "schema_version": 1, "kind": "catalog", "tools": tools,
    }, ensure_ascii=False), encoding="utf-8")


def write_deployment(dir_path: Path, name: str, *, extends: str = "",
                     tools=None, filename: str | None = None) -> None:
    (dir_path / (filename or f"{name}.json")).write_text(json.dumps({
        "schema_version": 1,
        "kind": "deployment",
        "name": name,
        "desc": f"{name} desc",
        "extends": extends,
        "tools": tools or [],
    }, ensure_ascii=False), encoding="utf-8")


class DbTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.src = self.dir / "deployments"
        self.src.mkdir()
        self.db = self.dir / "var" / "test.db"

    def tearDown(self):
        self.tmp.cleanup()

    def test_build_and_read_roundtrip(self):
        write_catalog(self.src, {
            "curl": {"type": "package", "backend": "apt", "packages": "curl",
                     "commands": "curl", "deps": ["ca-certificates"], "group": "core",
                     "platforms": ["linux", "win"], "win_backend": "builtin"},
            "ca-certificates": {"type": "package", "backend": "apt",
                                "packages": "ca-certificates", "commands": "",
                                "platforms": ["linux", "win"], "win_backend": "builtin"},
            "git": {"type": "config", "action": "git",
                    "artifacts": ["~/.gitconfig", "~/.config/git/config"],
                    "deps": ["curl"], "group": "config",
                    "platforms": ["linux", "win"]},
        })
        write_deployment(self.src, "minimal", tools=["@core", "git"])
        write_deployment(self.src, "full", extends="minimal", tools=["curl"])
        result = core.build_db(self.src, self.db)
        self.assertEqual(result["tools"], 3)
        self.assertEqual(result["deployments"], 2)
        self.assertTrue(self.db.is_file())

        tools = {t["id"]: t for t in core.read_tools(self.db)}
        self.assertEqual(list(tools), ["curl", "ca-certificates", "git"])
        self.assertEqual(tools["git"]["artifacts"], "~/.gitconfig ~/.config/git/config")
        self.assertEqual(tools["curl"]["deps"], "ca-certificates")
        self.assertEqual(tools["curl"]["platforms"], "linux win")
        self.assertEqual(tools["curl"]["win_backend"], "builtin")
        self.assertEqual(tools["git"]["sudo"], 0)
        deps = core.read_deployments(self.db)
        self.assertEqual([d["name"] for d in deps], ["full", "minimal"])
        self.assertEqual(deps[1]["tools"], "@core, git")
        self.assertEqual(deps[0]["extends"], "minimal")

        conn = sqlite3.connect(self.db)
        try:
            tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertTrue({"tools", "tool_deps", "tool_artifacts", "deployments",
                             "deployment_tools", "meta"}.issubset(tables))
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 1)
        finally:
            conn.close()

    def test_ensure_rebuilds_on_change_only(self):
        write_catalog(self.src, {"curl": {"type": "package", "backend": "apt", "packages": "curl"}})
        self.assertTrue(core.ensure_db(self.src, self.db))
        self.assertFalse(core.ensure_db(self.src, self.db))
        mtime = self.db.stat().st_mtime_ns
        write_catalog(self.src, {"curl": {"type": "package", "backend": "apt", "packages": "curl"},
                                 "jq": {"type": "package", "backend": "apt", "packages": "jq"}})
        self.assertTrue(core.ensure_db(self.src, self.db))
        self.assertEqual([t["id"] for t in core.read_tools(self.db)], ["curl", "jq"])
        self.assertGreaterEqual(self.db.stat().st_mtime_ns, mtime)

    def test_invalid_catalog_rejected(self):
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
        for tools in cases:
            with self.subTest(tools=tools):
                write_catalog(self.src, tools)
                with self.assertRaises(core.DbError):
                    core.build_db(self.src, self.db)
        self.assertFalse(self.db.exists())

    def test_invalid_deployment_catalog_only(self):
        write_catalog(self.src, {"git": {"type": "config", "action": "git"}})
        (self.src / "broken.json").write_text(json.dumps({
            "schema_version": 1, "kind": "deployment", "name": "broken", "bogus": 1,
            "tools": ["git"],
        }), encoding="utf-8")
        with self.assertRaises(core.DbError):
            core.build_db(self.src, self.db)
        core.build_db(self.src, self.db, catalog_only=True)
        self.assertEqual([t["id"] for t in core.read_tools(self.db)], ["git"])
        self.assertEqual(core.read_deployments(self.db), [])

    def test_duplicate_tool_and_deployment_rejected(self):
        write_catalog(self.src, {"x": {"type": "package", "backend": "apt", "packages": "x"}},
                      name="a.json")
        write_catalog(self.src, {"x": {"type": "package", "backend": "apt", "packages": "y"}},
                      name="b.json")
        with self.assertRaises(core.DbError):
            core.build_db(self.src, self.db)
        (self.src / "b.json").unlink()
        write_deployment(self.src, "dup", filename="d1.json")
        write_deployment(self.src, "dup", filename="d2.json")
        with self.assertRaises(core.DbError):
            core.build_db(self.src, self.db)

    def test_parse_profile_file(self):
        path = self.src / "exported.json"
        write_deployment(self.src, "exported", tools=["git", "curl"], filename="exported.json")
        dep = core.parse_profile_file(path)
        self.assertEqual(dep["name"], "exported")
        self.assertEqual(dep["tools"], ["git", "curl"])
        (self.src / "wrong.json").write_text(json.dumps({
            "schema_version": 1, "kind": "catalog", "tools": {},
        }), encoding="utf-8")
        with self.assertRaises(core.DbError):
            core.parse_profile_file(self.src / "wrong.json")


if __name__ == "__main__":
    unittest.main()
