"""Create the owner's GitHub App and prove who chose an account."""

import base64
import contextlib
import hashlib
import hmac
import html
import json
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx
from forge_ci.connection import setup_screen

from .ssh import Failure

API = "https://api.github.com"
PERMISSIONS = {
    "actions": "read",
    "administration": "write",
    "metadata": "read",
    "pull_requests": "read",
}
# GitHub compares the whole return address, so the ports are fixed when the App is created.
SIGN_IN = [f"http://127.0.0.1:{port}/signed-in" for port in range(8431, 8436)]


def manifest(name: str, port: int, public: str | None, shared: bool) -> dict[str, Any]:
    data: dict[str, Any] = {
        "name": name,
        "url": public or "https://github.com",
        "redirect_url": f"http://127.0.0.1:{port}/created",
        # GitHub lists all your accounts only for an App that any account can install.
        "public": shared,
        "default_permissions": PERMISSIONS,
        "default_events": [],
        # The VPS polls, so GitHub never needs to reach it.
        "hook_attributes": {
            "url": (public or "https://example.com") + "/webhooks/github",
            "active": False,
        },
    }
    callbacks = SIGN_IN if shared else []
    if public:
        callbacks = [*callbacks, public + "/api/v1/auth/callback"]
    if callbacks:
        data["callback_urls"] = callbacks
    return data


def page(manifest_json: str, state: str, organization: str | None, shared: bool) -> bytes:
    owner = f"organizations/{organization}/settings" if organization else "settings"
    action = f"https://github.com/{owner}/apps/new?state={state}"
    about = (
        """<p>GitHub will create one app for all your accounts. Next, GitHub lists your personal
account and your organizations so you can pick one.</p>
<p>Other people can find this app too. Forge ignores every account you have not approved.</p>"""
        if shared
        else "<p>GitHub will create a private app that only its owner can install.</p>"
    )
    return setup_screen(f"""<h1>Connect GitHub</h1>
{about}
<p>It can start CI runners and read Actions jobs and pull requests in the repositories you
choose. GitHub requires the Administration permission to add a runner. The key stays on your VPS
and is never given to a job.</p>
<form method="post" action="{html.escape(action)}">
<input type="hidden" name="manifest" value="{html.escape(manifest_json)}">
<button>Continue on GitHub</button></form>""")


class Loopback(HTTPServer):
    """This computer only. Accepts a single code that carries our random state."""

    path, done = "", ""

    def __init__(self, port: int = 0):
        super().__init__(("127.0.0.1", port), Handler)
        self.state = secrets.token_urlsafe(32)
        self.code = ""
        self.refused = False
        self.page = b""

    def wait(self) -> str:
        self.timeout = 5
        for _ in range(720):
            self.handle_request()
            if self.refused:
                raise Failure("You cancelled on GitHub. Nothing was changed.")
            if self.code:
                return self.code
        raise Failure("GitHub setup timed out. Run it again.")


class Setup(Loopback):
    path, done = "/created", "GitHub App created"

    def __init__(
        self, name: str, public: str | None, organization: str | None, shared: bool = False
    ):
        super().__init__()
        body = json.dumps(manifest(name, self.server_port, public, shared))
        self.page = page(body, self.state, organization, shared)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}/"


class SignIn(Loopback):
    """Prove who is choosing. The VPS holds the App secret, so it redeems the code."""

    path, done = "/signed-in", "Signed in"

    def __init__(self, port: int, client_id: str, login: str):
        super().__init__(port)
        self.verifier = secrets.token_urlsafe(48)
        self.redirect_uri = f"http://127.0.0.1:{self.server_port}{self.path}"
        challenge = base64.urlsafe_b64encode(hashlib.sha256(self.verifier.encode()).digest())
        self.url = "https://github.com/login/oauth/authorize?" + urlencode(
            dict(
                client_id=client_id,
                state=self.state,
                redirect_uri=self.redirect_uri,
                login=login,
                code_challenge=challenge.decode().rstrip("="),
                code_challenge_method="S256",
            )
        )

    def proof(self) -> dict[str, str]:
        return dict(code=self.wait(), verifier=self.verifier, redirect_uri=self.redirect_uri)


def sign_in(client_id: str, login: str) -> SignIn:
    for address in SIGN_IN:
        with contextlib.suppress(OSError):
            return SignIn(urlsplit(address).port or 0, client_id, login)
    raise Failure("Ports 8431 to 8435 are all in use on this computer. Free one and try again.")


class Handler(BaseHTTPRequestHandler):
    server: Loopback

    def log_message(self, format: str, *args: Any) -> None:
        """Requests contain a one-use code."""

    def do_GET(self) -> None:
        parts = urlsplit(self.path)
        status, body = 404, b"Not found"
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
            status = 400
        elif parts.path == "/" and self.server.page:
            status, body = 200, self.server.page
        elif parts.path == self.server.path:
            query = parse_qs(parts.query)
            state = query.get("state", [""])[0]
            if not hmac.compare_digest(state.encode(), self.server.state.encode()):
                status, body = (
                    403,
                    setup_screen(
                        "<h1>This link does not match the current setup.</h1>"
                        "<p>Return to your terminal and run <code>forge github</code> again.</p>"
                    ),
                )
            elif "code" in query:
                self.server.code = query["code"][0]
                status = 200
                body = setup_screen(
                    f"<h1>{self.server.done}</h1><p>Return to your terminal to continue.</p>"
                )
            else:
                self.server.refused = True
                status = 200
                body = setup_screen("<h1>Cancelled</h1><p>Return to your terminal.</p>")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def exchange(http: httpx.Client, code: str, admin: str | None) -> dict[str, Any]:
    if not code.isalnum():
        raise Failure("GitHub returned an unexpected code.")
    response = http.post(f"{API}/app-manifests/{code}/conversions")
    if response.status_code != 201:
        raise Failure("GitHub did not accept the setup code. Run: forge github")
    app: dict[str, Any] = response.json()
    owner = app["owner"]
    if owner.get("type") == "User" and not admin:
        app["admin"] = {"id": owner["id"], "login": owner["login"]}
    else:
        user = http.get(f"{API}/users/{admin}") if admin else None
        if user is None or user.status_code != 200 or user.json().get("type") != "User":
            raise Failure("Name the person who will manage Forge CI: --admin their-login")
        app["admin"] = {"id": user.json()["id"], "login": user.json()["login"]}
    keep = ("id", "client_id", "client_secret", "webhook_secret", "pem", "html_url", "admin")
    return {key: app[key] for key in keep} | {
        "account": owner["login"],
        "account_id": owner["id"],
    }
