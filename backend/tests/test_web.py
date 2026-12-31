from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from backend.app.core import schema
from backend.app.core.settings import AppConfig
from backend.app.main import create_app


def _make_dist(sandbox):
    dist = sandbox["root"] / "dist"
    dist.mkdir(parents=True, exist_ok=True)
    (dist / "index.html").write_text("<html><head><title>os-config</title></head><body>app</body></html>", encoding="utf-8")
    (dist / "app.js").write_text("console.log('ok');", encoding="utf-8")
    return dist


def setup_app(sandbox):
    cfg = AppConfig(
        root=sandbox["root"],
        static_dir=_make_dist(sandbox),
        state_dir=sandbox["state"],
        config_dir=sandbox["config"],
        deployments_dir=sandbox["deployments"],
        logs_dir=sandbox["logs"],
        db_file=sandbox["root"] / "data" / "os-config.db",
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
    from backend.app.services import versions as web_versions

    calls = []

    def fake_fetch(pkg, registry):
        calls.append((pkg, registry))
        if "broken" in pkg:
            raise RuntimeError("模拟网络超时")
        return "9.9.9"

    monkeypatch.setattr(web_versions, "fetch_npm_latest", fake_fetch)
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



def test_custom_lists_crud_and_catalog_merge(sandbox):
    import stat as stat_mod

    client = setup_app(sandbox)
    assert client.get("/api/lists").status_code == 401
    assert client.post("/api/lists", json={}).status_code == 401
    assert client.put("/api/lists/x", json={}).status_code == 401
    assert client.delete("/api/lists/x").status_code == 401

    builtin_names = [p["name"] for p in client.get("/api/catalog", headers=auth()).json()["profiles"]]
    assert "default" in builtin_names

    created = client.post("/api/lists", json={
        "name": "  我的工具  ", "desc": " 常用环境 ", "tools": ["git", "npm:@scope/custom-pkg"],
    }, headers=auth())
    assert created.status_code == 201, created.text
    item = created.json()["list"]
    assert item["name"] == "我的工具" and item["desc"] == "常用环境"
    assert item["tools"] == ["git", "npm:@scope/custom-pkg"]

    stored_path = sandbox["config"] / "custom-lists.json"
    assert stored_path.is_file()
    assert stat_mod.S_IMODE(stored_path.stat().st_mode) == 0o600
    assert json.loads(stored_path.read_text(encoding="utf-8"))["lists"][0]["name"] == "我的工具"

    cat = client.get("/api/catalog", headers=auth()).json()
    custom_entries = [p for p in cat["profiles"] if p.get("custom")]
    assert custom_entries == [{"name": "我的工具", "desc": "常用环境", "tools": ["git", "npm:@scope/custom-pkg"], "custom": True}]
    fresh_client = setup_app(sandbox)
    fresh_cat = fresh_client.get("/api/catalog", headers=auth()).json()
    assert [p["name"] for p in fresh_cat["profiles"] if not p.get("custom")] == builtin_names
    assert len(fresh_client.get("/api/lists", headers=auth()).json()["lists"]) == 1
    state_profiles = client.get("/api/state", headers=auth()).json()["profiles"]
    assert any(p.get("custom") and p["name"] == "我的工具" for p in state_profiles)

    renamed = client.put("/api/lists/我的工具", json={"name": "新名字", "desc": "更新说明"}, headers=auth())
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["list"]["tools"] == ["git", "npm:@scope/custom-pkg"]
    assert client.delete("/api/lists/我的工具", headers=auth()).status_code == 404

    overwritten = client.put("/api/lists/新名字", json={"tools": ["curl"]}, headers=auth())
    assert overwritten.status_code == 200 and overwritten.json()["list"]["tools"] == ["curl"]
    assert overwritten.json()["list"]["desc"] == "更新说明"

    assert client.post("/api/lists", json={"name": "另一个", "tools": ["git"]}, headers=auth()).status_code == 201
    assert client.put("/api/lists/另一个", json={"name": "新名字"}, headers=auth()).status_code == 409
    assert client.post("/api/lists", json={"name": "新名字", "tools": ["git"]}, headers=auth()).status_code == 409
    assert client.post("/api/lists", json={"name": "default", "tools": ["git"]}, headers=auth()).status_code == 409
    assert client.put("/api/lists/另一个", json={"name": builtin_names[1]}, headers=auth()).status_code == 409

    assert client.post("/api/lists", json={"name": "坏工具", "tools": ["no-such-tool"]}, headers=auth()).status_code == 400
    assert client.post("/api/lists", json={"name": "空工具", "tools": []}, headers=auth()).status_code == 400
    assert client.post("/api/lists", json={"name": "重复", "tools": ["git", "git"]}, headers=auth()).status_code == 400
    assert client.post("/api/lists", json={"name": "冲突", "tools": ["git", "apt:git"]}, headers=auth()).status_code == 400
    assert client.post("/api/lists", json={"name": "   ", "tools": ["git"]}, headers=auth()).status_code == 400
    assert client.post("/api/lists", json={"name": "a\nb", "tools": ["git"]}, headers=auth()).status_code == 400
    assert client.post("/api/lists", json={"name": "x" * 41, "tools": ["git"]}, headers=auth()).status_code == 400
    assert client.put("/api/lists/不存在", json={"desc": "x"}, headers=auth()).status_code == 404

    assert not (sandbox["config"] / "ui.env").exists()

    assert client.delete("/api/lists/新名字", headers=auth()).status_code == 200
    assert client.delete("/api/lists/另一个", headers=auth()).status_code == 200
    assert client.get("/api/lists", headers=auth()).json()["lists"] == []
    assert len(client.get("/api/catalog", headers=auth()).json()["profiles"]) == len(builtin_names)


def test_custom_lists_corrupt_file_tolerance(sandbox):
    path = sandbox["config"] / "custom-lists.json"
    path.write_text("{broken json", encoding="utf-8")
    client = setup_app(sandbox)
    assert client.get("/api/lists", headers=auth()).status_code == 200
    assert client.get("/api/lists", headers=auth()).json()["lists"] == []
    assert client.get("/api/catalog", headers=auth()).status_code == 200
    res = client.post("/api/lists", json={"name": "新", "tools": ["git"]}, headers=auth())
    assert res.status_code == 500
    assert path.read_text(encoding="utf-8") == "{broken json"



def test_compat_shims_and_token_cookie_via_api(sandbox):
    from os_config.web import app as compat_app, schema as compat_schema
    assert compat_app.create_app is create_app
    assert compat_schema.validate_pick is schema.validate_pick
    client = setup_app(sandbox)
    # 模拟经 Vite 代理请求 /api/state?token=...：由后端下发 Cookie，后续无 token 请求可正常鉴权
    res = client.get("/api/state?token=tok")
    assert res.status_code == 200
    assert "os_config_token=tok" in res.headers.get("set-cookie", "")
    assert client.get("/api/catalog").status_code == 200
    # 未知静态文件与 SPA fallback
    assert client.get("/assets/missing.js", headers=auth()).status_code == 404
    assert client.get("/any/route", headers=auth()).status_code == 200
    assert client.get("/api/not-exist", headers=auth()).status_code == 404


def test_health_endpoint(sandbox):
    client = setup_app(sandbox)
    assert client.get("/api/health", headers=auth()).json() == {"ok": True}
