"""Adding, upgrading and removing extra VPSes."""

import json
import subprocess
import sys

import pytest
from forge_ci.actions.remote import PRIMARY
from forge_cli import __main__ as cli
from forge_cli import wizard, workers
from forge_cli.ssh import Disconnected, Failure, Server

SCRIPT = str(cli.REMOTE / "install.sh")
DIGEST = "a" * 64
KEY = "ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAI" + "A" * 43
HOST_KEY = "ssh-ed25519 AAAAhost"
MAIN = Server("me@main")


@pytest.fixture(autouse=True)
def config(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)


@pytest.fixture
def servers(monkeypatch):
    """Two servers that remember what they were told."""

    class State:
        listed: list = []
        calls: list = []
        old = unreachable = refused = False

    state = State()
    state.listed, state.calls = [], []

    def sudo(self, *command, data=b"", **_):
        words = " ".join(command)
        state.calls.append((self.target, words, data))
        if self.target == "me@new" and state.unreachable:
            raise Disconnected("gone")
        if words.endswith("admin workers"):
            if state.old:
                raise Failure("error: unknown admin command")
            return json.dumps(state.listed)
        if words.endswith("admin tunnel-key"):
            return KEY + "\n"
        if words.endswith(" join"):
            return f"{DIGEST}\n{HOST_KEY}\n"
        if "worker-add" in words:
            if state.refused:
                raise Failure("error: The new server refused forge-tunnel.")
            state.listed.append(dict(id=command[-1], mode="active", last_seen=1, online=True))
        return ""

    def run(self, *command, **_):
        return "/tmp/x\n" if command[0] == "mktemp" else ""

    def check(server, options):
        state.calls.append((server.target, "check", options))
        return {"installed": "no"}

    monkeypatch.setattr(Server, "sudo", sudo)
    monkeypatch.setattr(Server, "run", run)
    monkeypatch.setattr(cli, "check", check)
    monkeypatch.setattr(cli, "require_build", lambda: None)
    monkeypatch.setattr(
        cli, "send", lambda server, options: state.calls.append((server.target, "send", options))
    )
    monkeypatch.setattr(
        workers,
        "resolve",
        lambda s: (
            dict(hostname="203.0.113.7", port="2222")
            if s.target == "me@new"
            else dict(hostname=s.target.split("@")[1], port="22")
        ),
    )
    Server("me@main").save()
    return state


def forge(monkeypatch, *words):
    monkeypatch.setattr("sys.argv", ["forge", "workers", *words])
    cli.main()


ADD = ("add", "me@new", "--name", "vps-2", "--yes")


def test_add_connects_the_servers_before_the_long_installation(servers, monkeypatch, capsys):
    forge(monkeypatch, *ADD, "--cpus", "2")
    steps = [(target, step) for target, step, _ in servers.calls]
    link = next(i for i, (_, step) in enumerate(steps) if "worker-add" in step)
    assert steps[link][0] == "me@main"
    assert link < steps.index(("me@new", "send"))
    data = {step.split(" ")[-1]: data for _, step, data in servers.calls}
    assert data["join"] == (KEY + "\n").encode()
    assert data["vps-2"].decode() == f"{DIGEST}\n203.0.113.7\n2222\n{HOST_KEY}\n"
    assert data["send"] == data["check"] == ["--cpus=2", "--role=worker"]
    assert workers.load(MAIN) == {"vps-2": Server("me@new")}
    # The main VPS is still the one that every other command uses.
    assert Server.load().target == "me@main"
    assert "vps-2 is online" in capsys.readouterr().out


def test_a_refused_connection_installs_and_saves_nothing(servers, monkeypatch):
    servers.refused = True
    with pytest.raises(SystemExit, match="refused forge-tunnel"):
        forge(monkeypatch, *ADD)
    assert not any(step == "send" for _, step, _ in servers.calls)
    assert workers.load(MAIN) == {}


def test_an_older_main_vps_stops_before_any_change(servers, monkeypatch):
    servers.old = True
    with pytest.raises(SystemExit, match="forge update"):
        forge(monkeypatch, *ADD)
    assert len(servers.calls) == 1


def test_add_asks_for_what_is_missing(servers, monkeypatch, capsys):
    servers.listed.append(dict(id="vps-2", mode="active", last_seen=1, online=True))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(Server, "reach", lambda _: "")
    answers = ["me@new", "", "Big Box", "", "y"]
    asked = []
    monkeypatch.setattr("builtins.input", lambda q: (asked.append(q), answers.pop(0))[1])
    forge(monkeypatch, "add")
    assert not answers
    assert "[vps-3]" in asked[2]
    assert set(workers.load(MAIN)) == {"vps-3"}


def test_a_script_must_name_everything(servers, monkeypatch):
    with pytest.raises(SystemExit, match="--name NAME --yes"):
        forge(monkeypatch, "add", "me@new")
    assert not servers.calls


def test_remove_ends_access_first_and_never_touches_a_main_installation(servers, monkeypatch):
    forge(monkeypatch, *ADD)
    servers.calls.clear()
    forge(monkeypatch, "remove", "vps-2", "--yes")
    steps = [(target, step) for target, step, _ in servers.calls]
    assert steps[1] == ("me@main", "bash /opt/forge-ci/install.sh admin worker-remove vps-2")
    assert steps[2] == ("me@new", "bash -s -- uninstall --purge --role=worker")
    assert workers.load(MAIN) == {}


def test_a_lost_vps_can_be_removed(servers, monkeypatch, capsys):
    forge(monkeypatch, *ADD)
    servers.unreachable = True
    forge(monkeypatch, "remove", "vps-2", "--yes")
    assert any("worker-remove" in step for _, step, _ in servers.calls)
    assert "still installed there" in capsys.readouterr().out


def test_upgrade_needs_a_login_for_every_worker(servers, monkeypatch):
    forge(monkeypatch, *ADD)
    servers.calls.clear()
    forge(monkeypatch, "upgrade", "--yes")
    assert servers.calls[-1] == ("me@new", "send", ["--role=worker"])
    workers.forget(MAIN, "vps-2")
    with pytest.raises(SystemExit, match="no login for vps-2"):
        forge(monkeypatch, "upgrade", "--yes")


def test_logins_belong_to_one_main_vps(servers, monkeypatch):
    forge(monkeypatch, *ADD)
    servers.calls.clear()
    servers.listed.clear()
    other = Server("me@other")
    other.save()
    with pytest.raises(SystemExit, match="no extra worker called vps-2"):
        forge(monkeypatch, "remove", "vps-2", "--yes")
    assert {target for target, *_ in servers.calls} == {"me@other"}
    workers.remember(other, "vps-2", Server("me@elsewhere"))
    workers.forget(other, "vps-2")
    # Another account on the same server still finds them.
    assert workers.load(Server("root@main")) == {"vps-2": Server("me@new")}


def test_one_private_address_behind_two_jump_hosts_is_two_servers(monkeypatch, tmp_path):
    monkeypatch.undo()
    conf = tmp_path / "ssh_config"
    conf.write_text(
        "Host a a-again\n ProxyJump first\nHost b\n ProxyJump second\n"
        "Host c\n ProxyCommand nc %h %p\nHost *\n HostName 10.0.0.5\n"
    )
    ssh = Server.ssh
    monkeypatch.setattr(Server, "ssh", lambda s, *o: ssh(s, "-F", str(conf), *o))
    homes = [workers.home(Server(f"me@{name}")) for name in ("a", "b", "c", "d")]
    assert len(set(homes)) == 4
    assert workers.home(Server("root@a-again")) == homes[0]


def test_the_main_vps_stays_while_it_has_workers(tmp_path):
    """The server decides, because another computer may have added them."""
    body = subprocess.run(
        ["sed", "-nE", r"/^uninstall\(\) /,/^}/p", SCRIPT], capture_output=True, text=True
    ).stdout.replace("/etc/", f"{tmp_path}/etc/")
    # Everything after the check would change the server.
    assert body.count('  say "Removing Forge CI"\n') == 1
    body = body.split('  say "Removing Forge CI"\n')[0] + "  echo removing\n}"
    script = f"set -euo pipefail\nROLE=main UNITS={tmp_path}\nroot() {{ :; }}\n"
    script += f'die() {{ echo "$*"; exit 1; }}\n{body}\nuninstall'

    def run():
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True)

    assert run().stdout == "removing\n"
    (tmp_path / "etc/forge-ci/tunnels").mkdir(parents=True)
    (tmp_path / "etc/forge-ci/tunnels/vps-2.conf").touch()
    done = run()
    assert done.returncode == 1 and "forge workers remove vps-2" in done.stdout


def test_list(servers, monkeypatch, capsys):
    servers.listed += [
        dict(id="vps-2", mode="active", last_seen=0, online=False),
        dict(id="vps-3", mode="paused", last_seen=9, online=True),
    ]
    forge(monkeypatch)
    out = capsys.readouterr().out
    assert "not connected yet" in out and "online, paused" in out


def test_names():
    assert workers.MAIN == PRIMARY
    assert workers.suggest({"vps-2", "vps-3"}) == "vps-4"
    for bad in ("vps", "Big", "a b", "-a", "a;id", "a" * 33, ""):
        with pytest.raises(Failure):
            workers.name(bad)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("10.0.0.2", ("10.0.0.2", 22)),
        ("box.example:2222", ("box.example", 2222)),
        ("2001:db8::1", ("2001:db8::1", 22)),
        ("[2001:db8::1]:2222", ("2001:db8::1", 2222)),
    ],
)
def test_addresses(text, expected):
    assert workers.place(text) == expected


@pytest.mark.parametrize("text", ["-oProxyCommand=id", "a b", "box:0", "box:x"])
def test_bad_addresses(text):
    with pytest.raises(Failure):
        workers.place(text)


def test_the_real_address_comes_from_ssh(tmp_path):
    # No connection is made. ssh only prints what it would use.
    assert workers.address(Server("me@203.0.113.9", 2200)) == ("203.0.113.9", 2200)


def test_reach_keeps_a_login_that_works(monkeypatch):
    monkeypatch.setattr(Server, "reach", lambda _: "")
    server = Server("me@new", 2222)
    assert wizard.reach(server) is server


def bash(folder, stdin, call, **stubs):
    """Run one function of the installer with every outside effect inside a folder."""
    fake = dict(
        root=":", systemctl=f'echo "systemctl $*" >>{folder}/log', tunnel_key=":", chown=":"
    )
    fake["sshd"] = "printf 'gatewayports no\\nallowstreamlocalforwarding no\\n'"
    fake |= dict(as_api=f"cat >{folder}/saved", runuser=f'echo "ssh $*" >>{folder}/log') | stubs
    names = "die|say|worker_add|worker_remove|join|token|tunnel_limits"
    functions = subprocess.run(
        ["sed", "-nE", f"/^({names})\\(\\) /,/^}}/p", SCRIPT], capture_output=True, text=True
    ).stdout
    body = "\n".join(f"{name}() {{ {text}; }}" for name, text in fake.items())
    head = f"ETC={folder} TUNNEL={folder}/tunnel TUNNEL_USER=forge-tunnel PORT=8420"
    head += f" SSHD_CONF={folder}/sshd.conf"
    return subprocess.run(
        ["bash", "-c", f"set -euo pipefail\n{head}\n{functions}\n{body}\n{call}"],
        input=stdin,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.fixture
def etc(tmp_path):
    (tmp_path / "tunnels").mkdir()
    return tmp_path


def request(digest=DIGEST, host="203.0.113.7", port="2222", key=HOST_KEY):
    return f"{digest}\n{host}\n{port}\n{key}\n"


def test_a_worker_is_saved_after_the_connection_was_tried(etc):
    done = bash(etc, request(), "worker_add vps-2")
    assert done.returncode == 0, done.stderr
    conf = (etc / "tunnels/vps-2.conf").read_text()
    assert "HostName 203.0.113.7\n  Port 2222\n" in conf
    assert "StrictHostKeyChecking yes" in conf and ".new" not in conf
    assert (etc / "tunnels/vps-2.conf.hosts").read_text() == f"forge-worker {HOST_KEY}\n"
    assert json.loads((etc / "saved").read_text()) == dict(id="vps-2", token_digest=DIGEST)
    log = (etc / "log").read_text()
    assert log.index(" -f -N -R ") < log.index("systemctl start")


@pytest.mark.parametrize(
    "bad",
    [
        dict(digest="x"),
        dict(host="-oProxyCommand=id"),
        dict(host="a b"),
        dict(host="$(id)"),
        dict(port="22;id"),
        dict(key="nonsense\nProxyCommand id"),
        dict(key=""),
    ],
)
def test_nothing_unexpected_reaches_the_ssh_settings(etc, bad):
    assert bash(etc, request(**bad), "worker_add vps-2").returncode == 1
    assert not list((etc / "tunnels").iterdir())


@pytest.mark.parametrize(
    ("message", "hint"),
    [
        ("forge-tunnel@x: Permission denied (publickey).", "AllowUsers"),
        ("Error: remote port forwarding failed for listen port 8420", "AllowTcpForwarding"),
        ("Host key verification failed.", "--address"),
        ("ssh: connect to host x port 22: Connection timed out", "could not reach"),
        ("", "did not answer"),
    ],
)
def test_a_failed_connection_is_explained_and_keeps_the_old_one(etc, message, hint):
    (etc / "tunnels/vps-2.conf").write_text("old")
    done = bash(etc, request(), "worker_add vps-2", runuser=f"echo '{message}' >&2; return 255")
    assert done.returncode == 1 and hint in done.stderr
    assert [f.name for f in (etc / "tunnels").iterdir()] == ["vps-2.conf"]
    assert (etc / "tunnels/vps-2.conf").read_text() == "old"
    assert not (etc / "saved").exists()
    assert "systemctl start forge-ci-tunnel@vps-2" in (etc / "log").read_text()


def test_the_worker_lets_the_main_server_do_one_thing(etc):
    done = bash(etc, KEY + "\n", "join", id=":")
    assert done.returncode == 0, done.stderr
    line = (etc / "tunnel/.ssh/authorized_keys").read_text()
    assert line == (
        'restrict,port-forwarding,permitlisten="127.0.0.1:8420",permitopen="127.0.0.1:1",'
        f'command="/usr/bin/pkill -u forge-tunnel sshd" {KEY}\n'
    )
    assert (etc / "worker.token").stat().st_mode & 0o077 == 0
    again = bash(etc, KEY + "\n", "join", id=":")
    # The token stays, so running it again repairs a worker instead of replacing it.
    assert again.stdout == done.stdout and len(done.stdout.split("\n")[0]) == 64


def test_the_worker_checks_the_limits_that_a_key_cannot_express(etc):
    assert bash(etc, KEY + "\n", "join", id=":").returncode == 0
    conf = (etc / "sshd.conf").read_text()
    assert conf.index("Match User forge-tunnel") < conf.index("GatewayPorts no")
    # Settings that follow in other files must apply to everyone again.
    assert conf.endswith("Match all\n")
    assert "systemctl reload ssh.service" in (etc / "log").read_text()


@pytest.mark.parametrize("answer", ["echo gatewayports yes", "return 255"])
def test_a_server_that_ignores_the_limits_is_not_joined(etc, answer):
    done = bash(etc, KEY + "\n", "join", id=":", sshd=answer)
    assert done.returncode == 1 and "sshd_config.d" in done.stderr
    assert not (etc / "sshd.conf").exists() and not (etc / "tunnel").exists()
    assert "reload" not in ((etc / "log").read_text() if (etc / "log").exists() else "")


@pytest.mark.parametrize("key", ["", "ssh-rsa AAAA", 'command="id" ' + KEY, KEY + " x"])
def test_the_worker_accepts_only_a_plain_key(etc, key):
    assert bash(etc, key + "\n", "join", id=":").returncode == 1
    assert not (etc / "tunnel").exists()


def test_roles_do_not_mix(tmp_path):
    functions = subprocess.run(
        ["sed", "-nE", "/^(clamp|saved|facts|problems)\\(\\) /,/^}/p", SCRIPT],
        capture_output=True,
        text=True,
        check=True,
    ).stdout

    def found(role):
        shell = f"set -euo pipefail\nROLE={role} PORT=1 IMAGE=/none ETC=/none UNITS={tmp_path}"
        shell += f" TUNNEL={tmp_path}/tunnel"
        return subprocess.run(
            ["bash", "-c", f"{shell}\n{functions}\nfacts\nproblems"], capture_output=True, text=True
        ).stdout

    assert "extra worker" not in found("main") + found("worker")
    (tmp_path / "forge-ci-worker.service").touch()
    assert "is an extra worker" in found("main") and "already runs" not in found("worker")
    (tmp_path / "forge-ci-api.service").touch()
    assert "already runs Forge CI itself" in found("worker")
    assert "extra worker" not in found("main")


def test_the_tunnel_does_not_block_its_own_installation(tmp_path):
    """The main server listens on the port before the long installation starts."""
    functions = subprocess.run(
        ["sed", "-nE", "/^(clamp|saved|facts|problems)\\(\\) /,/^}/p", SCRIPT],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    head = f"PORT=8420 IMAGE=/none ETC=/none UNITS={tmp_path} TUNNEL={tmp_path}"

    def found(role):
        script = f"set -euo pipefail\nROLE={role} {head}\n{functions}\nss() {{ echo LISTEN; }}"
        return subprocess.run(
            ["bash", "-c", f"{script}\nfacts\nproblems"], capture_output=True, text=True
        ).stdout

    assert "Port 8420" in found("worker") and "Port 8420" in found("main")
    (tmp_path / ".ssh").mkdir()
    (tmp_path / ".ssh/authorized_keys").touch()
    assert "Port 8420" not in found("worker") and "Port 8420" in found("main")
