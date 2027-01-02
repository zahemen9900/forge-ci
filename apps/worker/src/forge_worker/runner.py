"""Run one GitHub Actions job per container using GitHub's just-in-time runner."""

import os
import re
import socket
import sys
import traceback
from typing import Protocol

import httpx
from forge_contracts.jobs import RunnerPoll

from .usage import Usage
from .worker import PREFIX, Canceled, Check, Expired, Lease, Lines, Lost, Write

# Must stay shorter than the API's LEASE for runners.
GRACE = 60.0
RESULT = re.compile(r"completed with result: (\w+)")
STATES = {
    "ready": "Ready for jobs",
    "memory": "Paused: memory is low",
    "disk": "Paused: disk space is low",
    "busy": "Paused: other programs keep the processor busy",
    "containment": "Stopped: a safety check failed",
    "runtime": "Stopped: Docker is not responding",
}


def tell(reason: str) -> None:
    """Tell systemd the real state, so a broken worker never looks healthy."""
    path = os.getenv("NOTIFY_SOCKET")
    if path:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as sock:
            sock.connect("\0" + path[1:] if path[0] == "@" else path)
            sock.sendall(f"READY=1\nSTATUS={STATES[reason]}".encode())


class Host(Protocol):
    usage: Usage

    def ready(self) -> tuple[str, int]: ...
    def github(self, name: str, project: int, config: str, write: Write, check: Check) -> int: ...
    def cleanup(self) -> None: ...


class Runner:
    def __init__(self, client: httpx.Client, host: Host):
        self.client = client
        self.host = host
        self.booted = False

    def boot(self) -> None:
        """Tell the API this process just started so any orphaned lease closes immediately."""
        if self.booted:
            return
        response = self.client.post(PREFIX + "/runners/boot", json={}, timeout=15)
        # Older APIs do not have /boot; ignore 404/405 so upgrades stay seamless.
        if response.status_code not in (404, 405):
            response.raise_for_status()
        self.booted = True

    def once(self) -> bool:
        reason, free = self.host.ready()
        response = self.client.post(
            PREFIX + "/runners/poll",
            json=dict(capabilities=["linux"], ready=reason == "ready", reason=reason, free_mb=free),
            # The API contacts GitHub before it answers.
            timeout=60,
        ).raise_for_status()
        grant = RunnerPoll.model_validate(response.json()).runner
        # Before the job, which can take hours.
        tell(reason)
        if grant is None:
            # Idle, so nothing competes for the disk. Docker is not checked in other states.
            if reason in ("ready", "memory", "disk", "busy"):
                self.host.usage.measure()
            self.host.usage.report(self.client)
            return False
        lease = Lease(self.client, "runners/" + grant.id, grant.timeout, GRACE)
        status = "infrastructure_error"
        outcome = ""

        def show(line: str) -> None:
            nonlocal outcome
            # GitHub masks secrets and keeps job logs. These are lifecycle lines.
            print(line, end="", file=sys.stderr, flush=True)
            if match := RESULT.search(line):
                outcome = match[1]

        lines = Lines(show)
        interrupted = False
        lease.thread.start()
        try:
            code = self.host.github(
                "forge-" + grant.id, grant.project, grant.config, lines.write, lease.check
            )
            lines.flush()
            lease.check()
            if code == 0:
                status = {"Succeeded": "succeeded", "Canceled": "canceled"}.get(
                    outcome, "failed" if outcome else "canceled"
                )
        except Lost:
            return True
        except Expired:
            status = "timed_out"
        except Canceled:
            status = "canceled"
        except (SystemExit, KeyboardInterrupt):
            interrupted = True
            status = "infrastructure_error"
            raise
        except Exception as exc:
            # Docker's own message. The job's configuration is never an argument.
            detail = (getattr(exc, "stderr", None) or b"").decode(errors="replace").strip()
            # Name the check that failed. `require` itself says nothing.
            steps = [f for f in traceback.extract_tb(exc.__traceback__) if f.name != "require"]
            where = f"{steps[-1].name}:{steps[-1].lineno} {steps[-1].line}"
            print(
                f"Runner failed: {type(exc).__name__} at {where} {detail[-600:]}", file=sys.stderr
            )
            sys.stderr.flush()
        finally:
            try:
                if interrupted:
                    stop = getattr(self.host, "stop_running", None)
                    if callable(stop):
                        stop()
                self.host.cleanup()
            except Exception:
                status = "infrastructure_error"
            finally:
                lease.stop.set()
                lease.thread.join()
            if interrupted:
                try:
                    lease.post("finish", status=status)
                except (Lost, httpx.HTTPError):
                    pass
        try:
            lease.post("finish", status=status)
        except Lost:
            pass
        self.host.usage.report(self.client)
        return True
