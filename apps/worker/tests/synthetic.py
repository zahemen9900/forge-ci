"""Test only. The guest receives a single known string and a fixed program."""

import io
import subprocess
import tarfile

from forge_worker.worker import Check, Job, Write, require

FIXTURE = b"forge fixture\n"
SMOKE = """
set -eu
test ! -e /home
test ! -e /run
test ! -e /var
test -z "${FORGE_WORKER_TOKEN-}"
/bin/busybox cat > message.txt
/bin/busybox cp message.txt result.txt
echo '<testsuite tests="1" failures="0"><testcase name="smoke"/></testsuite>' > junit.xml
echo '{"count":1}' > forge-outputs.json
/bin/busybox tar -cf - result.txt junit.xml forge-outputs.json
"""


class Synthetic:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    def ready(self) -> tuple[str, int]:
        return "ready", 60000

    def prepare(self, job: Job, source: bytes, check: Check) -> None:
        check()
        require(all(s["run"] == "forge-smoke" and s["cwd"] == "." for s in job["steps"]))
        with tarfile.open(fileobj=io.BytesIO(source), mode="r:") as archive:
            require(archive.getnames() == ["message.txt"])
            data = archive.extractfile("message.txt")
            require(data and data.read() == FIXTURE)

    def run(self, step: Job, write: Write, check: Check) -> int:
        check()
        result = subprocess.run(
            [
                "/usr/bin/bwrap",
                "--unshare-all",
                "--die-with-parent",
                "--new-session",
                "--cap-drop",
                "ALL",
                "--clearenv",
                "--ro-bind",
                "/usr/bin/busybox",
                "/bin/busybox",
                "--tmpfs",
                "/work",
                "--chdir",
                "/work",
                "/bin/busybox",
                "sh",
                "-c",
                SMOKE,
            ],
            input=FIXTURE,
            capture_output=True,
            env={},
            timeout=5,
            check=True,
        )
        check()
        with tarfile.open(fileobj=io.BytesIO(result.stdout), mode="r:") as archive:
            for member in archive:
                data = archive.extractfile(member)
                if data:
                    self.files[member.name] = data.read()
        write(self.files["result.txt"])
        return 0

    def read(self, path: str, check: Check) -> bytes:
        check()
        return self.files[path]

    def cleanup(self) -> None:
        self.files.clear()
