#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
uv build --wheel --out-dir "$work"
uv export --locked --no-dev --no-emit-project --format requirements-txt > "$work/deps.txt"
uv venv --python 3.12 "$work/venv"
export TEST_PYTHON="$work/venv/bin/python" TEST_WORK="$work"
uv pip install --python "$TEST_PYTHON" -r "$work/deps.txt" "$work"/*.whl
unset PYTHONPATH
read -r api web < <("$TEST_PYTHON" -I - <<'PY'
import socket
with socket.socket() as api, socket.socket() as web:
    for sock in (api, web):
        sock.bind(("127.0.0.1",0))
    print(api.getsockname()[1], web.getsockname()[1])
PY
)
export TEST_WEB_PORT="$web" FORGE_CI_PROXY_TARGET="http://127.0.0.1:$api"
cd apps/dashboard
node_modules/.bin/playwright test --project=live
