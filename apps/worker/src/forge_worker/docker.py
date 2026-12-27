"""Only the supervisor invokes Docker. No socket, credentials or host binds enter jobs."""

from __future__ import annotations

import json
import os
import re
import selectors
import subprocess
import tempfile
import time
from pathlib import Path
from typing import BinaryIO

from . import limits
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


def stream(command: list[str], write: Write, check: Check) -> int:
    with subprocess.Popen(
        command,
        env={},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        bufsize=0,
    ) as process:
        try:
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
        "--network=none",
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


class Docker:
    def __init__(self) -> None:
        self.endpoint = Path(f"/run/user/{os.getuid()}/docker.sock")
        self.reservation: BinaryIO | None = None
        self.container = ""
        self.env: list[str] = []
        self.verified = False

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
        return subprocess.run(
            self.cli(*args), env={}, input=data, capture_output=True, check=True, timeout=6
        ).stdout

    def owned(self) -> list[str]:
        ids = self.call("ps", "-aq", "--no-trunc", "--filter", "label=" + LABEL).decode().split()
        require(all(re.fullmatch("[0-9a-f]{64}", item) for item in ids))
        return ids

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
            info = json.loads(self.call("info", "--format", "{{json .}}"))
            options = info["SecurityOptions"]
            require(
                "name=rootless" in options
                and any(value.startswith("name=seccomp,") for value in options)
            )
            require(info["CgroupVersion"] == "2" and info["CgroupDriver"] == "systemd")
            self.verified = True
            self.cleanup()
            free = limits.storage(Path(info["DockerRootDir"]))
            if limits.pressure(free):
                return "pressure", free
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
