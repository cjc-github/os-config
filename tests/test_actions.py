from __future__ import annotations

import os

from tests.conftest import write_exec


def _fake_sudo(bin_dir):
    write_exec(bin_dir / "sudo", '#!/usr/bin/env bash\n'
               'while [[ "${1:-}" == -* ]]; do shift; done\n'
               'exec "$@"\n')


def test_git_action_identity_and_proxy(rt_factory, sandbox):
    rt = rt_factory()
    home = sandbox["home"]
    rt.env.update({
        "GIT_USER_NAME": "Test User", "GIT_USER_EMAIL": "t@example.com",
        "PROXY_ENABLED": "true", "PROXY_HOST": "127.0.0.1", "PROXY_PORT": "7890",
    })
    write_exec(sandbox["bin"] / "ping", "#!/usr/bin/env bash\nexit 0\n")
    from os_config.actions import git as git_action
    assert git_action.apply(rt, rt.tools["git"]) == 0
    cfg = (home / ".gitconfig").read_text(encoding="utf-8")
    assert "Test User" in cfg and "t@example.com" in cfg
    assert "http://127.0.0.1:7890" in cfg
    assert git_action.verify(rt, rt.tools["git"]) == 0
    rt.env["PROXY_ENABLED"] = "false"
    assert git_action.apply(rt, rt.tools["git"]) == 0
    cfg = (home / ".gitconfig").read_text(encoding="utf-8")
    assert "proxy" not in cfg and "Test User" in cfg


def test_proxy_action_lifecycle(rt_factory, sandbox):
    rt = rt_factory()
    home = sandbox["home"]
    write_exec(sandbox["bin"] / "ping", "#!/usr/bin/env bash\nexit 0\n")
    write_exec(sandbox["bin"] / "curl", "#!/usr/bin/env bash\nexit 0\n")
    rt.env.update({"PROXY_ENABLED": "true", "PROXY_HOST": "127.0.0.1", "PROXY_PORT": "7890"})
    from os_config.actions import proxy as proxy_action
    assert proxy_action.apply(rt, rt.tools["proxy"]) == 0
    bashrc = (home / ".bashrc").read_text(encoding="utf-8")
    assert proxy_action.BEGIN in bashrc and "http://127.0.0.1:7890" in bashrc
    assert proxy_action.verify(rt, rt.tools["proxy"]) == 0
    rt.env["PROXY_ENABLED"] = "false"
    assert proxy_action.verify(rt, rt.tools["proxy"]) == 1
    assert proxy_action.apply(rt, rt.tools["proxy"]) == 0
    assert proxy_action.BEGIN not in (home / ".bashrc").read_text(encoding="utf-8")
    assert proxy_action.verify(rt, rt.tools["proxy"]) == 0


def test_ssh_action(rt_factory, sandbox):
    rt = rt_factory()
    b = sandbox["bin"]
    write_exec(b / "ssh-keygen", '#!/usr/bin/env bash\n'
               'out=""; while (( $# )); do case "$1" in -f) out="$2"; shift 2;; *) shift;; esac; done\n'
               '[[ -n "$out" ]] || exit 1; : > "$out"; echo pub > "$out.pub"; chmod 600 "$out"\n')
    write_exec(b / "ssh", "#!/usr/bin/env bash\nexit 0\n")
    from os_config.actions import ssh as ssh_action
    rt.env["SSH_KEY_TYPE"] = "ed25519"
    assert ssh_action.apply(rt, rt.tools["ssh"]) == 0
    key = sandbox["home"] / ".ssh" / "id_ed25519"
    assert key.is_file()
    assert ssh_action.verify(rt, rt.tools["ssh"]) == 0
    assert ssh_action.remove(rt, rt.tools["ssh"]) == 0
    assert not key.exists()


def test_nodejs_action(rt_factory, sandbox):
    rt = rt_factory(options=None)
    rt.options.assume_yes = True
    home = sandbox["home"]
    b = sandbox["bin"]
    (home / ".nvm").mkdir(parents=True)
    (home / ".nvm" / "nvm.sh").write_text(
        'nvm() { case "${1:-}" in --version) echo 0.40.1;; version-remote) echo v22.0.0;; *) return 0;; esac; }\n',
        encoding="utf-8",
    )
    write_exec(b / "node", "#!/usr/bin/env bash\nprintf 'v22.0.0\\n'\n")
    write_exec(b / "npm", '#!/usr/bin/env bash\n'
               'rc="$HOME/.npmrc"\n'
               'if [[ "${1:-}" == --version ]]; then echo 10.0.0; exit 0; fi\n'
               'if [[ "${2:-}" == get ]]; then\n'
               '  if [[ "${3:-}" == userconfig ]]; then echo "$rc"; exit 0; fi\n'
               '  [[ -f "$rc" ]] && grep -m1 "^${3}=" "$rc" | cut -d= -f2-\n'
               '  exit 0\n'
               'fi\n'
               'if [[ "${2:-}" == set ]]; then\n'
               '  tmp="$rc.t"; [[ -f "$rc" ]] && grep -v "^${3}=" "$rc" > "$tmp" || : > "$tmp"\n'
               '  echo "${3}=${4}" >> "$tmp"; mv "$tmp" "$rc"; exit 0\n'
               'fi\nexit 0\n')
    (home / ".npmrc").write_text("registry=https://old.example\n", encoding="utf-8")
    rt.env.update({"NODE_LTS_MAJOR": "22", "NODE_VERSION": "", "NPM_REGISTRY": "https://registry.example"})
    from os_config.actions import nodejs as nodejs_action
    assert nodejs_action.apply(rt, rt.tools["nodejs"]) == 0
    npmrc = (home / ".npmrc").read_text(encoding="utf-8")
    assert "registry=https://registry.example" in npmrc
    assert "audit=false" in npmrc and "prefer-offline=true" in npmrc
    assert nodejs_action.verify(rt, rt.tools["nodejs"]) == 0
    assert nodejs_action.remove(rt, rt.tools["nodejs"]) == 0
    npmrc = (home / ".npmrc").read_text(encoding="utf-8")
    assert "registry=https://old.example" in npmrc and "audit=" not in npmrc
    assert not (home / ".nvm").exists()


def test_mirrors_action(rt_factory, sandbox, monkeypatch):
    rt = rt_factory()
    b = sandbox["bin"]
    _fake_sudo(b)
    write_exec(b / "dpkg", '#!/usr/bin/env bash\nif [[ "${1:-}" == --print-architecture ]]; then echo amd64; fi\n')
    write_exec(b / "apt-get", "#!/usr/bin/env bash\nexit 0\n")
    write_exec(b / "fuser", "#!/usr/bin/env bash\nexit 1\n")
    from os_config.actions import mirrors
    src = sandbox["root"] / "ubuntu.sources"
    src.write_text("Types: deb\nURIs: http://archive.ubuntu.com/ubuntu\nSuites: noble\n", encoding="utf-8")
    monkeypatch.setattr(mirrors, "SOURCES", [src])
    rt.env.update({"MIRROR_APT_URL": "https://mirror.example/ubuntu", "MIRROR_SKIP_APT_UPDATE": "true"})
    assert mirrors.apply(rt, rt.tools["mirrors"]) == 0
    assert "mirror.example" in src.read_text(encoding="utf-8")
    assert mirrors.verify(rt, rt.tools["mirrors"]) == 0
    assert mirrors.remove(rt, rt.tools["mirrors"]) == 0
    assert "archive.ubuntu.com" in src.read_text(encoding="utf-8")


def test_syslog_action(rt_factory, sandbox, monkeypatch):
    rt = rt_factory()
    b = sandbox["bin"]
    _fake_sudo(b)
    write_exec(b / "logrotate", "#!/usr/bin/env bash\nexit 0\n")
    write_exec(b / "systemctl", "#!/usr/bin/env bash\nexit 0\n")
    write_exec(b / "batcat", "#!/usr/bin/env bash\nexit 0\n")
    from os_config.actions import syslog
    dropin = sandbox["root"] / "journald.conf"
    monkeypatch.setattr(syslog, "DROPIN", dropin)
    rt.env["JOURNALD_MAX_USE"] = "200M"
    assert syslog.apply(rt, rt.tools["syslog"]) == 0
    assert "SystemMaxUse=200M" in dropin.read_text(encoding="utf-8")
    assert syslog.ALIAS_BEGIN in (sandbox["home"] / ".bashrc").read_text(encoding="utf-8")
    assert syslog.verify(rt, rt.tools["syslog"]) == 0
    assert syslog.remove(rt, rt.tools["syslog"]) == 0
    assert not dropin.exists()


def test_nosuspend_action(rt_factory, sandbox):
    rt = rt_factory()
    b = sandbox["bin"]
    state = sandbox["root"] / "gsettings.txt"
    state.write_text("org.gnome.desktop.session idle-delay=600\n"
                     "org.gnome.desktop.screensaver lock-enabled=true\n"
                     "org.gnome.desktop.screensaver idle-delay=900\n", encoding="utf-8")
    write_exec(b / "gsettings", f'''#!/usr/bin/env python3
import sys
path = {str(state)!r}
args = sys.argv[1:]
d = dict(line.split("=", 1) for line in open(path).read().splitlines() if "=" in line)
key = args[1] + " " + args[2]
if args[0] == "get":
    print(d.get(key, ""))
elif args[0] == "set":
    d[key] = args[3]
    open(path, "w").write("".join(f"{{k}}={{v}}\\n" for k, v in d.items()))
elif args[0] == "reset":
    d.pop(key, None)
    open(path, "w").write("".join(f"{{k}}={{v}}\\n" for k, v in d.items()))
''')
    rt.env.update({"XDG_CURRENT_DESKTOP": "GNOME", "DBUS_SESSION_BUS_ADDRESS": "unix:path=x"})
    from os_config.actions import nosuspend
    assert nosuspend.apply(rt, rt.tools["nosuspend"]) == 0
    assert nosuspend.verify(rt, rt.tools["nosuspend"]) == 0
    assert nosuspend.remove(rt, rt.tools["nosuspend"]) == 0
    text = state.read_text(encoding="utf-8")
    assert "idle-delay=600" in text and "lock-enabled=true" in text
