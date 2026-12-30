"""Keep the dashboard reachable from this computer, without a terminal."""

import contextlib
import fcntl
import json
import os
import shutil
import signal
import socket
import subprocess
import time
from collections.abc import Iterator
from dataclasses import asdict, replace
from pathlib import Path
from typing import Any

import httpx

from .ssh import Disconnected, Server, config_path

PAUSE = 10.0
SOCKET = "s"
SHELL = ("/bin/sh", "-c")
# The first connection is made in the terminal, where ssh can ask for a passphrase. When it is
# lost, this connects again. It must stop after a refusal, or the VPS may block this computer.
HELPER = """
pause=$1
shift
refused='Permission denied|Too many authentication failures'
refused="$refused|Host key verification failed|local forwarding"
while ssh -F /dev/null -S s -O check forge; do sleep "$pause"; done
while :; do
  "$@" 2>log
  grep -Eq "$refused" log && exit
  sleep "$pause"
done
"""


def folder() -> Path:
    return config_path().with_name("dashboard")


@contextlib.contextmanager
def alone() -> Iterator[None]:
    """Two terminals can run this at once. Each must see all that the other one started."""
    path = folder().with_suffix(".lock")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with path.open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def state() -> dict[str, Any]:
    try:
        found = json.loads((folder() / "state.json").read_text())
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def settled(server: Server) -> Server:
    """ssh runs in another folder here, so a relative path to a key must not depend on it."""
    if not server.identity:
        return server
    return replace(server, identity=str(Path(server.identity).expanduser().absolute()))


def login(server: Server) -> dict[str, Any]:
    found = asdict(settled(server))
    return {k: v for k, v in found.items() if k in ("target", "port", "identity")}


def control(word: str) -> bool:
    """Ask the connection that was made in the terminal."""
    if not folder().is_dir():
        return False
    # A short path, because the system limits the length of a socket's name.
    command = ["ssh", "-F", "/dev/null", "-S", SOCKET, "-O", word, "forge"]
    done = subprocess.run(command, cwd=folder(), capture_output=True, check=False)
    return done.returncode == 0


def answers(port: int, wait: float = 0) -> bool:
    limit = time.monotonic() + wait
    while True:
        with contextlib.suppress(httpx.HTTPError):
            url = f"http://127.0.0.1:{port}/health/live"
            if httpx.get(url, timeout=3, trust_env=False).status_code == 200:
                return True
        if time.monotonic() >= limit:
            return False
        time.sleep(0.5)


def taken(port: int) -> bool:
    with contextlib.suppress(OSError), socket.create_connection(("127.0.0.1", port), 1):
        return True
    return False


def running(server: Server) -> int | None:
    """The port of a connection that still works.

    A sign-in link goes there, so an answer is not enough. The port must be known to be ours.
    """
    found = state()
    if found.get("server") != login(server) or not control("check"):
        return None
    port = int(found["port"])
    return port if answers(port) else None


def start(server: Server, port: int) -> None:
    """Connect while the terminal is there, then leave it."""
    with alone():
        end()
        folder().mkdir(mode=0o700, parents=True)
        helper = None
        try:
            connect(settled(server), port)
            helper = watch(settled(server), port)
            saved = {"server": login(server), "port": port, "pid": helper}
            (folder() / "state.json").write_text(json.dumps(saved) + "\n")
        except BaseException:
            # Without the saved state, nothing could stop these later.
            finish(helper, port)
            raise


def forward(port: int) -> tuple[str, ...]:
    where = f"127.0.0.1:{port}:127.0.0.1:8420"
    return ("-N", "-o", "ExitOnForwardFailure=yes", "-L", where)


def connect(server: Server, port: int) -> None:
    log = folder() / "log"
    first = ("-f", "-M", "-S", SOCKET, "-o", "ControlPersist=no")
    with log.open("wb") as errors:
        done = subprocess.run(
            server.ssh(*first, *forward(port)),
            cwd=folder(),
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=errors,
            check=False,
        )
    if done.returncode:
        lines = log.read_text(errors="replace").strip().splitlines()
        raise Disconnected("Could not connect to the dashboard. " + "".join(lines[-1:]))


def watch(server: Server, port: int) -> int:
    """Start the helper in its own session, so closing the terminal does not reach it."""
    again = ("-o", "BatchMode=yes", "-o", "ControlMaster=no", "-o", "ControlPath=none")
    command = server.ssh(*again, *forward(port))
    helper = subprocess.Popen(
        [*SHELL, HELPER, str(folder()), str(PAUSE), *command],
        cwd=folder(),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    return helper.pid


def helps(pid: int) -> bool:
    """After a restart of this computer, the saved number can belong to any program."""
    command = ["ps", "-ww", "-o", "pgid=,args=", "-p", str(pid)]
    done = subprocess.run(command, capture_output=True, check=False)
    group, _, words = done.stdout.decode(errors="replace").strip().partition(" ")
    ours = words.lstrip().startswith(" ".join(SHELL) + " ") and f" {folder()} " in words
    return ours and group == str(pid)


def stop() -> bool:
    """Return whether it was open."""
    with alone():
        return end()


def end() -> bool:
    if not folder().is_dir():
        return False
    found = state()
    pid, port = found.get("pid"), found.get("port")
    ours = isinstance(pid, int) and pid > 1 and helps(pid)
    return finish(pid if ours else None, port)


def finish(helper: int | None, port: int | None) -> bool:
    # The helper first, so that it does not connect again.
    if helper:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(helper, signal.SIGTERM)
    was = control("exit") or helper is not None
    if was and port:
        # Both end shortly after they were asked, and the port may be needed again.
        limit = time.monotonic() + 5
        while taken(port) and time.monotonic() < limit:
            time.sleep(0.05)
    shutil.rmtree(folder(), ignore_errors=True)
    return was
