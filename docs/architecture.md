# Forge CI architecture

## Implemented in Milestone 1

Forge CI is an independent CI service for GitHub-hosted projects. This first slice runs on one developer machine. It does not host Git, deploy applications, train models or publish packages.

The React dashboard polls `/health/ready` through Vite's same-origin proxy. A request times out after five seconds. A failed poll clears previous success. FastAPI serves shared Pydantic response models and exposes OpenAPI at `/api/v1/openapi.json`. The API and dashboard tests consume the same checked-in health fixtures. Review any schema change against both clients.

The API factory creates a lazy SQLAlchemy engine and session factory. Each probe opens a fresh existing-file connection in a worker thread. Liveness needs no database. Readiness checks SQLite connectivity, exact revision heads and WAL mode without provisioning schema. SQLite may manage its own WAL and shared-memory sidecars. A successful check cannot guarantee a future write. The empty baseline records a schema revision only.

The migration CLI provisions directories and files, negotiates WAL and runs packaged Alembic revisions. Each connection enables foreign keys and a five-second busy timeout. The installed-wheel test checks migration and recovery from outside the checkout.

## Milestone 2 integration

The GitHub inbox commits a receipt and one normalized delivery per matched project before acknowledging an accepted event. The signed delivery records the head, base, ref and a digest of the configured lane list where applicable. This digest identifies preview configuration only. A lifespan consumer claims work using SQLite RETURNING, reads current open PRs using repository-scoped installation tokens and commits the resulting snapshot under a generation fence. Removal and suspension invalidate earlier claims. Late PR notifications reconcile against provider state. Previously observed PRs missing from the open snapshot become closed.

The PR list reports the head SHA, never a synthetic merge. Executed SHA stays null. Eligible events create local queued-check payloads. The simulated Checks transport exercises creation, progress and completion in tests only. No check is published. Pipeline scheduling, source staging, push and PR execution deduplication and the reporting outbox remain future work. See the [integration guide](github-app.md).

## Planned execution path

1. A GitHub App validates signed deliveries. Persist the event before acknowledgement and associate the repository, installation, PR, head, base, executed SHA and reviewed pipeline digest. Initial checks cover the exact head commit. Show merge-result checks separately if added.
2. Resolve an approved pipeline, expand matrices and persist dependencies. Share execution across push and PR only when source, trust and pipeline context match. Cancel obsolete PR work without canceling independent tag runs.
3. A worker authenticates to a narrow pull API. Claim a job atomically with an attempt ID, expiry and heartbeats. Fence expired attempts so a resumed worker cannot overwrite a retry. Distinguish timeouts, cancellation, dependency skips, infrastructure failures and test failures.
4. A trusted fetcher stages credential-free source. The worker executes in a fresh restricted container. Collect redacted log segments, typed outputs, JUnit and private artifacts. Preserve attempts and require complete evidence before success.
5. A durable outbox retries GitHub Checks updates independently of execution. The authenticated dashboard and future MCP adapter use the same scoped REST API. No remote shell is exposed.

Use short transactions, foreign keys and explicit migrations. Keep job claims and idempotency constraints behind a database interface. Test concurrent claims, lease recovery and outbox delivery before moving from local SQLite to PostgreSQL. Store large payloads separately from metadata.

## Planned Signify coverage

Start with SDK quality, Python 3.12 SDK tests, Bandit, frontend validation, npm audit, backend tests with disposable Redis and pip-audit. Follow with the Python 3.10–3.14 SDK matrix, commercial contracts, wheel checks and provenance. Then add lightweight Text2Sign, Sign2Text, retrieval contracts and credential-free adapter checks. Measure the pinned retrieval image on a disposable builder before admitting container comparisons.

Compare each lane to the latest upstream definitions. Preserve the existing SDK publication bridge and managed research receipt gates until equivalent evidence is independently verified and cutover authorized. See the [milestone roadmap](superpowers/plans/2026-12-27-forge-ci-platform.md#roadmap-after-milestone-1) and the operator-held design brief, sections 14–15.

## Planned installation and capacity

Provide versioned Linux bundles with separate control-plane and worker roles, configurable loopback endpoints, systemd units and optional existing HTTPS ingress. Validate Ubuntu and Debian on disposable machines. Require dry-run checks, repeatable installation, backup and restore, compatible rollback and state-preserving uninstall. No provider dependency is required.

The proposed shared-host worker starts with one trusted job, two CPU cores and 5 GiB aggregate memory. Pause admission under 7 GiB available memory or if the 50 GiB free-space reserve cannot be met. Enforce a 30 GiB total disk budget including 8 GiB dependency cache, 4 GiB artifacts, 1 GiB logs and 17 GiB images and workspaces. Expire unused caches and ordinary artifacts after seven days and logs after fourteen. Evict least recently used entries within trust domains. Reserve retained release evidence separately. Refuse new work if limits cannot be enforced.
