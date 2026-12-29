"""Use the system ssh client so existing keys, agents and host checks apply."""

import contextlib
import getpass
import json
import os
import re
import shlex
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path

INSTALLED = "/opt/forge-ci/install.sh"


class Failure(Exception):
    """A message for the owner. No traceback is needed."""


class Stopped(Failure):
    """The owner pressed Ctrl+C."""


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
            raise Failure("No VPS is connected yet. Run: forge") from None

    def ssh(self, *options: str) -> list[str]:
        command = ["ssh", "-o", "ConnectTimeout=30", "-o", "ServerAliveInterval=15", *options]
        if self.port:
            command += ["-p", str(self.port)]
        if self.identity:
            command += ["-i", self.identity]
        return [*command, "--", self.target]

    def reach(self) -> str:
        """Try to log in with a key. Return why it failed, or nothing."""
        # ssh still asks about a new host or a locked key, because it uses the terminal directly.
        keys_only = ("PasswordAuthentication=no", "KbdInteractiveAuthentication=no")
        options = [part for option in keys_only for part in ("-o", option)]
        result = subprocess.run(
            [*self.ssh(*options), "true"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            check=False,
        )
        if result.returncode == 0:
            return ""
        lines = result.stderr.decode(errors="replace").strip().splitlines()
        return lines[-1] if lines else "The server did not answer."

    def follow(self, command: list[str], data: bytes, each: Callable[[str], None]) -> None:
        with subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        ) as process:
            assert process.stdin and process.stdout  # nosec B101
            with contextlib.suppress(BrokenPipeError):
                process.stdin.write(data)
                process.stdin.close()
            for line in process.stdout:
                each(line.decode(errors="replace").rstrip())
        if process.returncode == 255:
            raise Disconnected("Could not connect over SSH.")
        if process.returncode:
            raise Failure("The command on the VPS failed. See the output above.")

    def run(
        self,
        *command: str,
        data: bytes = b"",
        show: bool = False,
        each: Callable[[str], None] | None = None,
    ) -> str:
        """Send one quoted command. Output streams live when it is meant for the owner."""
        if each:
            self.follow([*self.ssh(), shlex.join(command)], data, each)
            return ""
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

    def unlock(self) -> None:
        """Check the sudo password before any work starts. Allow for a typing mistake."""
        for attempt in range(3):
            try:
                self.sudo("true")
                return
            except Disconnected:
                raise
            except Failure:
                if self.password is None or attempt == 2:
                    raise Failure(f"sudo did not accept you on {self.target}.") from None
                print("That password was not accepted. Try again.")
                self.prompted, self.password = False, None

    def sudo(
        self,
        *command: str,
        data: bytes = b"",
        show: bool = False,
        each: Callable[[str], None] | None = None,
    ) -> str:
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
            return self.run("sudo", "-n", *command, data=data, show=show, each=each)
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
            each=each,
        )
