from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from os_config.engine.backends import Backends
from os_config.engine.doctor import doctor_run
from os_config.engine.export import export_run
from os_config.engine.graph import GraphError, build_graph
from os_config.engine.orchestrator import Orchestrator
from os_config.engine.rollback import RollbackManager
from os_config.engine.runtime import Runtime, RuntimeError_, RuntimeOptions
from os_config.engine.state import StateManager, StateError


def test_graph_closure_and_cycle():
    deps = {"curl": ["ca"], "git": ["curl"], "ca": []}
    assert build_graph(["git"], lambda x: deps.get(x, [])) == ["ca", "curl", "git"]
    with pytest.raises(GraphError):
        build_graph(["a"], lambda x: ["b"] if x == "a" else ["a"])


def test_state_manifest_and_lock(tmp_path):
    st = StateManager(tmp_path / "state")
    st.record("git", "git", ["/tmp/a", "/tmp/b"])
    assert st.has("git")
    assert st.artifacts("git") == ["/tmp/a", "/tmp/b"]
    assert st.entries()[0]["id"] == "git"
    st.record("git", "git", [])
    assert st.artifacts("git") == []
    st.forget("git")
    assert not st.has("git")
    st.acquire_lock()
    assert st.locked()
    with pytest.raises(StateError):
        st.acquire_lock()
    st.release_lock()
    assert not st.locked()


def test_rollback_restore_and_new_file(tmp_path):
    rb = RollbackManager(tmp_path / "rb")
    existing = tmp_path / "existing"
    existing.write_text("old", encoding="utf-8")
    rb.register(existing)
    existing.write_text("new", encoding="utf-8")
    new_file = tmp_path / "new"
    rb.register(new_file)
    new_file.write_text("x", encoding="utf-8")
    rb.rollback()
    assert existing.read_text() == "old"
    assert not new_file.exists()


def test_runtime_selection_and_variables(rt_factory):
    rt = rt_factory({"CLAUDE_CODE_PKG": "@custom/claude"})
    assert len(rt.tool_order) == 104
    assert rt.tools["claude"].packages == "@custom/claude"


def test_pin_version_latest_normalizes_to_track_latest(rt_factory, monkeypatch):
    rt = rt_factory({"CLAUDE_CODE_VERSION": "latest", "CODEX_VERSION": "1.2.3"})
    claude = rt.tools["claude"]
    assert claude.track == "latest" and claude.version == ""
    codex = rt.tools["codex"]
    assert codex.track == "pin" and codex.version == "1.2.3"

    # track=latest 下安装走 pkg@latest，且状态判断只查命令存在、不把 "latest" 当版本号比对
    b = Backends(rt)
    monkeypatch.setattr(b, "_cmd_exists", lambda name, env=None: name == "claude")
    assert b._npm_tool_state(claude) is True
    assert b._npm_verify(claude) == 0

    captured = {}
    monkeypatch.setattr(b, "_cmd_exists", lambda name, env=None: True)
    monkeypatch.setattr(b, "_npm_selfcheck", lambda tool: True)
    monkeypatch.setattr(rt, "run_step", lambda desc, args, **kw: captured.setdefault("args", args) or True)
    assert b._npm_install_impl(claude, True) == 0
    assert captured["args"][-1].endswith("@latest")
    assert rt.resolve_deployment("minimal")[:3] == ["mirrors", "ca-certificates", "curl"]
    assert len(rt.resolve_deployment("dev")) == 56
    ident = rt.resolve_tokens(["apt:my-tool", "npm:@scope/pkg"], "test")
    assert ident == ["my-tool", "scope-pkg"]
    assert rt.tools["scope-pkg"].group == "adhoc"
    with pytest.raises(RuntimeError_):
        rt.resolve_tokens(["@nope"], "test")
    with pytest.raises(RuntimeError_):
        rt.resolve_tokens(["no-such-tool"], "test")


def test_orchestrator_dry_run_does_not_write_state(rt_factory):
    rt = rt_factory(options=RuntimeOptions(dry_run=True))
    orch = Orchestrator(rt)
    res = orch.run("install", ["git"])
    assert res.rc == 0
    assert res.ok == 2
    assert not (rt.paths.state_dir / "manifest.conf").exists()


def test_export_and_doctor(rt_factory, sandbox, monkeypatch):
    rt = rt_factory()
    rt.state.record("git", "git", [str(sandbox["home"] / ".gitconfig")])
    (sandbox["home"] / ".gitconfig").write_text("[user]\n", encoding="utf-8")
    out = sandbox["root"] / "exported.json"
    assert export_run(rt, out) == 0
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["kind"] == "deployment"
    assert data["name"] == "exported"
    assert "git" in data["tools"]
    assert data["schema_version"] == 1
    rc = doctor_run(rt)
    assert rc in (0, 1)


def test_backend_apt_with_fakes(rt_factory, sandbox):
    from tests.conftest import write_exec
    b = sandbox["bin"]
    write_exec(b / "sudo", "#!/usr/bin/env bash\nwhile [[ \"${1:-}\" == -* ]]; do shift; done\nexec \"$@\"\n")
    write_exec(b / "dpkg-query", "#!/usr/bin/env bash\nif [[ \"$*\" == *Status* ]]; then printf 'install ok installed'; else printf '1.0'; fi\n")
    write_exec(b / "apt-get", "#!/usr/bin/env bash\nexit 0\n")
    write_exec(b / "fuser", "#!/usr/bin/env bash\nexit 1\n")
    rt = rt_factory({"PATH": str(b) + os.pathsep + os.environ["PATH"]})
    backends = Backends(rt)
    tool = rt.tools["curl"]
    assert backends.is_installed(tool) is True
    assert backends.dispatch("verify", tool) == 0  # curl command may be missing; handle below
