"""Owner commands on the host. Run as root through SSH, never over HTTP."""

import argparse
import json
import os
import secrets
import shutil
import sys
from pathlib import Path
from typing import Any

import httpx

from .actions import remote
from .config import Settings
from .database.engine import create_db_engine
from .github.auth import login_link
from .github.inbox import label, positive
from .github.provider import API, app_jwt, checked
from .github.settings import Approval, GitHub, SigningApp

ETC = Path("/etc/forge-ci")


class Refused(ValueError):
    """A message for the owner. It never contains a credential."""


def write(path: Path, value: str) -> None:
    """Replace atomically. Only root can write and only the API account can read."""
    temporary = path.with_name(path.name + ".new")
    temporary.unlink(missing_ok=True)
    fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as stream:
        stream.write(value)
    if os.geteuid() == 0:
        shutil.chown(temporary, "root", "forge-ci")
        temporary.chmod(0o640)
    temporary.replace(path)


def save(cfg: dict[str, Any], etc: Path) -> None:
    value = json.dumps(cfg, separators=(",", ":"))
    if "'" in value or "\n" in value:
        raise ValueError("unsafe configuration value")
    write(etc / "github.env", f"FORGE_CI_GITHUB='{value}'\n")


def load(etc: Path) -> dict[str, Any]:
    line = (etc / "github.env").read_text().strip()
    data = json.loads(line.removeprefix("FORGE_CI_GITHUB='").removesuffix("'"))
    if not isinstance(data, dict):
        raise ValueError
    return data


def configure(raw: dict[str, Any], etc: Path) -> str:
    """Keep the primary login identity when attaching more Apps."""
    number = positive(raw["id"])
    uid = positive(raw["admin"]["id"])
    url = label(raw["html_url"]) + "/installations/new"
    extra = (etc / "github.env").exists()
    key = etc / (f"github-app-{number}.pem" if extra else "github-app.pem")
    app: dict[str, Any] = dict(
        app_id=number, private_key=str(key), account=raw.get("account"), install_url=url
    )
    # An older command does not send the number.
    if raw.get("account_id") is not None:
        app["account_id"] = positive(raw["account_id"])
    credentials = dict(client_id=label(raw["client_id"]), client_secret=label(raw["client_secret"]))
    if raw.get("shared"):
        app |= credentials | {"approved": []}
    if extra:
        cfg = load(etc)
        primary = GitHub.model_validate(cfg)
        if uid != primary.owner:
            raise Refused(
                f"{primary.owner_login} manages Forge CI. Sign in to GitHub as that account and "
                "run forge github again. You can delete the app you just created on GitHub."
            )
        if raw.get("shared"):
            if any(a.approved is not None for a in primary.apps):
                raise Refused("Forge CI already has an app for all your accounts.")
        elif connected(primary, app.get("account_id"), app["account"]):
            raise Refused(
                "This account is already connected. You can delete the app you just created on "
                "GitHub. If the account has a new name, run: forge repos"
            )
        cfg.setdefault("additional_apps", []).append(app)
    else:
        cfg = dict(
            **(app | credentials),
            webhook_secret=label(raw["webhook_secret"] or secrets.token_urlsafe(48)),
            owner=uid,
            owner_login=label(raw["admin"]["login"]),
            projects=[],
        )
    GitHub.model_validate(cfg)
    write(key, str(raw["pem"]))
    save(cfg, etc)
    return url


def connected(cfg: GitHub, number: int | None, name: str | None) -> bool:
    """Numbers decide. Names can change, so they count only where a number is missing."""
    saved: list[tuple[int | None, str | None]] = []
    for app in cfg.apps:
        if app.approved is not None:
            saved += [(a.account, a.login) for a in app.approved]
        else:
            enabled = (p.account for p in cfg.projects if cfg.signing_app(p) is app)
            saved.append((app.account_id or next(enabled, None), app.account))
    wanted = (name or "").lower()
    return any(
        known == number if known and number else wanted != "" and (login or "").lower() == wanted
        for known, login in saved
    )


def bearer(value: str) -> dict[str, str]:
    return {"Authorization": "Bearer " + value}


def about(http: httpx.Client, app: SigningApp) -> dict[str, Any]:
    info: dict[str, Any] = checked(http.get(API + "/app", headers=bearer(app_jwt(app))))
    if positive(info["id"]) != app.app_id:
        raise ValueError("GitHub App identity mismatch")
    return info


def accounts(etc: Path) -> dict[str, Any]:
    # The marker tells the command that this version keeps an approval list.
    result: dict[str, Any] = {"approvals": True, "apps": []}
    if not (etc / "github.env").exists():
        return result
    cfg = GitHub.model_validate(load(etc))
    # Older installations never recorded the original App owner or URL.
    if not cfg.account or not cfg.install_url:
        with httpx.Client(timeout=15, trust_env=False) as http:
            info = about(http, cfg)
        cfg.account = label(info["owner"]["login"])
        cfg.install_url = label(info["html_url"]) + "/installations/new"
    for a in cfg.apps:
        app: dict[str, Any] = dict(account=a.account, url=a.install_url)
        if a.approved is not None:
            app |= dict(client_id=a.client_id, approved=[v.login for v in a.approved])
        result["apps"].append(app)
    return result | {"owner": cfg.owner_login}


def shared_app(cfg: GitHub) -> SigningApp:
    app = next((a for a in cfg.apps if a.approved is not None), None)
    if not app:
        raise Refused("Connect GitHub first: forge github")
    return app


def separate(http: httpx.Client, cfg: GitHub) -> set[int]:
    """Accounts that have their own private App, by number because names can change."""
    return {positive(about(http, a)["owner"]["id"]) for a in cfg.apps if a.approved is None}


def usable(item: dict[str, Any], app: SigningApp, cfg: GitHub) -> bool:
    """The administrator can only install on organizations and their own account."""
    account = item["account"]
    return (
        positive(item["app_id"]) == app.app_id
        and not item.get("suspended_at")
        and (account["type"] == "Organization" or positive(account["id"]) == cfg.owner)
    )


def installations(http: httpx.Client, raw: dict[str, Any], etc: Path) -> list[dict[str, Any]]:
    """Ask GitHub which installations the administrator can reach. Change nothing.

    Anyone can install this App, so the answer must come from a sign-in as the administrator.
    """
    cfg = GitHub.model_validate(load(etc))
    app = shared_app(cfg)
    if not app.client_secret:
        raise ValueError
    answer = checked(
        http.post(
            "https://github.com/login/oauth/access_token",
            headers={"Accept": "application/json"},
            data=dict(
                client_id=app.client_id,
                client_secret=app.client_secret.get_secret_value(),
                code=label(raw["code"]),
                code_verifier=label(raw["verifier"]),
                redirect_uri=label(raw["redirect_uri"]),
            ),
        )
    )
    if "access_token" not in answer:
        raise Refused("GitHub did not accept the sign-in. Run: forge github")
    token = label(answer["access_token"])
    user = checked(http.get(API + "/user", headers=bearer(token)))
    if positive(user["id"]) != cfg.owner:
        raise Refused(
            f"You signed in to GitHub as {label(user['login'])}, but {cfg.owner_login} manages "
            "Forge CI. Switch accounts on GitHub and run: forge github"
        )
    items = [
        i
        for i in pages(http, API + "/user/installations", token, "installations")
        if usable(i, app, cfg)
    ]
    known = {(a.account, a.installation) for a in app.approved or []}
    own = separate(http, cfg) if items else set()
    return [
        dict(
            installation=positive(i["id"]),
            login=label(i["account"]["login"]),
            personal=i["account"]["id"] == cfg.owner,
            state="approved"
            if (i["account"]["id"], i["id"]) in known
            else "separate"
            if i["account"]["id"] in own
            else "new",
        )
        for i in items
    ]


def approve(http: httpx.Client, numbers: list[Any], etc: Path) -> list[dict[str, Any]]:
    """Record the accounts the administrator confirmed, then refresh the repositories."""
    raw = load(etc)
    cfg = GitHub.model_validate(raw)
    app = shared_app(cfg)
    own = separate(http, cfg)
    chosen = {a.account: a for a in app.approved or []}
    for number in numbers:
        item = checked(
            http.get(f"{API}/app/installations/{positive(number)}", headers=bearer(app_jwt(app)))
        )
        uid = positive(item["account"]["id"])
        if positive(item["id"]) != number or not usable(item, app, cfg) or uid in own:
            raise Refused("GitHub no longer offers that account. Run: forge github")
        chosen[uid] = Approval(account=uid, login=item["account"]["login"], installation=number)
    record(raw, app, list(chosen.values()))
    # An account that was installed again has a new number, so its old entries must go.
    valid = {(a.account, a.installation) for a in chosen.values()}
    raw["projects"] = [
        p
        for p in raw["projects"]
        if p.get("app_id", cfg.app_id) != app.app_id or (p["account"], p["installation"]) in valid
    ]
    GitHub.model_validate(raw)
    save(raw, etc)
    return repositories(http, etc)


def record(raw: dict[str, Any], app: SigningApp, approved: list[Approval]) -> None:
    entry(raw, app)["approved"] = [a.model_dump() for a in approved]


def entry(raw: dict[str, Any], app: SigningApp) -> dict[str, Any]:
    apps: list[dict[str, Any]] = [raw, *raw.get("additional_apps", [])]
    return next(a for a in apps if a["app_id"] == app.app_id)


def remember(raw: dict[str, Any], app: SigningApp, chosen: list[dict[str, Any]]) -> None:
    """Keep the accounts that are still installed, under the names they have now."""
    if app.approved is not None:
        names = {i["id"]: i["account"]["login"] for i in chosen}
        kept = [a for a in app.approved if a.installation in names]
        for approval in kept:
            approval.login = names[approval.installation]
        record(raw, app, kept)
    elif chosen:
        account = chosen[0]["account"]
        saved = entry(raw, app)
        saved["account_id"] = positive(account["id"])
        if app.account:
            saved["account"] = label(account["login"])


def pages(http: httpx.Client, url: str, auth: str, field: str | None = None) -> list[Any]:
    result: list[Any] = []
    for page in range(1, 51):
        response = http.get(url, headers=bearer(auth), params=dict(per_page=100, page=page))
        data = checked(response)
        result.extend(data[field] if field else data)
        if "next" not in response.links:
            return result
    raise ValueError("Too many pages, keeping previous repository list")


def trusted(http: httpx.Client, app: SigningApp, signer: str) -> list[dict[str, Any]]:
    """Installations on accounts the administrator chose. Others are never even listed."""
    if app.approved is None:
        # GitHub keeps a private App on its owner, unless someone makes it public later.
        owner = positive(about(http, app)["owner"]["id"])
        items = pages(http, API + "/app/installations", signer)
        return [i for i in items if positive(i["account"]["id"]) == owner]
    found = []
    for a in app.approved:
        response = http.get(f"{API}/app/installations/{a.installation}", headers=bearer(signer))
        # The owner removed the App. A new installation has to be approved again.
        if response.status_code == 404:
            continue
        item = checked(response)
        if (positive(item["id"]), positive(item["account"]["id"])) == (a.installation, a.account):
            found.append(item)
    return found


def repositories(http: httpx.Client, etc: Path) -> list[dict[str, Any]]:
    """Match the enabled projects to what the owner selected on GitHub.

    An account can be connected twice. The connection added first then keeps the repository.
    """
    cfg = load(etc)
    github = GitHub.model_validate(cfg)
    known = {p["id"]: p for p in cfg["projects"]}
    found, projects = [], []
    seen: set[int] = set()
    for app in github.apps:
        signer = app_jwt(app)
        chosen = trusted(http, app, signer)
        remember(cfg, app, chosen)
        for installation in chosen:
            if installation.get("suspended_at"):
                continue
            number = positive(installation["id"])
            token = checked(
                http.post(
                    f"{API}/app/installations/{number}/access_tokens",
                    headers=bearer(signer),
                    json={"permissions": {"metadata": "read"}},
                )
            )["token"]
            for repo in pages(http, API + "/installation/repositories", token, "repositories"):
                account = positive(installation["account"]["id"])
                uid = positive(repo["id"])
                if positive(repo["owner"]["id"]) != account or uid in seen:
                    continue
                seen.add(uid)
                private = repo["private"] is True
                found.append(dict(name=label(repo["full_name"]), private=private))
                if private:
                    previous = known.get(uid, {})
                    if (
                        previous.get("app_id", github.app_id) != app.app_id
                        or previous.get("installation") != number
                    ):
                        previous = {}
                    members = previous.get("members") or {}
                    members[str(cfg["owner"])] = "administrator"
                    projects.append(
                        dict(
                            previous,
                            id=uid,
                            name=repo["full_name"],
                            installation=number,
                            members=members,
                            app_id=app.app_id,
                            account=account,
                        )
                    )
    cfg["projects"] = projects
    GitHub.model_validate(cfg)
    save(cfg, etc)
    return found


def workers(command: str, name: str) -> str:
    """Run as the API account, so SQLite never gets files that only root can open."""
    engine = create_db_engine(Settings())
    if command == "workers":
        return json.dumps(remote.listing(engine)) + "\n"
    if command == "worker-add":
        try:
            remote.add(engine, remote.Remote.model_validate(json.load(sys.stdin)))
        except remote.Taken as exc:
            raise Refused(str(exc)) from exc
    elif not remote.remove(engine, name):
        raise Refused(f"There is no extra worker called {name}.")
    return ""


def main() -> None:
    parser = argparse.ArgumentParser(prog="forge-ci-admin")
    parser.add_argument(
        "command",
        choices=[
            "login-link",
            "accounts",
            "add-github",
            "github",
            "installations",
            "approve",
            "repositories",
            "public-url",
            "workers",
            "worker-add",
            "worker-remove",
        ],
    )
    parser.add_argument("value", nargs="?")
    args = parser.parse_args()
    if args.command.startswith("worker"):
        print(workers(args.command, args.value or ""), end="")
    elif args.command == "login-link":
        cfg = GitHub.model_validate(load(ETC)) if (ETC / "github.env").exists() else None
        if not cfg or not cfg.projects:
            sys.exit("Connect GitHub first: forge github")
        print(login_link(create_db_engine(Settings()), cfg))
    elif args.command == "accounts":
        print(json.dumps(accounts(ETC)))
    elif args.command in ("github", "add-github"):
        print(configure(json.load(sys.stdin), ETC))
    elif args.command in ("installations", "approve"):
        action = installations if args.command == "installations" else approve
        with httpx.Client(timeout=20, trust_env=False) as http:
            print(json.dumps(action(http, json.load(sys.stdin), ETC)))
    elif args.command == "repositories":
        with httpx.Client(timeout=20, trust_env=False) as http:
            print(json.dumps(repositories(http, ETC)))
    else:
        url = httpx.URL(args.value or "")
        if url.scheme != "https" or not url.host or url.path != "/" or url.query or url.userinfo:
            sys.exit("Use an HTTPS address without a path")
        write(ETC / "host.env", f"FORGE_CI_PUBLIC_BASE_URL=https://{url.netloc.decode()}\n")


if __name__ == "__main__":
    try:
        main()
    except Refused as exc:
        sys.exit(str(exc))
