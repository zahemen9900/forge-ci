"""Ask for everything `forge connect` needs, so nobody has to remember its options."""

import re
import shlex
from collections.abc import Callable
from pathlib import Path
from typing import Any

from . import ui
from .ssh import Failure, Server


def login(text: str) -> Server:
    """Accept an address, an SSH host alias or a whole ssh command."""
    try:
        words = shlex.split(text)
    except ValueError:
        raise Failure("The quotes in that command do not match.") from None
    if words and words[0] == "ssh":
        words = words[1:]
    options: dict[str, str] = {}
    places = []
    while words:
        word = words.pop(0)
        if not word.startswith("-"):
            places.append(word)
            continue
        flag, value = word[:2], word[2:]
        if flag not in ("-i", "-p", "-l"):
            raise Failure(f"Leave out {word}. Put it in ~/.ssh/config and use that host's name.")
        if not value and not words:
            raise Failure(f"{flag} needs a value.")
        options[flag] = value or words.pop(0)
    if len(places) != 1:
        raise Failure("Use an address such as root@203.0.113.10, or your ssh command.")
    target, port = places[0], options.get("-p")
    if target.count(":") == 1 and not port:
        target, port = target.split(":")
    if "-l" in options and "@" not in target:
        target = f"{options['-l']}@{target}"
    if port is not None and not (port.isdecimal() and 0 < int(port) < 65536):
        raise Failure("The port must be a number from 1 to 65535.")
    identity = key_file(options["-i"]) if "-i" in options else None
    return Server(target, int(port) if port else None, identity)


def key_file(text: str) -> str:
    path = Path(text).expanduser().absolute()
    try:
        with path.open("rb") as file:
            private = b"PRIVATE KEY" in file.readline(200)
    except OSError:
        raise Failure(f"Could not read {path}.") from None
    if not private:
        raise Failure(f"{path} is not a private key.")
    return str(path)


def keys() -> list[str]:
    found = []
    folder = Path.home() / ".ssh"
    for path in sorted(folder.iterdir()) if folder.is_dir() else []:
        try:
            found.append(key_file(str(path)))
        except Failure:
            continue
    return found


def server(saved: Server | None = None) -> Server:
    """Return a server that accepted a connection."""
    ui.title("Your VPS")
    ui.note(
        "Paste its address or the command you log in with, for example\n"
        "root@203.0.113.10  or  ssh -i ~/.ssh/my_key me@my-vps"
    )
    print()
    chosen = ui.ask("How do you log in?", login, saved.target if saved else "")
    if saved and chosen == Server(saved.target):
        chosen = saved
    return reach(chosen)


def reach(chosen: Server) -> Server:
    """Find a login that works, starting with this one."""
    refused: set[str] = set()
    while True:
        ui.note("Connecting…")
        problem = chosen.reach()
        if not problem:
            ui.good(f"Connected to {chosen.target}")
            return chosen
        if "Permission denied" not in problem and "authentication failures" not in problem:
            ui.bad(problem)
            chosen, refused = ui.ask("How do you log in?", login), set()
            continue
        if chosen.identity:
            refused.add(chosen.identity)
            ui.bad(f"{chosen.target} did not accept {Path(chosen.identity).name}.")
        else:
            ui.bad(f"{chosen.target} did not accept your usual SSH keys.")
            ui.note(
                "Pick the key you use for it. If it has none yet, add one from another\n"
                f"terminal first: ssh-copy-id {chosen.target}"
            )
        print()
        found = [key for key in keys() if key not in refused]
        names = [Path(key).name for key in found]
        pick = ui.choose("Which key?", [*names, "Another file", "Change the address"])
        if pick < len(found):
            chosen.identity = found[pick]
        elif pick == len(found):
            chosen.identity = ui.ask("Path to the private key", key_file)
        else:
            chosen, refused = ui.ask("How do you log in?", login, chosen.target), set()


def number(low: int) -> Callable[[str], int]:
    def parse(text: str) -> int:
        if not text.isdecimal() or int(text) < low:
            raise Failure(f"Type a whole number, {low} or more.")
        return int(text)

    return parse


def limits(check: Callable[[list[str]], dict[str, str]]) -> tuple[dict[str, str], list[str]]:
    """Show what CI may use and let the owner change it. The server checks every answer."""
    ui.title("What CI may use")
    options: list[str] = []
    found = check(options)
    while not ui.yes("Use these limits?"):
        cpus = ui.ask("Processor cores", number(1), found["budget_cpus"])
        memory = ui.ask("Memory in MiB", number(256), found["budget_memory_mb"])
        disk = []
        if found["installed"] == "yes":
            ui.note(f"The CI disk keeps its size, {found['budget_disk_gb']} GiB.")
        else:
            size = ui.ask("Disk for CI in GiB", number(1), found["budget_disk_gb"])
            disk = [f"--disk-gb={size}"]
        free = ui.ask(
            "Pause CI when less than this many GiB of disk is free",
            number(1),
            str(-(-int(found["disk_reserve_mb"]) // 1024)),
        )
        changed = [
            f"--cpus={cpus}",
            f"--memory-mb={memory}",
            *disk,
            f"--reserve-mb={free * 1024}",
        ]
        try:
            found = check(changed)
            options = changed
        except Failure as exc:
            ui.bad(str(exc))
            ui.note("Your last working limits are kept.")
            found = check(options)
    return found, options


def separate(names: list[str]) -> int | None:
    """Accounts with their own app keep it. Return which one to change, if any."""
    if not names:
        return None
    choice = ui.choose(
        "What would you like to do?",
        ["Pick an account on GitHub", *(f"Change the repositories of {name}" for name in names)],
    )
    return choice - 1 if choice else None


def approve(found: list[dict[str, Any]]) -> list[int]:
    """Say who gets access before anything can run on the VPS."""
    chosen = []
    for item in found:
        name = item["login"]
        if item["state"] == "separate":
            ui.note(f"{name} already uses its own app, so Forge ignores this new installation.")
            ui.note(f"Run forge github and choose: Change the repositories of {name}")
        elif item["state"] == "new" and (
            item["personal"]
            or ui.yes(f"Let private repositories of {name} run jobs on your VPS?", default=False)
        ):
            chosen.append(item["installation"])
            ui.good(f"{name} approved")
    if not any(item["state"] == "new" for item in found):
        ui.note(
            "No new account was found. If an organization owner has to approve the app first,\n"
            "run forge github again after they do."
        )
    return chosen


def account(text: str) -> str:
    if not re.fullmatch("[A-Za-z0-9-]{1,64}", text):
        raise Failure("That is not a GitHub name.")
    return text
