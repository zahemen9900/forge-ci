# Forge worker

`forge connect` and `forge workers add` prepare everything on this page. Read it to understand what the worker requires, or why it reports that it is not ready.

The worker runs as `forge-runner` with its own rootless Docker daemon and takes one job at a time. It holds a lock, so a second copy cannot start.

| Variable | Meaning |
|---|---|
| FORGE_API_URL | API address. Plain HTTP is allowed only on literal loopback. |
| FORGE_WORKER_TOKEN_FILE | Token file with mode 0400 or 0600, owned by the worker |
| FORGE_WORKER_DISK_RESERVE_MB | Host disk that must stay free. The default is 10%, at least 5 GiB. |
| FORGE_WORKER_RUNNER_IMAGE | Image for Actions jobs. The default is `forge-runner:local`. |
| FORGE_WORKER_NATIVE | Set to 1 to also run native pipelines |

| Code | Meaning |
|---|---|
| ready | The worker can take a job. The container is still checked before each job starts. |
| memory | Memory is low. Jobs wait. |
| disk | Disk space is low. Jobs wait. |
| busy | Other programs keep the processor busy. Jobs wait. |
| pressure | One of the three above, from a worker up to version 0.1.10 |
| containment | A limit, mount, account or firewall rule is missing. Jobs do not start. |
| runtime | A Docker operation failed or timed out |

## What the worker checks

- The worker, its Docker daemon and each job container sit under `forgeci.slice`. It has a CPU quota leaving at least one core for the host (up to `CPUS - 1`), a memory limit of at most 70% of host RAM, no swap and low CPU/I/O priority (`CPUWeight=10`, `IOWeight=10`).
- The account's own systemd slice has the CPU, memory and process controllers. Rootless Docker reads them there and silently drops a limit that is missing.
- `/var/lib/forge-ci-worker` is its own mounted filesystem and holds all Docker data.
- The worker's account cannot open a loopback connection, which proves the firewall rules are loaded.
- The job container's own process, CPU, memory and swap limits match what was asked for.

An Actions job runs GitHub's runner as UID 1001. It has internet access and a cache volume for its repository. It gets no host folder and no Docker socket.

The volume keeps downloads and incremental caches for npm, pnpm, Yarn, Corepack, Node V8 compile cache (`NODE_COMPILE_CACHE`), pip, uv, Go (`GOMODCACHE` and `GOCACHE`), Cargo, Gradle, Maven, Playwright, Turborepo, Ruff, Mypy, ccache, sccache and pre-commit. Node 22 LTS, Node 24 LTS, Corepack and uv are pre-installed in the runner image's own `/opt/hostedtoolcache` and `/usr/local/bin`, so `actions/setup-node` resolves locally while keeping every job's installed packages isolated. `/tmp` is mounted as an in-memory `tmpfs` (bounded by the container's cgroup memory limit), and each job's ephemeral `_work` directory lives on the cache filesystem so `pnpm` and `uv` can hardlink packages instead of copying them. Workflows that run `mvn install` also leave their own packages there. Other tools can use a folder under `/cache`. A job that sets its own cache location uses that instead.

The worker reports the size of each volume and the network use of each job to the API. See [Storage](architecture.md#storage). It measures volumes only while it has no job. If that fails, it writes `Cache size unknown` to its log and tries again after at least ten minutes. If it cannot read the network use of a job, that job has no figure. Neither stops it from taking jobs.

A native job runs as UID 65532 with a read-only root, no capabilities and no network. Its image must be pinned by digest and provide `/bin/sleep`, `/bin/sh`, GNU `/bin/tar` and `/usr/bin/python3`.

## Native job lifecycle and evidence

The [worker protocol](worker-protocol.md) defines requests. A heartbeat renews the lease during source transfer, execution and collection. Local monotonic deadlines and the container's finite-lived PID 1 bound execution. HTTP 409 ends writes. A lost lease stops work, and the API owns expiry and requeue. Paused or draining workers finish existing leases and skip claims. On exit and before admission, cleanup targets only the dedicated daemon's containers labelled `org.forge-ci.worker=dedicated-v1`. Never share that label or daemon. After a hard crash the next start recovers remaining labelled containers.

The worker checks the full tar SHA-256 and reconstructs ordinary entries in memory, then streams them into the verified container. It sends complete lines with sequence numbers and marks truncation. The server handles durable redaction and retention. Each declared artifact and JUnit file is read inside the guest through directory-relative descriptors with symlink following disabled. Only single-link regular files up to 4 MiB qualify. Declared outputs must match `forge-outputs.json` exactly. A failed transfer or cleanup prevents success.

## Local checks

```sh
PYTHONPATH=apps/worker/src uv run --no-sync pytest -q apps/worker/tests
uv run --no-sync ruff check apps/worker
uv run --no-sync mypy --strict apps/worker/src apps/worker/tests
```

The integration test requires unprivileged user namespaces, Bubblewrap and static BusyBox. The adapter under `apps/worker/tests` accepts only the fixed `forge-smoke` command and known message bytes. It is excluded from the installed package. There is no production option for this adapter or for host execution.
