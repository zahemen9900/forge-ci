"""Serve the built dashboard from the API so both share one origin."""

from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, Response

STATIC = Path(__file__).with_name("static")
HEADERS = {
    "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data:; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; "
    "form-action 'self'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}
RESERVED = ("api", "internal", "webhooks", "health", "docs")


def install(app: FastAPI, root: Path | None = None) -> None:
    root = root or STATIC
    index = root / "index.html"
    if not index.is_file():
        return
    # Look names up in a fixed list. Request paths never reach the filesystem.
    files = {f.relative_to(root).as_posix(): f for f in root.rglob("*") if f.is_file()}

    @app.get("/{path:path}", include_in_schema=False)
    def page(request: Request, path: str) -> Response:
        if path.split("/")[0] in RESERVED:
            raise HTTPException(404)
        file = files.get(path)
        if file is None and "." in path.rsplit("/", 1)[-1]:
            raise HTTPException(404)
        cache = "public, max-age=31536000, immutable" if path.startswith("assets/") else "no-cache"
        return FileResponse(file or index, headers=HEADERS | {"Cache-Control": cache})
