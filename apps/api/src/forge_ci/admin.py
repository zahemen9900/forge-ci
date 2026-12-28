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

from .config import Settings
from .database.engine import create_db_engine
from .github.auth import login_link
from .github.inbox import label, positive
from .github.provider import API, app_jwt, checked
from .github.settings import GitHub

ETC = Path("/etc/forge-ci")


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
    """Keep the primary login identity when attaching private Apps for other owners."""
    number = positive(raw["id"])
    uid = positive(raw["admin"]["id"])
    url = label(raw["html_url"]) + "/installations/new"
    extra = (etc / "github.env").exists()
    key = etc / (f"github-app-{number}.pem" if extra else "github-app.pem")
    app = dict(app_id=number, private_key=str(key), account=raw.get("account"), install_url=url)
    if extra:
        cfg = load(etc)
        primary = GitHub.model_validate(cfg)
        if uid != primary.owner:
            raise ValueError("Use the existing Forge administrator")
        if app["account"] and any(
            a.account and a.account.lower() == str(app["account"]).lower()
            for a in [primary, *primary.additional_apps]
        ):
            raise ValueError("This account already has a Forge App")
        cfg.setdefault("additional_apps", []).append(app)
    else:
        cfg = dict(
            **app,
            client_id=label(raw["client_id"]),
            client_secret=label(raw["client_secret"]),
            webhook_secret=label(raw["webhook_secret"] or secrets.token_urlsafe(48)),
            owner=uid,
            owner_login=label(raw["admin"]["login"]),
            projects=[],
        )
    GitHub.model_validate(cfg)
    write(key, str(raw["pem"]))
    save(cfg, etc)
    return url


def accounts(etc: Path) -> dict[str, Any]:
    if not (etc / "github.env").exists():
        return {"apps": []}
    cfg = GitHub.model_validate(load(etc))
    # Older installations never recorded the original App owner or URL.
    if not cfg.account or not cfg.install_url:
        with httpx.Client(timeout=15, trust_env=False) as http:
            info = checked(
                http.get(API + "/app", headers={"Authorization": "Bearer " + app_jwt(cfg)})
            )
        if positive(info["id"]) != cfg.app_id:
            raise ValueError("GitHub App identity mismatch")
        cfg.account = label(info["owner"]["login"])
        cfg.install_url = label(info["html_url"]) + "/installations/new"
    return {
        "owner": cfg.owner_login,
        "apps": [dict(account=a.account, url=a.install_url) for a in [cfg, *cfg.additional_apps]],
    }


def pages(http: httpx.Client, url: str, auth: str, field: str | None = None) -> list[Any]:
    result: list[Any] = []
    for page in range(1, 51):
        response = http.get(
            url, headers={"Authorization": "Bearer " + auth}, params=dict(per_page=100, page=page)
        )
        data = checked(response)
        result.extend(data[field] if field else data)
        if "next" not in response.links:
            return result
    raise ValueError("Too many pages, keeping previous repository list")


def repositories(http: httpx.Client, etc: Path) -> list[dict[str, Any]]:
    """Match the enabled projects to what the owner selected on GitHub."""
    cfg = load(etc)
    github = GitHub.model_validate(cfg)
    known = {p["id"]: p for p in cfg["projects"]}
    found, projects = [], []
    for app in [github, *github.additional_apps]:
        signer = app_jwt(app)
        for installation in pages(http, API + "/app/installations", signer):
            if installation.get("suspended_at"):
                continue
            number = positive(installation["id"])
            token = checked(
                http.post(
                    f"{API}/app/installations/{number}/access_tokens",
                    headers={"Authorization": "Bearer " + signer},
                    json={"permissions": {"metadata": "read"}},
                )
            )["token"]
            for repo in pages(http, API + "/installation/repositories", token, "repositories"):
                private = repo["private"] is True
                found.append(dict(name=label(repo["full_name"]), private=private))
                if private:
                    uid = positive(repo["id"])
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
                        )
                    )
    cfg["projects"] = projects
    GitHub.model_validate(cfg)
    save(cfg, etc)
    return found


def main() -> None:
    parser = argparse.ArgumentParser(prog="forge-ci-admin")
    parser.add_argument(
        "command",
        choices=["login-link", "accounts", "add-github", "github", "repositories", "public-url"],
    )
    parser.add_argument("value", nargs="?")
    args = parser.parse_args()
    if args.command == "login-link":
        cfg = GitHub.model_validate(load(ETC)) if (ETC / "github.env").exists() else None
        if not cfg or not cfg.projects:
            sys.exit("Connect GitHub first: forge github")
        print(login_link(create_db_engine(Settings()), cfg))
    elif args.command == "accounts":
        print(json.dumps(accounts(ETC)))
    elif args.command in ("github", "add-github"):
        print(configure(json.load(sys.stdin), ETC))
    elif args.command == "repositories":
        with httpx.Client(timeout=20, trust_env=False) as http:
            print(json.dumps(repositories(http, ETC)))
    else:
        url = httpx.URL(args.value or "")
        if url.scheme != "https" or not url.host or url.path != "/" or url.query or url.userinfo:
            sys.exit("Use an HTTPS address without a path")
        write(ETC / "host.env", f"FORGE_CI_PUBLIC_BASE_URL=https://{url.netloc.decode()}\n")


if __name__ == "__main__":
    main()
