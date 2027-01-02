"""Only the supervisor invokes Docker. No socket, credentials or host binds enter jobs."""

from __future__ import annotations

import json
import math
import os
import re
import selectors
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO

from . import limits
from .usage import Traffic, Usage
from .worker import MB, Check, Job, Write, require

LABEL = "org.forge-ci.worker=dedicated-v1"
# This runs inside the trusted image. Open every component relative to an
# already-open directory. Never follow a job-created link or block on a FIFO.
READ_FILE = """
import os,stat,sys
fd=os.open('/work', os.O_RDONLY|os.O_DIRECTORY)
parts=sys.argv[1].split('/')
flags=os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK
for name in parts[:-1]:
    fd=os.open(name,flags|os.O_DIRECTORY,dir_fd=fd)
fd=os.open(parts[-1],flags,dir_fd=fd)
info=os.fstat(fd)
if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>4194304:
    sys.exit(1)
sys.stdout.buffer.write(os.fdopen(fd,'rb').read(4194305))
"""


def stream(
    command: list[str], write: Write, check: Check, secret: Callable[[], bytes] | None = None
) -> int:
    with subprocess.Popen(
        command,
        env={},
        stdin=subprocess.PIPE if secret else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        bufsize=0,
    ) as process:
        try:
            if secret:
                assert process.stdin
                # Only produced once the caller has verified the container.
                process.stdin.write(secret())
                process.stdin.close()
            with selectors.DefaultSelector() as selector:
                assert process.stdout
                selector.register(process.stdout, selectors.EVENT_READ)
                while True:
                    check()
                    if selector.select(0.2):
                        data = os.read(process.stdout.fileno(), 8192)
                        if not data:
                            break
                        write(data)
            while process.poll() is None:
                check()
                time.sleep(0.1)
            return process.wait()
        finally:
            if process.poll() is None:
                process.kill()


def flags(job: Job) -> list[str]:
    memory = f"{job['memory_mb']}m"
    return [
        "run",
        "--detach",
        "--label",
        LABEL,
        "--pull=never",
        "--user=65532:65532",
        "--network=" + ("bridge" if job["network"] == "internet" else "none"),
        "--ipc=none",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--read-only",
        "--no-healthcheck",
        "--log-driver=none",
        "--restart=no",
        "--pids-limit=512",
        f"--cpus={job['cpu']}",
        f"--memory={memory}",
        f"--memory-swap={memory}",
        "--ulimit=core=0",
        "--tmpfs",
        f"/work:rw,nosuid,nodev,size={job['storage_mb']}m,mode=1777",
        "--workdir=/work",
        "--entrypoint=/bin/sleep",
        job["image"],
        str(job["timeout"]),
    ]


CACHE_LABEL = "org.forge-ci.cache=v1"
CACHE_SCHEMA = 2
# Share downloads and incremental build caches only. Tools from `setup-*` actions stay in
# the container image/layer, so packages installed by one job never leak to the next.
CACHE_ENV = {
    "npm_config_cache": "npm",
    "npm_config_store_dir": "pnpm",
    "YARN_CACHE_FOLDER": "yarn",
    "PIP_CACHE_DIR": "pip",
    "UV_CACHE_DIR": "uv",
    "GOMODCACHE": "go",
    "GOCACHE": "go-build",
    "PLAYWRIGHT_BROWSERS_PATH": "playwright",
    "NODE_COMPILE_CACHE": "node-compile",
    "TURBO_CACHE_DIR": "turbo",
    "COREPACK_HOME": "corepack",
    "RUFF_CACHE_DIR": "ruff",
    "MYPY_CACHE_DIR": "mypy",
    "CCACHE_DIR": "ccache",
    "SCCACHE_DIR": "sccache",
    "PRE_COMMIT_HOME": "pre-commit",
}
RUNNER_ENV = {
    "NEXT_TELEMETRY_DISABLED": "1",
    "DO_NOT_TRACK": "1",
}
# These tools keep credentials beside their downloads, so share only the downloads.
# Real mounts, unlike symlinks, also work with workflows that use actions/cache.
CACHE_HOME = {
    ".cargo/registry": "cargo/registry",
    ".cargo/git": "cargo/git",
    ".gradle/caches": "gradle/caches",
    ".gradle/wrapper": "gradle/wrapper",
    ".m2/repository": "maven/repository",
    ".m2/wrapper": "maven/wrapper",
}
CACHE_TARGETS = {"/cache", *("/home/runner/" + path for path in CACHE_HOME)}
RUNNER_UID = 1001
RUNNER_PIDS = 4096
# The configuration arrives on stdin and the runner reads it from the environment.
# As an argument it would show in the host's process list to every local account.
# When a per-job work name ($1) is passed and /cache is writable, place _work on the same
# filesystem as /cache so pnpm and uv can hardlink packages instead of copying every file.
RUNNER_START = (
    "read -r ACTIONS_RUNNER_INPUT_JITCONFIG && export ACTIONS_RUNNER_INPUT_JITCONFIG && "
    'if [ -n "${1:-}" ] && [ -w /cache ] && [ -w /home/runner ]; then '
    'work="/cache/.work/current"; '
    'rm -rf /cache/.work && mkdir -p "$work" && ln -sfn "$work" /home/runner/_work || exit 1; '
    'taskset --cpu-list "$0" /home/runner/run.sh & pid=$!; '
    'trap \'kill -TERM "$pid" 2>/dev/null; wait "$pid" 2>/dev/null; rm -rf "$work"; exit 143\' '
    "TERM INT HUP; "
    'wait "$pid"; code=$?; rm -rf "$work"; exit "$code"; '
    'else exec taskset --cpu-list "$0" /home/runner/run.sh; fi'
)


def cpu_list(cpu: float, host_cpus: int | None = None) -> str:
    """Expose only the cores this job may use, avoiding CPU 0 when host headroom exists."""
    count = max(1, math.ceil(cpu))
    if host_cpus is not None and count < host_cpus:
        return f"{host_cpus - count}-{host_cpus - 1}"
    return f"0-{count - 1}"


def runner_flags(
    name: str,
    image: str,
    project: int,
    cpu: float,
    memory: int,
    host_cpus: int | None = None,
) -> list[str]:
    shm_mb = min(1024, max(256, memory // 4))
    tmp_mb = min(2048, max(256, memory // 2))
    return [
        "run",
        "--interactive",
        "--name=" + name,
        "--label=" + LABEL,
        "--pull=never",
        f"--user={RUNNER_UID}",
        "--init",
        "--network=bridge",
        "--cap-drop=ALL",
        *("--cap-add=" + cap for cap in limits.RUNNER_CAPS),
        "--no-healthcheck",
        "--log-driver=none",
        "--restart=no",
        f"--pids-limit={RUNNER_PIDS}",
        f"--cpus={cpu}",
        f"--memory={memory}m",
        f"--memory-swap={memory}m",
        f"--shm-size={shm_mb}m",
        "--tmpfs",
        f"/tmp:rw,exec,nosuid,nodev,size={tmp_mb}m,mode=1777",
        "--ulimit=core=0",
        f"--volume=forge-cache-{project}:/cache",
        *(f"--env={key}=/cache/{folder}" for key, folder in CACHE_ENV.items()),
        *(f"--env={key}={value}" for key, value in RUNNER_ENV.items()),
        *(
            f"--mount=type=volume,source=forge-cache-{project},"
            f"target=/home/runner/{path},volume-subpath={folder}"
            for path, folder in CACHE_HOME.items()
        ),
        "--workdir=/home/runner",
        "--entrypoint=/bin/sh",
        image,
        "-c",
        RUNNER_START,
        # Programs count the CPUs they see. With more than the limit allows, their threads
        # compete and numeric work takes several times longer. Rootless Docker ignores
        # --cpuset-cpus here, because it looks for support outside our slice.
        cpu_list(cpu, host_cpus),
        name,
    ]


class Docker:
    def __init__(self) -> None:
        self.endpoint = Path(f"/run/user/{os.getuid()}/docker.sock")
        self.reservation: BinaryIO | None = None
        self.container = ""
        self.env: list[str] = []
        self.verified = False
        self.usage = Usage(self.endpoint)

    def cli(self, *args: str) -> list[str]:
        # A guaranteed empty config path prevents CLI proxy/env injection.
        return [
            "/usr/bin/docker",
            "--host",
            "unix://" + str(self.endpoint),
            "--config",
            "/proc/self/forge-empty",
            *args,
        ]

    def call(self, *args: str, data: bytes = b"") -> bytes:
        timeout = 120 if data else 15
        return subprocess.run(
            self.cli(*args), env={}, input=data, capture_output=True, check=True, timeout=timeout
        ).stdout

    def owned(self) -> list[str]:
        ids = self.call("ps", "-aq", "--no-trunc", "--filter", "label=" + LABEL).decode().split()
        require(all(re.fullmatch("[0-9a-f]{64}", item) for item in ids))
        return ids

    def stop_running(self, timeout: int = 15) -> None:
        """Ask running job containers to exit cleanly before force-removing them.

        GitHub's runner catches SIGTERM and reports termination immediately instead of
        leaving the job stuck "in progress" on GitHub until the runner heartbeat expires.
        """
        if not self.verified:
            return
        for ident in self.owned():
            try:
                subprocess.run(
                    self.cli("stop", f"--time={timeout}", ident),
                    env={},
                    capture_output=True,
                    check=False,
                    timeout=timeout + 15,
                )
            except subprocess.SubprocessError:
                pass

    def cleanup(self) -> None:
        self.container = ""
        self.env = []
        if self.verified:
            for ident in self.owned():
                self.call("rm", "--force", ident)
            require(not self.owned())

    def ready(self) -> tuple[str, int]:
        self.verified = False
        try:
            limits.verify_daemon(self.endpoint)
            limits.verify_firewall()
            info = json.loads(self.call("info", "--format", "{{json .}}"))
            options = info["SecurityOptions"]
            require(
                "name=rootless" in options
                and any(value.startswith("name=seccomp,") for value in options)
            )
            require(info["CgroupVersion"] == "2" and info["CgroupDriver"] == "systemd")
            self.verified = True
            self.cleanup()
            root = Path(info["DockerRootDir"])
            free = limits.storage(root)
            while limits.low(free) and self.drop_cache():
                free = limits.storage(root)
            if squeezed := "disk" if limits.low(free) else limits.pressure():
                return squeezed, free
            if self.reservation is None:
                reserve = tempfile.TemporaryFile(dir=limits.STORE)
                try:
                    os.posix_fallocate(reserve.fileno(), 0, 32 * MB)
                except OSError:
                    reserve.close()
                    raise
                self.reservation = reserve
            return "ready", free
        except (ValueError, KeyError, StopIteration, OSError):
            return "containment", 0
        except subprocess.SubprocessError:
            return "runtime", 0

    def prepare(self, job: Job, source: bytes, check: Check) -> None:
        require(self.ready()[0] == "ready")
        image = json.loads(self.call("image", "inspect", job["image"]))[0]
        require(not image["Config"].get("Volumes"))
        require(job["image"] in image["RepoDigests"])
        check()
        self.container = self.call(*flags(job)).decode().strip()
        require(re.fullmatch("[0-9a-f]{64}", self.container))
        details = json.loads(self.call("container", "inspect", self.container))[0]
        require(details["Image"] == image["Id"] and not details["HostConfig"]["Privileged"])
        require(
            all(m["Type"] == "tmpfs" and m["Destination"] == "/work" for m in details["Mounts"])
        )
        limits.verify_job(details["State"]["Pid"], self.container, job)
        check()
        probe = self.call("exec", self.container, "/usr/bin/python3", "-IS", "-c", limits.PROBE)
        limits.verify_guest(json.loads(probe), job)
        check()
        self.call(
            "exec", "-i", self.container, "/bin/tar", "--no-same-owner", "-xf", "-", data=source
        )
        self.env = ["--env=TMPDIR=/work"]
        for name, value in job["env"].items():
            self.env.append(f"--env={name}={value}")

    def run(self, step: Job, write: Write, check: Check) -> int:
        command = self.cli(
            "exec",
            *self.env,
            "--workdir=/work/" + step["cwd"],
            self.container,
            "/bin/sh",
            "-ec",
            step["run"],
        )
        return stream(command, write, check)

    def read(self, path: str, check: Check) -> bytes:
        check()
        return self.call("exec", self.container, "/usr/bin/python3", "-IS", "-c", READ_FILE, path)

    def _cache_state(self) -> tuple[dict[str, float], dict[str, int]]:
        """Read cache timestamps and initialized schema versions (tolerates legacy dict format)."""
        try:
            raw = json.loads((limits.STORE / "caches.json").read_text())
        except (OSError, ValueError):
            return {}, {}
        if isinstance(raw, dict) and "used" in raw and isinstance(raw["used"], dict):
            used = {str(k): float(v) for k, v in raw["used"].items()}
            ready = {str(k): int(v) for k, v in raw.get("ready", {}).items()}
            return used, ready
        if isinstance(raw, dict):
            return {str(k): float(v) for k, v in raw.items()}, {}
        return {}, {}

    def caches(self) -> dict[str, float]:
        """Last use per volume. An unreadable record only affects eviction order."""
        names = self.call("volume", "ls", "-q", "--filter", "label=" + CACHE_LABEL)
        used, _ = self._cache_state()
        return {name: float(used.get(name, 0)) for name in names.decode().split()}

    def drop_cache(self) -> bool:
        used = self.caches()
        if not used:
            return False
        name = min(used, key=lambda name: used[name])
        self.call("volume", "rm", name)
        self.usage.forget(name)
        return True

    def prepare_cache(self, project: int, image: str) -> None:
        name = f"forge-cache-{project}"
        used = self.caches()
        _, ready = self._cache_state()
        # Recorded only once it is ready, so an interrupted preparation runs again.
        if not used.get(name):
            self.call("volume", "create", "--label", CACHE_LABEL, name)
            self.call(
                "run",
                "--rm",
                "--label=" + LABEL,
                "--pull=never",
                "--network=none",
                "--user=0",
                f"--volume={name}:/cache",
                "--entrypoint=/bin/chown",
                image,
                f"{RUNNER_UID}:{RUNNER_UID}",
                "/cache",
            )
            ready.pop(name, None)
        # Docker mounts only folders that exist. Create them as the runner, never as root,
        # because an earlier job controls what is in the volume. Skip once initialized for
        # this schema so warm jobs do not pay for an extra container startup.
        if ready.get(name) != CACHE_SCHEMA:
            self.call(
                "run",
                "--rm",
                "--label=" + LABEL,
                "--pull=never",
                "--network=none",
                f"--user={RUNNER_UID}",
                f"--volume={name}:/cache",
                "--entrypoint=/bin/mkdir",
                image,
                "-p",
                *("/cache/" + folder for folder in CACHE_HOME.values()),
            )
            ready[name] = CACHE_SCHEMA
        used[name] = time.time()
        ready = {k: v for k, v in ready.items() if k in used}
        (limits.STORE / "caches.json").write_text(json.dumps({"used": used, "ready": ready}))

    def github(self, name: str, project: int, config: str, write: Write, check: Check) -> int:
        """Run GitHub's own runner for exactly one job."""
        image = os.environ.get("FORGE_WORKER_RUNNER_IMAGE", "forge-runner:local")
        cpu, memory = limits.budget()
        meter: Traffic | None = None

        def watched() -> None:
            if meter:
                meter.read()
            check()

        def verified() -> bytes:
            nonlocal meter
            for _ in range(150):
                check()
                try:
                    found = json.loads(self.call("container", "inspect", name))[0]
                    if found["State"]["Running"]:
                        break
                except subprocess.CalledProcessError:
                    pass
                time.sleep(0.2)
            else:
                raise ValueError("container did not start")
            host = found["HostConfig"]
            require(not host["Privileged"] and not host["Devices"])
            volume = f"forge-cache-{project}"
            mounts = found["Mounts"]
            volumes = [m for m in mounts if m["Type"] == "volume"]
            tmpfs = [m for m in mounts if m["Type"] == "tmpfs"]
            require(len(volumes) + len(tmpfs) == len(mounts))
            require(all(m["Name"] == volume for m in volumes))
            require(sorted(m["Destination"] for m in volumes) == sorted(CACHE_TARGETS))
            require(len(tmpfs) <= 1 and all(m["Destination"] == "/tmp" for m in tmpfs))
            limits.verify_runner(found["State"]["Pid"], found["Id"], cpu, memory, RUNNER_PIDS)
            # Before the job starts, while this is surely the container's process.
            try:
                meter = Traffic(found["State"]["Pid"])
            except OSError:
                pass
            return config.encode() + b"\n"

        command = self.cli(*runner_flags(name, image, project, cpu, memory, os.cpu_count()))
        try:
            self.prepare_cache(project, image)
            return stream(command, write, watched, verified)
        finally:
            self.usage.finished(name.removeprefix("forge-"), meter)
            if meter:
                meter.close()
