"""Measure what each repository uses. A failure here never delays or fails a job."""

import math
import os
import re
import sys
import threading
import time
from pathlib import Path

import httpx

from .worker import PREFIX, require

# Only volumes, never images or layers. Docker 26 added this version, and mounting a
# folder of a volume needs it too.
DF = "/v1.45/system/df?type=volume"
# Docker visits every file. That takes a while when a large cache is not in memory.
LIMIT = 300.0
RETRY = 600.0
CACHE = re.compile("forge-cache-([0-9]+)")


class Traffic:
    """Bytes through one container's own network interface, with nothing inside it involved.

    The open file stays with that container's network, even after its process is gone and
    the number belongs to another one. Docker removes the interface as the container
    stops, so read often and keep the last answer.
    """

    def __init__(self, pid: int):
        self.fd = os.open(f"/proc/{pid}/net/dev", os.O_RDONLY)
        self.received = self.sent = 0
        self.next = 0.0

    def read(self) -> None:
        if time.monotonic() < self.next:
            return
        self.next = time.monotonic() + 0.2
        try:
            lines = os.pread(self.fd, 65536, 0).decode().splitlines()[2:]
        except OSError:
            return
        for line in lines:
            name, _, numbers = line.partition(":")
            if name.strip() == "eth0":
                values = numbers.split()
                self.received, self.sent = int(values[0]), int(values[8])

    def close(self) -> None:
        os.close(self.fd)


class Usage:
    def __init__(self, endpoint: Path):
        self.endpoint = endpoint
        # None until the first answer, which is not the same as empty.
        self.caches: dict[int, int] | None = None
        self.traffic: dict[str, tuple[int, int]] = {}
        self.sent: dict[int, int] | None = None
        self.retry = 0.0
        self.due = 0.0
        self.gone: set[int] = set()
        self.lock = threading.Lock()
        self.thread: threading.Thread | None = None

    def finished(self, runner: str, meter: Traffic | None) -> None:
        """A job ended, so its cache may have changed."""
        self.due = 0
        if meter:
            self.traffic[runner] = (meter.received, meter.sent)
            # An API that never accepts reports must not fill memory.
            while len(self.traffic) > 100:
                self.traffic.pop(next(iter(self.traffic)))

    def forget(self, volume: str) -> None:
        """It was removed. A measurement that is still running may have seen it."""
        match = CACHE.fullmatch(volume)
        project = int(match[1]) if match else 0
        with self.lock:
            self.gone.add(project)
            if self.caches is not None:
                self.caches = {k: v for k, v in self.caches.items() if k != project}

    def measure(self) -> None:
        """Start in the background when needed. Docker keeps serving jobs meanwhile."""
        if (self.thread and self.thread.is_alive()) or time.monotonic() < self.due:
            return
        self.due = math.inf
        self.gone.clear()
        self.thread = threading.Thread(target=self.run, daemon=True)
        try:
            self.thread.start()
        except RuntimeError:  # The system refused another thread.
            self.due = time.monotonic() + RETRY

    def run(self) -> None:
        try:
            found = self.sizes()
        except Exception as exc:
            print(f"Cache size unknown: {type(exc).__name__}", file=sys.stderr, flush=True)
            self.due = min(self.due, time.monotonic() + RETRY)
            return
        with self.lock:
            self.caches = {k: v for k, v in found.items() if k not in self.gone}

    def sizes(self) -> dict[int, int]:
        # The files belong to the container's accounts, so only Docker can add them up.
        # `docker system df` would also measure images, and it rounds.
        with httpx.Client(
            transport=httpx.HTTPTransport(uds=str(self.endpoint)),
            base_url="http://docker",
            trust_env=False,
            timeout=LIMIT,
        ) as client:
            volumes = client.get(DF).raise_for_status().json()["Volumes"] or []
        found = {}
        for volume in volumes:
            if match := CACHE.fullmatch(volume["Name"]):
                size = volume["UsageData"]["Size"]
                # Docker answers -1 when it could not read a volume.
                require(size >= 0)
                found[int(match[1])] = size
        return found

    def report(self, client: httpx.Client) -> None:
        """An older API answers 404 and an outage fails. Both only wait for a later try."""
        caches = self.caches
        if (caches is self.sent and not self.traffic) or time.monotonic() < self.retry:
            return
        body = dict(
            caches=None if caches is None else [dict(project=k, size=v) for k, v in caches.items()],
            runners=[dict(id=k, received=r, sent=s) for k, (r, s) in self.traffic.items()],
        )
        try:
            client.post(PREFIX + "/runners/usage", json=body).raise_for_status()
        except httpx.HTTPError:
            self.retry = time.monotonic() + RETRY
            return
        self.sent = caches
        self.traffic.clear()
