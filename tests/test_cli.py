from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from click.testing import CliRunner

from os_config.cli import cli


def test_list_json_and_option_validation(sandbox):
    runner = CliRunner()
    res = runner.invoke(cli, ["--list", "--json"])
    assert res.exit_code == 0, res.output
    data = json.loads(res.output)
    assert len(data["catalog"]) == 104
    assert {p["name"] for p in data["profiles"]} == {"ai", "default", "dev", "minimal"}
    by_id = {t["id"]: t for t in data["catalog"]}
    assert by_id["git"]["type"] == "config" and by_id["git"]["action"] == "git"
    assert by_id["git"]["deps"] == "git-cli"
    assert by_id["git"]["artifacts"][0].endswith("/.gitconfig")
    assert isinstance(by_id["git"]["sudo"], bool)
    profs = {p["name"]: p for p in data["profiles"]}
    assert profs["default"]["extends"] == "minimal"
    assert len(profs["minimal"]["tools"]) == 7
    assert len(profs["dev"]["tools"]) == 56
    assert runner.invoke(cli, ["--json"]).exit_code == 2
    assert runner.invoke(cli, ["--fix", "--list"]).exit_code == 2
    assert runner.invoke(cli, ["frobnicate"]).exit_code == 2
    assert runner.invoke(cli, ["--list", "--profile", "minimal", "--pick", "git"]).exit_code == 2


def test_bootstrap_and_dry_run(sandbox):
    runner = CliRunner()
    res = runner.invoke(cli, ["bootstrap"])
    assert res.exit_code == 0, res.output
    db = sandbox["root"] / "var" / "db" / "os-config.db"
    assert db.is_file()
    conn = sqlite3.connect(db)
    try:
        assert conn.execute("select count(*) from tools").fetchone()[0] == 104
        assert conn.execute("select count(*) from deployments").fetchone()[0] == 4
    finally:
        conn.close()
    res = runner.invoke(cli, ["install", "--dry-run", "--pick", "git"])
    assert res.exit_code == 0, res.output
    assert "dry-run" in res.output
    assert not (sandbox["state"] / "manifest.conf").exists()
    res = runner.invoke(cli, ["--profile", "no-such", "--dry-run"])
    assert res.exit_code == 2
    res = runner.invoke(cli, ["--list"])
    assert res.exit_code == 0 and "部署清单" in res.output


def test_cli_install_git_verify_and_remove(sandbox, monkeypatch):
    import os, pytest
    if os.name == "nt":
        pytest.skip("Windows 上避免调用真实 winget/git")
    runner = CliRunner()
    monkeypatch.setenv("PROXY_ENABLED", "false")
    monkeypatch.setenv("GIT_USER_NAME", "CLI User")
    monkeypatch.setenv("GIT_USER_EMAIL", "cli@example.com")
    res = runner.invoke(cli, ["install", "--pick", "git", "--yes"])
    assert res.exit_code == 0, res.output
    cfg = (sandbox["home"] / ".gitconfig").read_text(encoding="utf-8")
    assert "CLI User" in cfg and "cli@example.com" in cfg
    res = runner.invoke(cli, ["verify", "--pick", "git", "--yes"])
    assert res.exit_code == 0, res.output
    res = runner.invoke(cli, ["remove", "--pick", "git", "--yes", "--no-sudo"])
    assert res.exit_code == 0, res.output
