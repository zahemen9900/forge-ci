"""One command updates this computer, the main VPS and the extra workers."""

import subprocess
import sys

import pytest
from forge_cli import __main__ as cli
from forge_cli import update, workers
from forge_cli.ssh import Disconnected, Failure, Server, Stopped

MAIN, EXTRA = Server("me@main"), Server("me@extra")
NEW = "0.2.0"


@pytest.fixture(autouse=True)
def config(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)


@pytest.fixture
def fleet(monkeypatch):
    """Servers with a version each. None cannot be reached."""

    class State:
        versions = {"me@main": "0.1.0", "me@extra": "0.1.0"}
        stopped: set = set()
        failing: dict = {}
        busy: set = set()
        listed = ["vps-2"]
        sent: list = []

    state = State()
    state.versions, state.stopped, state.sent = dict(State.versions), set(), []
    state.failing, state.busy = {}, set()

    def installed(server, main):
        found = state.versions[server.target]
        if found is None:
            raise Disconnected("gone")
        return found, server.target not in state.stopped

    def send(server, options):
        state.sent.append((server.target, options))
        if server.target in state.failing:
            raise state.failing[server.target]
        if server.target not in state.busy:
            state.versions[server.target] = NEW
            state.stopped.discard(server.target)

    monkeypatch.setattr(update, "installed", installed)
    monkeypatch.setattr(update, "version", lambda: NEW)
    monkeypatch.setattr(update, "computer", lambda: False)
    monkeypatch.setattr(cli, "checkout", lambda: None)
    monkeypatch.setattr(cli, "require_build", lambda: None)
    monkeypatch.setattr(cli, "send", send)
    monkeypatch.setattr(workers, "home", lambda s: s.target)
    monkeypatch.setattr(workers, "listed", lambda _: [{"id": name} for name in state.listed])
    MAIN.save()
    workers.remember(MAIN, "vps-2", EXTRA)
    return state


def forge(monkeypatch, *words):
    monkeypatch.setattr("sys.argv", ["forge", "update", *words])
    cli.main()


def test_the_main_vps_goes_first_and_every_limit_stays(fleet, monkeypatch, capsys):
    forge(monkeypatch, "--yes")
    # Without sizes, the installer keeps the limits in use.
    assert fleet.sent == [("me@main", []), ("me@extra", ["--role=worker"])]
    out = capsys.readouterr().out.replace("→", "->")
    # The login tells servers apart, and the name is what forge workers uses.
    assert f"me@main (main)  0.1.0 -> {NEW}" in out
    assert f"me@extra (vps-2)  0.1.0 -> {NEW}" in out
    assert "Main VPS" not in out


def test_a_worker_called_main_does_not_hide_the_main_vps(fleet, monkeypatch):
    workers.store(MAIN, {"main": Server("me@main", 2222)})
    fleet.listed = ["main"]
    forge(monkeypatch, "--yes")
    # Both have the same version here, so the order and the role are what matters.
    assert [options for _, options in fleet.sent] == [[], ["--role=worker"]]


def test_a_server_that_is_up_to_date_keeps_its_jobs(fleet, monkeypatch, capsys):
    fleet.versions["me@main"] = NEW
    forge(monkeypatch, "--yes")
    assert fleet.sent == [("me@extra", ["--role=worker"])]
    fleet.sent.clear()
    # Nothing is left to do, so it must not even ask.
    forge(monkeypatch)
    assert not fleet.sent
    assert "up to date" in capsys.readouterr().out


def test_an_interrupted_update_is_finished(fleet, monkeypatch):
    """The files are new, but the installer stopped before it started the services."""
    fleet.versions = dict.fromkeys(fleet.versions, NEW)
    fleet.stopped = {"me@main"}
    forge(monkeypatch, "--yes")
    assert fleet.sent == [("me@main", [])]


def test_nothing_is_sent_without_a_yes(fleet, monkeypatch):
    with pytest.raises(SystemExit, match="keep their version"):
        forge(monkeypatch)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda _: "n")
    with pytest.raises(SystemExit, match="keep their version"):
        forge(monkeypatch)
    assert not fleet.sent


def test_a_lost_worker_does_not_hold_up_the_others(fleet, monkeypatch):
    fleet.versions["me@extra"] = None
    with pytest.raises(SystemExit, match=r"Not updated: me@extra \(vps-2\)"):
        forge(monkeypatch, "--yes")
    assert fleet.sent == [("me@main", [])]


def test_a_worker_without_a_login_here_is_named(fleet, monkeypatch):
    fleet.listed = ["vps-2", "vps-3"]
    # The second time, everything that this computer can reach is up to date.
    for _ in range(2):
        with pytest.raises(SystemExit, match="Not updated: vps-3"):
            forge(monkeypatch, "--yes")
    assert len(fleet.sent) == 2


@pytest.fixture
def third(fleet):
    workers.remember(MAIN, "vps-3", Server("me@third"))
    fleet.versions["me@third"] = "0.1.0"
    fleet.listed = ["vps-2", "vps-3"]
    return fleet


def test_a_failed_worker_does_not_hold_up_the_others(third, monkeypatch, capsys):
    third.failing["me@extra"] = Failure("no space left")
    with pytest.raises(SystemExit, match=r"Not updated: me@extra \(vps-2\)"):
        forge(monkeypatch, "--yes")
    assert third.versions["me@third"] == NEW
    assert "no space left" in capsys.readouterr().out


def test_ctrl_c_stops_all_of_it(third, monkeypatch):
    third.failing["me@extra"] = Stopped("Stopped watching.")
    with pytest.raises(SystemExit, match="Stopped watching"):
        forge(monkeypatch, "--yes")
    assert [target for target, _ in third.sent] == ["me@main", "me@extra"]


def test_workers_never_get_ahead_of_the_main_vps(third, monkeypatch):
    third.failing["me@main"] = Failure("no space left")
    with pytest.raises(SystemExit, match="no space left"):
        forge(monkeypatch, "--yes")
    # An older installation was still running, so the VPS showed that one instead.
    third.failing.clear()
    third.busy = {"me@main"}
    with pytest.raises(SystemExit, match="still runs 0.1.0"):
        forge(monkeypatch, "--yes")
    assert {target for target, _ in third.sent} == {"me@main"}


@pytest.mark.parametrize("target", ["me@main", "me@extra"])
def test_a_newer_server_is_never_downgraded(fleet, monkeypatch, target):
    fleet.versions[target] = "0.10.0"
    with pytest.raises(SystemExit, match="newer"):
        forge(monkeypatch, "--yes")
    assert not fleet.sent


def test_a_main_vps_without_forge_needs_setup(fleet, monkeypatch):
    fleet.versions["me@main"] = ""
    with pytest.raises(SystemExit, match="forge setup"):
        forge(monkeypatch, "--yes")
    assert not fleet.sent


def test_without_a_vps_only_this_computer_is_updated(fleet, monkeypatch, capsys):
    cli.Server.__init__.__globals__["config_path"]().unlink()
    forge(monkeypatch, "--yes")
    assert "No VPS is connected yet" in capsys.readouterr().out


def test_a_folder_is_always_sent_because_its_version_may_not_change(fleet, monkeypatch, tmp_path):
    fleet.versions = dict.fromkeys(fleet.versions, NEW)
    monkeypatch.setattr(cli, "checkout", lambda: tmp_path)
    monkeypatch.setattr(update, "computer", lambda: pytest.fail("a folder is not a uv tool"))
    forge(monkeypatch, "--yes")
    assert len(fleet.sent) == 2


def test_the_new_version_updates_the_servers(fleet, monkeypatch):
    """This process still holds the old code, so it must not send anything itself."""
    started = []

    def execv(path, words):
        started.append((path, words))
        raise SystemExit(0)

    monkeypatch.setattr(update, "computer", lambda: True)
    monkeypatch.setattr(cli.os, "execv", execv)
    with pytest.raises(SystemExit):
        forge(monkeypatch, "--yes")
    path, words = started[0]
    assert path == words[0] == sys.executable
    assert words[1:] == ["-P", "-m", "forge_cli", "update", "--servers-only", "--yes"]
    assert not fleet.sent
    monkeypatch.setattr(update, "computer", lambda: pytest.fail("it would never end"))
    forge(monkeypatch, *words[5:])
    assert len(fleet.sent) == 2


@pytest.fixture
def tool(monkeypatch, tmp_path):
    """An installation by uv in a folder that is not the default one."""
    prefix = tmp_path / "tools" / "forge-ci"
    prefix.mkdir(parents=True)
    path = tmp_path / "bin" / "forge"
    (prefix / "uv-receipt.toml").write_text(
        f'[tool]\nentrypoints = [{{ name = "forge", install-path = "{path}" }}]\n'
    )
    monkeypatch.setattr(sys, "prefix", str(prefix))
    monkeypatch.setattr(update.shutil, "which", lambda _: "/usr/bin/uv")
    return prefix


@pytest.mark.parametrize(("after", "changed"), [("0.1.0", False), (NEW, True)])
def test_uv_upgrades_the_command_that_is_running(tool, monkeypatch, tmp_path, after, changed):
    calls = []
    versions = iter(["0.1.0", after])
    monkeypatch.setattr(update, "version", lambda: next(versions))

    def run(command, env, check):
        calls.append((command, env["UV_TOOL_DIR"], env["UV_TOOL_BIN_DIR"]))
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(subprocess, "run", run)
    assert update.computer() is changed
    places = str(tmp_path / "tools"), str(tmp_path / "bin")
    assert calls == [(["/usr/bin/uv", "tool", "upgrade", "forge-ci"], *places)]


def test_a_failed_upgrade_stops_before_the_servers(tool, monkeypatch):
    monkeypatch.setattr(update, "version", lambda: "0.1.0")
    monkeypatch.setattr(subprocess, "run", lambda c, **_: subprocess.CompletedProcess(c, 2))
    with pytest.raises(Failure, match="uv could not update"):
        update.computer()


def test_another_installer_is_left_alone(tool, monkeypatch, capsys):
    (tool / "uv-receipt.toml").unlink()
    monkeypatch.setattr(subprocess, "run", lambda *_, **__: pytest.fail("not ours to change"))
    assert update.computer() is False
    assert "the way you installed it" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("answer", "main", "expected"),
    [
        ("/x/forge_ci-0.1.3.dist-info\nactive\nactive\n", True, ("0.1.3", True)),
        ("/x/forge_ci-0.1.3.dist-info\nactive\ninactive\n", True, ("0.1.3", False)),
        ("/x/forge_ci-0.1.3.dist-info\nactive\n", False, ("0.1.3", True)),
        ("inactive\ninactive\n", True, ("", False)),
    ],
)
def test_a_server_reports_its_version(monkeypatch, answer, main, expected):
    asked = []
    monkeypatch.setattr(Server, "run", lambda _, *words: (asked.append(words), answer)[1])
    monkeypatch.setattr(Server, "sudo", lambda *_, **__: pytest.fail("this needs no password"))
    assert update.installed(MAIN, main) == expected
    # An extra worker has no API of its own.
    assert ("forge-ci-api" in asked[0][-1]) is main


def test_the_question_runs_in_a_real_shell(monkeypatch, tmp_path):
    """With commands of our own, so it never matters what this computer has installed."""

    def run(self, *words):
        return subprocess.run(
            ["/bin/sh", *words[1:]],
            capture_output=True,
            check=True,
            text=True,
            env={"PATH": str(tmp_path)},
        ).stdout

    def command(name, body):
        path = tmp_path / name
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(0o755)

    monkeypatch.setattr(Server, "run", run)
    # A server without Forge is an answer, not an error.
    command("ls", "echo missing >&2; exit 2")
    command("systemctl", "echo inactive; echo inactive; exit 3")
    assert update.installed(MAIN, True) == ("", False)
    command("ls", "echo /opt/x/site-packages/forge_ci-0.1.3.dist-info")
    command("systemctl", "echo active; echo active")
    assert update.installed(MAIN, True) == ("0.1.3", True)


@pytest.fixture
def snapshot(fleet, monkeypatch):
    """The main VPS runs the new version and still has a snapshot of the one before."""
    fleet.versions = {"me@main": NEW, "me@extra": "0.1.0"}
    fleet.earlier = f"from={NEW}\nto=0.1.0\ntaken=1700000000\n"

    def sudo(server, *words, data=b""):
        assert server.target == "me@main" and words == ("bash", "-s", "--", "earlier")
        assert data.startswith(b"#!")
        return fleet.earlier

    def send(server, options):
        fleet.sent.append((server.target, options))
        if server.target not in fleet.busy:
            fleet.versions[server.target] = "0.1.0"

    monkeypatch.setattr(Server, "sudo", sudo)
    monkeypatch.setattr(cli, "send", send)
    monkeypatch.setattr(update, "computer", lambda: pytest.fail("this computer stays as it is"))
    return fleet


def test_undo_returns_the_main_vps_to_the_version_before(snapshot, monkeypatch, capsys):
    forge(monkeypatch, "--undo", "--yes")
    assert snapshot.sent == [("me@main", ["--undo"])]
    out = capsys.readouterr().out
    assert "0.1.0" in out and "2023" in out


def test_undo_asks_first(snapshot, monkeypatch):
    with pytest.raises(SystemExit, match="Nothing was changed"):
        forge(monkeypatch, "--undo")
    assert not snapshot.sent


def test_undo_without_a_snapshot_changes_nothing(snapshot, monkeypatch):
    snapshot.earlier = f"from={NEW}\nto=\n"
    with pytest.raises(SystemExit, match="no snapshot"):
        forge(monkeypatch, "--undo", "--yes")
    assert not snapshot.sent


def test_undo_never_leaves_a_worker_ahead_of_the_main_vps(snapshot, monkeypatch, capsys):
    snapshot.versions["me@extra"] = NEW
    with pytest.raises(SystemExit, match="forge workers remove vps-2"):
        forge(monkeypatch, "--undo", "--yes")
    assert not snapshot.sent
    # A worker that is gone must not stand in the way.
    snapshot.versions["me@extra"] = None
    forge(monkeypatch, "--undo", "--yes")
    assert snapshot.sent
    assert "vps-2" in capsys.readouterr().out


def test_undo_notices_when_the_version_did_not_change(snapshot, monkeypatch):
    snapshot.busy = {"me@main"}
    with pytest.raises(SystemExit, match=f"still runs {NEW}"):
        forge(monkeypatch, "--undo", "--yes")
