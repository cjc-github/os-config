from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from os_config.web import schema
from os_config.web.app import AppConfig, create_app


def setup_app(sandbox):
    from os_config.paths import Paths
    from pathlib import Path
    pkg = Path(__file__).resolve().parent.parent / "src" / "os_config"
    cfg = AppConfig(
        root=sandbox["root"],
        static_dir=pkg / "web" / "static",
        state_dir=sandbox["state"],
        config_dir=sandbox["config"],
        deployments_dir=sandbox["deployments"],
        logs_dir=sandbox["logs"],
        db_file=sandbox["root"] / "var" / "db" / "os-config.db",
        token="tok",
    )
    return TestClient(create_app(cfg))


def auth():
    return {"Authorization": "Bearer tok"}


def test_auth_catalog_state_and_static(sandbox):
    client = setup_app(sandbox)
    assert client.get("/api/catalog").status_code == 401
    res = client.get("/api/catalog", headers=auth())
    assert res.status_code == 200
    data = res.json()
    assert len(data["catalog"]) == 104
    assert len(data["profiles"]) == 4
    assert "param_groups" in data
    res = client.get("/api/state", headers=auth())
    assert res.status_code == 200
    st = res.json()
    assert st["selection"]["tools"]
    assert "GIT_USER_NAME" in st["params"] or "GIT_USER_EMAIL" not in st["params"]
    assert "running" in st and "sudo" in st
    res = client.get("/static/../app.py", headers=auth())
    assert res.status_code == 404
    res = client.get("/static/index.html", headers=auth())
    assert res.status_code == 200
    assert "text/html" in res.headers["content-type"]
    res = client.get("/?token=tok")
    assert res.status_code == 200
    assert "os_config_token=tok" in res.headers.get("set-cookie", "")
    assert res.headers.get("cache-control") == "no-cache"
    res = client.get("/static/app.js", headers=auth())
    assert res.status_code == 200
    assert res.headers.get("cache-control") == "no-cache"


def test_version_fields_allow_latest():
    claude_fields = {f["key"]: f for g in schema.PARAM_GROUPS if g["id"] == "claude" for f in g["fields"]}
    assert claude_fields["CLAUDE_CODE_VERSION"]["allow_latest"] is True
    # latest 合法，空串仍拒绝（catalog 使用 ${VAR:-默认}，但空串不应作为 pin 版本提交）
    schema.validate_params({"CLAUDE_CODE_VERSION": "latest"}, [])
    schema.validate_params({"CLAUDE_CODE_VERSION": "1.2.3"}, [])
    with pytest.raises(schema.ValidationError):
        schema.validate_params({"CLAUDE_CODE_VERSION": ""}, [])


def test_latest_versions_endpoint(sandbox, monkeypatch):
    from os_config.web import app as web_app

    calls = []

    def fake_fetch(pkg, registry):
        calls.append((pkg, registry))
        if "broken" in pkg:
            raise RuntimeError("模拟网络超时")
        return "9.9.9"

    monkeypatch.setattr(web_app, "_fetch_npm_latest", fake_fetch)
    client = setup_app(sandbox)
    body = {"params": {"CLAUDE_CODE_PKG": "@scope/broken-pkg", "NPM_REGISTRY": "https://registry.npmmirror.com"}, "force": True}
    assert client.post("/api/versions/latest", json=body).status_code == 401

    res = client.post("/api/versions/latest", json=body, headers=auth())
    assert res.status_code == 200
    data = res.json()
    assert len(data["items"]) == 7
    by_key = {it["key"]: it for it in data["items"]}
    assert by_key["CODEX_VERSION"]["latest"] == "9.9.9" and by_key["CODEX_VERSION"]["error"] == ""
    assert by_key["CLAUDE_CODE_VERSION"]["latest"] == "" and "模拟网络超时" in by_key["CLAUDE_CODE_VERSION"]["error"]
    # 只读查询不应把页面参数写入 ui.env
    assert not (sandbox["config"] / "ui.env").exists()

    bad = client.post("/api/versions/latest", json={"params": {"NPM_REGISTRY": "file:///etc"}}, headers=auth())
    assert bad.status_code == 400


def test_plan_and_run_history(sandbox):
    client = setup_app(sandbox)
    res = client.post("/api/plan", json={"verb": "install", "pick": ["git"]}, headers=auth())
    assert res.status_code == 200, res.text
    plan = res.json()
    assert plan["exit"] == 0
    ids = [x["id"] for x in plan["items"]]
    assert "git" in ids and any(i in ids for i in ("git-cli", "curl", "ca-certificates"))
    assert plan["logs"]

    res = client.post("/api/run", json={"verb": "install", "pick": ["git"], "dry_run": True}, headers=auth())
    assert res.status_code == 202, res.text
    run_id = res.json()["run_id"]
    for _ in range(200):
        st = client.get("/api/state", headers=auth()).json()
        if not st["running"]:
            break
        time.sleep(0.05)
    else:
        raise AssertionError("run did not finish")
    hist = client.get(f"/api/history/{run_id}", headers=auth())
    assert hist.status_code == 200
    body = hist.json()
    assert body["meta"]["finished"]
    assert body["events"]
    assert body["meta"]["rc"] == 0

    listing = client.get("/api/history", headers=auth())
    assert listing.status_code == 200
    assert any(r["run_id"] == run_id and r["pick"] == ["git"] for r in listing.json())
    assert all(isinstance(r.get("pick"), list) for r in listing.json())

    res = client.post("/api/run", json={"verb": "remove", "pick": ["git"]}, headers=auth())
    assert res.status_code == 400
    res = client.post("/api/run", json={"verb": "frobnicate", "pick": ["git"]}, headers=auth())
    assert res.status_code == 400
    assert client.get("/api/history/bad-id", headers=auth()).status_code == 400
    assert client.get("/api/events", headers=auth(), params={"run_id": "../x"}).status_code == 400
    assert client.head("/api/events", headers=auth()).status_code == 405


def test_installed_and_sudo(sandbox):
    client = setup_app(sandbox)
    (sandbox["state"]).mkdir(parents=True, exist_ok=True)
    (sandbox["state"] / "manifest.conf").write_text("git|git|/tmp/x|2026-01-01T00:00:00\n", encoding="utf-8")
    res = client.get("/api/installed", headers=auth())
    assert res.status_code == 200
    data = res.json()
    assert data["entries"][0]["id"] == "git"
    assert any(t["id"] == "git" for t in data["catalog_tools"])
    res = client.post("/api/sudo/check", json={}, headers=auth())
    assert res.status_code == 200
    assert "available" in res.json()
    res = client.post("/api/sudo/check", content="x", headers={**auth(), "Content-Type": "text/plain"})
    assert res.status_code == 415
