"""Upgrade the command on this computer and find out what each server runs."""

import importlib
import os
import re
import shutil
import subprocess
import sys
import tomllib
from importlib.metadata import distribution
from pathlib import Path

from . import ui
from .ssh import Failure, Server


def version() -> str:
    return distribution("forge-ci").version


def newer(one: str, other: str) -> bool:
    def numbers(text: str) -> list[int]:
        return [int(n) for n in re.findall(r"\d+", text)]

    return numbers(one) > numbers(other)


def computer() -> bool:
    """Let uv upgrade the command that is running now. Return whether it changed."""
    prefix = Path(sys.prefix)
    uv = shutil.which("uv")
    try:
        receipt = tomllib.loads((prefix / "uv-receipt.toml").read_text())
        link = Path(receipt["tool"]["entrypoints"][0]["install-path"])
    except (OSError, ValueError, LookupError, TypeError):
        link = None
    if not uv or not link:
        ui.note(
            "uv did not install this command or cannot be found, so its version stays the same.\n"
            "Update it the way you installed it, then run this again."
        )
        return False
    before = version()
    # Without these, uv could upgrade another copy than the one that is running.
    places = {"UV_TOOL_DIR": str(prefix.parent), "UV_TOOL_BIN_DIR": str(link.parent)}
    done = subprocess.run([uv, "tool", "upgrade", "forge-ci"], env=os.environ | places, check=False)
    if done.returncode:
        raise Failure("uv could not update the command. Your servers were not changed.")
    importlib.invalidate_caches()
    after = version()
    ui.good(f"{before} {ui.glyph('→', '->')} {after}" if after != before else f"Runs {after}")
    return after != before


def installed(server: Server, main: bool) -> tuple[str, bool]:
    """The version on a server, and whether its services run. This needs no sudo."""
    units = "forge-ci-worker.service" + (" forge-ci-api.service" if main else "")
    answer = server.run(
        "sh",
        "-c",
        "ls -d /opt/forge-ci/venv/lib/python*/site-packages/forge_ci-*.dist-info 2>/dev/null;"
        f" systemctl is-active {units}; true",
    )
    found = re.search(r"/forge_ci-([^/]+)\.dist-info$", answer, re.M)
    states = [line for line in answer.splitlines() if "/" not in line]
    return found[1] if found else "", bool(states) and set(states) == {"active"}
