"""Use the system ssh client so existing keys, agents and host checks apply."""

import getpass
import json
import os
import re
import shlex
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path

INSTALLED = "/opt/forge-ci/install.sh"


class Failure(Exception):
    """A message for the owner. No traceback is needed."""


class Disconnected(Failure):
    """The connection dropped or never opened. The VPS may still be working."""


def config_path() -> Path:
    root = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(root) / "forge-ci" / "server.json"


@dataclass
class Server:
    target: str
    port: int | None = None
    identity: str | None = None
    password: str | None = field(default=None, repr=False)
    prompted: bool = False

    def __post_init__(self) -> None:
        # A leading dash would be read by ssh as an option.
        if not re.fullmatch(
            r"([A-Za-z0-9_][A-Za-z0-9_.-]*@)?[A-Za-z0-9_\[][A-Za-z0-9_.:\[\]-]*", self.target
        ):
            raise Failure("Use an address such as user@203.0.113.10 or an SSH host alias.")

    def save(self) -> None:
        path = config_path()
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        data = {k: v for k, v in asdict(self).items() if k in ("target", "port", "identity")}
        path.write_text(json.dumps(data, indent=2) + "\n")

    @classmethod
    def load(cls) -> "Server":
        try:
            return cls(**json.loads(config_path().read_text()))
        except (OSError, ValueError, TypeError):
            raise Failure("No VPS is connected yet. Run: forge connect user@host") from None

    def ssh(self, *options: str) -> list[str]:
        command = ["ssh", "-o", "ConnectTimeout=30", "-o", "ServerAliveInterval=15", *options]
        if self.port:
            command += ["-p", str(self.port)]
        if self.identity:
            command += ["-i", self.identity]
        return [*command, "--", self.target]

    def run(self, *command: str, data: bytes = b"", show: bool = False) -> str:
        """Send one quoted command. Output streams live when it is meant for the owner."""
        result = subprocess.run(
            [*self.ssh(), shlex.join(command)],
            input=data,
            stdout=None if show else subprocess.PIPE,
            stderr=None if show else subprocess.PIPE,
            check=False,
        )
        if result.returncode:
            detail = (result.stderr or b"").decode(errors="replace").strip()
            if result.returncode == 255:
                raise Disconnected(f"Could not connect over SSH. {detail}")
            raise Failure(detail or "The command on the VPS failed. See the output above.")
        return (result.stdout or b"").decode()

    def sudo(self, *command: str, data: bytes = b"", show: bool = False) -> str:
        if not self.prompted:
            self.prompted = True
            probe = subprocess.run(
                [*self.ssh(), "test $(id -u) = 0 || sudo -n true"], capture_output=True, check=False
            )
            if probe.returncode == 255:
                raise Disconnected("Could not connect over SSH. " + probe.stderr.decode().strip())
            if probe.returncode:
                self.password = getpass.getpass(f"sudo password for {self.target}: ")
        if self.password is None:
            return self.run("sudo", "-n", *command, data=data, show=show)
        # -k ignores cached access, so sudo always consumes exactly the first line.
        return self.run(
            "sudo",
            "-k",
            "-S",
            "-p",
            "",
            *command,
            data=self.password.encode() + b"\n" + data,
            show=show,
        )
