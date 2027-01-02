import json
import os
import socket
import socketserver
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from http.server import BaseHTTPRequestHandler
from pathlib import Path

import httpx
import pytest
from forge_contracts.jobs import UsageReport
from forge_worker import limits, worker
from forge_worker.docker import (
    CACHE_HOME,
    CACHE_TARGETS,
    RUNNER_START,
    Docker,
    cpu_list,
    runner_flags,
    stream,
)
from forge_worker.runner import Runner
from forge_worker.usage import Traffic, Usage
from forge_worker.worker import Check, Write

GRANT = dict(id="a" * 32, project=11, timeout=60, config="c2VjcmV0")


class Host:
    def __init__(self, output: bytes = b"", code: int = 0, reason: str = "ready") -> None:
        self.output, self.code, self.reason = output, code, reason
        self.started: list[tuple[str, int, str]] = []
        self.cleaned = 0
        self.usage = Usage(Path("/nonexistent"))

    def ready(self) -> tuple[str, int]:
        return self.reason, 9000

    def github(self, name: str, project: int, config: str, write: Write, check: Check) -> int:
        self.started.append((name, project, config))
        write(self.output)
        check()
        return self.code

    def cleanup(self) -> None:
        self.cleaned += 1


def run(host: Host, grant: object = GRANT) -> list[tuple[str, dict[str, object]]]:
    calls = []

    def handle(req: httpx.Request) -> httpx.Response:
        calls.append((req.url.path, json.loads(req.content)))
        if req.url.path.endswith("/poll"):
            return httpx.Response(200, json=dict(mode="active", runner=grant))
        return httpx.Response(200, json=dict(ok=True, cancel=False))

    with httpx.Client(transport=httpx.MockTransport(handle), base_url="https://test") as client:
        Runner(client, host).once()
    return calls


@pytest.mark.parametrize(
    ("output", "code", "status"),
    [
        (b"Job Test completed with result: Succeeded\n", 0, "succeeded"),
        (b"Job Test completed with result: Failed\n", 0, "failed"),
        (b"Job Test completed with result: Canceled", 0, "canceled"),
        (b"Listening for Jobs\n", 0, "canceled"),
        (b"boom\n", 1, "infrastructure_error"),
    ],
)
def test_result(output: bytes, code: int, status: str) -> None:
    host = Host(output, code)
    calls = run(host)
    assert host.started == [("forge-" + "a" * 32, 11, "c2VjcmV0")] and host.cleaned == 1
    assert calls[-1] == (f"/internal/v1/runners/{'a' * 32}/finish", {"status": status})


@pytest.mark.parametrize("reason", ["memory", "disk", "busy"])
def test_no_work_and_pressure(reason: str) -> None:
    host = Host(reason=reason)
    calls = run(host, None)
    assert calls[0][1]["ready"] is False and not host.started and len(calls) == 1


@pytest.mark.parametrize(
    ("reason", "status"),
    [
        ("ready", "Ready"),
        ("containment", "Stopped"),
        ("memory", "Paused: memory is low"),
        ("disk", "Paused: disk space is low"),
        ("busy", "Paused: other programs"),
    ],
)
def test_systemd_sees_the_real_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reason: str, status: str
) -> None:
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as server:
        server.bind(str(tmp_path / "notify"))
        server.settimeout(5)
        monkeypatch.setenv("NOTIFY_SOCKET", str(tmp_path / "notify"))
        run(Host(reason=reason), None)
        message = server.recv(200).decode()
    assert message.startswith("READY=1\nSTATUS=" + status)


def test_configuration_is_not_an_argument() -> None:
    args = runner_flags("forge-x", "image", 11, 2, 4096)
    assert args[-3] == RUNNER_START and "--memory-swap=4096m" in args
    assert "--shm-size=1024m" in args
    assert "--tmpfs" in args and any(a.startswith("/tmp:rw,exec,nosuid,nodev,size=") for a in args)
    assert "--env=GOCACHE=/cache/go-build" in args
    assert "--env=NODE_COMPILE_CACHE=/cache/node-compile" in args
    assert "--env=TURBO_CACHE_DIR=/cache/turbo" in args
    assert "--env=NEXT_TELEMETRY_DISABLED=1" in args
    text = " ".join(args)
    for banned in ("--privileged", "docker.sock", "SYS_ADMIN", "NET_RAW", "NET_ADMIN", "--device"):
        assert banned not in text


@pytest.mark.parametrize(("cpu", "seen"), [(2, "0-1"), (1.5, "0-1"), (0.5, "0-0")])
def test_job_sees_only_the_cpus_it_may_use(cpu: float, seen: str) -> None:
    args = runner_flags("forge-x", "image", 11, cpu, 4096)
    assert f"--cpus={cpu}" in args and args[-3:] == [RUNNER_START, seen, "forge-x"]


@pytest.mark.parametrize(
    ("cpu", "host", "seen"), [(2, 4, "2-3"), (3, 4, "1-3"), (4, 4, "0-3"), (1, 2, "1-1")]
)
def test_cpu_affinity_avoids_cpu_zero_when_room_exists(cpu: float, host: int, seen: str) -> None:
    assert cpu_list(cpu, host) == seen


def test_installed_packages_are_not_shared_between_jobs() -> None:
    args = " ".join(runner_flags("forge-x", "image", 11, 2, 4096))
    assert "PIP_CACHE_DIR=/cache/pip" in args
    assert "TOOL_CACHE" not in args and "TOOLSDIRECTORY" not in args


def test_secret_is_sent_only_after_verification() -> None:
    seen: list[bytes] = []
    echo = [sys.executable, "-c", "print(input())"]
    assert stream(echo, seen.append, lambda: None, lambda: b"value\n") == 0
    assert b"".join(seen) == b"value\n"

    def unsafe() -> bytes:
        raise ValueError

    with pytest.raises(ValueError):
        stream(echo, seen.append, lambda: None, unsafe)
    assert b"".join(seen) == b"value\n"


def test_job_never_starts_without_its_limits(monkeypatch: pytest.MonkeyPatch) -> None:
    found = dict(
        Id="c" * 64,
        State=dict(Running=True, Pid=1),
        HostConfig=dict(Privileged=False, Devices=None),
        Mounts=[dict(Type="volume", Name="forge-cache-11", Destination=t) for t in CACHE_TARGETS],
    )

    def verify(*_: object) -> None:
        raise ValueError("no limit")

    def run(command: object, write: object, check: object, secret: Callable[[], bytes]) -> int:
        pytest.fail(f"started with {secret()!r}")

    monkeypatch.setattr(Docker, "call", lambda *_, **__: json.dumps([found]).encode())
    monkeypatch.setattr(Docker, "prepare_cache", lambda *_: None)
    monkeypatch.setattr(limits, "budget", lambda: (1.0, 1000))
    monkeypatch.setattr(limits, "verify_runner", verify)
    monkeypatch.setattr("forge_worker.docker.stream", run)
    with pytest.raises(ValueError, match="no limit"):
        Docker().github("forge-x", 11, "config", lambda _: None, lambda: None)


def test_worker_waits_when_docker_would_drop_a_limit(tmp_path: Path) -> None:
    """Seen on a server with nobody logged in: Docker ignored --cpus without an error."""
    folder = tmp_path / f"user-{os.getuid()}.slice"
    folder.mkdir()
    (folder / "cgroup.controllers").write_text("cpuset cpu io memory pids\n")
    limits.controllers(tmp_path)
    (folder / "cgroup.controllers").write_text("memory pids\n")
    with pytest.raises(ValueError):
        limits.controllers(tmp_path)


def test_start_script_reads_long_configuration(tmp_path: Path) -> None:
    fake = tmp_path / "run.sh"
    fake.write_text('#!/bin/sh\nprintf %s "$#$(nproc)$ACTIONS_RUNNER_INPUT_JITCONFIG"\n')
    fake.chmod(0o755)
    script = RUNNER_START.replace("/home/runner/run.sh", str(fake))
    config = "a" * 60000
    result = subprocess.run(
        ["/bin/sh", "-c", script, "0-0"], input=config + "\n", text=True, capture_output=True
    )
    # No arguments: those are visible to every account on the host.
    assert result.stdout == "01" + config


def test_same_filesystem_workspace_hardlinks_and_cleans_up(tmp_path: Path) -> None:
    cache = tmp_path / "cache"
    home = tmp_path / "home"
    cache.mkdir()
    home.mkdir()
    stale = cache / ".work" / "stale-job"
    stale.mkdir(parents=True)
    (stale / "leftover").write_text("old")
    (cache / "pkg.bin").write_text("hello")
    fake = home / "run.sh"
    fake.write_text(
        f'#!/bin/sh\nln "{cache}/pkg.bin" "{home}/_work/linked.bin" && '
        f'[ ! -e "{stale}" ] && exit 7\n'
    )
    fake.chmod(0o755)
    script = (
        RUNNER_START.replace("/home/runner/run.sh", str(fake))
        .replace("/home/runner", str(home))
        .replace("/cache", str(cache))
    )
    result = subprocess.run(
        ["/bin/sh", "-c", script, "0-0", "forge-job1"],
        input="secret\n",
        text=True,
        capture_output=True,
    )
    assert result.returncode == 7
    assert not (cache / ".work" / "current").exists()
    assert not stale.exists()


def test_verified_mounts_allow_tmpfs_only_on_tmp_and_reject_binds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base_mounts = [dict(Type="volume", Name="forge-cache-11", Destination=t) for t in CACHE_TARGETS]
    for extra, allowed in [
        ([dict(Type="tmpfs", Destination="/tmp")], True),
        ([dict(Type="tmpfs", Destination="/var")], False),
        ([dict(Type="bind", Source="/etc", Destination="/etc")], False),
    ]:
        found = dict(
            Id="c" * 64,
            State=dict(Running=True, Pid=1),
            HostConfig=dict(Privileged=False, Devices=None),
            Mounts=base_mounts + extra,
        )
        monkeypatch.setattr(Docker, "call", lambda *_, f=found, **__: json.dumps([f]).encode())
        monkeypatch.setattr(Docker, "prepare_cache", lambda *_: None)
        monkeypatch.setattr(limits, "budget", lambda: (2.0, 4096))
        monkeypatch.setattr(limits, "verify_runner", lambda *_: None)
        monkeypatch.setattr(
            "forge_worker.docker.stream",
            lambda command, write, check, secret: 0 if secret() == b"cfg\n" else 1,
        )
        if allowed:
            assert Docker().github("forge-x", 11, "cfg", lambda _: None, lambda: None) == 0
        else:
            with pytest.raises(ValueError):
                Docker().github("forge-x", 11, "cfg", lambda _: None, lambda: None)


def test_budget_caps_daemon_reserve_and_aggregate_allows_cpus_minus_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "cpu.max").write_text("300000 100000")
    (tmp_path / "memory.max").write_text(str(10 << 30))
    (tmp_path / "memory.high").write_text(str(9 << 30))
    (tmp_path / "memory.swap.max").write_text("0")
    (tmp_path / "cpu.weight").write_text("10")
    (tmp_path / "io.weight").write_text("default 10")
    monkeypatch.setattr(os, "cpu_count", lambda: 4)
    monkeypatch.setattr(limits, "meminfo", {"MemTotal": 16000}.get)
    limits.aggregate(tmp_path)
    # 10 GiB slice caps daemon reserve at 512 MiB instead of taking 15% (~1.5 GiB).
    assert limits.budget(tmp_path) == (3.0, 10240 - 512)
    (tmp_path / "cpu.max").write_text("400000 100000")
    with pytest.raises(ValueError):
        limits.aggregate(tmp_path)


@pytest.mark.parametrize(
    ("available", "reserve", "load", "reason"),
    [
        (9000, 0, 0, ""),
        (4000, 0, 0, "memory"),
        (9000, 1 << 40, 0, "disk"),
        (9000, 0, 10_000, "busy"),
    ],
)
def test_pressure_scales_with_host(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    available: int,
    reserve: int,
    load: int,
    reason: str,
) -> None:
    (tmp_path / "memory.stat").write_text("anon 0\nfile 5")
    (tmp_path / "memory.max").write_text(str(4 << 30))
    monkeypatch.setattr(limits, "meminfo", {"MemAvailable": available, "MemTotal": 16000}.get)
    monkeypatch.setattr(limits, "disk_reserve", lambda total: reserve)
    monkeypatch.setattr(limits.os, "getloadavg", lambda: (load, 0, 0))
    assert limits.pressure(tmp_path) == reason
    # A full runner disk comes after memory and before a busy processor.
    assert limits.pressure(tmp_path, full=True) == ("memory" if reason == "memory" else "disk")


def test_small_host_can_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A 2 GiB VPS was locked out by the old fixed 7 GiB requirement."""
    memory = {"MemAvailable": 1700, "MemTotal": 2048}
    (tmp_path / "memory.stat").write_text("anon 0")
    (tmp_path / "memory.max").write_text(str(1 << 30))
    monkeypatch.setattr(limits, "meminfo", memory.get)
    monkeypatch.setattr(limits, "disk_reserve", lambda total: 0)
    monkeypatch.setattr(limits.os, "getloadavg", lambda: (0, 0, 0))
    assert not limits.pressure(tmp_path)


@pytest.mark.parametrize(
    ("replies", "grace", "survives"),
    [
        ([None, 503, 200, 200], 5.0, True),
        ([None] * 40, 0.1, False),
        ([401], 5.0, False),
        ([409], 5.0, False),
    ],
    ids=["restart", "gone", "revoked", "replaced"],
)
def test_job_survives_a_short_api_restart(
    monkeypatch: pytest.MonkeyPatch, replies: list[int | None], grace: float, survives: bool
) -> None:
    monkeypatch.setattr(worker, "HEARTBEAT_SECONDS", 0.02)
    pending = list(replies)

    def handle(req: httpx.Request) -> httpx.Response:
        code = pending.pop(0) if pending else 200
        if code is None:
            raise httpx.ConnectError("restarting")
        return httpx.Response(code, json=dict(cancel=False))

    with httpx.Client(transport=httpx.MockTransport(handle), base_url="https://test") as client:
        lease = worker.Lease(client, "runners/x", 60, grace)
        lease.thread.start()
        lease.thread.join(0.4)
        assert lease.thread.is_alive() is survives
        lease.stop.set()
        lease.thread.join()
    if survives:
        lease.check()
    else:
        with pytest.raises(worker.Lost):
            lease.check()


def test_grace_is_shorter_than_the_api_lease() -> None:
    from forge_ci.actions.state import LEASE
    from forge_worker.runner import GRACE

    # One more heartbeat and its timeout can pass after the grace check.
    assert GRACE + worker.HEARTBEAT_SECONDS + 5 < LEASE


@pytest.mark.parametrize("error", [None, TimeoutError, ConnectionRefusedError])
def test_only_a_refusal_proves_the_network_rules(
    monkeypatch: pytest.MonkeyPatch, error: type[OSError] | None
) -> None:
    """A slow host also times out, so a timeout must not count as protection."""
    if error:

        def fail(*_: object, **__: object) -> None:
            raise error

        monkeypatch.setattr(limits.socket, "create_connection", fail)
    if error is ConnectionRefusedError:
        limits.verify_firewall()
    else:
        with pytest.raises(ValueError, match="network rules"):
            limits.verify_firewall()


def test_caches_share_downloads_but_not_credentials() -> None:
    args = runner_flags("forge-x", "image", 11, 2, 4096)
    assert "--env=PLAYWRIGHT_BROWSERS_PATH=/cache/playwright" in args
    mounts = [arg for arg in args if arg.startswith("--mount=")]
    assert len(mounts) == len(CACHE_HOME)
    assert all("source=forge-cache-11," in mount for mount in mounts)
    # Cargo, Gradle and Maven keep credentials directly in these folders.
    assert not CACHE_TARGETS & {"/home/runner/" + p for p in (".cargo", ".gradle", ".m2")}
    dockerfile = Path(__file__).parents[2] / "cli/src/forge_cli/remote/Dockerfile"
    assert all("~/" + path in dockerfile.read_text() for path in CACHE_HOME)


def test_cache_folders_are_never_created_as_root(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[tuple[str, ...]] = []

    def call(self: Docker, *args: str, data: bytes = b"") -> bytes:
        calls.append(args)
        return b"forge-cache-11" if args[:2] == ("volume", "ls") else b""

    monkeypatch.setattr(Docker, "call", call)
    monkeypatch.setattr(limits, "STORE", tmp_path)
    # The volume exists but was never recorded: an earlier preparation was interrupted.
    Docker().prepare_cache(11, "image")
    assert any("--entrypoint=/bin/chown" in args for args in calls)
    [create] = [args for args in calls if "--entrypoint=/bin/mkdir" in args]
    assert "--user=1001" in create and "--network=none" in create
    assert set(create) >= {"/cache/" + folder for folder in CACHE_HOME.values()}
    # Warm jobs skip the helper container once the volume is initialized for this schema.
    calls.clear()
    Docker().prepare_cache(11, "image")
    assert not [args for args in calls if args[0] == "run"]
    # Legacy caches.json (without schema version) creates folders as runner, never as root.
    (tmp_path / "caches.json").write_text(json.dumps({"forge-cache-11": 123.0}))
    calls.clear()
    Docker().prepare_cache(11, "image")
    [create] = [args for args in calls if args[0] == "run"]
    assert "--user=1001" in create and "--network=none" in create
    assert not any("--entrypoint=/bin/chown" in args for args in calls)


VOLUMES = [
    dict(Name="forge-cache-11", UsageData=dict(Size=5000)),
    dict(Name="forge-cache-12", UsageData=dict(Size=70)),
    dict(Name="other", UsageData=dict(Size=1)),
]


@pytest.fixture
def daemon(tmp_path: Path) -> Iterator[tuple[Path, list[dict[str, object]], list[str]]]:
    """Answer like Docker on a real socket."""
    volumes: list[dict[str, object]] = [dict(v) for v in VOLUMES]
    asked: list[str] = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            asked.append(self.path)
            body = json.dumps(dict(Volumes=volumes or None)).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def address_string(self) -> str:
            return "socket"

        def log_message(self, *_: object) -> None:
            pass

    path = tmp_path / "docker.sock"
    with socketserver.UnixStreamServer(str(path), Handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        yield path, volumes, asked
        server.shutdown()
        thread.join()


def measured(usage: Usage) -> dict[int, int] | None:
    usage.measure()
    assert usage.thread
    usage.thread.join()
    return usage.caches


def test_cache_sizes_come_from_docker(
    daemon: tuple[Path, list[dict[str, object]], list[str]],
) -> None:
    path, volumes, asked = daemon
    usage = Usage(path)
    assert usage.caches is None
    assert measured(usage) == {11: 5000, 12: 70}
    # Images and layers are slow to measure and say nothing about a repository.
    assert asked == ["/v1.45/system/df?type=volume"]
    # Idle polls do not repeat it. The end of a job does.
    assert measured(usage) == {11: 5000, 12: 70} and len(asked) == 1
    usage.finished("a" * 32, None)
    volumes[0]["UsageData"] = dict(Size=6000)
    assert measured(usage) == {11: 6000, 12: 70} and len(asked) == 2
    usage.finished("a" * 32, None)
    volumes.clear()
    assert measured(usage) == {}


def test_unreadable_volume_is_not_reported_as_empty(
    daemon: tuple[Path, list[dict[str, object]], list[str]],
) -> None:
    path, volumes, asked = daemon
    usage = Usage(path)
    volumes[0]["UsageData"] = dict(Size=-1)
    assert measured(usage) is None
    # It waits before the next try.
    assert measured(usage) is None and len(asked) == 1
    assert 0 < usage.due - time.monotonic() <= 600


def test_evicted_cache_disappears_even_during_a_measurement(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    host = Docker()
    host.usage.caches = {11: 5000, 12: 70}
    removed: list[str] = []

    def call(self: Docker, *args: str, data: bytes = b"") -> bytes:
        if args[:2] == ("volume", "rm"):
            removed.append(args[2])
        return b"forge-cache-11 forge-cache-12"

    def slow() -> dict[int, int]:
        started.set()
        assert release.wait(5)
        return {11: 5000, 12: 70}

    started, release = threading.Event(), threading.Event()
    monkeypatch.setattr(Docker, "call", call)
    monkeypatch.setattr(limits, "STORE", tmp_path)
    monkeypatch.setattr(host.usage, "sizes", slow)
    (tmp_path / "caches.json").write_text(json.dumps({"forge-cache-11": 1, "forge-cache-12": 2}))
    host.usage.measure()
    assert started.wait(5)
    assert host.drop_cache() and removed == ["forge-cache-11"]
    assert host.usage.caches == {12: 70}
    release.set()
    assert host.usage.thread
    host.usage.thread.join()
    assert host.usage.caches == {12: 70}


def test_a_failed_preparation_is_measured_again(monkeypatch: pytest.MonkeyPatch) -> None:
    host = Docker()
    host.usage.due = float("inf")

    def fail(self: Docker, project: int, image: str) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(Docker, "prepare_cache", fail)
    monkeypatch.setattr(limits, "budget", lambda: (2, 4096))
    with pytest.raises(OSError):
        host.github("forge-" + "a" * 32, 11, "", lambda _: None, lambda: None)
    assert host.usage.due == 0


def test_a_slow_measurement_never_delays_a_job(monkeypatch: pytest.MonkeyPatch) -> None:
    host = Host(b"Job Test completed with result: Succeeded\n")
    release = threading.Event()
    monkeypatch.setattr(host.usage, "sizes", lambda: {} if release.wait(10) else {})
    began = time.monotonic()
    assert len(run(host, None)) == 1
    assert host.usage.thread and host.usage.thread.is_alive()
    # The next poll gets a job and finishes it while Docker is still counting.
    assert [path.rsplit("/", 1)[1] for path, _ in run(host)] == ["poll", "finish"]
    assert time.monotonic() - began < 5 and host.usage.thread.is_alive()
    release.set()
    host.usage.thread.join()


@pytest.mark.parametrize("reason", ["containment", "runtime"])
def test_docker_is_not_asked_while_it_is_not_trusted(reason: str) -> None:
    host = Host(reason=reason)
    run(host, None)
    assert host.usage.thread is None


@pytest.mark.parametrize("status", [404, 422, 500])
def test_older_api_refuses_a_report_without_stopping_jobs(status: int) -> None:
    usage = Usage(Path("/nonexistent"))
    usage.caches = {11: 5}
    usage.traffic["a" * 32] = (10, 20)
    replies = [status, 200]
    seen: list[dict[str, object]] = []

    def handle(req: httpx.Request) -> httpx.Response:
        assert req.url.path == "/internal/v1/runners/usage"
        seen.append(json.loads(req.content))
        return httpx.Response(replies.pop(0), json=dict(ok=True))

    with httpx.Client(transport=httpx.MockTransport(handle), base_url="https://test") as client:
        usage.report(client)
        usage.report(client)
        assert len(seen) == 1
        # Nothing is lost. It goes out once the API accepts it, and only once.
        usage.retry = 0
        usage.report(client)
        usage.report(client)
    assert len(seen) == 2 and seen[0] == seen[1]
    UsageReport.model_validate(seen[1])
    assert seen[1] == dict(
        caches=[dict(project=11, size=5)], runners=[dict(id="a" * 32, received=10, sent=20)]
    )


def test_a_worker_with_very_many_caches_can_still_report() -> None:
    usage = Usage(Path("/nonexistent"))
    usage.caches = {n: 1 for n in range(1, 20_001)}

    def handle(req: httpx.Request) -> httpx.Response:
        UsageReport.model_validate_json(req.content)
        return httpx.Response(200)

    with httpx.Client(transport=httpx.MockTransport(handle), base_url="https://test") as client:
        usage.report(client)
    assert usage.sent is usage.caches


@pytest.mark.integration
def test_traffic_is_read_from_the_containers_own_network() -> None:
    """The counters stay readable after the process is gone, and never show the host's."""
    script = (
        "ip link add eth0 type dummy && ip addr add 10.9.9.1/24 dev eth0 && ip link set eth0 up && "
        "ip neigh add 10.9.9.2 lladdr 02:00:00:00:00:02 dev eth0 && echo up && read x && "
        f'{sys.executable} -c "import socket; s=socket.socket(2,2); '
        "[s.sendto(b'x'*1000,('10.9.9.2',9)) for _ in range(100)]\" && echo sent && read x"
    )
    with subprocess.Popen(
        ["unshare", "--user", "--map-root-user", "--net", "/bin/sh", "-c", script],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    ) as process:
        assert process.stdin and process.stdout
        assert process.stdout.readline() == b"up\n"
        meter = Traffic(process.pid)
        meter.read()
        assert meter.sent < 5000
        process.stdin.write(b"\n")
        process.stdin.flush()
        assert process.stdout.readline() == b"sent\n"
        process.stdin.close()
        process.wait()
    meter.next = 0
    meter.read()
    meter.close()
    assert 100_000 <= meter.sent < 120_000 and meter.received == 0


def test_a_finished_job_reports_its_traffic(monkeypatch: pytest.MonkeyPatch) -> None:
    found = dict(
        Id="c" * 64,
        State=dict(Running=True, Pid=os.getpid()),
        HostConfig=dict(Privileged=False, Devices=None),
        Mounts=[dict(Type="volume", Name="forge-cache-11", Destination=t) for t in CACHE_TARGETS],
    )
    counters = [(100, 10), (900, 70)]

    def read(self: Traffic) -> None:
        # The interface can be gone by the last read. The earlier answer stays.
        if counters:
            self.received, self.sent = counters.pop(0)

    def fake(command: object, write: object, check: Check, secret: Callable[[], bytes]) -> int:
        check()
        secret()
        for _ in range(3):
            check()
        raise worker.Canceled

    monkeypatch.setattr(Docker, "call", lambda *_, **__: json.dumps([found]).encode())
    monkeypatch.setattr(Docker, "prepare_cache", lambda *_: None)
    monkeypatch.setattr(limits, "budget", lambda: (1.0, 1000))
    monkeypatch.setattr(limits, "verify_runner", lambda *_: None)
    monkeypatch.setattr(Traffic, "read", read)
    monkeypatch.setattr("forge_worker.docker.stream", fake)
    host = Docker()
    host.usage.due = 1e18
    with pytest.raises(worker.Canceled):
        host.github("forge-" + "a" * 32, 11, "config", lambda _: None, lambda: None)
    assert host.usage.traffic == {"a" * 32: (900, 70)}
    # Its cache may have changed.
    assert host.usage.due == 0


def test_sigterm_stops_container_gracefully_and_finishes_lease() -> None:
    events: list[str] = []

    class StoppingHost(Host):
        def github(self, name: str, project: int, config: str, write: Write, check: Check) -> int:
            events.append("github")
            raise SystemExit(0)

        def stop_running(self) -> None:
            events.append("stop_running")

        def cleanup(self) -> None:
            events.append("cleanup")
            super().cleanup()

    host = StoppingHost()
    calls: list[tuple[str, dict[str, object]]] = []

    def handle(req: httpx.Request) -> httpx.Response:
        calls.append((req.url.path, json.loads(req.content)))
        if req.url.path.endswith("/poll"):
            return httpx.Response(200, json=dict(mode="active", runner=GRANT))
        return httpx.Response(200, json=dict(ok=True, cancel=False))

    with (
        httpx.Client(transport=httpx.MockTransport(handle), base_url="https://test") as client,
        pytest.raises(SystemExit),
    ):
        Runner(client, host).once()
    assert events == ["github", "stop_running", "cleanup"]
    assert calls[-1] == (
        f"/internal/v1/runners/{'a' * 32}/finish",
        {"status": "infrastructure_error"},
    )


def test_docker_stop_running_sends_graceful_stop(monkeypatch: pytest.MonkeyPatch) -> None:
    host = Docker()
    host.verified = True
    cid = "b" * 64
    monkeypatch.setattr(Docker, "owned", lambda _: [cid])
    seen: list[list[str]] = []

    def fake_run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", fake_run)
    host.stop_running(timeout=12)
    assert len(seen) == 1
    assert seen[0][-3:] == ["stop", "--time=12", cid]


def test_boot_runs_once_and_ignores_older_api_404() -> None:
    paths: list[str] = []

    def handle(req: httpx.Request) -> httpx.Response:
        paths.append(req.url.path)
        return httpx.Response(404)

    with httpx.Client(transport=httpx.MockTransport(handle), base_url="https://test") as client:
        runner = Runner(client, Host())
        runner.boot()
        runner.boot()
    assert paths == ["/internal/v1/runners/boot"]
