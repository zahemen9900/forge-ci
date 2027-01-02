"""forge: turn a VPS you already pay for into a CI runner."""

import argparse
import base64
import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import signal
import socket
import subprocess
import sys
import tarfile
import time
import webbrowser
import zipfile
from collections import Counter
from collections.abc import Callable
from importlib.metadata import PackageNotFoundError, distribution
from importlib.resources import files
from pathlib import Path
from typing import Any

import httpx

from . import dashboard, host, ui, wizard, workers
from . import update as updates
from .github import Setup, exchange, sign_in
from .ssh import INSTALLED, Disconnected, Failure, Server, Stopped

INSTALL_URL = re.compile(r"https://github[.]com/apps/[A-Za-z0-9_-]+/installations/new")
_OPEN_BROWSER = webbrowser.open
REMOTE = files("forge_cli") / "remote"
STAGE = ".cache/forge-ci-install"
DASHBOARD_PORT = 8421
LISTED = 20
PLAN = """This will
  - install rootless Docker, updating an existing package only if Docker requires it
  - create two system accounts, one disk file and four services
  - block CI jobs from reaching this server's own services and private networks

It will not restart other services or open any port."""


def confirm(question: str, yes: bool) -> None:
    if yes:
        return
    if not sys.stdin.isatty() or input(question + " [y/N] ").strip().lower() not in ("y", "yes"):
        raise Failure("Nothing was changed.")


def browse(url: str) -> None:
    print("Opening your browser. If nothing opens, visit:\n  " + url)
    if webbrowser.open is not _OPEN_BROWSER:
        webbrowser.open(url)
        return
    if not url.startswith(("http://", "https://")):
        return
    try:
        browser = webbrowser.get()
    except webbrowser.Error:
        return
    # GenericBrowser (used for custom $BROWSER paths such as Windows Chrome under WSL)
    # calls Popen.wait(), which blocks `forge open` in the terminal until the browser closes.
    if type(browser) is webbrowser.GenericBrowser:
        args = [arg.replace("%s", url) for arg in browser.args]
        with contextlib.suppress(OSError):
            subprocess.Popen(
                [browser.name, *args],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                start_new_session=os.name != "nt",
            )
        return
    with contextlib.suppress(webbrowser.Error):
        browser.open(url)


def sizes(args: argparse.Namespace) -> list[str]:
    values = {"memory-mb": args.memory_mb, "cpus": args.cpus, "disk-gb": args.disk_gb}
    values["reserve-mb"] = args.reserve_gb * 1024 if args.reserve_gb else None
    return [f"--{key}={value}" for key, value in values.items() if value]


def check(server: Server, options: list[str]) -> dict[str, str]:
    script = (REMOTE / "install.sh").read_bytes()
    output = server.run("bash", "-s", "--", "check", *options, data=script)
    pairs = [line.split("=", 1) for line in output.splitlines() if "=" in line]
    found = {key: value for key, value in pairs if key != "problem"}
    problems = [value for key, value in pairs if key == "problem"]

    def gib(key: str) -> str:
        return f"{int(found[key]) / 1024:.1f} GiB"

    installed = "installed" if found["installed"] == "yes" else "not installed"
    print(f"""
  {server.target}
    System      {found["os"]}, {found["cpus"]} cores
    Memory      {gib("ram_mb")}, {gib("available_mb")} free
    Disk        {gib("disk_free_mb")} free
    Forge CI    {installed}

  CI would be limited to
    Processor   {found["budget_cpus"]} cores, at low priority
    Memory      {gib("budget_memory_mb")}, no swap
    Disk        {found["budget_disk_gb"]} GiB, reserved in one file
    Pauses when less than {gib("disk_reserve_mb")} of disk is free or memory runs low
""")
    if problems:
        raise Failure("This server is not ready:\n" + "\n".join("  - " + p for p in problems))
    return found


def checkout() -> Path | None:
    """The source folder, when the command runs from one."""
    source = Path(__file__).resolve().parents[4]
    found = (source / "pyproject.toml").is_file() and (source / "uv.lock").is_file()
    return source if found else None


def wheel() -> tuple[str, bytes]:
    """Send the code that is running here, so both ends always match."""
    if source := checkout():
        folder = source / "dist"
        subprocess.run(
            ["uv", "build", "-q", "--wheel", "--out-dir", str(folder)], cwd=source, check=True
        )
        path = max(folder.glob("forge_ci-*.whl"), key=lambda p: p.stat().st_mtime)
        return path.name, path.read_bytes()
    return repack()


def repack() -> tuple[str, bytes]:
    """Rebuild the wheel from the installed files, so nothing is downloaded for the VPS."""
    try:
        package = distribution("forge-ci")
    except PackageNotFoundError:
        raise Failure("Forge CI is not installed correctly.") from None
    folder = f"forge_ci-{package.version}.dist-info"
    keep = {"METADATA", "WHEEL", "entry_points.txt", "top_level.txt", "licenses"}
    records = []
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        for file in sorted(package.files or []):
            top, *rest = file.parts
            # Skip what the installer added: the forge command, compiled code and its own notes.
            if top == folder:
                wanted = rest[0] in keep
            else:
                wanted = top.startswith("forge_") and "__pycache__" not in rest
            if not wanted:
                continue
            content = Path(str(package.locate_file(file))).read_bytes()
            digest = base64.urlsafe_b64encode(hashlib.sha256(content).digest()).decode().rstrip("=")
            if not file.hash or (file.hash.mode, file.hash.value) != ("sha256", digest):
                raise Failure("Forge CI has changed files. Reinstall it, then try again.")
            archive.writestr(file.as_posix(), content)
            records.append(f"{file.as_posix()},sha256={digest},{len(content)}")
        if not records:
            raise Failure("Forge CI is not installed correctly.")
        archive.writestr(f"{folder}/RECORD", "\n".join([*records, f"{folder}/RECORD,,", ""]))
    return f"forge_ci-{package.version}-py3-none-any.whl", stream.getvalue()


def require_build() -> None:
    if not (REMOTE / "requirements.txt").is_file():
        raise Failure("This copy of Forge CI is not built yet. Run: make dashboard")


def bundle() -> bytes:
    require_build()
    name, content = wheel()
    items = {name: content}
    for file in ("install.sh", "Dockerfile", "requirements.txt"):
        items[file] = (REMOTE / file).read_bytes()
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w:gz") as tar:
        for key, value in items.items():
            info = tarfile.TarInfo(key)
            info.size = len(value)
            info.mode = 0o644
            tar.addfile(info, io.BytesIO(value))
    return stream.getvalue()


def install(server: Server, script: str, options: list[str]) -> None:
    """Follow the installer. It runs as a service, so a lost connection cannot stop it."""
    server.unlock()
    if not ui.live():
        follow(server, script, options, None)
        return
    print()
    try:
        with ui.Progress() as progress:
            follow(server, script, options, progress.line)
    except KeyboardInterrupt:
        again = "forge update --undo" if "--undo" in options else "forge setup"
        raise Stopped(f"Stopped watching. The VPS keeps working. Run: {again}") from None


def follow(
    server: Server, script: str, options: list[str], each: Callable[[str], None] | None
) -> None:
    for _ in range(20):
        try:
            server.sudo("bash", script, "detach", *options, show=not each, each=each)
            return
        except Disconnected:
            lost = "Connection lost. The VPS keeps installing. Reconnecting…"
            if each:
                each("==> " + lost)
            else:
                print("\n" + lost, flush=True)
            time.sleep(15)
            options = ["--attach"]
    raise Failure("The VPS stopped answering. Run forge connect again when it is back.")


def connect(args: argparse.Namespace) -> None:
    server = Server(args.target, args.port, args.identity)
    options = sizes(args)
    found = check(server, options)
    if args.command == "check":
        print("This server is ready. Nothing was changed.")
        return
    print(PLAN + "\n")
    again = found["installed"] == "yes"
    if again:
        print("Forge CI is already installed. A job that is running now will be stopped.\n")
    confirm("Reinstall Forge CI?" if again else "Install Forge CI?", args.yes)
    if deploy(server, options):
        print("\nYour VPS is ready and still connected to GitHub.\n  forge open")
    else:
        print("\nYour VPS is ready. Next, connect GitHub:\n  forge github")


def send(server: Server, options: list[str]) -> None:
    """Copy this version to a VPS and install it."""
    package = bundle()
    # The installer takes every package in this folder, so remove the one from the last version.
    unpack = (
        f"umask 077 && mkdir -p {STAGE} && rm -f -- {STAGE}/forge_ci-*.whl"
        f" && tar -xzf - -C {STAGE} && cd {STAGE} && pwd"
    )
    folder = server.run("sh", "-c", unpack, data=package).strip()
    install(server, folder + "/install.sh", options)


def deploy(server: Server, options: list[str]) -> bool:
    """Install and remember the server. Return whether GitHub is already connected."""
    send(server, options)
    server.save()
    if workers.load(server):
        print("\nYour extra workers still run their old version. Update them: forge update")
    probe = "test -e /etc/forge-ci/github.env && echo yes || echo no"
    return server.sudo("sh", "-c", probe).strip() == "yes"


def setup(args: argparse.Namespace) -> None:
    if not sys.stdin.isatty():
        raise Failure(
            "Setup asks questions, so it needs a terminal. In a script, use forge connect."
        )
    require_build()
    ui.banner()
    saved = None
    with contextlib.suppress(Failure):
        saved = Server.load()
    server = wizard.server(saved)
    found, options = wizard.limits(lambda sizes: check(server, sizes))
    ui.title("Install")
    ui.note(PLAN)
    if found["installed"] == "yes":
        ui.note("\nForge CI is already installed here. A job that is running now will be stopped.")
    print()
    if not ui.yes("Start?"):
        raise Failure("  Nothing was changed.")
    connected = deploy(server, options)
    ui.good("Your VPS is ready")
    ui.title("GitHub")
    if not connected:
        ui.note(
            "Pick your personal account or an organization on GitHub's own page. Add more any time."
        )
        if not ui.yes("Connect GitHub now?"):
            ui.note("Run this when you are ready: forge github")
            return
    else:
        connections(server)
    if not connected or ui.yes("Connect another account or change repositories?", default=False):
        github(argparse.Namespace(name=None, organization=None, admin=None, public_url=None))
    ui.title("Dashboard")
    if ui.yes("Open it now?"):
        tunnel(argparse.Namespace(local_port=None, no_browser=False))
    else:
        ui.note("Open it any time: forge open")


def connections(server: Server) -> None:
    """Show which GitHub accounts can run jobs. A problem here must not stop setup."""
    try:
        apps = json.loads(server.sudo("bash", INSTALLED, "admin", "accounts"))["apps"]
    except (Failure, json.JSONDecodeError):
        ui.note("Could not read the connected accounts.")
        return
    # One app can serve several approved accounts. Any other app serves the account that owns it.
    names = [name for app in apps for name in app.get("approved", [app["account"]]) if name]
    if not names:
        ui.note("No account is approved yet.")
        return
    ui.note("Connected accounts")
    for name in dict.fromkeys(names):
        ui.good(name)
    print()


def home(args: argparse.Namespace) -> None:
    """Plain `forge`: set up the first time, then show where things are."""
    try:
        server = Server.load()
    except Failure:
        setup(args)
        return
    ui.banner()
    ui.good(f"Connected to {server.target}\n")
    for command, text in (
        ("forge open", "Open the dashboard. It keeps running in the background"),
        ("forge close", "Stop the dashboard on this computer"),
        ("forge status", "Show services and recent messages"),
        ("forge github", "Connect an account or change repositories"),
        ("forge repos", "Refresh the enabled repositories"),
        ("forge workers", "Add another VPS, so jobs run in parallel"),
        ("forge update", "Update this computer and your servers"),
        ("forge setup", "Change the limits or use another VPS"),
        ("forge --help", "Everything else"),
    ):
        print(f"  {ui.paint(command.ljust(14), ui.ACCENT)}  {text}")


def refresh(server: Server) -> list[dict[str, object]]:
    found: list[dict[str, object]] = json.loads(
        server.sudo("bash", INSTALLED, "admin", "repositories")
    )
    return found


def show(found: list[dict[str, object]], everything: bool = False) -> bool:
    enabled = [r for r in found if r["private"]]
    if everything or len(found) <= LISTED:
        for repo in found:
            print(f"  {repo['name']}" + ("" if repo["private"] else "  skipped, public repository"))
    else:
        for account, total in Counter(owner(r) for r in found).items():
            ready = sum(owner(r) == account for r in enabled)
            public = f", {total - ready} public skipped" if total > ready else ""
            print(f"  {account}  {ready} private{public}")
        print("\nSee every name: forge repos --all")
    if enabled:
        print("""
Run a job on your VPS by changing one line in its workflow:
  runs-on: [self-hosted, forge]

Then open the dashboard:
  forge open""")
    return bool(enabled)


def owner(repo: dict[str, object]) -> str:
    return str(repo["name"]).partition("/")[0]


def github(args: argparse.Namespace) -> None:
    server = Server.load()
    public = host.origin(args.public_url) if args.public_url else None
    try:
        saved = json.loads(server.sudo("bash", INSTALLED, "admin", "accounts"))
    except (Failure, json.JSONDecodeError) as exc:
        raise Failure(
            "Could not read GitHub connections. Check SSH, then run: forge update"
        ) from exc
    # An older VPS would use every installation of an app that anyone can install.
    if not saved.get("approvals"):
        raise Failure("Forge CI on your VPS is older than this command. Run: forge update")
    if saved["apps"] and public:
        raise Failure("Use forge public-url to change the dashboard address for your existing app.")
    if sys.stdin.isatty() and not (args.organization or args.admin):
        pick(server, saved, args.name, public)
    else:
        private_app(server, saved, args, public)


def create(
    server: Server,
    setup: Setup,
    admin: str | None,
    public: str | None,
    org: str | None = None,
    shared: bool = False,
) -> dict[str, Any]:
    """Create an app in the browser and hand its key to the VPS."""
    try:
        browse(setup.url)
        code = setup.wait()
    finally:
        setup.server_close()
    with httpx.Client(timeout=30, headers={"Accept": "application/vnd.github+json"}) as http:
        app = exchange(http, code, admin)
    if org and app["account"].lower() != org.lower():
        raise Failure("GitHub returned a different organization. Nothing was changed.")
    if shared:
        app["shared"] = True
    data = json.dumps(app).encode()
    app["url"] = server.sudo("bash", INSTALLED, "admin", "add-github", data=data).strip()
    if public:
        server.sudo("bash", INSTALLED, "admin", "public-url", public)
    return app


def install_page(link: str) -> None:
    if not INSTALL_URL.fullmatch(link):
        raise Failure("The VPS returned an unexpected installation link.")
    browse(link)


def pick(server: Server, saved: dict[str, Any], name: str | None, public: str | None) -> None:
    """Let GitHub list the accounts, so nobody types a name."""
    ui.title("GitHub")
    own = [a for a in saved["apps"] if "approved" not in a]
    change = wizard.separate([a["account"] for a in own])
    if change is not None:
        install_page(own[change]["url"])
        input("  Press Enter after saving your choice on GitHub. ")
        summary(refresh(server))
        return
    app = next((a for a in saved["apps"] if "approved" in a), None)
    if not app:
        ui.note("First, create the app that Forge uses for all your accounts. You do this once.")
        setup = Setup(name or "Forge CI " + host.suffix(), public, None, shared=True)
        app = create(server, setup, None, public, shared=True)
    owner = saved.get("owner") or app["admin"]["login"]
    while True:
        ui.note("Pick an account on GitHub, then select the private repositories to share.")
        install_page(app["url"])
        input("  Press Enter after installing or saving on GitHub. ")
        summary(approve(server, app["client_id"], owner))
        if not ui.yes("Connect another account?", default=False):
            return


def approve(server: Server, client_id: str, owner: str) -> list[dict[str, object]]:
    ui.note("GitHub now confirms that it is you, because other people can install this app too.")
    login = sign_in(client_id, owner)
    try:
        browse(login.url)
        proof = json.dumps(login.proof()).encode()
    finally:
        login.server_close()
    found = json.loads(server.sudo("bash", INSTALLED, "admin", "installations", data=proof))
    chosen = wizard.approve(found)
    if not chosen:
        return refresh(server)
    data = json.dumps(chosen).encode()
    result: list[dict[str, object]] = json.loads(
        server.sudo("bash", INSTALLED, "admin", "approve", data=data)
    )
    return result


def summary(found: list[dict[str, object]]) -> None:
    if not show(found):
        print("No private repositories selected yet. After approval, run forge repos.")


def private_app(
    server: Server, saved: dict[str, Any], args: argparse.Namespace, public: str | None
) -> None:
    """For scripts: one private app for one named owner."""
    interactive = sys.stdin.isatty()
    org = wizard.account(args.organization) if args.organization else None
    admin = saved.get("owner") or args.admin
    ui.title("GitHub · " + (org or "Personal account"))
    existing = {
        name.lower(): a["url"]
        for a in saved["apps"]
        for name in a.get("approved", [a["account"]])
        if name
    }
    link = existing.get((org or admin or "").lower())
    if not link:
        if org and not admin:
            if not interactive:
                raise Failure("Use --admin with your personal GitHub username.")
            admin = ui.ask("Your own GitHub username, to manage Forge", wizard.account)
        setup = Setup(args.name or "Forge CI " + host.suffix(), public, org)
        app = create(server, setup, admin if org else args.admin, public, org)
        link = app["url"]
    ui.note("Select the private repositories this account should share with Forge.")
    install_page(link)
    if not interactive:
        print("Then run: forge repos")
        return
    input("Press Enter after selecting repositories on GitHub. ")
    summary(refresh(server))


def repos(args: argparse.Namespace) -> None:
    if not show(refresh(Server.load()), args.all):
        print("No private repositories are enabled across your GitHub installations.")


def free_port(wanted: int | None) -> int:
    """Return a free local port, so a sign-in link never reaches another program."""
    for port in (DASHBOARD_PORT, 0) if wanted is None else (wanted,):
        with socket.socket() as probe:
            # As ssh does. A port that was just closed can be used again.
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            with contextlib.suppress(OSError):
                probe.bind(("127.0.0.1", port))
                return int(probe.getsockname()[1])
    raise Failure(f"Port {wanted} is already in use on this computer. Try: forge open")


def tunnel(args: argparse.Namespace) -> None:
    """Open the dashboard and return. The connection stays in the background."""
    server = Server.load()
    port = dashboard.running(server)
    if port is None or args.local_port not in (None, port):
        dashboard.stop()
        port = free_port(args.local_port)
    link = server.sudo("bash", INSTALLED, "admin", "login-link").strip()
    if not re.fullmatch(r"/api/v1/auth/local\?token=[A-Za-z0-9_-]+", link):
        raise Failure("The VPS returned an unexpected sign-in link.")
    # Making the link takes a while, so a connection that worked before can be gone by now.
    if dashboard.running(server) != port:
        dashboard.stop()
        port = free_port(args.local_port)
        dashboard.start(server, port)
        if not dashboard.answers(port, wait=30):
            dashboard.stop()
            raise Failure("The dashboard did not answer. Run: forge status")
    address = f"http://127.0.0.1:{port}{link}"
    if args.no_browser:
        print(address)
    else:
        browse(address)
    print("The dashboard keeps running, so you can close this terminal. Stop it: forge close")


def close(args: argparse.Namespace) -> None:
    if dashboard.stop():
        print("The dashboard is closed on this computer. CI keeps running.")
    else:
        print("The dashboard is not open on this computer.")


def status(args: argparse.Namespace) -> None:
    Server.load().sudo("bash", INSTALLED, "admin", "status", show=True)


def public_url(args: argparse.Namespace) -> None:
    address = host.origin(args.url)
    Server.load().sudo("bash", INSTALLED, "admin", "public-url", address)
    print(f"GitHub sign-in is now available at {address}")


def extra_workers(args: argparse.Namespace) -> None:
    found = workers.listed(Server.load())
    rows = [(workers.MAIN, "main VPS")]
    for w in found:
        state = "online" if w["online"] else "offline" if w["last_seen"] else "not connected yet"
        rows.append((w["id"], state if w["mode"] == "active" else f"{state}, {w['mode']}"))
    for name, state in rows:
        print(f"  {ui.paint(name.ljust(16), ui.ACCENT)}  {state}")
    print("\nEach one runs one job at a time.")
    print("  forge workers add" + ("\n  forge workers remove NAME" if found else ""))


def add_worker(args: argparse.Namespace) -> None:
    require_build()
    main = Server.load()
    chosen = (
        workers.plain(wizard.login(args.target), args.port, args.identity) if args.target else None
    )
    where = workers.place(args.address) if args.address else None
    name = workers.name(args.name) if args.name else None
    asking = sys.stdin.isatty() and not args.yes
    if not asking and not (chosen and name and args.yes):
        raise Failure("In a script, use: forge workers add me@my-vps --name NAME --yes")
    known = {w["id"] for w in workers.listed(main)}
    options = sizes(args)

    def fits(values: list[str]) -> dict[str, str]:
        return check(server, [*values, workers.ROLE])

    if asking:
        server = wizard.reach(chosen) if chosen else wizard.server()
        if options:
            fits(options)
        else:
            _, options = wizard.limits(fits)
        name = name or ui.ask("Name for this worker", workers.name, workers.suggest(known))
    else:
        assert chosen  # nosec B101
        server = chosen
        fits(options)
    assert name  # nosec B101
    ui.title("Install")
    ui.note(PLAN)
    ui.note(
        f"\nYour main VPS, {main.target}, then keeps an SSH connection to this one.\n"
        "Its key cannot open a shell there."
    )
    if name in known:
        ui.note(
            f"\n{name} already exists. This replaces it, and a job it runs now will be stopped."
        )
    print()
    confirm(f"Add {server.target} as {name}?", args.yes)
    main.unlock()
    server.unlock()
    ui.note("Connecting the two servers…")
    workers.link(main, server, name, where or workers.address(server))
    # From here on, running this again or removing the worker needs the login.
    workers.remember(main, name, server)
    ui.good("Your main VPS can reach it")
    send(server, [*options, workers.ROLE])
    if not workers.online(main, name):
        raise Failure(f"{name} is installed but does not answer yet. Check it with: forge workers")
    ui.good(f"{name} is online and takes jobs from every enabled repository")


def upgrade_workers(args: argparse.Namespace) -> None:
    require_build()
    main = Server.load()
    saved = workers.load(main)
    names = [args.name] if args.name else [w["id"] for w in workers.listed(main)]
    if not names:
        print("There are no extra workers.")
        return
    if missing := [n for n in names if n not in saved]:
        raise Failure(f"This computer has no login for {', '.join(missing)}. Add it again here.")
    confirm(f"Upgrade {', '.join(names)}? Jobs that are running there will be stopped.", args.yes)
    for name in names:
        ui.title(name)
        send(saved[name], [workers.ROLE])
        ui.good(f"{name} is up to date")


def update(args: argparse.Namespace) -> None:
    """Update this computer, then the main VPS, then the extra workers."""
    if args.undo:
        undo(args)
        return
    folder = checkout()
    if not args.servers_only:
        ui.title("This computer")
        if folder:
            ui.note(f"This command runs from {folder}, so update that folder yourself.")
        elif updates.computer():
            # This process still holds the old code. Every later version must accept these words.
            words = ["update", "--servers-only", *(["--yes"] if args.yes else [])]
            # -P keeps Python files in the current folder out of it.
            os.execv(sys.executable, [sys.executable, "-P", "-m", "forge_cli", *words])  # nosec B606
    try:
        main = Server.load()
    except Failure as exc:
        ui.note(str(exc))
        return
    require_build()
    old, failed = outdated(main, always=folder is not None)
    if old:
        names = ", ".join(name for name, _ in old)
        question = f"Update {names}? Jobs that are running there will be stopped."
        if not args.yes and not (sys.stdin.isatty() and ui.yes(question)):
            raise Failure("  Your servers keep their version. Continue any time: forge update")
    for name, server in old:
        ui.title(name)
        try:
            renew(name, server, [] if server is main else [workers.ROLE])
        except Failure as exc:
            # Workers must not get ahead of the main VPS. Otherwise one does not hold up the next.
            if server is main or isinstance(exc, Stopped):
                raise
            ui.bad(str(exc))
            failed.append(name)
    saved = workers.load(main)
    for name in (w["id"] for w in workers.listed(main) if w["id"] not in saved):
        ui.bad(f"{name}: this computer has no login for it. Add it again: forge workers add")
        failed.append(name)
    if failed:
        raise Failure(f"  Not updated: {', '.join(failed)}")


def undo(args: argparse.Namespace) -> None:
    """Return the main VPS to the version and data from before its last update."""
    main = Server.load()
    require_build()
    # The script on the VPS can be the older one, which has no snapshots yet.
    script = (REMOTE / "install.sh").read_bytes()
    answer = main.sudo("bash", "-s", "--", "earlier", data=script)
    found = dict(line.split("=", 1) for line in answer.splitlines() if "=" in line)
    old = found.get("to")
    if not old:
        raise Failure(f"There is no snapshot of an earlier version on {main.target}.")
    for name, server in workers.load(main).items():
        try:
            runs, _ = updates.installed(server, False)
        except Disconnected:
            ui.note(f"Could not reach {name}, so its version is unknown.")
            continue
        if updates.newer(runs, old):
            raise Failure(
                f"{name} already runs {runs}, and a main VPS with {old} may refuse it. "
                f"Remove it first, then add it again later: forge workers remove {name}"
            )
    taken = time.strftime("%d %b %Y, %H:%M", time.localtime(int(found["taken"])))
    ui.title(f"{main.target} (main)")
    print(f"  {found['from'] or 'unfinished'} {ui.glyph('→', '->')} {old}, as it was on {taken}")
    ui.note(
        "Runs and settings from after that are no longer shown. A copy stays on the VPS.\n"
        "A job that is running now will be stopped."
    )
    confirm(f"Go back to {old}?", args.yes)
    send(main, ["--undo"])
    runs, _ = updates.installed(main, True)
    if runs != old:
        raise Failure(f"{main.target} still runs {runs or 'nothing'}. Run: forge update --undo")
    ui.good(f"{main.target} runs {old} again")
    ui.note("This computer keeps its version. To try the update again: forge update")


def renew(name: str, server: Server, options: list[str]) -> None:
    # Without sizes, the installer keeps the limits in use.
    send(server, options)
    # If an older installation was still running, the VPS finished that one instead.
    found, _ = updates.installed(server, workers.ROLE not in options)
    if found != updates.version():
        raise Failure(f"{name} still runs {found or 'nothing'}. Run this again: forge update")
    ui.good(f"{name} runs {found}")


def outdated(main: Server, always: bool) -> tuple[list[tuple[str, Server]], list[str]]:
    """Show what every server runs. Return those to update, and those that cannot be.

    The main VPS comes first, because it accepts older workers but not newer ones.
    """
    ui.title("Your servers")
    new = updates.version()
    old = []
    failed = []
    fleet = [(f"{main.target} (main)", main)]
    fleet += [(f"{s.target} ({name})", s) for name, s in workers.load(main).items()]
    for name, server in fleet:
        try:
            found, running = updates.installed(server, server is main)
        except Disconnected:
            if server is main:
                raise
            ui.bad(f"{name}: could not connect")
            failed.append(name)
            continue
        if not found:
            if server is main:
                raise Failure(f"Forge CI is not installed on {name}. Run: forge setup")
            ui.bad(f"{name}: Forge CI is not installed there. Add it again: forge workers add")
            failed.append(name)
        elif updates.newer(found, new):
            raise Failure(
                f"{name} runs {found}, which is newer than this command, {new}. "
                "Update this computer first: forge update"
            )
        elif found == new and running and not always:
            ui.good(f"{name} is up to date, {new}")
        else:
            state = "" if running else ", not running"
            print(f"  {ui.glyph('•', '-')} {name}  {found}{state} {ui.glyph('→', '->')} {new}")
            old.append((name, server))
    return old, failed


def remove_worker(args: argparse.Namespace) -> None:
    main = Server.load()
    server = workers.load(main).get(args.name)
    known = args.name in {w["id"] for w in workers.listed(main)}
    if not known and not server:
        raise Failure(f"There is no extra worker called {args.name}.")
    confirm(f"Remove {args.name}? A job that it runs now will be stopped.", args.yes)
    if known:
        # First, so that it cannot take another job.
        main.sudo("bash", INSTALLED, "admin", "worker-remove", args.name)
        ui.good("It gets no more jobs")
    if not server:
        ui.note("This computer has no login for it, so Forge CI is still installed there.")
        return
    script = (REMOTE / "install.sh").read_bytes()
    try:
        server.sudo("bash", "-s", "--", "uninstall", "--purge", workers.ROLE, data=script)
        server.run("rm", "-rf", "--", STAGE)
    except Disconnected:
        ui.note(f"Could not reach {server.target}, so Forge CI is still installed there.")
        ui.note(f"If it still exists, run this again later: forge workers remove {args.name}")
        return
    workers.forget(main, args.name)
    ui.good(f"Forge CI is removed from {server.target}")


def uninstall(args: argparse.Namespace) -> None:
    server = Server.load()
    print(f"This removes Forge CI, its caches and its runner disk from {server.target}.")
    if args.purge:
        print("It also deletes run history and GitHub credentials.")
    confirm("Remove it?", args.yes)
    dashboard.stop()
    # Copy first because the script removes its own folder.
    script = (REMOTE / "install.sh").read_bytes()
    extra = ["--purge"] if args.purge else []
    server.sudo("bash", "-s", "--", "uninstall", *extra, data=script, show=True)
    server.run("rm", "-rf", "--", STAGE)


def login_options(p: argparse.ArgumentParser) -> None:
    p.add_argument("--port", type=int, help="SSH port")
    p.add_argument("--identity", help="SSH private key file")
    p.add_argument("--memory-mb", type=int, help="memory budget for CI")
    p.add_argument("--cpus", type=int, help="processor budget for CI")
    p.add_argument("--disk-gb", type=int, help="disk reserved for CI")
    p.add_argument("--reserve-gb", type=int, help="disk that must stay free")
    p.add_argument("--yes", action="store_true", help="do not ask for confirmation")


def main() -> None:
    # Exit normally when stopped, so that unfinished work is cleaned up.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    # Keep our messages in order with the output that ssh writes directly.
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(line_buffering=True)
    parser = argparse.ArgumentParser(prog="forge", description=__doc__)
    parser.set_defaults(run=home)
    commands = parser.add_subparsers(dest="command")
    p = commands.add_parser("setup", help="Set up a VPS step by step")
    p.set_defaults(run=setup)
    for name, text in (
        ("check", "Check a VPS without changing it"),
        ("connect", "Set up a VPS without questions, for scripts"),
    ):
        p = commands.add_parser(name, help=text)
        p.add_argument("target", help="user@host or an SSH host alias")
        login_options(p)
        p.set_defaults(run=connect)
    p = commands.add_parser("update", help="Update this computer and all your servers")
    p.add_argument("--servers-only", action="store_true", help="keep the version on this computer")
    p.add_argument(
        "--undo",
        action="store_true",
        help="return the main VPS to the version and data from before its last update",
    )
    p.add_argument("--yes", action="store_true", help="do not ask for confirmation")
    p.set_defaults(run=update)
    p = commands.add_parser("workers", help="Show, add or remove extra VPSes that run jobs")
    p.set_defaults(run=extra_workers)
    actions = p.add_subparsers(dest="action")
    p = actions.add_parser("add", help="Add a VPS, so more jobs run at the same time")
    p.add_argument("target", nargs="?", help="user@host or an SSH host alias")
    p.add_argument("--name", help="name in the dashboard, such as vps-2")
    p.add_argument("--address", help="host[:port] the main VPS uses, if yours does not work there")
    login_options(p)
    p.set_defaults(run=add_worker)
    p = actions.add_parser("upgrade", help="Bring extra workers to the version of this command")
    p.add_argument("name", nargs="?")
    p.add_argument("--yes", action="store_true")
    p.set_defaults(run=upgrade_workers)
    p = actions.add_parser("remove", help="Remove an extra worker and uninstall it")
    p.add_argument("name")
    p.add_argument("--yes", action="store_true")
    p.set_defaults(run=remove_worker)
    p = commands.add_parser("github", help="Pick GitHub accounts and choose repositories")
    p.add_argument("--name", help="name of your GitHub app")
    p.add_argument("--organization", help="for scripts: a private app for one organization")
    p.add_argument("--admin", help="GitHub login that manages Forge CI")
    p.add_argument("--public-url", help="address of a hosted dashboard, if you have one")
    p.set_defaults(run=github)
    p = commands.add_parser("repos", help="Refresh the enabled repositories")
    p.add_argument("--all", action="store_true", help="show every name, however many there are")
    p.set_defaults(run=repos)
    p = commands.add_parser("open", help="Open the dashboard and keep it in the background")
    p.add_argument("--local-port", type=int, help=f"default {DASHBOARD_PORT}, or any free port")
    p.add_argument("--no-browser", action="store_true", help="only print the sign-in link")
    p.set_defaults(run=tunnel)
    p = commands.add_parser("close", help="Stop the dashboard on this computer. CI keeps running")
    p.set_defaults(run=close)
    p = commands.add_parser("status", help="Show services and recent messages")
    p.set_defaults(run=status)
    p = commands.add_parser("host", help="Prepare a dashboard for Cloudflare or Vercel")
    p.add_argument("platform", choices=["cloudflare", "vercel"])
    p.add_argument("--url", required=True, help="address people will open")
    p.add_argument("--vps-url", required=True, help="HTTPS address that reaches the VPS")
    p.add_argument("--output", type=Path, default=Path("forge-dashboard"))
    p.set_defaults(run=host.generate)
    p = commands.add_parser("public-url", help="Allow GitHub sign-in at a hosted address")
    p.add_argument("url")
    p.set_defaults(run=public_url)
    p = commands.add_parser("uninstall", help="Remove Forge CI from the VPS")
    p.add_argument("--purge", action="store_true", help="also delete history and credentials")
    p.add_argument("--yes", action="store_true")
    p.set_defaults(run=uninstall)
    args = parser.parse_args()
    if not shutil.which("ssh"):
        sys.exit("forge needs the ssh command.")
    try:
        args.run(args)
    except Failure as exc:
        sys.exit(f"{exc}")
    except httpx.HTTPError as exc:
        sys.exit(f"Could not reach GitHub: {type(exc).__name__}")
    except (KeyboardInterrupt, EOFError):
        sys.exit("\nStopped.")


if __name__ == "__main__":
    main()
