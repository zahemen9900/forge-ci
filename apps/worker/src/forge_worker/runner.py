"""Run one GitHub Actions job per container using GitHub's just-in-time runner."""

import re
import sys
from typing import Protocol

import httpx
from forge_contracts.jobs import RunnerPoll

from .worker import PREFIX, Canceled, Check, Expired, Lease, Lines, Lost, Write

# The API ends a runner after 90 seconds without a heartbeat.
GRACE = 60.0
RESULT = re.compile(r"completed with result: (\w+)")


class Host(Protocol):
    def ready(self) -> tuple[str, int]: ...
    def github(self, name: str, project: int, config: str, write: Write, check: Check) -> int: ...
    def cleanup(self) -> None: ...


class Runner:
    def __init__(self, client: httpx.Client, host: Host):
        self.client = client
        self.host = host

    def once(self) -> bool:
        reason, free = self.host.ready()
        response = self.client.post(
            PREFIX + "/runners/poll",
            json=dict(capabilities=["linux"], ready=reason == "ready", reason=reason, free_mb=free),
            # The API contacts GitHub before it answers.
            timeout=60,
        ).raise_for_status()
        grant = RunnerPoll.model_validate(response.json()).runner
        if grant is None:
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
        except Exception as exc:
            print(f"Runner failed: {type(exc).__name__}", file=sys.stderr, flush=True)
        finally:
            try:
                self.host.cleanup()
            except Exception:
                status = "infrastructure_error"
            finally:
                lease.stop.set()
                lease.thread.join()
        try:
            lease.post("finish", status=status)
        except Lost:
            pass
        return True
