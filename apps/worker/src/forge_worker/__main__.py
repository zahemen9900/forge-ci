"""Run one serial supervisor with no alternate execution backends."""

import fcntl
import os
import signal
import sys
import time
from pathlib import Path
from types import FrameType

import httpx

from .docker import Docker
from .runner import Runner
from .worker import Worker, require


def terminate(signum: int, frame: FrameType | None) -> None:
    raise SystemExit(0)


def main() -> None:
    signal.signal(signal.SIGTERM, terminate)
    url = httpx.URL(os.environ["FORGE_API_URL"])
    require(url.scheme == "https" or (url.scheme == "http" and url.host in ("127.0.0.1", "::1")))
    require(
        url.host and not url.userinfo and url.path == "/" and not url.query and not url.fragment
    )
    token_file = Path(os.environ["FORGE_WORKER_TOKEN_FILE"])
    require(not token_file.stat().st_mode & 0o077 and token_file.is_file())
    token = token_file.read_text().strip()
    require(len(token) >= 32 and all(33 <= ord(c) <= 126 for c in token))
    caps = tuple(os.getenv("FORGE_WORKER_CAPABILITIES", "linux").split(","))
    # Lock a directory inode. No lock file or privileged setup is needed.
    lock = os.open(f"/run/user/{os.getuid()}", os.O_RDONLY | os.O_DIRECTORY)
    fcntl.flock(lock, fcntl.LOCK_NB | fcntl.LOCK_EX)
    with httpx.Client(
        base_url=url, headers={"Authorization": "Bearer " + token}, trust_env=False, timeout=5
    ) as client:
        host = Docker()
        loops: list[Runner | Worker] = [Runner(client, host)]
        if os.getenv("FORGE_WORKER_NATIVE") == "1":
            loops.append(Worker(client, host, caps))
        # Start warm so freshly started workers pick up queued work immediately once the API syncs.
        hot = 5
        while True:
            busy = False
            for loop in loops:
                try:
                    loop.boot()
                    busy = loop.once() or busy
                except httpx.HTTPError as exc:
                    print(f"API unavailable: {type(exc).__name__}", file=sys.stderr, flush=True)
                    if isinstance(loop, Worker):
                        loop.registered = False
            if busy:
                hot = 3
            else:
                time.sleep(1.5 if hot > 0 else 5)
                hot = max(0, hot - 1)


if __name__ == "__main__":
    main()
