"""Write a static dashboard with a proxy, so browsers only ever see one origin."""

import argparse
import json
import secrets
import shutil
from importlib.resources import as_file, files
from pathlib import Path
from typing import Any

import httpx
from forge_ci.dashboard import HEADERS

from .ssh import Failure

PREFIXES = ("/api/", "/health/")
WORKER = """// Serves the dashboard and forwards its API calls to your VPS.
const PREFIXES = %(prefixes)s;
export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (!PREFIXES.some((prefix) => url.pathname.startsWith(prefix)))
      return env.ASSETS.fetch(request);
    const target = new URL(url.pathname + url.search, env.VPS_URL);
    // Redirects go back to the browser so GitHub sign-in can finish there.
    return fetch(new Request(target, request), { redirect: "manual" });
  },
};
"""


def suffix() -> str:
    return secrets.token_hex(3)


def origin(value: str) -> str:
    url = httpx.URL(value)
    if url.scheme != "https" or not url.host or url.path != "/" or url.query or url.userinfo:
        raise Failure(f"Use an HTTPS address without a path, not {value}")
    return "https://" + url.netloc.decode()


def generate(args: argparse.Namespace) -> None:
    public, vps = origin(args.url), origin(args.vps_url)
    if public == vps:
        raise Failure("The dashboard and the VPS need different addresses.")
    out: Path = args.output
    if out.exists() and any(out.iterdir()):
        raise Failure(f"{out} is not empty. Choose another folder with --output.")
    static = files("forge_ci") / "static"
    if not (static / "index.html").is_file():
        raise Failure("This build has no dashboard. Run: make dashboard")
    with as_file(static) as folder:
        shutil.copytree(folder, out / "public", dirs_exist_ok=True)
    if args.platform == "cloudflare":
        lines = ["/*", *(f"  {key}: {value}" for key, value in HEADERS.items())]
        (out / "public" / "_headers").write_text("\n".join(lines) + "\n")
        (out / "worker.js").write_text(WORKER % {"prefixes": json.dumps(PREFIXES)})
        config: dict[str, Any] = {
            "name": "forge-ci-dashboard",
            "main": "worker.js",
            "compatibility_date": "2026-10-01",
            "assets": {
                "directory": "public",
                "binding": "ASSETS",
                "not_found_handling": "single-page-application",
                "run_worker_first": [prefix + "*" for prefix in PREFIXES],
            },
            "routes": [{"pattern": httpx.URL(public).host, "custom_domain": True}],
            "vars": {"VPS_URL": vps},
        }
        if httpx.URL(public).host.endswith(".workers.dev"):
            del config["routes"]
        (out / "wrangler.json").write_text(json.dumps(config, indent=2) + "\n")
        command = "npx wrangler deploy"
    else:
        rewrites = [{"source": p + ":path*", "destination": vps + p + ":path*"} for p in PREFIXES]
        rewrites.append({"source": "/(.*)", "destination": "/index.html"})
        config = {
            "framework": None,
            "buildCommand": None,
            "outputDirectory": "public",
            "rewrites": rewrites,
            # Vercel caches proxied responses by default. These are private to each person.
            "headers": [
                {
                    "source": prefix + ":path*",
                    "headers": [{"key": "x-vercel-enable-rewrite-caching", "value": "0"}],
                }
                for prefix in PREFIXES
            ]
            + [
                {
                    "source": "/(.*)",
                    "headers": [{"key": key, "value": value} for key, value in HEADERS.items()],
                }
            ],
        }
        (out / "vercel.json").write_text(json.dumps(config, indent=2) + "\n")
        command = "npx vercel deploy --prod"
    print(f"""Dashboard files are in {out}.

1. Point {vps} at port 8420 on your VPS with an HTTPS tunnel or proxy.
2. In your GitHub App settings, add this callback URL:
     {public}/api/v1/auth/callback
3. Tell the VPS its public address:
     forge public-url {public}
4. Deploy:
     cd {out} && {command}

Only accounts you allow can sign in, using GitHub.""")
