import argparse
import re
import socket
import sys
import time

import pytest
from forge_cli import __main__ as cli
from forge_cli import ui, wizard
from forge_cli.ssh import Failure, Server

FACTS = """os=ubuntu 24.04
cpus=4
ram_mb=16000
available_mb=14000
disk_free_mb=100000
installed=no
budget_memory_mb=5330
budget_cpus=2
budget_disk_gb=19
disk_reserve_mb=19700
"""


@pytest.fixture(autouse=True)
def home(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "require_build", lambda: None)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    keys = tmp_path / ".ssh"
    keys.mkdir()
    for name in ("good", "old"):
        (keys / name).write_text("-----BEGIN OPENSSH PRIVATE KEY-----\n")
    (keys / "good.pub").write_text("ssh-ed25519 AAAA\n")
    return tmp_path


def answers(monkeypatch, *lines):
    """Answer each question in turn and record what was asked."""
    asked, left = [], list(lines)

    def reply(prompt=""):
        asked.append(prompt.strip())
        return left.pop(0)

    monkeypatch.setattr("builtins.input", reply)
    return asked, left


def fake_ssh(monkeypatch, folder, body):
    """A stand-in for the ssh command. The remote command is its last argument."""
    path = folder / "bin" / "ssh"
    path.parent.mkdir()
    path.write_text('#!/bin/bash\nremote="${@: -1}"\n' + body)
    path.chmod(0o755)
    monkeypatch.setenv("PATH", f"{path.parent}:/usr/bin:/bin")


@pytest.mark.parametrize(
    ("text", "target", "port"),
    [
        ("root@203.0.113.10", "root@203.0.113.10", None),
        ("my-vps", "my-vps", None),
        ("ssh me@vps -p 2222", "me@vps", 2222),
        ("ssh -p2222 -l me vps", "me@vps", 2222),
        ("me@vps:2200", "me@vps", 2200),
    ],
)
def test_login_accepts_what_people_paste(text, target, port):
    server = wizard.login(text)
    assert (server.target, server.port) == (target, port)


@pytest.mark.parametrize(
    "text",
    ["ssh", "me@vps reboot", "ssh -o ProxyCommand=id me@vps", "me@vps -p", "me@vps:0", "'me@vps"],
)
def test_login_refuses_what_it_cannot_keep(text):
    with pytest.raises(Failure):
        wizard.login(text)


def test_login_reads_the_key(home):
    assert wizard.login("ssh -i ~/.ssh/good me@vps").identity == str(home / ".ssh/good")
    with pytest.raises(Failure, match="not a private key"):
        wizard.login("ssh -i ~/.ssh/good.pub me@vps")


def test_a_refused_key_is_not_offered_again(monkeypatch, capsys, home):
    monkeypatch.setattr(
        Server,
        "reach",
        lambda s: "" if (s.identity or "").endswith("good") else "Permission denied (publickey).",
    )
    # The keys are listed as good, old. Once old is refused, good is the only one.
    answers(monkeypatch, "me@vps", "2", "1")
    assert wizard.server().identity == str(home / ".ssh/good")
    last = capsys.readouterr().out.rsplit("did not accept old", 1)[1]
    assert "good" in last and "old" not in last


def test_setup_remembers_the_key(monkeypatch, home):
    monkeypatch.setattr(Server, "reach", lambda _: "")
    saved = Server("me@vps", 2222, str(home / ".ssh/good"))
    answers(monkeypatch, "", "other")
    assert wizard.server(saved) == saved
    assert wizard.server(saved).identity is None


def test_limits_keep_the_last_working_answer(monkeypatch, capsys):
    tried = []

    def check(options):
        tried.append(options)
        if "--cpus=9" in options:
            raise Failure("The CPU budget must be 1 to 2 cores.")
        return dict(line.split("=", 1) for line in FACTS.splitlines())

    answers(monkeypatch, "n", "9", "", "30", "50", "n", "x", "2", "", "30", "50", "")
    _, options = wizard.limits(check)
    assert options == ["--cpus=2", "--memory-mb=5330", "--disk-gb=30", "--reserve-mb=51200"]
    assert tried == [[], ["--cpus=9", *options[1:]], [], options]
    assert "1 to 2 cores" in capsys.readouterr().out


def test_an_installed_server_is_not_asked_for_a_disk_size(monkeypatch, capsys):
    facts = dict(line.split("=", 1) for line in FACTS.splitlines()) | {"installed": "yes"}
    answers(monkeypatch, "n", "", "", "50", "")
    _, options = wizard.limits(lambda _: facts)
    assert options == ["--cpus=2", "--memory-mb=5330", "--reserve-mb=51200"]
    assert "keeps its size" in capsys.readouterr().out


def run_setup(monkeypatch, home, installer):
    fake_ssh(
        monkeypatch,
        home,
        f"""
echo "$remote" >> {home}/log
case "$remote" in
  *"sudo -n true"*) exit 1 ;;
  "sudo -k"*) read -r password; [ "$password" = right ] || exit 1 ;;
esac
case "$remote" in
  *" check"*) cat >/dev/null; cat <<'X'
{FACTS}X
  ;;
  *detach*) {installer} ;;
  *tar*) cat >/dev/null; echo /stage ;;
  *github.env*) echo no ;;
esac
""",
    )
    typed = iter(["wrong", "right"])
    monkeypatch.setattr("getpass.getpass", lambda _: next(typed))
    monkeypatch.setattr(cli, "bundle", lambda: b"x")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(ui, "live", lambda: True)
    monkeypatch.setattr("sys.argv", ["forge"])


def test_plain_forge_sets_up_a_server_once(monkeypatch, capsys, home):
    run_setup(
        monkeypatch,
        home,
        "echo '==> Installing packages'; echo noise; echo; echo '==> Starting Forge CI'",
    )
    asked, left = answers(monkeypatch, "me@vps", "", "", "n")
    cli.main()
    out = capsys.readouterr().out
    assert not left and asked[-1].startswith("Connect GitHub now?")
    assert "password was not accepted" in out and "Installing packages" in out
    assert "noise" not in out
    assert "right" not in (home / "log").read_text()
    assert Server.load().target == "me@vps"
    # The next plain `forge` must not start another installation.
    cli.main()
    assert "forge open" in capsys.readouterr().out


def test_a_failed_installation_shows_its_last_messages(monkeypatch, capsys, home):
    run_setup(monkeypatch, home, "echo '==> Installing packages'; echo 'error: no mirror'; exit 1")
    answers(monkeypatch, "me@vps", "", "")
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code not in (0, None)
    assert "error: no mirror" in capsys.readouterr().out
    with pytest.raises(Failure):
        Server.load()


def test_an_unbuilt_copy_stops_before_any_question(monkeypatch, tmp_path):
    monkeypatch.undo()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(cli, "REMOTE", tmp_path)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("sys.argv", ["forge"])
    with pytest.raises(SystemExit, match="make dashboard"):
        cli.main()


def test_setup_needs_a_terminal(monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    monkeypatch.setattr("sys.argv", ["forge"])
    with pytest.raises(SystemExit, match="forge connect"):
        cli.main()


def test_progress_ignores_sections_repeated_after_a_reconnection(monkeypatch, capsys):
    monkeypatch.setattr(ui, "live", lambda: True)
    with ui.Progress() as progress:
        for line in ("==> One", "==> Two", "==> One", "==> Two"):
            progress.line(line)
        time.sleep(0.25)
    plain = re.sub(r"\033\[[0-9;]*[mK]", "", capsys.readouterr().out)
    assert re.findall(r"✓ (\w+)", plain) == ["One", "Two"]


def test_banner_works_everywhere(monkeypatch, capsys):
    ui.banner()
    assert "\033" not in capsys.readouterr().out
    monkeypatch.setattr(ui, "fits", lambda _: False)
    ui.banner()
    assert "FORGE CI" in capsys.readouterr().out


@pytest.fixture
def busy():
    with socket.socket() as other:
        other.bind(("127.0.0.1", 0))
        other.listen()
        yield other.getsockname()[1]


def test_the_dashboard_uses_another_port_when_its_own_is_taken(monkeypatch, busy):
    monkeypatch.setattr(cli, "DASHBOARD_PORT", busy)
    assert cli.free_port(None) not in (0, busy)


def test_a_taken_port_is_refused_before_a_sign_in_link_exists(monkeypatch, busy):
    Server("me@vps").save()
    monkeypatch.setattr(Server, "sudo", lambda *_, **__: pytest.fail("asked for a link"))
    with pytest.raises(Failure, match=f"Port {busy} is already in use"):
        cli.tunnel(argparse.Namespace(local_port=busy, no_browser=False))


def test_personal_and_multiple_organizations(monkeypatch):
    _, left = answers(monkeypatch, "3", "acme", "y", "lab", "n")
    assert wizard.owners() == [None, "acme", "lab"]
    assert not left


def test_github_reuses_personal_app_and_attaches_org(monkeypatch):
    import json

    calls = []
    urls = []

    class Saved:
        def sudo(self, *command, data=None):
            calls.append(command[-1])
            if command[-1] == "accounts":
                return json.dumps(
                    {
                        "owner": "sam",
                        "apps": [
                            {
                                "account": "sam",
                                "url": "https://github.com/apps/personal/installations/new",
                            }
                        ],
                    }
                )
            if command[-1] == "add-github":
                assert json.loads(data)["account"] == "acme"
                return "https://github.com/apps/team/installations/new"
            assert command[-1] == "repositories"
            return "[]"

    class Setup:
        url = "http://127.0.0.1:8888/"

        def __init__(self, name, public, org):
            assert org == "acme"

        def wait(self):
            return "fixture"

        def server_close(self):
            pass

    def exchange(http, code, admin):
        assert admin == "sam"
        return {"account": "acme", "admin": {"login": "sam"}}

    monkeypatch.setattr(cli.Server, "load", lambda: Saved())
    monkeypatch.setattr(cli, "Setup", Setup)
    monkeypatch.setattr(cli, "exchange", exchange)
    monkeypatch.setattr(cli, "browse", urls.append)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr(wizard, "owners", lambda: [None, "acme"])
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    cli.github(argparse.Namespace(name=None, organization=None, admin=None, public_url=None))
    assert calls == ["accounts", "repositories", "add-github", "repositories"]
    assert "personal" in urls[0] and "team" in urls[-1]
