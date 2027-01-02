"""Runs the installer's own snapshot functions on a server made of temporary folders."""

import os
import shutil
import sqlite3
import subprocess
import sys

import pytest
from forge_cli import __main__ as cli

FUNCTIONS = (cli.REMOTE / "install.sh").read_text().split("\nROLE=main\naction=")[0]
UNITS = ("forge-ci-api.service", "forge-ci-worker.service", "forge-ci-image.timer")


class Vps:
    def __init__(self, folder):
        self.folder = folder
        self.log = folder / "systemctl.log"
        self.db = folder / "data/forge-ci.db"
        self.snapshots = folder / "snapshots"
        for name in ("opt/image", "etc/tunnels", "data", "units"):
            (folder / name).mkdir(parents=True)

    def install(self, version, rows=(), secret="first"):
        """What a finished installation of this version leaves behind."""
        shutil.rmtree(self.folder / "opt/venv", ignore_errors=True)
        (self.folder / f"opt/venv/lib/python3.12/site-packages/forge_ci-{version}.dist-info").mkdir(
            parents=True
        )
        (self.folder / "opt/venv/bin").mkdir()
        (self.folder / "opt/venv/bin/python").symlink_to(sys.executable)
        (self.folder / "opt/install.sh").write_text(version)
        (self.folder / "opt/image/Dockerfile").write_text(version)
        (self.folder / "etc/github.env").write_text(secret)
        (self.folder / "etc/github.env").chmod(0o640)
        for unit in (*UNITS, "forgeci.slice"):
            (self.folder / "units" / unit).write_text(version)
        self.write(*rows)

    def write(self, *rows):
        with sqlite3.connect(self.db) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS runs (name)")
            db.executemany("INSERT INTO runs VALUES (?)", [(row,) for row in rows])
        db.close()

    def rows(self, path=None):
        with sqlite3.connect(path or self.db) as db:
            found = [name for (name,) in db.execute("SELECT name FROM runs")]
        db.close()
        return found

    def version(self):
        [found] = (self.folder / "opt/venv/lib/python3.12/site-packages").iterdir()
        return found.name.removeprefix("forge_ci-").removesuffix(".dist-info")

    def saved(self):
        return sorted(p.name for p in self.snapshots.iterdir() if p.is_dir())

    def run(self, action, role="main", **stubs):
        stubs = {"start": "echo start", "free_mb": "echo 99999"} | stubs
        shell = f"""{FUNCTIONS}
OPT={self.folder}/opt ETC={self.folder}/etc DATA={self.folder}/data
UNITS={self.folder}/units SNAPSHOTS={self.snapshots} ROLE={role}
root() {{ :; }}
systemctl() {{ echo "$*" >>{self.log}; }}
runuser() {{ shift 3; "$@"; }}
{chr(10).join(f"{name}() {{ {body}; }}" for name, body in stubs.items())}
{action}
"""
        return subprocess.run(
            ["bash", "-c", shell],
            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin"},
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
        )

    def ok(self, action, **options):
        done = self.run(action, **options)
        assert done.returncode == 0, done.stdout + done.stderr
        return done.stdout


@pytest.fixture
def vps(tmp_path):
    return Vps(tmp_path)


def test_a_snapshot_holds_everything_that_an_update_replaces(vps):
    vps.install("0.1.6", ["old"])
    # The API keeps running, so the newest rows are still in SQLite's second file.
    live = sqlite3.connect(vps.db)
    live.execute("INSERT INTO runs VALUES ('newest')")
    live.commit()
    assert "0.1.6" in vps.ok("snapshot")
    live.close()
    folder = vps.snapshots / "0.1.6"
    assert vps.rows(folder / "forge-ci.db") == ["old", "newest"]
    assert (folder / "etc/github.env").read_text() == "first"
    assert (folder / "etc/github.env").stat().st_mode & 0o777 == 0o640
    assert (folder / "install.sh").read_text() == "0.1.6"
    assert (folder / "units/forge-ci-api.service").read_text() == "0.1.6"
    assert (folder / "venv/bin/python").is_symlink()
    # It contains credentials.
    assert vps.snapshots.stat().st_mode & 0o777 == 0o700
    assert folder.stat().st_mode & 0o777 == 0o700
    # The services were not touched, and no temporary file is left next to the database.
    assert not vps.log.exists()
    assert not [p for p in (vps.folder / "data").iterdir() if not p.name.startswith("forge-ci.db")]


def test_only_the_last_three_versions_are_kept(vps):
    for n in (1, 2, 3, 10):
        vps.install(f"0.1.{n}")
        vps.ok("snapshot; finished")
        os.utime(vps.snapshots / f"0.1.{n}", (n, n))
    # Setup runs the installer too. It must not push out the version before.
    vps.write("later")
    vps.ok("snapshot; finished")
    assert vps.saved() == ["0.1.10", "0.1.2", "0.1.3"]
    assert vps.rows(vps.snapshots / "0.1.10/forge-ci.db") == ["later"]


def test_trying_a_failed_update_again_keeps_the_good_snapshot(vps):
    vps.install("0.1.6", ["good"])
    vps.ok("snapshot")
    vps.install("0.1.7", ["damaged"])
    vps.ok("snapshot")
    assert vps.saved() == ["0.1.6"]
    assert vps.rows(vps.snapshots / "0.1.6/forge-ci.db") == ["good"]
    vps.ok("finished; snapshot")
    assert vps.saved() == ["0.1.6", "0.1.7"]


@pytest.mark.parametrize("role", ["main", "worker"])
def test_there_is_nothing_to_save_on_a_new_server(vps, role):
    vps.ok("snapshot", role=role)
    assert not vps.snapshots.exists() or not vps.saved()
    if role == "main":
        # The first installation failed. That is no version to return to.
        vps.install("0.1.7")
        vps.ok("snapshot")
        assert not vps.saved()
        assert vps.run("undo").returncode


def test_an_update_stops_before_any_change_when_the_snapshot_fails(vps):
    vps.install("0.1.6")
    done = vps.run("snapshot", free_mb="echo 900")
    assert done.returncode and "Nothing was changed" in done.stderr
    vps.db.write_bytes(b"SQLite format 3\0" + b"x" * 8000)
    done = vps.run("snapshot")
    assert done.returncode and "Nothing was changed" in done.stderr
    assert not vps.saved()
    script = (cli.REMOTE / "install.sh").read_text()
    steps = script.split("\n  install)\n")[1].split(";;")[0].split()
    assert steps.index("snapshot") < steps.index("packages")
    assert steps[-1] == "finished"


def test_going_back_restores_the_program_the_data_and_the_settings(vps):
    vps.install("0.1.6", ["good"])
    (vps.folder / "etc/tunnels/vps-2.conf").write_text("")
    vps.ok("snapshot")
    vps.install("0.1.7", ["migrated"], secret="changed")
    (vps.folder / "etc/tunnels/vps-3.conf").write_text("")
    (vps.folder / "units/forge-ci-new.service").write_text("0.1.7")
    # The stopped API left its second file. SQLite must not apply it to the older database.
    live = sqlite3.connect(vps.db)
    live.execute("INSERT INTO runs VALUES ('last')")
    live.commit()
    out = vps.ok("undo")
    live.close()
    assert "0.1.6" in out
    assert vps.version() == "0.1.6"
    assert vps.rows() == ["good"]
    assert (vps.folder / "opt/install.sh").read_text() == "0.1.6"
    assert (vps.folder / "opt/image/Dockerfile").read_text() == "0.1.6"
    assert (vps.folder / "etc/github.env").read_text() == "first"
    assert (vps.folder / "units/forge-ci-api.service").read_text() == "0.1.6"
    assert (vps.folder / "units/forgeci.slice").read_text() == "0.1.6"
    assert not (vps.folder / "units/forge-ci-new.service").exists()
    # Connections match the workers that the older database knows.
    assert [p.name for p in (vps.folder / "etc/tunnels").iterdir()] == ["vps-2.conf"]
    log = vps.log.read_text()
    assert "disable -q --now forge-ci-tunnel@vps-3.service" in log
    assert "enable -q --now --no-block forge-ci-tunnel@vps-2.service" in log
    # Nothing is lost for good.
    undone = vps.snapshots / "undone"
    assert vps.rows(undone / "forge-ci.db") == ["good", "migrated", "last"]
    assert (undone / "etc/github.env").read_text() == "changed"


@pytest.mark.parametrize("command", ["mv", "cp", "rm", "install"])
def test_going_back_can_be_interrupted(vps, command):
    """Stop it at each use of this command. The same command must then finish the work."""
    vps.install("0.1.6", ["good"])
    vps.ok("snapshot")
    for n in range(1, 30):
        vps.install("0.1.7", ["migrated"], secret="changed")
        vps.ok('echo 0.1.6 >"$SNAPSHOTS/pending"')
        count = vps.folder / f"count-{n}"
        stop = f"echo >>{count}; [ $(wc -l <{count}) != {n} ] || exit 1; "
        done = vps.run("undo", **{command: stop + f'command {command} "$@"'})
        if done.returncode == 0:
            break
        vps.ok("undo")
        assert (vps.version(), vps.rows()) == ("0.1.6", ["good"]), n
        assert (vps.snapshots / "undone/etc/github.env").read_text() == "changed", n
    assert 1 < n < 29


def test_an_update_refuses_a_server_that_is_only_half_restored(vps):
    vps.install("0.1.6", ["good"])
    vps.ok("snapshot")
    vps.install("0.1.7", ["migrated"])
    swap = 'case $1 in */etc.new) return 1 ;; esac; command mv "$@"'
    assert vps.run("undo", mv=swap).returncode
    done = vps.run("snapshot")
    assert done.returncode and "forge update --undo" in done.stderr
    vps.ok("undo")
    vps.ok("snapshot")


def test_a_restored_server_that_does_not_start_is_not_restored_twice(vps):
    vps.install("0.1.6", ["good"])
    vps.ok("snapshot")
    vps.install("0.1.7", ["migrated"])
    assert vps.run("undo", start="exit 1").returncode
    vps.write("since then")
    vps.ok("undo")
    assert vps.rows() == ["good", "since then"]
    assert vps.rows(vps.snapshots / "undone/forge-ci.db") == ["good", "migrated"]
    # Trying the update again instead makes the next undo a new one.
    vps.ok("snapshot; finished")
    vps.install("0.1.7", ["migrated"])
    vps.ok('echo 0.1.6 >"$SNAPSHOTS/pending"')
    assert vps.run("undo", start="exit 1").returncode
    vps.ok("snapshot")
    vps.install("0.1.8", ["again"])
    vps.ok("undo")
    assert vps.version() == "0.1.6"


def test_going_back_after_a_finished_update(vps):
    for n in (5, 6):
        vps.install(f"0.1.{n}", [n])
        vps.ok("snapshot; finished")
        os.utime(vps.snapshots / f"0.1.{n}", (n, n))
    vps.install("0.1.7", [7])
    assert vps.ok("earlier").split() == ["from=0.1.7", "to=0.1.6", "taken=6"]
    vps.ok("undo")
    assert (vps.version(), vps.rows()) == ("0.1.6", [5, 6])
    # Again means one version further, never forward.
    vps.ok("undo")
    assert (vps.version(), vps.rows()) == ("0.1.5", [5])
    assert vps.ok("earlier").split() == ["from=0.1.5", "to="]
    done = vps.run("undo")
    assert done.returncode and "no snapshot" in done.stderr
    assert vps.version() == "0.1.5"


def test_a_failed_change_of_limits_goes_back_to_the_same_version(vps):
    vps.install("0.1.5")
    vps.ok("snapshot; finished")
    vps.install("0.1.6", ["good"])
    vps.ok("snapshot")
    assert "to=0.1.6" in vps.ok("earlier")


def test_going_back_needs_room_before_it_stops_anything(vps):
    vps.install("0.1.6")
    vps.ok("snapshot")
    done = vps.run("undo", free_mb="echo 900")
    assert done.returncode and "Nothing was changed" in done.stderr
    assert not vps.log.exists()


@pytest.mark.parametrize(("pending", "hint"), [("0.1.6", True), ("", False), (None, False)])
def test_a_failed_update_says_how_to_go_back(vps, pending, hint):
    vps.snapshots.mkdir()
    if pending is not None:
        (vps.snapshots / "pending").write_text(pending + "\n")
    done = vps.run(
        f"LOG={vps.folder}/install.log; detach",
        systemctl="case $* in *Result*) echo exit-code ;; *) echo dead ;; esac",
        sleep=":",
        **{"systemd-run": ":"},
    )
    assert done.returncode
    assert ("forge update --undo" in done.stderr) is hint
    assert ("0.1.6" in done.stderr) is hint


def test_removing_everything_removes_the_snapshots_too():
    """They contain credentials."""
    script = (cli.REMOTE / "install.sh").read_text()
    purge = script.split('if [ "${PURGE:-no}" = yes ]')[1].split("else")[0]
    assert "/var/lib/forge-ci-snapshots" in purge
