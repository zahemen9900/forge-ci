"""The dashboard stays open without a terminal. A stand-in for ssh makes real processes."""

import os
import signal
import socket
import subprocess
import sys
import time

import httpx
import pytest
from forge_cli import __main__ as cli
from forge_cli import dashboard
from forge_cli.ssh import Failure, Server

VPS = Server("me@vps")
LINK = "/api/v1/auth/local?token=abc"

# Like ssh: -f returns once the port is open, and -O asks the one that -M started.
SSH = """#!{python}
import http.server, os, signal, sys
args = sys.argv[1:]
with open("{calls}", "a") as calls:
    calls.write(" ".join(args) + "\\n")
if "-O" in args:
    try:
        pid = int(open("s").read())
        os.kill(pid, signal.SIGTERM if "exit" in args else 0)
    except (OSError, ValueError):
        sys.exit(255)
    sys.exit(0)
if os.path.exists("{refuse}"):
    sys.exit(open("{refuse}").read() or "me@vps: Permission denied (publickey).")
class Health(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
    def log_message(self, *_):
        pass
port = int(args[args.index("-L") + 1].split(":")[1])
server = http.server.HTTPServer(("127.0.0.1", port), Health)
if "-f" in args:
    if child := os.fork():
        # Before it returns, as ssh does.
        with open("s", "w") as file:
            file.write(str(child))
        os._exit(0)
    os.setsid()
server.serve_forever()
"""


@pytest.fixture(autouse=True)
def computer(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    path = tmp_path / "bin" / "ssh"
    path.parent.mkdir()
    path.write_text(
        SSH.format(python=sys.executable, calls=tmp_path / "calls", refuse=tmp_path / "refuse")
    )
    path.chmod(0o755)
    monkeypatch.setenv("PATH", f"{path.parent}:{os.environ['PATH']}")
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        monkeypatch.setattr(cli, "DASHBOARD_PORT", probe.getsockname()[1])
    monkeypatch.setattr(dashboard, "PAUSE", 0.2)
    monkeypatch.setattr(Server, "sudo", lambda *_, **__: LINK + "\n")
    VPS.save()
    yield tmp_path
    dashboard.stop()


@pytest.fixture
def opened(monkeypatch):
    found: list = []
    monkeypatch.setattr(cli.webbrowser, "open", found.append)
    return found


def forge(monkeypatch, *words):
    monkeypatch.setattr("sys.argv", ["forge", *words])
    cli.main()


def answers(port):
    try:
        url = f"http://127.0.0.1:{port}/health/live"
        return httpx.get(url, timeout=1, trust_env=False).status_code == 200
    except httpx.HTTPError:
        return False


def until(check):
    limit = time.monotonic() + 10
    while not check():
        assert time.monotonic() < limit
        time.sleep(0.05)


def connections(folder):
    return [c for c in (folder / "calls").read_text().splitlines() if "-L" in c]


def test_open_returns_and_the_dashboard_stays(monkeypatch, opened, capsys):
    forge(monkeypatch, "open")
    port = cli.DASHBOARD_PORT
    assert opened == [f"http://127.0.0.1:{port}{LINK}"]
    assert answers(port)
    out = capsys.readouterr().out
    assert "close this terminal" in out and "forge close" in out
    # Closing a terminal ends its session, so nothing may belong to ours.
    helper = dashboard.state()["pid"]
    assert os.getsid(helper) == helper != os.getsid(0)
    forge(monkeypatch, "close")
    assert not answers(port)
    assert not dashboard.folder().exists()
    assert "closed" in capsys.readouterr().out


def test_open_again_uses_the_same_connection(monkeypatch, opened, computer):
    forge(monkeypatch, "open")
    forge(monkeypatch, "open")
    # Every time a new link, because each works once.
    assert len(opened) == 2
    assert len(connections(computer)) == 1


def test_another_vps_or_port_replaces_it(monkeypatch, opened, computer):
    forge(monkeypatch, "open")
    Server("me@other").save()
    forge(monkeypatch, "open")
    assert [c.split()[-1] for c in connections(computer)] == ["me@vps", "me@other"]
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    forge(monkeypatch, "open", "--local-port", str(port))
    assert answers(port) and not answers(cli.DASHBOARD_PORT)


def test_it_connects_again_after_the_network_was_lost(monkeypatch, opened, computer):
    forge(monkeypatch, "open")
    os.kill(int((dashboard.folder() / "s").read_text()), signal.SIGKILL)
    until(lambda: len(connections(computer)) == 2 and answers(cli.DASHBOARD_PORT))
    # Nobody can answer a question in the background.
    assert "BatchMode=yes" in connections(computer)[1]
    forge(monkeypatch, "close")
    assert not answers(cli.DASHBOARD_PORT)


@pytest.mark.parametrize("answer", ["", "Received disconnect: Too many authentication failures"])
def test_a_refused_login_is_not_repeated(monkeypatch, opened, computer, answer):
    """Many refused logins can get this computer blocked by the VPS."""
    forge(monkeypatch, "open")
    helper = dashboard.state()["pid"]
    (computer / "refuse").write_text(answer)
    os.kill(int((dashboard.folder() / "s").read_text()), signal.SIGKILL)

    def gone():
        done = subprocess.run(["ps", "-o", "stat=", "-p", str(helper)], capture_output=True)
        return not done.stdout.strip() or done.stdout.startswith(b"Z")

    until(gone)
    assert not answers(cli.DASHBOARD_PORT)


def test_a_failed_connection_says_why_and_leaves_nothing(monkeypatch, opened, computer):
    (computer / "refuse").touch()
    with pytest.raises(SystemExit, match="Permission denied"):
        forge(monkeypatch, "open")
    assert not opened and not dashboard.folder().exists()


def test_close_never_stops_a_program_that_is_not_ours(monkeypatch, capsys):
    """After a restart of this computer, the old number can belong to anything."""
    folder = dashboard.folder()
    # Even to a program that works with the same folder.
    command = ["sh", "-c", "sleep 60; true", "x", str(folder / "log")]
    with subprocess.Popen(command, start_new_session=True) as other:
        folder.mkdir(parents=True)
        (folder / "state.json").write_text(f'{{"pid": {other.pid}, "port": 1, "server": {{}}}}')
        forge(monkeypatch, "close")
        time.sleep(0.1)
        assert other.poll() is None
        os.killpg(other.pid, signal.SIGKILL)
    assert not folder.exists()
    assert "not open" in capsys.readouterr().out


def test_a_sign_in_link_needs_our_own_connection(monkeypatch, opened):
    """Another program could have taken the port while the connection was down."""
    forge(monkeypatch, "open")
    with monkeypatch.context() as patched:
        patched.setattr(dashboard, "control", lambda _: False)
        assert dashboard.answers(cli.DASHBOARD_PORT)
        assert dashboard.running(VPS) is None


def test_a_connection_lost_while_the_link_is_made_is_replaced(monkeypatch, opened, computer):
    forge(monkeypatch, "open")

    def sudo(*_, **__):
        # Asking for the link takes a while, and it can even wait for a password.
        os.killpg(dashboard.state()["pid"], signal.SIGKILL)
        os.kill(int((dashboard.folder() / "s").read_text()), signal.SIGKILL)
        until(lambda: not dashboard.taken(cli.DASHBOARD_PORT))
        return LINK

    monkeypatch.setattr(Server, "sudo", sudo)
    forge(monkeypatch, "open")
    assert len(opened) == len(connections(computer)) == 2
    assert answers(cli.DASHBOARD_PORT)


def test_two_at_once_leave_one_connection(computer):
    """Whatever wins, forge close must be able to stop all of it."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        other = probe.getsockname()[1]
    ports = (cli.DASHBOARD_PORT, other)
    code = (
        "import sys; from forge_cli import dashboard; from forge_cli.ssh import Server;"
        "dashboard.start(Server('me@vps'), int(sys.argv[1]))"
    )
    started = [subprocess.Popen([sys.executable, "-c", code, str(p)]) for p in ports]
    assert [p.wait(20) for p in started] == [0, 0]
    assert sum(answers(p) for p in ports) == 1
    dashboard.stop()
    time.sleep(0.5)
    assert not any(answers(p) for p in ports)


def test_a_half_started_dashboard_is_cleaned_up(monkeypatch):
    helpers = []
    real = subprocess.Popen

    def popen(command, **options):
        process = real(command, **options)
        if command[0] == "/bin/sh":
            helpers.append(process)
        return process

    def full(*_):
        raise OSError("No space left on device")

    monkeypatch.setattr(subprocess, "Popen", popen)
    monkeypatch.setattr(dashboard.json, "dumps", full)
    with pytest.raises(OSError, match="No space"):
        dashboard.start(VPS, cli.DASHBOARD_PORT)
    assert helpers[0].wait(5)
    assert not answers(cli.DASHBOARD_PORT) and not dashboard.folder().exists()


def test_a_relative_key_still_works(monkeypatch, opened, computer):
    monkeypatch.chdir(computer)
    Server("me@vps", identity="keys/mine").save()
    forge(monkeypatch, "open")
    forge(monkeypatch, "open")
    (only,) = connections(computer)
    assert f"-i {computer}/keys/mine " in only


def test_removing_forge_closes_the_dashboard(monkeypatch, opened):
    forge(monkeypatch, "open")
    monkeypatch.setattr(Server, "run", lambda *_, **__: "")
    forge(monkeypatch, "uninstall", "--yes")
    assert not answers(cli.DASHBOARD_PORT)


def test_a_dashboard_without_an_answer_is_closed(monkeypatch, opened):
    monkeypatch.setattr(dashboard, "answers", lambda *_, **__: False)
    with pytest.raises(Failure, match="did not answer"):
        cli.tunnel(cli.argparse.Namespace(local_port=None, no_browser=False))
    assert not opened and not dashboard.folder().exists()


def test_open_does_not_wait_for_a_blocking_browser(monkeypatch, computer, capsys):
    """A custom $BROWSER handled by GenericBrowser must not block `forge open`."""
    import webbrowser

    seen = computer / "browser.txt"
    fake = computer / "fake-browser"
    fake.write_text(
        f"#!{sys.executable}\n"
        "import os, sys, time\n"
        f"open({str(seen)!r}, 'w').write(f'{{os.getpid()}}\\n{{sys.argv[1]}}\\n')\n"
        "time.sleep(60)\n"
    )
    fake.chmod(0o755)
    monkeypatch.setattr(cli.webbrowser, "get", lambda: webbrowser.GenericBrowser(str(fake)))

    started = time.monotonic()
    forge(monkeypatch, "open")
    elapsed = time.monotonic() - started
    assert elapsed < 10

    until(lambda: seen.is_file() and len(seen.read_text().splitlines()) >= 2)
    pid_text, url = seen.read_text().splitlines()[:2]
    pid = int(pid_text)
    try:
        assert url == f"http://127.0.0.1:{cli.DASHBOARD_PORT}{LINK}"
        assert os.getsid(pid) == pid != os.getsid(0)
        assert "close this terminal" in capsys.readouterr().out
    finally:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
