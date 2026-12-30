import argparse
import base64
import hashlib
import io
import json
import re
import subprocess
import tarfile
import threading
import zipfile
from importlib.metadata import Distribution
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from forge_ci import admin
from forge_ci.github.settings import GitHub
from forge_cli import __main__ as cli
from forge_cli import host
from forge_cli.github import PERMISSIONS, Setup, exchange
from forge_cli.ssh import Disconnected, Failure, Server


@pytest.fixture(autouse=True)
def private_config(monkeypatch, tmp_path):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))


@pytest.mark.parametrize("target", ["-oProxyCommand=id", "a@-host", "host name", "host;id", ""])
def test_target_cannot_become_an_ssh_option(target):
    with pytest.raises(Failure):
        Server(target)


def test_remote_commands_are_quoted_and_password_stays_off_the_command_line(monkeypatch):
    calls = []

    def run(command, input=b"", **_):
        calls.append((command, input))
        return subprocess.CompletedProcess(command, 1 if "sudo -n" in command[-1] else 0, b"", b"")

    monkeypatch.setattr(subprocess, "run", run)
    monkeypatch.setattr("getpass.getpass", lambda _: "hunter2")
    server = Server("me@vps", 2222)
    server.sudo("bash", "/x y/$(id)", data=b"payload")
    command, data = calls[-1]
    assert command[-1] == "sudo -k -S -p '' bash '/x y/$(id)'"
    assert command[command.index("--") + 1] == "me@vps"
    assert data == b"hunter2\npayload"
    assert not any("hunter2" in part for c, _ in calls for part in c)
    server.save()
    assert "hunter2" not in repr(server)
    assert Server.load().port == 2222
    assert "password" not in json.loads(
        cli.Server.__init__.__globals__["config_path"]().read_text()
    )


def test_installer_check_is_read_only_and_understood(monkeypatch, capsys):
    """Run the real script here. The check action must not write anything."""

    def run(self, *command, data=b"", show=False):
        done = subprocess.run(command, input=data, capture_output=True, check=True)
        return done.stdout.decode()

    monkeypatch.setattr(Server, "run", run)
    # Problems depend on this computer. The report must be printed either way.
    try:
        cli.check(Server("me@vps"), ["--memory-mb=1024"])
    except Failure as exc:
        assert "not ready" in str(exc)
    assert "Memory      1.0 GiB, no swap" in capsys.readouterr().out


def test_installer_rejects_injected_sizes():
    script = str(cli.REMOTE / "install.sh")
    for option in ("--memory-mb=1;id", "--cpus=a[$(id)]", "--other=1"):
        done = subprocess.run(["bash", script, "check", option], capture_output=True, check=False)
        assert done.returncode == 1 and b"error:" in done.stderr


def app(owner):
    return dict(
        id=5,
        client_id="Iv1.a",
        client_secret="c" * 40,
        webhook_secret="w" * 40,
        pem="PRIVATE",
        html_url="https://github.com/apps/forge-x",
        owner=owner,
    )


def test_manifest_flow_requires_state_and_keeps_only_needed_secrets():
    setup = Setup("Forge CI x", None, "acme")
    result = []
    thread = threading.Thread(target=lambda: result.append(setup.wait()), daemon=True)
    thread.start()
    with httpx.Client(trust_env=False, timeout=5) as http:
        page = http.get(setup.url).text
        assert 'rel="icon" href="data:image/svg+xml;base64,' in page
        assert "https://github.com/organizations/acme/settings/apps/new?state=" in page
        assert http.get(setup.url, headers={"Host": "evil.test"}).status_code == 400
        assert http.get(setup.url + "created?code=bad&state=wrong").status_code == 403
        assert not result
        assert http.get(f"{setup.url}created?code=good&state={setup.state}").status_code == 200
    thread.join(5)
    setup.server_close()
    assert result == ["good"]

    def github(request):
        if request.url.path == "/app-manifests/good/conversions":
            return httpx.Response(201, json=app({"id": 9, "login": "acme", "type": "Organization"}))
        assert request.url.path == "/users/sam"
        return httpx.Response(200, json={"id": 7, "login": "sam", "type": "User"})

    with httpx.Client(transport=httpx.MockTransport(github)) as http:
        with pytest.raises(Failure, match="--admin"):
            exchange(http, "good", None)
        with pytest.raises(Failure):
            exchange(http, "../users/x", None)
        value = exchange(http, "good", "sam")
    assert value["admin"] == {"id": 7, "login": "sam"} and "owner" not in value
    assert (value["account"], value["account_id"]) == ("acme", 9)


def test_permissions_match_what_the_api_requests():
    from forge_ci.actions.provider import PERMISSIONS as needed

    levels = ["read", "write"]
    for name, level in needed.items():
        assert levels.index(PERMISSIONS[name]) >= levels.index(level)


def test_app_without_a_webhook_secret_is_accepted(tmp_path):
    raw = app(None) | {"admin": {"id": 7, "login": "sam"}, "webhook_secret": None}
    admin.configure(raw, tmp_path)
    cfg = GitHub.model_validate(admin.load(tmp_path))
    assert len(cfg.webhook_secret.get_secret_value()) >= 32


def test_admin_enables_only_private_repositories(monkeypatch, tmp_path):
    raw = app(None) | {"admin": {"id": 7, "login": "sam"}}
    assert admin.configure(raw, tmp_path) == "https://github.com/apps/forge-x/installations/new"
    monkeypatch.setattr(admin, "app_jwt", lambda _: "signed")
    sam = {"id": 7, "login": "sam", "type": "User"}
    repos = [
        dict(id=1, full_name="sam/private", private=True, owner=sam),
        dict(id=2, full_name="sam/public", private=False, owner=sam),
    ]

    def github(request):
        path = request.url.path
        if path == "/app":
            return httpx.Response(200, json={"id": 5, "owner": sam})
        if path == "/app/installations":
            stranger = {"id": 66, "login": "stranger", "type": "Organization"}
            return httpx.Response(
                200,
                json=[
                    {"id": 3, "account": sam},
                    {"id": 4, "account": sam, "suspended_at": "2026-01-01"},
                    # Possible only if someone makes this private app public on GitHub.
                    {"id": 6, "account": stranger},
                ],
            )
        if path == "/app/installations/3/access_tokens":
            return httpx.Response(201, json={"token": "short"})
        assert path == "/installation/repositories"
        return httpx.Response(200, json={"repositories": repos})

    with httpx.Client(transport=httpx.MockTransport(github)) as http:
        found = admin.repositories(http, tmp_path)
        assert [r["private"] for r in found] == [True, False]
        cfg = GitHub.model_validate(admin.load(tmp_path))
        assert [p.name for p in cfg.projects] == ["sam/private"]
        assert cfg.projects[0].members == {7: "administrator"}
        repos.pop(0)
        admin.repositories(http, tmp_path)
    assert admin.load(tmp_path)["projects"] == []
    assert (tmp_path / "github-app.pem").stat().st_mode & 0o077 == 0
    assert (tmp_path / "github.env").stat().st_mode & 0o077 == 0


@pytest.fixture
def static(monkeypatch, tmp_path):
    folder = tmp_path / "package" / "static"
    folder.mkdir(parents=True)
    (folder / "index.html").write_text("<p>dashboard")
    monkeypatch.setattr(host, "files", lambda _: tmp_path / "package")


def options(tmp_path, platform, **changes):
    values = dict(
        platform=platform,
        url="https://ci.example.com",
        vps_url="https://vps.example.com",
        output=tmp_path / "out",
    )
    return argparse.Namespace(**(values | changes))


def test_hosted_dashboards_keep_api_calls_on_one_origin(static, tmp_path, capsys):
    host.generate(options(tmp_path, "cloudflare", output=tmp_path / "cf"))
    config = json.loads((tmp_path / "cf/wrangler.json").read_text())
    assert config["vars"] == {"VPS_URL": "https://vps.example.com"}
    assert config["assets"]["run_worker_first"] == ["/api/*", "/health/*"]
    assert (tmp_path / "cf/public/index.html").is_file()
    host.generate(options(tmp_path, "vercel", output=tmp_path / "v"))
    vercel = json.loads((tmp_path / "v/vercel.json").read_text())
    rewrites = vercel["rewrites"]
    # A shared cache would hand one person's private data to another.
    off = {"key": "x-vercel-enable-rewrite-caching", "value": "0"}
    assert vercel["headers"][0] == {"source": "/api/:path*", "headers": [off]}
    assert "frame-ancestors 'none'" in (tmp_path / "cf/public/_headers").read_text()
    assert rewrites[0]["destination"].startswith("https://vps.example.com/api/")
    assert rewrites[-1]["destination"] == "/index.html"
    assert "https://ci.example.com/api/v1/auth/callback" in capsys.readouterr().out
    with pytest.raises(Failure, match="not empty"):
        host.generate(options(tmp_path, "vercel", output=tmp_path / "v"))


@pytest.mark.parametrize(
    "url", ["http://ci.example.com", "https://ci.example.com/x", "https://a:b@ci.example.com"]
)
def test_hosted_addresses_must_be_plain_https(static, tmp_path, url):
    with pytest.raises(Failure):
        host.generate(options(tmp_path, "vercel", url=url))
    assert not (tmp_path / "out").exists()


def test_login_link_shape_matches_the_api():
    source = re.search(r'fullmatch\(r"(.+?)", link\)', (cli.Path(cli.__file__)).read_text())
    assert source
    link = "/api/v1/auth/local?token=abc_-1"
    assert re.fullmatch(source[1], link)
    assert parse_qs(urlsplit(link).query)["token"] == ["abc_-1"]


def test_firewall_never_matches_other_accounts():
    """A closed socket has no owner, so `skuid !=` would drop other services' packets."""
    script = (cli.REMOTE / "install.sh").read_text()
    assert "meta skuid $RUN_UID jump jobs" in script
    assert "skuid !=" not in script


def test_worker_service_can_reach_docker_and_reports_its_state():
    script = (cli.REMOTE / "install.sh").read_text()
    unit = script.split('forge-ci-worker.service" <<UNIT')[1].split("\nUNIT\n")[0]
    # Both ProtectHome=yes and =tmpfs hide the Docker socket in /run/user.
    assert "\nProtectHome=" not in unit
    assert "\nInaccessiblePaths=-/home -/root -$DATA\n" in unit
    assert "\nType=notify\n" in unit


def test_budget_is_a_top_level_slice_that_the_worker_checks():
    """`a-b.slice` nests in `a.slice`, whose normal priority would hide our low one."""
    script = (cli.REMOTE / "install.sh").read_text()
    slices = set(re.findall(r'[\w-]+\.slice(?="? <<|$)', script, re.M))
    assert slices == {"forgeci.slice"}
    limits = Path(__file__).parents[2] / "worker/src/forge_worker/limits.py"
    assert '"/sys/fs/cgroup/forgeci.slice"' in limits.read_text()


@pytest.mark.parametrize(("answer", "step"), [("no\n", "forge github"), ("yes\n", "forge open")])
def test_connect_names_the_right_next_step(monkeypatch, capsys, answer, step):
    monkeypatch.setattr(cli, "check", lambda *_: {"installed": "yes"})
    monkeypatch.setattr(cli, "bundle", lambda: b"")
    monkeypatch.setattr(cli, "install", lambda *_: None)
    monkeypatch.setattr(Server, "run", lambda *_, **__: "/x\n")
    monkeypatch.setattr(Server, "save", lambda _: None)
    monkeypatch.setattr(Server, "sudo", lambda *_, **__: answer)
    monkeypatch.setattr("sys.argv", ["forge", "connect", "me@vps", "--yes"])
    cli.main()
    assert capsys.readouterr().out.rstrip().endswith(step)


def test_an_upgrade_replaces_the_uploaded_package(monkeypatch, tmp_path):
    """The installer takes every package in this folder, so an old one stops it."""

    class Local(Server):
        def run(self, *command, data=b"", **_):
            return subprocess.run(
                command, input=data, cwd=tmp_path, capture_output=True, check=True
            ).stdout.decode()

        def sudo(self, *command, **_):
            return "yes"

    def packed(version):
        stream = io.BytesIO()
        with tarfile.open(fileobj=stream, mode="w:gz") as tar:
            for name in (f"forge_ci-{version}-py3-none-any.whl", "install.sh"):
                info = tarfile.TarInfo(name)
                info.size = len(version)
                tar.addfile(info, io.BytesIO(version.encode()))
        return stream.getvalue()

    monkeypatch.setattr(cli, "install", lambda *_: None)
    for version in ("0.1.0", "0.1.1", "0.1.1"):
        monkeypatch.setattr(cli, "bundle", lambda version=version: packed(version))
        assert cli.deploy(Local("a@host"), [])
        found = {f.name: f.read_text() for f in (tmp_path / cli.STAGE).iterdir()}
        assert found == {f"forge_ci-{version}-py3-none-any.whl": version, "install.sh": version}


def test_install_reattaches_after_a_lost_connection(monkeypatch, capsys):
    calls = []

    def sudo(self, *command, **_):
        calls.append(command)
        if len(calls) in (2, 3):
            raise Disconnected("gone")
        return ""

    monkeypatch.setattr(Server, "sudo", sudo)
    monkeypatch.setattr(cli.time, "sleep", lambda _: None)
    cli.install(Server("me@vps"), "/x/install.sh", ["--cpus=1"])
    # The first attempt may have started it, so later attempts must only watch.
    assert calls[1:] == [
        ("bash", "/x/install.sh", "detach", "--cpus=1"),
        ("bash", "/x/install.sh", "detach", "--attach"),
        ("bash", "/x/install.sh", "detach", "--attach"),
    ]
    assert "Reconnecting" in capsys.readouterr().out


def test_installer_never_upgrades_a_running_docker():
    script = (cli.REMOTE / "install.sh").read_text()
    pattern = re.search(r"grep -qE '(.+?)' <<<\"\$changes\"", script)[1]
    stopped = [
        "Inst docker-ce [5:29.10.1-1] (5:29.10.2-1 Docker)",
        "Inst containerd.io [2.4.2] (2)",
    ]
    allowed = [
        "Inst docker-ce (5:29.10.2-1 Docker)",
        "Inst docker-ce-rootless-extras (5:29.10.1-1 Docker)",
        "Inst passwd [1:4.13] (1:4.14 Ubuntu)",
    ]
    assert all(re.search(pattern, line) for line in [*stopped, "Remv docker-ce [5:29]"])
    assert not any(re.search(pattern, line) for line in allowed)
    # The check has to run before the real installation.
    assert script.index('<<<"$changes"') < script.index('  apt-get install "${safe[@]}" "${missing')


def test_connecting_organization_preserves_personal_repos(tmp_path, monkeypatch):
    personal = app(None) | {"admin": {"id": 7, "login": "sam"}, "account": "sam"}
    org = personal | {
        "account": "team",
        "id": 8,
        "pem": "ORG",
        "html_url": "https://github.com/apps/team-ci",
    }
    admin.configure(personal, tmp_path)
    monkeypatch.setattr(admin, "app_jwt", lambda cfg: str(cfg.app_id))

    def remote(req):
        number = int(req.headers["authorization"].split()[1])
        owner = {"id": number + 100, "login": "sam" if number == 5 else "team"}
        if req.url.path == "/app":
            return httpx.Response(200, json={"id": number, "owner": owner})
        if req.url.path == "/app/installations":
            return httpx.Response(200, json=[{"id": number * 10, "account": owner}])
        if req.url.path.endswith("/access_tokens"):
            assert req.url.path == f"/app/installations/{number * 10}/access_tokens"
            return httpx.Response(201, json={"token": str(number)})
        name = "sam/api" if number == 5 else "team/web"
        return httpx.Response(
            200, json={"repositories": [dict(id=number, private=True, full_name=name, owner=owner)]}
        )

    with httpx.Client(transport=httpx.MockTransport(remote)) as http:
        admin.repositories(http, tmp_path)
        admin.configure(org, tmp_path)
        assert admin.load(tmp_path)["projects"][0]["name"] == "sam/api"
        assert [r["name"] for r in admin.repositories(http, tmp_path)] == ["sam/api", "team/web"]
    cfg = GitHub.model_validate(admin.load(tmp_path))
    assert cfg.app_id == 5
    assert [cfg.signing_app(p).private_key.read_text() for p in cfg.projects] == ["PRIVATE", "ORG"]
    before = admin.load(tmp_path)
    for invalid in [org, org | {"id": 9, "admin": {"id": 42, "login": "other"}}]:
        with pytest.raises(ValueError):
            admin.configure(invalid, tmp_path)
    assert admin.load(tmp_path) == before


def test_the_runner_disk_really_holds_its_space(tmp_path):
    """Formatting used to hand the reserved blocks straight back to the host."""
    script = str(cli.REMOTE / "install.sh")
    functions = "\n".join(
        subprocess.run(
            ["sed", "-n", f"/^{name}() {{/,/^}}/p", script],
            capture_output=True,
            text=True,
            check=True,
        ).stdout
        for name in ("create_image", "hold_space")
    )
    size = 64 * 1024 * 1024

    def run(action, reserve=0):
        subprocess.run(
            ["bash", "-euc", f"say() {{ :; }}\n{functions}\n{action}"],
            env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "RESERVE": str(reserve)},
            check=True,
        )

    image = tmp_path / "new.img"
    run(f"create_image {image} 64M")
    assert image.stat().st_blocks * 512 >= size

    old = tmp_path / "old.img"
    with old.open("wb") as file:
        file.write(b"kept")
        file.truncate(size)
    run(f"hold_space {old}", reserve=10**12)
    assert old.stat().st_blocks * 512 < size
    run(f"hold_space {old}")
    assert old.stat().st_blocks * 512 >= size
    assert old.stat().st_size == size
    assert old.read_bytes()[:4] == b"kept"


def test_installer_tuning_and_prebaked_runner_dockerfile():
    script = (cli.REMOTE / "install.sh").read_text()
    assert "CPUWeight=10" in script and "IOWeight=10" in script
    assert "Options=loop,nodev,nosuid,noatime,commit=60" in script
    dockerfile = (cli.REMOTE / "Dockerfile").read_text()
    assert "ENV RUNNER_TOOL_CACHE=/opt/hostedtoolcache" in dockerfile
    assert "for major in 22 24;" in dockerfile
    assert "SHASUMS256.txt" in dockerfile and "sha256sum -c --quiet" in dockerfile
    assert "x64.complete" in dockerfile and "UV_SHA256=" in dockerfile
    assert "ffmpeg" in dockerfile and "install -y --no-install-recommends gh" in dockerfile


def test_upgrading_starts_from_the_limits_in_use(tmp_path):
    script = str(cli.REMOTE / "install.sh")
    functions = subprocess.run(
        ["sed", "-n", "/^clamp() {/,/^}/p;/^saved() {/,/^}/p;/^facts() {/,/^}/p", script],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    image = tmp_path / "runner.img"

    def facts(cpus=8, **given):
        shell = f"""set -euo pipefail
nproc() {{ echo {cpus}; }}
{functions}
facts
echo "$CPU $MEMORY $STORE_GB $RESERVE"
"""
        done = subprocess.run(
            ["bash", "-c", shell],
            env={"PATH": "/usr/bin:/bin", "IMAGE": str(image), "ETC": str(tmp_path)}
            | {"UNITS": str(tmp_path)}
            | given,
            capture_output=True,
            text=True,
            check=True,
        )
        return done.stdout.split()

    suggested = facts()
    with image.open("wb") as file:
        file.truncate(23 * 1024**3)
    (tmp_path / "forgeci.slice").write_text("[Slice]\nCPUQuota=300%\nMemoryMax=1100M\n")
    (tmp_path / "worker.env").write_text("FORGE_WORKER_DISK_RESERVE_MB=51200\n")
    assert facts() == ["3", "1100", "23", "51200"] != suggested
    # New answers win, except for the disk, which keeps its first size.
    given = facts(CPU="2", MEMORY="1200", STORE_GB="40", RESERVE="6000")
    assert given == ["2", "1200", "23", "6000"]
    # Every limit that setup accepts is kept: all cores but one, and 70% of memory.
    assert facts(cpus=4)[0] == "3"
    ram = int(re.search(r"MemTotal: +(\d+)", Path("/proc/meminfo").read_text())[1]) // 1024
    most = ram * 70 // 100
    (tmp_path / "forgeci.slice").write_text(f"CPUQuota=700%\nMemoryMax={most}M\n")
    assert facts()[:2] == ["7", str(most)]
    # A VPS that became smaller gets limits that fit it again.
    assert facts(cpus=4)[0] == "2"
    (tmp_path / "forgeci.slice").write_text(f"MemoryMax={most + 1}M\n")
    assert facts()[1] == suggested[1]
    (tmp_path / "forgeci.slice").write_text("MemoryMax=99999999M\n")
    assert facts()[:2] == suggested[:2]


def installed(folder, **changed):
    """A package folder as an installer leaves it."""
    info = "forge_ci-9.8.7.dist-info"
    files = {
        "forge_ci/admin.py": b"code",
        "forge_ci/static/index.html": b"<p>",
        f"{info}/METADATA": b"Metadata-Version: 2.4\nName: forge-ci\nVersion: 9.8.7\n",
        f"{info}/WHEEL": b"Wheel-Version: 1.0\n",
        f"{info}/licenses/LICENSE": b"MIT",
        f"{info}/direct_url.json": b'{"url": "file:///home/someone"}',
        "forge_ci/__pycache__/admin.pyc": b"compiled",
        "other/secret.py": b"not ours",
    }
    lines = ["../../bin/forge,,", f"{info}/RECORD,,"]
    for name, content in files.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(changed.get(path.stem, content))
        digest = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).decode().rstrip("=")
        lines.append(f"{name},sha256={digest},{len(content)}")
    (folder / info / "RECORD").write_text("\n".join(lines))
    return Distribution.at(folder / info)


def test_the_vps_gets_the_installed_files_and_nothing_else(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "distribution", lambda _: installed(tmp_path))
    monkeypatch.setattr(httpx, "get", lambda *_, **__: pytest.fail("downloaded something"))
    name, content = cli.repack()
    assert name == "forge_ci-9.8.7-py3-none-any.whl"
    with zipfile.ZipFile(io.BytesIO(content)) as wheel:
        info = "forge_ci-9.8.7.dist-info"
        assert sorted(wheel.namelist()) == [
            f"{info}/METADATA",
            f"{info}/RECORD",
            f"{info}/WHEEL",
            f"{info}/licenses/LICENSE",
            "forge_ci/admin.py",
            "forge_ci/static/index.html",
        ]
        record = wheel.read(f"{info}/RECORD").decode()
    assert len(record.splitlines()) == 6 and "someone" not in record


def test_changed_files_are_not_sent_to_the_vps(monkeypatch, tmp_path):
    monkeypatch.setattr(cli, "distribution", lambda _: installed(tmp_path, admin=b"edited"))
    with pytest.raises(Failure, match="Reinstall"):
        cli.repack()


def test_installer_stops_worker_before_api_and_avoids_unnecessary_docker_restart():
    script = (cli.REMOTE / "install.sh").read_text()
    assert "TimeoutStopSec=45" in script
    stop_sequence = (
        "systemctl stop forge-ci-worker.service 2>/dev/null || true\n"
        "  systemctl stop forge-ci-api.service"
    )
    assert script.index(stop_sequence) > 0
    assert "if ! as_runner systemctl --user is-active --quiet docker.service ||" in script
