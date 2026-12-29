"""Keep the dashboard reachable from this computer, without a terminal."""

import contextlib
import json
import os
import shutil
import signal
import socket
import subprocess
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

import httpx

from .ssh import Disconnected, Server, config_path

PAUSE = 10.0
SOCKET = "s"
# The first connection is made in the terminal, where ssh can ask for a passphrase. When it is
# lost, this connects again. It must stop after a refusal, or the VPS may block this computer.
HELPER = """
pause=$1
shift
while ssh -F /dev/null -S s -O check forge; do sleep "$pause"; done
while :; do
  "$@" 2>log
  grep -Eq 'Permission denied|Host key verification failed|local forwarding' log && exit
  sleep "$pause"
done
"""


def folder() -> Path:
    return config_path().with_name("dashboard")


def state() -> dict[str, Any]:
    try:
        found = json.loads((folder() / "state.json").read_text())
    except (OSError, ValueError):
        return {}
    return found if isinstance(found, dict) else {}


def login(server: Server) -> dict[str, Any]:
    return {k: v for k, v in asdict(server).items() if k in ("target", "port", "identity")}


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
    stop()
    place = folder()
    place.mkdir(mode=0o700, parents=True)
    forward = f"127.0.0.1:{port}:127.0.0.1:8420"
    options = ("-N", "-o", "ExitOnForwardFailure=yes", "-L", forward)
    first = ("-f", "-M", "-S", SOCKET, "-o", "ControlPersist=no")
    with (place / "log").open("wb") as log:
        done = subprocess.run(
            server.ssh(*first, *options),
            cwd=place,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=log,
            check=False,
        )
    if done.returncode:
        lines = (place / "log").read_text(errors="replace").strip().splitlines()
        shutil.rmtree(place, ignore_errors=True)
        raise Disconnected("Could not connect to the dashboard. " + "".join(lines[-1:]))
    again = ("-o", "BatchMode=yes", "-o", "ControlMaster=no", "-o", "ControlPath=none")
    # Its own session, so closing the terminal does not reach it.
    helper = subprocess.Popen(
        ["/bin/sh", "-c", HELPER, str(place), str(PAUSE), *server.ssh(*again, *options)],
        cwd=place,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    saved = {"server": login(server), "port": port, "pid": helper.pid}
    (place / "state.json").write_text(json.dumps(saved) + "\n")


def helps(pid: int) -> bool:
    """After a restart of this computer, the saved number can belong to any program."""
    command = ["ps", "-ww", "-o", "args=", "-p", str(pid)]
    done = subprocess.run(command, capture_output=True, check=False)
    return str(folder()) in done.stdout.decode(errors="replace")


def stop() -> bool:
    """Return whether it was open."""
    if not folder().is_dir():
        return False
    found = state()
    pid, port = found.get("pid"), found.get("port")
    # The helper first, so that it does not connect again.
    was = False
    if isinstance(pid, int) and pid > 1 and helps(pid):
        was = True
        with contextlib.suppress(ProcessLookupError):
            os.killpg(pid, signal.SIGTERM)
    was = control("exit") or was
    if was and port:
        # Both end shortly after they were asked, and the port may be needed again.
        limit = time.monotonic() + 5
        while taken(port) and time.monotonic() < limit:
            time.sleep(0.05)
    shutil.rmtree(folder(), ignore_errors=True)
    return was
