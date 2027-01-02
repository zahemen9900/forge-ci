"""Verify kernel limits. Any missing or unreadable control is a failed check."""

import os
import socket
import struct
from pathlib import Path

from .worker import MB, Job, require

SLICE = Path("/sys/fs/cgroup/forgeci.slice")
STORE = Path("/var/lib/forge-ci-worker")
# CHOWN DAC_OVERRIDE FOWNER FSETID KILL SETGID SETUID SETPCAP NET_BIND_SERVICE
# SYS_CHROOT AUDIT_WRITE. Enough for sudo and apt, nothing that reaches the host.
RUNNER_CAPS = {
    "CHOWN": 0,
    "DAC_OVERRIDE": 1,
    "FOWNER": 3,
    "FSETID": 4,
    "KILL": 5,
    "SETGID": 6,
    "SETUID": 7,
    "SETPCAP": 8,
    "NET_BIND_SERVICE": 10,
    "SYS_CHROOT": 18,
    "AUDIT_WRITE": 29,
}


def read(path: Path) -> str:
    return path.read_text().strip()


def cgroup(pid: int) -> Path:
    prefix = "0::/forgeci.slice/"
    line = read(Path(f"/proc/{pid}/cgroup"))
    require(line.startswith(prefix) and ".." not in line.split("/"))
    return SLICE / line.removeprefix(prefix)


def verify_budget(group: Path, cpu: float, memory: int) -> None:
    quota, period = map(int, read(group / "cpu.max").split())
    require(0 < quota <= cpu * period)
    require(0 < int(read(group / "memory.max")) <= memory * MB)
    require(read(group / "memory.swap.max") == "0")


def meminfo(name: str) -> int:
    for line in read(Path("/proc/meminfo")).splitlines():
        if line.startswith(name + ":"):
            return int(line.split()[1]) // 1024
    raise ValueError("missing memory information")


def aggregate(group: Path, cpu: float | None = None, memory: int | None = None) -> None:
    """The whole CI tree leaves at least one core and 30% of RAM for the host, with no swap."""
    host_cpus = os.cpu_count() or 1
    cpu = cpu or max(1.0, float(host_cpus - 1))
    memory = memory or (meminfo("MemTotal") * 70 // 100) + 1
    verify_budget(group, cpu, memory)
    require(0 < int(read(group / "memory.high")) <= int(read(group / "memory.max")))
    require(0 < int(read(group / "cpu.weight")) < 100)
    io = read(group / "io.weight").splitlines()
    require(
        io and io[0].startswith("default ") and all(0 < int(rule.split()[1]) < 100 for rule in io)
    )


def budget(group: Path = SLICE) -> tuple[float, int]:
    """CPU and memory for one runner. Leave room for the daemon and worker."""
    quota, period = map(int, read(group / "cpu.max").split())
    slice_mb = int(read(group / "memory.max")) // MB
    reserve = min(512, max(128, slice_mb * 15 // 100))
    return round(quota / period, 2), max(256, slice_mb - reserve)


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
    controllers()


def controllers(root: Path = Path("/sys/fs/cgroup/user.slice")) -> None:
    """Rootless Docker silently drops a limit whose controller is missing here."""
    found = read(root / f"user-{os.getuid()}.slice" / "cgroup.controllers").split()
    require({"cpu", "memory", "pids"} <= set(found))


def verify_firewall() -> None:
    """The host rules must stop this account from reaching loopback services.

    Another tool can flush every nftables rule, so check before each job.
    """
    with socket.create_server(("127.0.0.1", 0)) as server:
        try:
            socket.create_connection(server.getsockname(), timeout=1).close()
        except ConnectionRefusedError:
            # The port is open, so only the rules can refuse it.
            return
        except OSError:
            pass
    raise ValueError("job network rules are missing")


def storage(root: Path) -> int:
    require(STORE.is_mount() and root.resolve().is_relative_to(STORE))
    require(root.stat().st_dev == STORE.stat().st_dev != Path("/").stat().st_dev)
    disk = os.statvfs(STORE)
    return disk.f_bavail * disk.f_frsize // MB


def low(free: int) -> bool:
    disk = os.statvfs(STORE)
    return free < max(2048, disk.f_blocks * disk.f_frsize // MB * 15 // 100)


def disk_reserve(total: int) -> int:
    return int(os.environ.get("FORGE_WORKER_DISK_RESERVE_MB") or max(5120, total // 10))


def pressure(group: Path = SLICE, full: bool = False) -> str:
    """What a job that uses its full budget would squeeze. Empty if there is room.

    `full` says that the runner disk, which is apart from the host's, is low.
    """
    anon = next(
        int(line.split()[1])
        for line in read(group / "memory.stat").splitlines()
        if line.startswith("anon ")
    )
    unused = max(0, int(read(group / "memory.max")) - anon) // MB
    host = os.statvfs("/")
    if meminfo("MemAvailable") < unused + max(512, meminfo("MemTotal") // 10):
        return "memory"
    if full or host.f_bavail * host.f_frsize // MB < disk_reserve(
        host.f_blocks * host.f_frsize // MB
    ):
        return "disk"
    return "busy" if os.getloadavg()[0] > (os.cpu_count() or 1) else ""


def verify_scope(pid: int, container: str, cpu: float, memory: int, pids: int) -> dict[str, str]:
    group = cgroup(pid)
    require(group.name == f"docker-{container}.scope")
    verify_budget(group, cpu, memory)
    require(0 < int(read(group / "pids.max")) <= pids)
    return dict(line.split(":", 1) for line in read(Path(f"/proc/{pid}/status")).splitlines())


def verify_runner(pid: int, container: str, cpu: float, memory: int, pids: int) -> None:
    status = verify_scope(pid, container, cpu, memory, pids)
    allowed = sum(1 << bit for bit in RUNNER_CAPS.values())
    require(int(status["Seccomp"]) == 2 and not int(status["CapBnd"], 16) & ~allowed)
    require(int(status["Uid"].split()[1]) not in (0, os.getuid()))
    for ns in ("pid", "ipc", "net", "mnt", "user"):
        require(os.stat(f"/proc/{pid}/ns/{ns}").st_ino != os.stat(f"/proc/self/ns/{ns}").st_ino)


def verify_job(pid: int, container: str, job: Job) -> None:
    status = verify_scope(pid, container, job["cpu"], job["memory_mb"], 512)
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
    names = {line.split(":")[0].strip() for line in interfaces}
    require("lo" in names and (job["network"] == "internet" or names == {"lo"}))
