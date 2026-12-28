import json
import os
import socket
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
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
from forge_worker.worker import Check, Write

GRANT = dict(id="a" * 32, project=11, timeout=60, config="c2VjcmV0")


class Host:
    def __init__(self, output: bytes = b"", code: int = 0, reason: str = "ready") -> None:
        self.output, self.code, self.reason = output, code, reason
        self.started: list[tuple[str, int, str]] = []
        self.cleaned = 0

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


def test_no_work_and_pressure() -> None:
    host = Host(reason="pressure")
    calls = run(host, None)
    assert calls[0][1]["ready"] is False and not host.started and len(calls) == 1


@pytest.mark.parametrize("reason", ["ready", "containment"])
def test_systemd_sees_the_real_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, reason: str
) -> None:
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as server:
        server.bind(str(tmp_path / "notify"))
        server.settimeout(5)
        monkeypatch.setenv("NOTIFY_SOCKET", str(tmp_path / "notify"))
        run(Host(reason=reason), None)
        message = server.recv(200).decode()
    assert message.startswith("READY=1\nSTATUS=" + ("Ready" if reason == "ready" else "Stopped"))


def test_configuration_is_not_an_argument() -> None:
    args = runner_flags("forge-x", "image", 11, 2, 4096)
    assert args[-3] == RUNNER_START and "--memory-swap=4096m" in args
    assert "--shm-size=1024m" in args
    assert "--tmpfs" in args and any(a.startswith("/tmp:rw,nosuid,nodev,size=") for a in args)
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
    assert not (cache / ".work" / "forge-job1").exists()
    assert not stale.exists()


def test_verified_mounts_allow_tmpfs_only_on_tmp_and_reject_binds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base_mounts = [
        dict(Type="volume", Name="forge-cache-11", Destination=t) for t in CACHE_TARGETS
    ]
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


@pytest.mark.parametrize(("available", "busy"), [(9000, False), (4000, True)])
def test_pressure_scales_with_host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, available: int, busy: bool
) -> None:
    (tmp_path / "memory.stat").write_text("anon 0\nfile 5")
    (tmp_path / "memory.max").write_text(str(4 << 30))
    monkeypatch.setattr(limits, "meminfo", {"MemAvailable": available, "MemTotal": 16000}.get)
    monkeypatch.setattr(limits, "disk_reserve", lambda total: 0)
    monkeypatch.setattr(limits.os, "getloadavg", lambda: (0, 0, 0))
    assert limits.pressure(tmp_path) is busy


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
