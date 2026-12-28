"""Choosing accounts on GitHub's own page, against a pretend GitHub and VPS."""

import argparse
import base64
import hashlib
import json
import subprocess
import sys
import threading
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from forge_ci import admin
from forge_ci.github.settings import GitHub
from forge_cli import __main__ as cli
from forge_cli import github as browser
from forge_cli import wizard
from forge_cli.ssh import Failure
from pydantic import ValidationError

SAM = {"id": 7, "login": "sam", "type": "User"}
ACME = {"id": 20, "login": "acme", "type": "Organization"}
LAB = {"id": 21, "login": "lab", "type": "Organization"}
STRANGER = {"id": 66, "login": "stranger", "type": "Organization"}
MALLORY = {"id": 67, "login": "mallory", "type": "User"}
SHARED, PRIVATE = 50, 5


def raw(number=SHARED, account="sam", **changes):
    return (
        dict(
            id=number,
            client_id=f"Iv1.{number}",
            client_secret="c" * 40,
            webhook_secret="w" * 40,
            pem="KEY",
            html_url=f"https://github.com/apps/forge-{number}",
            admin={"id": 7, "login": "sam"},
            account=account,
        )
        | changes
    )


class FakeGitHub:
    """Everyone may install the shared app. The private app belongs to one account."""

    def __init__(self):
        self.user = SAM
        self.items = {1: self.item(SAM), 2: self.item(ACME), 9: self.item(STRANGER)}
        self.visible = [1, 2]
        self.private_owner = ACME
        self.calls = []
        self.verifiers = {}

    def item(self, account, app=SHARED):
        return dict(account=account, app_id=app, suspended_at=None)

    def __call__(self, req):
        path, auth = req.url.path, req.headers.get("authorization", "").removeprefix("Bearer ")
        self.calls.append(path)

        def reply(data, status=200):
            return httpx.Response(status, json=data)

        if req.url.host == "github.com":
            assert path == "/login/oauth/access_token"
            form = {k: v[0] for k, v in parse_qs(req.content.decode()).items()}
            digest = hashlib.sha256(form["code_verifier"].encode()).digest()
            challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
            if self.verifiers.get(form["code"]) != challenge:
                return reply({"error": "bad_verification_code"})
            assert form["client_id"] == "Iv1.50" and form["client_secret"] == "c" * 40
            return reply({"access_token": "user-token"})
        assert req.url.host == "api.github.com"
        if path == "/user":
            assert auth == "user-token"
            return reply(self.user)
        if path == "/user/installations":
            assert auth == "user-token"
            return reply({"installations": [{"id": n, **self.items[n]} for n in self.visible]})
        if path == "/app":
            owner = SAM if auth == "jwt-50" else self.private_owner
            return reply({"id": int(auth[4:]), "owner": owner})
        if path == "/app/installations":
            assert auth == f"jwt-{PRIVATE}", "never list who installed the shared app"
            return reply([{"id": 100, **self.item(self.private_owner, PRIVATE)}])
        if path.endswith("/access_tokens"):
            return reply({"token": path.split("/")[3]}, 201)
        if path == "/installation/repositories":
            number = int(auth)
            owner = self.private_owner if number == 100 else self.items[number]["account"]
            data = [
                dict(id=owner["id"] * 10, full_name=owner["login"] + "/app", private=True),
                dict(id=owner["id"] * 10 + 1, full_name=owner["login"] + "/open", private=False),
            ]
            return reply({"repositories": [d | {"owner": owner} for d in data]})
        number = int(path.removeprefix("/app/installations/"))
        assert auth == "jwt-50"
        if number not in self.items:
            return reply({}, 404)
        return reply({"id": number, **self.items[number]})

    def proof(self):
        verifier = "v" * 64
        digest = hashlib.sha256(verifier.encode()).digest()
        self.verifiers["good"] = base64.urlsafe_b64encode(digest).decode().rstrip("=")
        return dict(code="good", verifier=verifier, redirect_uri=browser.SIGN_IN[0])


@pytest.fixture
def github(monkeypatch):
    monkeypatch.setattr(admin, "app_jwt", lambda app: f"jwt-{app.app_id}")
    return FakeGitHub()


@pytest.fixture
def http(github):
    with httpx.Client(transport=httpx.MockTransport(github)) as client:
        yield client


@pytest.fixture
def etc(tmp_path):
    folder = tmp_path / "etc"
    folder.mkdir()
    return folder


def names(etc):
    return [p.name for p in GitHub.model_validate(admin.load(etc)).projects]


def test_only_approved_accounts_are_used(github, http, etc):
    admin.configure(raw(shared=True), etc)
    # The app exists and strangers have it, but nothing is approved yet.
    assert admin.repositories(http, etc) == [] and names(etc) == []
    found = admin.installations(http, github.proof(), etc)
    assert [(i["login"], i["personal"], i["state"]) for i in found] == [
        ("sam", True, "new"),
        ("acme", False, "new"),
    ]
    assert admin.load(etc)["approved"] == []
    shown = admin.approve(http, [2], etc)
    assert [r["name"] for r in shown] == ["acme/app", "acme/open"]
    assert names(etc) == ["acme/app"]
    # Later refreshes ask GitHub only about the approved account.
    github.calls.clear()
    admin.repositories(http, etc)
    assert names(etc) == ["acme/app"]
    assert not any(path.startswith("/app/installations/9") for path in github.calls)
    assert [i["state"] for i in admin.installations(http, github.proof(), etc)] == [
        "new",
        "approved",
    ]
    admin.approve(http, [1], etc)
    assert names(etc) == ["acme/app", "sam/app"]


def test_a_sign_in_must_come_from_the_administrator(github, http, etc):
    admin.configure(raw(shared=True), etc)
    before = admin.load(etc)
    with pytest.raises(admin.Refused, match="did not accept"):
        admin.installations(http, github.proof() | {"code": "stolen"}, etc)
    with pytest.raises(admin.Refused, match="did not accept"):
        admin.installations(http, github.proof() | {"verifier": "x" * 64}, etc)
    github.user = MALLORY
    with pytest.raises(admin.Refused, match="signed in to GitHub as mallory"):
        admin.installations(http, github.proof(), etc)
    assert admin.load(etc) == before


def test_other_people_and_other_apps_are_never_offered(github, http, etc):
    """GitHub also lists places where the administrator is only a collaborator."""
    admin.configure(raw(shared=True), etc)
    github.items |= {
        3: github.item(MALLORY),
        4: github.item(LAB, app=999),
        5: github.item(LAB) | {"suspended_at": "2026-12-01"},
    }
    github.visible = [3, 4, 5]
    assert admin.installations(http, github.proof(), etc) == []
    for number in github.visible:
        with pytest.raises(admin.Refused):
            admin.approve(http, [number], etc)
    assert admin.load(etc)["approved"] == []


def test_a_new_installation_needs_a_new_approval(github, http, etc):
    admin.configure(raw(shared=True), etc)
    admin.approve(http, [2], etc)
    # Removed on GitHub, then installed again.
    github.items[12] = github.items.pop(2)
    admin.repositories(http, etc)
    assert names(etc) == [] and admin.load(etc)["approved"] == []
    admin.approve(http, [12], etc)
    assert names(etc) == ["acme/app"]
    # Installed again without a refresh in between.
    github.items[13] = github.items.pop(12)
    admin.approve(http, [13], etc)
    assert [p["installation"] for p in admin.load(etc)["projects"]] == [13]


def test_an_installation_that_changes_account_is_dropped(github, http, etc):
    admin.configure(raw(shared=True), etc)
    admin.approve(http, [2], etc)
    github.items[2] = github.item(STRANGER)
    admin.repositories(http, etc)
    assert names(etc) == []


def test_a_failed_refresh_keeps_the_approved_accounts(github, http, etc, monkeypatch):
    admin.configure(raw(shared=True), etc)
    admin.approve(http, [2], etc)
    before = admin.load(etc)
    broken = httpx.MockTransport(lambda _: httpx.Response(500))
    with httpx.Client(transport=broken) as client, pytest.raises(httpx.HTTPStatusError):
        admin.repositories(client, etc)
    assert admin.load(etc) == before


def test_separate_private_apps_keep_working(github, http, etc):
    admin.configure(raw(PRIVATE, "acme"), etc)
    admin.repositories(http, etc)
    before = admin.load(etc)
    assert before["projects"][0]["installation"] == 100 and "approved" not in before
    admin.configure(raw(shared=True), etc)
    assert admin.load(etc)["projects"] == before["projects"]
    found = admin.installations(http, github.proof(), etc)
    assert [(i["login"], i["state"]) for i in found] == [("sam", "new"), ("acme", "separate")]
    with pytest.raises(admin.Refused):
        admin.approve(http, [2], etc)
    admin.approve(http, [1], etc)
    assert names(etc) == ["acme/app", "sam/app"]
    cfg = GitHub.model_validate(admin.load(etc))
    assert [cfg.signing_app(p).app_id for p in cfg.projects] == [PRIVATE, SHARED]
    assert cfg.projects[0].installation == 100
    saved = admin.accounts(etc)
    assert saved["approvals"] and [a.get("approved") for a in saved["apps"]] == [None, ["sam"]]
    assert "c" * 40 not in json.dumps(saved)


def test_an_older_configuration_still_loads(github, http, etc):
    admin.configure(raw(PRIVATE, "acme"), etc)
    admin.repositories(http, etc)
    old = admin.load(etc)
    for key in ("account", "app_id"):
        del old["projects"][0][key]
    admin.save(old, etc)
    assert names(etc) == ["acme/app"]
    admin.repositories(http, etc)
    assert admin.load(etc)["projects"][0]["account"] == ACME["id"]


def test_duplicate_connections_are_refused(github, http, etc):
    admin.configure(raw(shared=True), etc)
    admin.approve(http, [2], etc)
    before = admin.load(etc)
    for app in (raw(51, shared=True), raw(PRIVATE, "ACME")):
        with pytest.raises(admin.Refused, match="already"):
            admin.configure(app, etc)
    with pytest.raises(admin.Refused, match="sam manages"):
        admin.configure(raw(PRIVATE, "lab", admin={"id": 67, "login": "mallory"}), etc)
    assert admin.load(etc) == before


def test_the_api_refuses_a_repository_without_an_approval(github, http, etc):
    admin.configure(raw(shared=True), etc)
    admin.approve(http, [2], etc)
    good = admin.load(etc)
    GitHub.model_validate(good)
    for change in ({"installation": 9}, {"account": 66}, {"account": None}):
        bad = json.loads(json.dumps(good))
        bad["projects"][0] |= change
        with pytest.raises(ValidationError, match="not approved"):
            GitHub.model_validate(bad)


def test_only_the_shared_app_is_public():
    shared = browser.manifest("Forge", 1234, "https://ci.example.com", True)
    assert shared["public"] is True
    assert shared["callback_urls"] == [
        *browser.SIGN_IN,
        "https://ci.example.com/api/v1/auth/callback",
    ]
    assert len(shared["callback_urls"]) <= 10
    private = browser.manifest("Forge", 1234, None, False)
    assert private["public"] is False and "callback_urls" not in private


def test_sign_in_uses_a_registered_address_and_requires_state():
    first = browser.sign_in("Iv1.50", "sam")
    second = browser.sign_in("Iv1.50", "sam")
    try:
        assert first.redirect_uri != second.redirect_uri
        assert {first.redirect_uri, second.redirect_uri} <= set(browser.SIGN_IN)
        query = {k: v[0] for k, v in parse_qs(urlsplit(first.url).query).items()}
        assert query["redirect_uri"] == first.redirect_uri
        assert query["code_challenge_method"] == "S256" and first.verifier not in first.url
        result = []
        thread = threading.Thread(target=lambda: result.append(first.proof()), daemon=True)
        thread.start()
        with httpx.Client(trust_env=False, timeout=5) as client:
            wrong = client.get(first.redirect_uri + "?code=x&installation_id=9&state=wrong")
            assert wrong.status_code == 403 and not result
            client.get(f"{first.redirect_uri}?code=good&state={first.state}")
        thread.join(5)
        assert result[0]["code"] == "good" and result[0]["verifier"] == first.verifier
    finally:
        first.server_close()
        second.server_close()


class FakeServer:
    """Runs the real owner commands without SSH."""

    def __init__(self, http, etc):
        self.http, self.etc, self.calls = http, etc, []

    def sudo(self, *command, data=b""):
        name = command[3]
        self.calls.append(name)
        if name == "accounts":
            return json.dumps(admin.accounts(self.etc))
        if name == "add-github":
            return admin.configure(json.loads(data), self.etc) + "\n"
        if name == "repositories":
            return json.dumps(admin.repositories(self.http, self.etc))
        action = {"installations": admin.installations, "approve": admin.approve}[name]
        return json.dumps(action(self.http, json.loads(data), self.etc))


@pytest.fixture
def terminal(monkeypatch, github, http, etc):
    """Play the person at the keyboard and their browser."""
    server = FakeServer(http, etc)
    server.opened, server.questions, server.answers = [], [], []

    def browse(url):
        server.opened.append(url)
        query = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        if "code_challenge" in query:
            github.verifiers["good"] = query["code_challenge"]

    def answer(prompt):
        server.questions.append(prompt)
        return "" if "Press Enter" in prompt else server.answers.pop(0)

    def exchange(http, code, admin_login):
        assert admin_login is None
        return raw()

    monkeypatch.setattr(browser.Loopback, "wait", lambda self: "good")
    monkeypatch.setattr(cli, "exchange", exchange)
    monkeypatch.setattr(cli, "browse", browse)
    monkeypatch.setattr(cli.Server, "load", lambda: server)
    monkeypatch.setattr("builtins.input", answer)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    return server


def run(**changes):
    values = dict(name=None, organization=None, admin=None, public_url=None)
    cli.github(argparse.Namespace(**(values | changes)))


def test_first_connection_needs_no_typed_name(terminal, etc, capsys):
    terminal.answers = ["y", "n"]
    run()
    assert terminal.calls == ["accounts", "add-github", "installations", "approve"]
    assert terminal.opened[1] == "https://github.com/apps/forge-50/installations/new"
    assert names(etc) == ["sam/app", "acme/app"]
    assert not any("name" in q.lower() for q in terminal.questions)
    assert "acme/open  skipped, public repository" in capsys.readouterr().out
    # The app is created once. Later runs start at GitHub's list.
    terminal.calls.clear()
    terminal.opened.clear()
    terminal.answers = ["n"]
    run()
    assert terminal.calls == ["accounts", "installations", "repositories"]
    assert terminal.opened[0] == "https://github.com/apps/forge-50/installations/new"


def test_an_organization_is_connected_only_after_a_yes(terminal, etc):
    terminal.answers = ["", "n"]
    run()
    assert any("acme run jobs on your VPS" in q for q in terminal.questions)
    assert names(etc) == ["sam/app"]


def test_existing_accounts_can_be_changed_or_joined_by_another(terminal, github, etc):
    admin.configure(raw(PRIVATE, "acme"), etc)
    terminal.answers = ["2"]
    run()
    assert terminal.calls == ["accounts", "repositories"]
    assert terminal.opened == ["https://github.com/apps/forge-5/installations/new"]
    terminal.answers = ["1", "n"]
    run()
    assert names(etc) == ["acme/app", "sam/app"]
    # Its own app stays in charge, so there is nothing to approve twice.
    assert not any("acme run jobs" in q for q in terminal.questions)


def test_an_older_vps_is_never_given_a_public_app(terminal, monkeypatch):
    monkeypatch.setattr(admin, "accounts", lambda _: {"apps": []})
    with pytest.raises(Failure, match="older than this command"):
        run()
    assert terminal.calls == ["accounts"] and not terminal.opened


def test_scripts_can_still_name_an_organization(terminal, monkeypatch, etc, capsys):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    app = raw(PRIVATE, "acme")
    monkeypatch.setattr(cli, "exchange", lambda http, code, login: app | {"account": login})
    with pytest.raises(Failure, match="--admin"):
        run(organization="acme")
    with pytest.raises(Failure, match="different organization"):
        run(organization="acme", admin="other")
    assert "add-github" not in terminal.calls
    monkeypatch.setattr(cli, "exchange", lambda http, code, login: dict(app))
    run(organization="acme", admin="sam")
    assert "approved" not in admin.load(etc) and admin.load(etc)["account"] == "acme"
    assert "forge repos" in capsys.readouterr().out
    # An account that is already connected only opens its page.
    terminal.calls.clear()
    run(organization="ACME")
    assert terminal.calls == ["accounts"]


def test_the_choice_explains_a_pending_approval(capsys):
    assert wizard.approve([]) == []
    assert "organization owner" in capsys.readouterr().out


@pytest.mark.parametrize("name, restarts", [("installations", False), ("approve", True)])
def test_the_vps_script_passes_the_request_on(tmp_path, name, restarts):
    """Only a change restarts the API. The request arrives on standard input."""
    python = tmp_path / "opt/venv/bin/python"
    python.parent.mkdir(parents=True)
    python.write_text('#!/bin/sh\necho "$@"\ncat\n')
    python.chmod(0o755)
    script = str(cli.REMOTE / "install.sh")
    stubs = "root() { :; }; systemctl() { echo restarted; }"
    done = subprocess.run(
        [
            "bash",
            "-euc",
            f"{stubs}\neval \"$(sed -n '/^admin() {{/,/^}}/p' {script})\"\nadmin {name}",
        ],
        input="request",
        env={"PATH": "/usr/bin:/bin", "OPT": str(tmp_path / "opt"), "ETC": str(tmp_path)},
        capture_output=True,
        text=True,
        check=True,
    )
    assert done.stdout.startswith(f"-m forge_ci.admin {name}\nrequest")
    assert ("restarted" in done.stdout) == restarts
