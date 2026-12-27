# Forge CI

Milestone 2 adds optional GitHub App sign-in, signed webhooks, project permissions, synchronized pull requests and simulated check previews. See the [GitHub App guide](docs/github-app.md). The default remains local and unconfigured. Automatic CI, check publication, workers and VPS installation are still planned.

## Run locally

Use Linux, Make, uv with Python 3.12, Node 24.20.0 (see `apps/dashboard/.nvmrc`) and npm 11.19.0. Run from the repository root.

1. Run `make setup` to install locked dependencies and Chromium.
2. Run `make migrate` to create the local database and apply the baseline.
3. Start `make dev-api`. In a second terminal run `make dev-dashboard`.
4. Open [Overview](http://127.0.0.1:5173). Expect **Operational** and **database: ok**.

Stop each service with Ctrl+C. The development servers are for loopback use only.

```sh
curl -i http://127.0.0.1:8420/health/live
curl -i http://127.0.0.1:8420/health/ready
```

Liveness returns 200 independently of SQLite. Readiness returns 503 until migration, then 200. The dashboard checks every 15 seconds in the foreground. **Degraded** means a valid unavailable response. **Unreachable** includes connection errors, timeouts and malformed replies. For `database_unavailable` check the configured path and filesystem access. For `migration_history_unavailable` verify the installed package contains migrations. Back up existing data before upgrading. Never reset a database to fix a revision mismatch.

See [API docs](http://127.0.0.1:8420/docs) or [OpenAPI](http://127.0.0.1:8420/api/v1/openapi.json).

## Configuration

The API reads process variables first, then an optional `.env` in the working directory. Keep the same working directory for migrations and startup or use an absolute database path.

| Variable | Default | Meaning |
|---|---|---|
| FORGE_CI_ENVIRONMENT | development | development, test or production. Production disables interactive docs. |
| FORGE_CI_HOST | 127.0.0.1 | API bind address |
| FORGE_CI_PORT | 8420 | TCP port from 1 to 65535 |
| FORGE_CI_DATABASE_PATH | var/forge-ci/forge-ci.db | Local SQLite file |
| FORGE_CI_LOG_LEVEL | INFO | DEBUG, INFO, WARNING or ERROR |
| FORGE_CI_PUBLIC_BASE_URL | unset | HTTPS origin for GitHub sign-in and check links |
| FORGE_CI_GITHUB | unset | Private JSON configuration in the [GitHub guide](docs/github-app.md) |
| FORGE_CI_PROXY_TARGET | http://127.0.0.1:8420 | Vite process environment only. For port 9100 run `FORGE_CI_PROXY_TARGET=http://127.0.0.1:9100 make dev-dashboard`. |

## Verification

Run `make verify` after setup. Stop Vite first or set `TEST_WEB_PORT` to an unused loopback port. The live browser test creates its own environment, API, database and proxy. One proxy connection failure is intentional during recovery. If Chromium lacks system libraries, review `npm --prefix apps/dashboard exec -- playwright install --with-deps chromium` with the machine owner before installing OS packages.

| Command | Coverage |
|---|---|
| `make lint`, `make typecheck` | Python and dashboard static checks |
| `make test`, `make test-integration` | Python and dashboard unit tests, migrations and server checks |
| `make test-security` | Bandit static scan. Behavioral redaction checks run in the test suites. |
| `make build` | Dashboard bundle, Python source distribution and wheel |
| `make test-e2e` | Mocked Chromium navigation and real installed-wheel recovery |

The API lives under `apps/api`, shared Python schemas under `packages/contracts`, the React client under `apps/dashboard` and the installed-package harness under `scripts`. The dashboard is a separate build. See [architecture](docs/architecture.md) and [security](docs/security.md).
