"""Standalone connection pages for the CLI and browser login failures."""

import base64
from pathlib import Path

from .dashboard import STATIC


def setup_screen(content: str) -> bytes:
    # Packaged builds include the dashboard. Editable installs can run before a build.
    logo = STATIC / "forge.svg"
    if not logo.is_file():
        logo = Path(__file__).resolve().parents[3] / "dashboard/public/forge.svg"
    icon = "data:image/svg+xml;base64," + base64.b64encode(logo.read_bytes()).decode()
    return f"""<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Forge CI · Connection</title><link rel="icon" href="{icon}">
<style>
:root {{ color-scheme:light dark; font:16px/1.55 system-ui }}
body {{ margin:0; padding:8vh 1rem; background:light-dark(#f6f6f3,#111213) }}
main {{ margin:auto; max-width:32rem; padding:clamp(1rem,5vw,2.5rem);
border-radius:16px; border:1px solid light-dark(#e4e4df,#343639);
background:light-dark(white,#1b1c1f);color:light-dark(#222321,#f5f4ef) }}
strong {{ display:flex; align-items:center; gap:.5rem; font-size:1.25rem }}
code {{ background:light-dark(#f6f6f3,#111213); padding:.2em .4em; border-radius:5px }}
h1 {{ font-size:1.8rem; letter-spacing:-.04em; margin-bottom:0 }}
a,button {{ display:inline-block; text-decoration:none;
font:inherit; padding:.6rem 1rem; background:#bc400d; color:white;
border:0; border-radius:8px; cursor:pointer }}
a:hover,button:hover {{ background:#a93608 }}
</style><main><strong><img alt="" src="{icon}" width="34">Forge CI</strong>
{content}</main></html>""".encode()
