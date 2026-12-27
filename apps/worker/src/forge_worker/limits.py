"""Verify kernel limits. Any missing or unreadable control is a failed check."""

import os
import socket
import struct
from pathlib import Path

from .worker import MB, Job, require

SLICE = Path("/sys/fs/cgroup/forge.slice/forge-ci.slice")
# Keep 13 GiB for API evidence/cache and 4 GiB for the largest workspace.
RUNTIME_MB = (30 - 13 - 4) * 1024
STORE = Path("/var/lib/forge-ci-worker")


def read(path: Path) -> str:
    return path.read_text().strip()


def cgroup(pid: int) -> Path:
    prefix = "0::/forge.slice/forge-ci.slice/"
    line = read(Path(f"/proc/{pid}/cgroup"))
    require(line.startswith(prefix) and ".." not in line.split("/"))
    return SLICE / line.removeprefix(prefix)


def verify_budget(group: Path, cpu: float, memory: int) -> None:
    quota, period = map(int, read(group / "cpu.max").split())
    require(0 < quota <= cpu * period)
    require(0 < int(read(group / "memory.max")) <= memory * MB)
    require(read(group / "memory.swap.max") == "0")


def aggregate(group: Path) -> None:
    verify_budget(group, 2, 5120)
    require(0 < int(read(group / "memory.high")) <= 4096 * MB)
    require(0 < int(read(group / "cpu.weight")) < 100)
    io = read(group / "io.weight").splitlines()
    require(
        io and io[0].startswith("default ") and all(0 < int(rule.split()[1]) < 100 for rule in io)
    )


def verify_daemon(endpoint: Path) -> None:
    require(os.getuid() != 0 and endpoint.is_socket() and endpoint.stat().st_uid == os.getuid())
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(2)
        sock.connect(str(endpoint))
        pid, uid, _ = struct.unpack(
            "3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12)
        )
        require(uid == os.getuid() and Path(f"/proc/{pid}/exe").resolve().name == "dockerd")
        cgroup(pid)
    cgroup(os.getpid())
    aggregate(SLICE)


def storage(root: Path) -> int:
    require(STORE.is_mount() and root.resolve().is_relative_to(STORE))
    require(root.stat().st_dev == STORE.stat().st_dev)
    disk = os.statvfs(STORE)
    require(0 < disk.f_blocks * disk.f_frsize <= RUNTIME_MB * MB)
    return disk.f_bavail * disk.f_frsize // MB


def pressure(free: int) -> bool:
    available = next(
        int(line.split()[1])
        for line in read(Path("/proc/meminfo")).splitlines()
        if line.startswith("MemAvailable:")
    )
    host = os.statvfs("/")
    return (
        available < 7 * 1024**2
        or free < 64
        or host.f_bavail * host.f_frsize < 51200 * MB
        or os.getloadavg()[0] > (os.cpu_count() or 1)
    )


def verify_job(pid: int, container: str, job: Job) -> None:
    group = cgroup(pid)
    require(group.name == f"docker-{container}.scope")
    verify_budget(group, job["cpu"], job["memory_mb"])
    require(0 < int(read(group / "pids.max")) <= 512)
    proc = Path(f"/proc/{pid}")
    status = dict(line.split(":", 1) for line in read(proc / "status").splitlines())
    require(int(status["NoNewPrivs"]) == 1 and int(status["Seccomp"]) == 2)
    require(int(status["CapEff"], 16) == 0 and int(status["CapBnd"], 16) == 0)
    require(int(status["Uid"].split()[1]) not in (0, os.getuid()))


PROBE = """
import os,json
print(json.dumps({
    'mounts':open('/proc/self/mountinfo').read().splitlines(),
    'interfaces':open('/proc/net/dev').read().splitlines()[2:],
    'uid':os.getuid(),
    'namespaces':{name:os.stat('/proc/self/ns/'+name).st_ino
                  for name in ('pid','ipc','net','mnt','user')}
}))
"""


def verify_guest(probe: Job, job: Job) -> None:
    require(probe["uid"] == 65532)
    mounts = [line.split() for line in probe["mounts"]]
    require(any(m[4] == "/" and "ro" in m[5].split(",") for m in mounts))
    work = next(m for m in mounts if m[4] == "/work")
    require(work[work.index("-") + 1] == "tmpfs")
    require({"nosuid", "nodev"} <= set(work[5].split(",")))
    size = next(item[5:] for item in work[-1].split(",") if item.startswith("size="))
    require(size.endswith("k") and 0 < int(size[:-1]) <= job["storage_mb"] * 1024)
    for ns in ("pid", "ipc", "net", "mnt", "user"):
        require(probe["namespaces"][ns] != os.stat(Path("/proc/self/ns") / ns).st_ino)
    interfaces = probe["interfaces"]
    require([line.split(":")[0].strip() for line in interfaces] == ["lo"])
