"""Create the owner's private GitHub App with GitHub's manifest flow."""

import base64
import hmac
import html
import json
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
from forge_ci.dashboard import STATIC

from .ssh import Failure

API = "https://api.github.com"
PERMISSIONS = {
    "actions": "read",
    "administration": "write",
    "metadata": "read",
    "pull_requests": "read",
}


def manifest(name: str, port: int, public: str | None) -> dict[str, Any]:
    data: dict[str, Any] = {
        "name": name,
        "url": public or "https://github.com",
        "redirect_url": f"http://127.0.0.1:{port}/created",
        "public": False,
        "default_permissions": PERMISSIONS,
        "default_events": [],
        # The VPS polls, so GitHub never needs to reach it.
        "hook_attributes": {
            "url": (public or "https://example.com") + "/webhooks/github",
            "active": False,
        },
    }
    if public:
        data["callback_urls"] = [public + "/api/v1/auth/callback"]
    return data


def setup_screen(content: str) -> bytes:
    # Packaged builds include the dashboard. Editable installs can run before a build.
    logo = STATIC / "forge.svg"
    if not logo.is_file():
        logo = Path(__file__).resolve().parents[3] / "dashboard/public/forge.svg"
    icon = "data:image/svg+xml;base64," + base64.b64encode(logo.read_bytes()).decode()
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Forge CI · GitHub setup</title><link rel="icon" href="{icon}">
<style>
:root {{ color-scheme:light dark; font:16px/1.55 system-ui }}
body {{ margin:0; padding:10vh 1rem; background:light-dark(#f6f6f3,#111213) }}
main {{ margin:auto; max-width:32rem; padding:clamp(1rem,5vw,2.5rem);
border-radius:16px; border:1px solid light-dark(#e4e4df,#343639);
background:light-dark(white,#1b1c1f);color:light-dark(#222321,#f5f4ef) }}
strong {{ display:flex; align-items:center; gap:.5rem; font-size:1.25rem }}
h1 {{ font-size:1.8rem; letter-spacing:-.04em; margin-bottom:0 }}
button {{ font:inherit; padding:.6rem 1rem; background:#bc400d; color:white;
border:0; border-radius:8px; cursor:pointer }}
button:hover {{ background:#a93608 }}
</style><main><strong><img alt="" src="{icon}" width="34">Forge CI</strong>
{content}</main></html>""".encode()


def page(manifest_json: str, state: str, organization: str | None) -> bytes:
    owner = f"organizations/{organization}/settings" if organization else "settings"
    action = f"https://github.com/{owner}/apps/new?state={state}"
    return setup_screen(f"""<h1>Connect GitHub</h1>
<p>GitHub will create a private app that only you own. It can start CI runners and read
Actions jobs and pull requests in the repositories you choose next.</p>
<p>GitHub requires the Administration permission to add a runner. The key stays on your VPS
and is never given to a job.</p>
<form method="post" action="{html.escape(action)}">
<input type="hidden" name="manifest" value="{html.escape(manifest_json)}">
<button>Continue on GitHub</button></form>""")


class Setup(HTTPServer):
    """Loopback only. Accepts a single code that carries our random state."""

    def __init__(self, name: str, public: str | None, organization: str | None):
        super().__init__(("127.0.0.1", 0), Handler)
        self.state = secrets.token_urlsafe(32)
        self.code = ""
        body = json.dumps(manifest(name, self.server_port, public))
        self.page = page(body, self.state, organization)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}/"

    def wait(self) -> str:
        self.timeout = 5
        for _ in range(720):
            self.handle_request()
            if self.code:
                return self.code
        raise Failure("GitHub setup timed out. Run it again.")


class Handler(BaseHTTPRequestHandler):
    server: Setup

    def log_message(self, format: str, *args: Any) -> None:
        """Requests contain a one-use code."""

    def do_GET(self) -> None:
        parts = urlsplit(self.path)
        status, body = 404, b"Not found"
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
            status = 400
        elif parts.path == "/":
            status, body = 200, self.server.page
        elif parts.path == "/created":
            query = parse_qs(parts.query)
            state = query.get("state", [""])[0]
            if hmac.compare_digest(state.encode(), self.server.state.encode()) and "code" in query:
                self.server.code = query["code"][0]
                status = 200
                body = setup_screen("<h1>GitHub is connected.</h1><p>Return to your terminal.</p>")
            else:
                status, body = (
                    403,
                    setup_screen(
                        "<h1>This link does not match the current setup.</h1>"
                    "<p>Return to your terminal and run <code>forge github</code> again.</p>"
                    ),
                )
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Referrer-Policy", "no-referrer")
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
    return {key: app[key] for key in keep}
