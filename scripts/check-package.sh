#!/usr/bin/env bash
# Install the built wheel as a user would, then check what it would send to a VPS.
set -euo pipefail
cd "$(dirname "$0")/.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
wheels=(dist/forge_ci-*.whl)
[ "${#wheels[@]}" -eq 1 ] || { echo "Expected one wheel in dist. Remove old ones." >&2; exit 1; }
wheel=$(realpath "${wheels[0]}")
uv venv -q --python 3.12 "$work/user"
uv pip install -q --python "$work/user/bin/python" "$wheel"
cd "$work"
"$work/user/bin/forge" --help > /dev/null
"$work/user/bin/python" -I - "$wheel" "$work" <<'PY'
import sys
import zipfile
from pathlib import Path

from forge_cli import __main__ as cli

cli.require_build()
name, content = cli.wheel()
path = Path(sys.argv[2], name)
path.write_bytes(content)


def files(source):
    with zipfile.ZipFile(source) as archive:
        return {n: archive.read(n) for n in archive.namelist() if not n.endswith("/RECORD")}


built = files(sys.argv[1])
assert Path(sys.argv[1]).name == name, "the version changed"
assert files(path) == built, "the VPS would get different files"
for needed in ("forge_ci/static/index.html", "forge_cli/remote/requirements.txt"):
    assert needed in built, f"{needed} is missing. Run: make build"
PY
uv venv -q --python 3.12 "$work/vps"
uv pip install -q --python "$work/vps/bin/python" --no-deps "$work"/forge_ci-*.whl
test -f "$work"/vps/lib/python3.12/site-packages/forge_ci/static/index.html
echo "The package installs, and a VPS would get the same files."
