import base64
import hashlib
import io
import json
import os
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import httpx
import pytest
from forge_worker import Worker, limits
from forge_worker.docker import LABEL, READ_FILE, Docker, flags
from forge_worker.worker import Check, Job, Lines, Write, normalize, validate
from synthetic import FIXTURE, Synthetic


def snapshot(name: str = "message.txt", kind: bytes = tarfile.REGTYPE) -> bytes:
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as tar:
        member = tarfile.TarInfo(name)
        member.type = kind
        member.size = len(FIXTURE)
        tar.addfile(member, io.BytesIO(FIXTURE))
    return stream.getvalue()


def job() -> Job:
    return dict(
        id="smoke",
        name="Smoke",
        image="example.test/ci@sha256:" + "a" * 64,
        steps=[{"name": "smoke", "run": "forge-smoke", "cwd": "."}],
        env={},
        cpu=1.5,
        memory_mb=3072,
        timeout=30,
        storage_mb=512,
        network="none",
        capabilities=["linux"],
        outputs={"count": "integer"},
        artifacts=["result.txt"],
        junit=["junit.xml"],
    )


class Server:
    def __init__(self) -> None:
        self.job = job()
        self.events: list[tuple[str, Job]] = []
        self.mode = "active"
        self.cancel = False
        self.conflict = ""
        self.source = snapshot()

    def handle(self, req: httpx.Request) -> httpx.Response:
        assert req.headers["authorization"] == "Bearer mock"
        op = req.url.path.split("/")[-1]
        self.events.append((op, json.loads(req.content or "{}")))
        if op == self.conflict:
            return httpx.Response(409)
        if op == "claim":
            return httpx.Response(
                200,
                json={
                    "attempt_id": "lease",
                    "job": self.job,
                    "source_digest": hashlib.sha256(snapshot()).hexdigest(),
                },
            )
        if op == "source":
            return httpx.Response(200, content=self.source)
        return httpx.Response(200, json={"mode": self.mode, "cancel": self.cancel, "ok": True})

    def run(self, runtime: Synthetic) -> bool:
        with httpx.Client(
            transport=httpx.MockTransport(self.handle),
            base_url="https://test",
            headers={"Authorization": "Bearer mock"},
        ) as client:
            return Worker(client, runtime, ("linux",)).once()


@pytest.mark.integration
def test_bubblewrap_fixture(monkeypatch: pytest.MonkeyPatch) -> None:
    if not all(Path("/usr/bin", binary).exists() for binary in ("busybox", "bwrap")):
        pytest.skip("requires bwrap and static busybox")
    monkeypatch.setenv("FORGE_WORKER_TOKEN", "must-not-leak")
    server = Server()
    runtime = Synthetic()
    assert server.run(runtime)
    assert [op for op, _ in server.events] == [
        "register",
        "claim",
        "heartbeat",
        "source",
        "start",
        "logs",
        "artifacts",
        "artifacts",
        "finish",
    ]
    assert server.events[5][1] == dict(seq=1, step="smoke", text=FIXTURE.decode())
    assert base64.b64decode(server.events[6][1]["data"]) == FIXTURE
    assert b"<testsuite" in base64.b64decode(server.events[7][1]["data"])
    assert server.events[-1][1] == dict(
        status="succeeded",
        outputs={"count": 1},
        steps=[dict(name="smoke", status="succeeded", exit_code=0)],
    )
    assert not runtime.files


@pytest.mark.parametrize(
    "path,kind",
    [
        ("../bad", b"0"),
        ("/bad", b"0"),
        ("bad", b"2"),
        ("bad", b"1"),
        ("bad", b"6"),
        ("a/../b", b"0"),
    ],
)
def test_archive_rejected(path: str, kind: bytes) -> None:
    data = snapshot(path, kind)
    with pytest.raises(ValueError):
        normalize(data, hashlib.sha256(data).hexdigest(), lambda: None)


@pytest.mark.parametrize(
    "field,value",
    [
        ("cpu", 2.1),
        ("memory_mb", 4097),
        ("storage_mb", 4097),
        ("timeout", 2401),
        ("image", "latest"),
        ("artifacts", ["../secret"]),
        ("capabilities", ["gpu"]),
        ("env", {"DOCKER_HOST": "local"}),
    ],
)
def test_preflight(field: str, value: object) -> None:
    with pytest.raises(ValueError):
        validate(job() | {field: value}, ("linux",))


def test_corrupt_archive() -> None:
    server = Server()
    server.source = b"corrupt"
    assert server.run(Synthetic())
    assert server.events[-1][1]["status"] == "infrastructure_error"
    assert "start" not in dict(server.events)


def test_cancel() -> None:
    server = Server()
    server.cancel = True
    assert server.run(Synthetic())
    assert server.events[-1][1]["status"] == "canceled"
    assert "source" not in dict(server.events)


class Stub(Synthetic):
    def run(self, step: Job, write: Write, check: Check) -> int:
        self.files["result.txt"] = FIXTURE
        self.files["junit.xml"] = b"<testsuite/>"
        self.files["forge-outputs.json"] = b'{"count":true}'
        write(b"hello")
        write(b" world\n")
        return 0


@pytest.mark.parametrize("stage", ["heartbeat", "source", "start", "logs", "artifacts", "finish"])
def test_stale_lease(stage: str) -> None:
    server = Server()
    server.conflict = stage
    runtime = Stub()
    assert server.run(runtime)
    assert server.events[-1][0] == stage
    assert not runtime.files


def test_bad_outputs() -> None:
    server = Server()
    assert server.run(Stub())
    assert server.events[-1][1]["status"] == "infrastructure_error"


@pytest.mark.parametrize("mode", ["paused", "draining"])
def test_pause(mode: str) -> None:
    server = Server()
    server.mode = mode
    assert not server.run(Stub())
    assert len(server.events) == 1


def test_deadline() -> None:
    class Slow(Stub):
        def run(self, step: Job, write: Write, check: Check) -> int:
            self.files["owned"] = b""
            while True:
                time.sleep(0.02)
                check()

    server = Server()
    server.job["timeout"] = 1
    runtime = Slow()
    assert server.run(runtime)
    assert server.events[-1][1]["status"] == "timed_out"
    assert server.events[-1][1]["steps"][0]["status"] == "timed_out"
    assert not runtime.files


def test_lines() -> None:
    logs: list[str] = []
    lines = Lines(logs.append)
    lines.write(b"one\ntw")
    lines.write(b"o\n" + b"\xff" * 32000 + b"\nlast")
    lines.flush()
    assert logs[:2] == ["one\n", "two\n"]
    assert logs[2].endswith(" [truncated]\n") and len(logs[2].encode()) <= 8192
    assert logs[3] == "last\n"


def test_missing_runtime(tmp_path: Path) -> None:
    runtime = Docker()
    runtime.endpoint = tmp_path / "not-present"
    assert runtime.ready() == ("containment", 0)


def test_cleanup_only_owned(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, ...]] = []

    def call(*args: str) -> bytes:
        calls.append(args)
        return b"a" * 64 if len(calls) == 1 else b""

    runtime = Docker()
    runtime.verified = True
    monkeypatch.setattr(runtime, "call", call)
    runtime.cleanup()
    assert calls[0] == calls[2] == ("ps", "-aq", "--no-trunc", "--filter", "label=" + LABEL)
    assert calls[1] == ("rm", "--force", "a" * 64)


def test_command() -> None:
    args = flags(job())
    for arg in [
        "--cap-drop=ALL",
        "--network=none",
        "--ipc=none",
        "--read-only",
        "--user=65532:65532",
        "--pull=never",
        "--security-opt=no-new-privileges",
        "--cpus=1.5",
        "--pids-limit=512",
        "--memory=3072m",
        "--memory-swap=3072m",
    ]:
        assert arg in args
    assert not any(arg.startswith(("--privileged", "--volume", "--mount", "--env")) for arg in args)


@pytest.mark.parametrize(
    "key,bad",
    [
        ("cpu.max", "200001 100000"),
        ("memory.swap.max", "1"),
        ("memory.max", "max"),
        ("memory.high", "max"),
        ("cpu.weight", "100"),
        ("io.weight", "default 100"),
    ],
)
def test_aggregate(tmp_path: Path, key: str, bad: str) -> None:
    for name, value in {
        "cpu.max": "200000 100000",
        "memory.max": str(5 << 30),
        "memory.high": str(4 << 30),
        "memory.swap.max": "0",
        "cpu.weight": "50",
        "io.weight": "default 50",
    }.items():
        (tmp_path / name).write_text(value)
    limits.aggregate(tmp_path, 2, 5120)
    (tmp_path / key).write_text(bad)
    with pytest.raises(ValueError):
        limits.aggregate(tmp_path, 2, 5120)


def test_reader(tmp_path: Path) -> None:
    (tmp_path / "file").write_bytes(FIXTURE)
    (tmp_path / "link").symlink_to("file")
    (tmp_path / "dir").symlink_to(".")
    os.mkfifo(tmp_path / "pipe")
    script = READ_FILE.replace("'/work'", repr(str(tmp_path)))
    for path in ("file", "link", "dir/file", "pipe"):
        result = subprocess.run(
            [sys.executable, "-IS", "-c", script, path], capture_output=True, timeout=2
        )
        if path == "file":
            assert result.returncode == 0 and result.stdout == FIXTURE
        else:
            assert result.returncode != 0 and not result.stdout


def test_guest_probe() -> None:
    probe: Job = {
        "uid": 65532,
        "mounts": [
            "1 0 0:1 / / ro - overlay overlay ro",
            "2 1 0:2 / /work rw,nodev,nosuid - tmpfs tmpfs rw,size=524288k",
        ],
        "interfaces": ["lo: 0"],
        "namespaces": dict.fromkeys(["pid", "ipc", "net", "mnt", "user"], 1),
    }
    limits.verify_guest(probe, job())
    with pytest.raises(ValueError):
        limits.verify_guest(probe, job() | {"storage_mb": 16})
    with pytest.raises(ValueError):
        limits.verify_guest(probe | {"interfaces": ["lo: 0", "eth0: 0"]}, job())
    limits.verify_guest(
        probe | {"interfaces": ["lo: 0", "eth0: 0"]}, job() | {"network": "internet"}
    )
    with pytest.raises(ValueError):
        limits.verify_guest(probe | {"uid": 0}, job())


def test_background_cancellation(monkeypatch: pytest.MonkeyPatch) -> None:
    import forge_worker.worker as module

    server = Server()

    class Active(Stub):
        def run(self, step: Job, write: Write, check: Check) -> int:
            self.files["owned"] = b""
            server.cancel = True
            for _ in range(100):
                time.sleep(0.01)
                check()
            return 0

    monkeypatch.setattr(module, "HEARTBEAT_SECONDS", 0.05)
    runtime = Active()
    assert server.run(runtime)
    assert server.events[-1][1]["status"] == "canceled"
    assert not runtime.files


def test_fail_fast() -> None:
    class Fail(Stub):
        def run(self, step: Job, write: Write, check: Check) -> int:
            return 3

    server = Server()
    server.job.update(artifacts=[], junit=[])
    server.job["steps"].append(dict(name="later", run="forge-smoke", cwd="."))
    assert server.run(Fail())
    assert server.events[-1][1] == dict(
        status="failed", outputs={}, steps=[dict(name="smoke", status="failed", exit_code=3)]
    )


def test_sigterm_stops_native_job_and_finishes_for_requeue() -> None:
    events: list[str] = []

    class Stopping(Stub):
        def run(self, step: Job, write: Write, check: Check) -> int:
            events.append("run")
            raise SystemExit(0)

        def stop_running(self) -> None:
            events.append("stop_running")

        def cleanup(self) -> None:
            events.append("cleanup")
            super().cleanup()

    server = Server()
    server.job.update(artifacts=[], junit=[])
    with pytest.raises(SystemExit):
        server.run(Stopping())
    assert events == ["run", "stop_running", "cleanup"]
    assert server.events[-1][0] == "finish"
    assert server.events[-1][1]["status"] == "infrastructure_error"
    assert server.events[-1][1]["steps"][0]["status"] == "infrastructure_error"
