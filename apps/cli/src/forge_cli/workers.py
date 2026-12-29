"""Extra VPSes that run jobs for the main one."""

import json
import re
import subprocess
import time
from dataclasses import replace
from importlib.resources import files
from typing import Any

from .ssh import INSTALLED, Failure, Server, config_path

MAIN = "vps"
ROLE = "--role=worker"


def name(text: str) -> str:
    if not re.fullmatch("[a-z0-9][a-z0-9-]{0,31}", text):
        raise Failure("Use lowercase letters, digits and dashes, 32 at most.")
    if text == MAIN:
        raise Failure(f"{MAIN} is your main VPS. Choose a different name.")
    return text


def suggest(taken: set[str]) -> str:
    return next(n for n in (f"vps-{i}" for i in range(2, 1000)) if n not in taken)


def saved() -> dict[str, dict[str, Server]]:
    """How this computer logs in to each one. The main VPS never learns this."""
    try:
        found = json.loads(config_path().with_name("workers.json").read_text())
        return {
            main: {key: Server(**value) for key, value in workers.items()}
            for main, workers in found.items()
        }
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def home(main: Server) -> str:
    """Two main VPSes can use the same worker names. The user name in the login may change."""
    found = resolve(main)
    # Behind different jump hosts, one private address can be two servers.
    route = (found[key] for key in ("proxyjump", "proxycommand") if key in found)
    return " ".join([found["hostname"], found.get("port", "22"), *route])


def load(main: Server) -> dict[str, Server]:
    found = saved()
    return found.get(home(main), {}) if found else {}


def store(main: Server, servers: dict[str, Server]) -> None:
    path = config_path().with_name("workers.json")
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    data = {
        name: {
            key: dict(target=s.target, port=s.port, identity=s.identity) for key, s in own.items()
        }
        for name, own in (saved() | {home(main): servers}).items()
        if own
    }
    path.write_text(json.dumps(data, indent=2) + "\n")


def remember(main: Server, key: str, server: Server) -> None:
    store(main, load(main) | {key: server})


def forget(main: Server, key: str) -> None:
    store(main, {k: s for k, s in load(main).items() if k != key})


def listed(main: Server) -> list[dict[str, Any]]:
    try:
        found: list[dict[str, Any]] = json.loads(main.sudo("bash", INSTALLED, "admin", "workers"))
    except Failure as exc:
        if "unknown admin command" in str(exc):
            raise Failure(
                "Forge CI on your main VPS is older than this command. Run: forge update"
            ) from None
        raise
    return found


def resolve(server: Server) -> dict[str, str]:
    """The SSH settings that this computer uses for a login. This makes no connection."""
    done = subprocess.run(server.ssh("-G"), capture_output=True, check=False)
    pairs = (line.split(" ", 1) for line in done.stdout.decode(errors="replace").splitlines())
    found = {pair[0]: pair[1] for pair in pairs if len(pair) == 2}
    if done.returncode or "hostname" not in found:
        raise Failure(f"Could not read the address of {server.target} from your SSH settings.")
    return found


def address(server: Server) -> tuple[str, int]:
    """Where the login really leads. The main VPS does not know this computer's SSH aliases."""
    found = resolve(server)
    return found["hostname"], int(found.get("port", 22))


def place(text: str) -> tuple[str, int]:
    """An address for --address, with an optional port."""
    host, colon, port = text.rpartition(":")
    if not colon or ":" in host.strip("[]") and not host.endswith("]"):
        host, port = text, "22"
    if not port.isdecimal() or not 0 < int(port) < 65536:
        raise Failure("The port must be a number from 1 to 65535.")
    return Server(host).target.strip("[]"), int(port)


def link(main: Server, worker: Server, key: str, where: tuple[str, int]) -> None:
    """Let the main VPS reach the worker. Only public keys and a digest pass through here."""
    public = main.sudo("bash", INSTALLED, "admin", "tunnel-key")
    script = (files("forge_cli") / "remote" / "install.sh").read_bytes()
    # sudo hands over the whole input, so the script goes first as a file of its own.
    folder = worker.run("mktemp", "-d").strip()
    try:
        worker.run("sh", "-c", f"cat > {folder}/install.sh", data=script)
        answer = worker.sudo("bash", f"{folder}/install.sh", "join", data=public.encode())
    finally:
        worker.run("rm", "-rf", "--", folder)
    digest, *hosts = answer.split("\n")
    lines = [digest, where[0], str(where[1]), *(h for h in hosts if h)]
    data = "".join(line + "\n" for line in lines).encode()
    main.sudo("bash", INSTALLED, "admin", "worker-add", key, data=data)


def online(main: Server, key: str, wait: float = 30) -> bool:
    limit = time.monotonic() + wait
    while True:
        if any(w["id"] == key and w["online"] for w in listed(main)):
            return True
        if time.monotonic() > limit:
            return False
        time.sleep(3)


def plain(server: Server, port: int | None, identity: str | None) -> Server:
    return replace(server, port=port or server.port, identity=identity or server.identity)
