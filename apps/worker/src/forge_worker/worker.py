from __future__ import annotations

import base64
import hashlib
import io
import json
import re
import tarfile
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

import httpx
from forge_contracts.jobs import SOURCE_LIMIT
from forge_contracts.jobs import Job as ContractJob

MB = 1024**2
HEARTBEAT_SECONDS = 10.0
PREFIX = "/internal/v1"
type Job = dict[str, Any]
type Check = Callable[[], None]
type Write = Callable[[bytes], None]


class Runtime(Protocol):
    def ready(self) -> tuple[str, int]: ...
    def prepare(self, job: Job, source: bytes, check: Check) -> None: ...
    def run(self, step: Job, write: Write, check: Check) -> int: ...
    def read(self, path: str, check: Check) -> bytes: ...
    def cleanup(self) -> None: ...


class Canceled(Exception):
    pass


class Expired(Exception):
    pass


class Lost(Exception):
    pass


def require(condition: object) -> None:
    if not condition:
        raise ValueError("invalid protocol or unsafe input")


def path_ok(path: str) -> bool:
    return all(part not in {"", ".", ".."} for part in path.split("/")) and not any(
        c in path for c in ("\\", "\x00", "\r", "\n")
    )


def normalize(data: bytes, digest: str, check: Check) -> bytes:
    """Rebuild regular entries in memory. Do not extract onto the host."""
    require(len(data) <= SOURCE_LIMIT and hashlib.sha256(data).hexdigest() == digest)
    seen: set[str] = set()
    out = io.BytesIO()
    with (
        tarfile.open(fileobj=io.BytesIO(data), mode="r:") as src,
        tarfile.open(fileobj=out, mode="w:") as dest,
    ):
        for member in src:
            check()
            require(member.type in (tarfile.REGTYPE, tarfile.AREGTYPE) and member.sparse is None)
            require(0 <= member.size <= len(data) and path_ok(member.name))
            require(member.name not in seen and len(member.name.encode()) <= 4096)
            seen.add(member.name)
            clean = tarfile.TarInfo(member.name)
            clean.mode = 0o755 if member.mode & 0o111 else 0o644
            clean.size = member.size
            dest.addfile(clean, src.extractfile(member))
            require(out.tell() <= 2 * SOURCE_LIMIT)
    return out.getvalue()


def validate(job: Job, capabilities: tuple[str, ...]) -> Job:
    spec = ContractJob.model_validate(job, strict=True)
    require(set(spec.capabilities) <= set(capabilities))
    return spec.model_dump()


class Lines:
    """Keep at most one bounded partial line even for binary or newline-free output."""

    def __init__(self, emit: Callable[[str], None]):
        self.emit = emit
        self.pending = b""
        self.truncated = False

    def write(self, chunk: bytes) -> None:
        for part in re.findall(rb"[^\n]*\n?", chunk):
            self.pending += part[: 8192 - len(self.pending)]
            if len(self.pending) >= 8192:
                self.truncated = True
            if part.endswith(b"\n"):
                self.flush()

    def flush(self) -> None:
        if not self.pending:
            return
        raw = self.pending.removesuffix(b"\n").decode(errors="replace").encode()
        if self.truncated or len(raw) >= 8192:
            raw = raw[:8160] + b" [truncated]"
        self.emit(raw.decode(errors="ignore") + "\n")
        self.pending = b""
        self.truncated = False


class Lease:
    def __init__(self, client: httpx.Client, path: str, timeout: int, grace: float = 0):
        self.client = client
        # How long the API may be away, for example while it restarts. This must stay
        # shorter than the API's own lease so two workers can never hold one job.
        self.grace = grace
        self.path = f"{PREFIX}/{path}"
        self.deadline = time.monotonic() + timeout
        self.stop = threading.Event()
        self.failure: Exception | None = None
        self.thread = threading.Thread(target=self.monitor, daemon=True)

    def post(self, operation: str, **body: Any) -> None:
        response = self.client.post(f"{self.path}/{operation}", json=body)
        if response.status_code == 409:
            raise Lost
        data = response.raise_for_status().json()
        if operation == "heartbeat":
            if data["cancel"] is not False:
                raise Canceled
        else:
            require(data["ok"] is True)

    def monitor(self) -> None:
        try:
            seen = time.monotonic()
            while not self.stop.wait(HEARTBEAT_SECONDS):
                try:
                    self.post("heartbeat")
                    seen = time.monotonic()
                except httpx.HTTPError as exc:
                    denied = isinstance(exc, httpx.HTTPStatusError) and exc.response.is_client_error
                    if denied or time.monotonic() - seen > self.grace:
                        raise
        except Exception as exc:
            self.failure = exc if isinstance(exc, Canceled) else Lost()

    def check(self) -> None:
        if self.failure:
            raise self.failure
        if time.monotonic() >= self.deadline:
            raise Expired

    def source(self, digest: str) -> bytes:
        buf = bytearray()
        with self.client.stream("GET", self.path + "/source") as response:
            if response.status_code == 409:
                raise Lost
            response.raise_for_status()
            for chunk in response.iter_bytes(65536):
                self.check()
                require(len(buf) + len(chunk) <= SOURCE_LIMIT)
                buf.extend(chunk)
        return normalize(bytes(buf), digest, self.check)


class Worker:
    def __init__(self, client: httpx.Client, runtime: Runtime, capabilities: tuple[str, ...]):
        self.client = client
        self.runtime = runtime
        self.capabilities = capabilities
        self.registered = False
        self.booted = False

    def boot(self) -> None:
        """Tell the API this process just started so any orphaned attempt re-queues immediately."""
        if self.booted:
            return
        response = self.client.post(PREFIX + "/boot", json={})
        if response.status_code not in (404, 405):
            response.raise_for_status()
        self.booted = True

    def once(self) -> bool:
        reason, free = self.runtime.ready()
        ready = reason == "ready"
        op = "heartbeat" if self.registered else "register"
        result = (
            self.client.post(
                f"{PREFIX}/{op}",
                json={
                    "capabilities": list(self.capabilities),
                    "ready": ready,
                    "reason": reason,
                    "free_mb": free,
                },
            )
            .raise_for_status()
            .json()
        )
        self.registered = True
        if not ready or result["mode"] != "active":
            return False
        response = self.client.post(PREFIX + "/claim", json={}).raise_for_status()
        if response.status_code == 204:
            return False
        claim = response.json()
        require(re.fullmatch("[A-Za-z0-9_-]{1,128}", claim["attempt_id"]))
        job = claim["job"]
        lease = Lease(self.client, "attempts/" + claim["attempt_id"], min(job["timeout"], 2400))
        steps: list[Job] = []
        outputs: Job = {}
        status = "infrastructure_error"
        interrupted = False
        lease.thread.start()
        try:
            job = validate(job, self.capabilities)
            lease.post("heartbeat")
            source = lease.source(claim["source_digest"])
            lease.check()
            self.runtime.prepare(job, source, lease.check)
            lease.check()
            lease.post("start")
            status = self.execute(job, lease, steps)
            for path in dict.fromkeys(job["artifacts"] + job["junit"]):
                lease.check()
                blob = self.runtime.read(path, lease.check)
                require(len(blob) <= 4 * MB)
                lease.check()
                lease.post("artifacts", path=path, data=base64.b64encode(blob).decode())
            if status == "succeeded" and job["outputs"]:
                lease.check()
                candidate = json.loads(self.runtime.read("forge-outputs.json", lease.check))
                require(isinstance(candidate, dict) and candidate.keys() == job["outputs"].keys())
                for key, kind in job["outputs"].items():
                    require(
                        type(candidate[key])
                        is {"string": str, "integer": int, "boolean": bool}[kind]
                    )
                outputs = candidate
            lease.check()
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
        except Exception:
            status = "infrastructure_error"
        finally:
            try:
                if interrupted:
                    stop = getattr(self.runtime, "stop_running", None)
                    if callable(stop):
                        stop()
                self.runtime.cleanup()
            except Exception:
                status = "infrastructure_error"
            finally:
                lease.stop.set()
                lease.thread.join()
            if interrupted:
                if steps and steps[-1]["status"] == "running":
                    steps[-1]["status"] = status
                try:
                    lease.post("finish", status=status, steps=steps, outputs={})
                except (Lost, httpx.HTTPError):
                    pass
        if isinstance(lease.failure, Lost):
            return True
        if isinstance(lease.failure, Canceled):
            status = "canceled"
        if steps and steps[-1]["status"] == "running":
            steps[-1]["status"] = status
        try:
            lease.post(
                "finish",
                status=status,
                steps=steps,
                outputs=outputs if status == "succeeded" else {},
            )
        except Lost:
            pass
        return True

    def execute(self, job: Job, lease: Lease, steps: list[Job]) -> str:
        seq = 0

        def emit(text: str) -> None:
            nonlocal seq
            lease.check()
            seq += 1
            lease.post("logs", seq=seq, step=steps[-1]["name"], text=text)

        for step in job["steps"]:
            lease.check()
            steps.append({"name": step["name"], "status": "running", "exit_code": None})
            lines = Lines(emit)
            code = self.runtime.run(step, lines.write, lease.check)
            lines.flush()
            lease.check()
            steps[-1].update(exit_code=code, status="succeeded" if code == 0 else "failed")
            if code:
                return "failed"
        return "succeeded"
