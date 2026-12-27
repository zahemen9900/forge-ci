# Forge pull worker

**Deployment is pending disposable-VM qualification.** The local namespace test only runs a fixed fixture. It cannot qualify Docker, systemd delegation, swap, storage or isolation on a production host. No installer, privileges, services or credentials are provisioned here.

## Run in a prepared qualification environment

1. Use a dedicated non-root Linux account and rootless Docker daemon. Reserve that daemon for one Forge supervisor. Configure the operator's project and worker token digest on the API. Put the matching random bearer token (at least 32 printable non-space ASCII characters) in a private mode 0600 file outside all workspaces.
2. Supply the API origin over HTTPS with a certificate trusted by the worker. HTTP is allowed only on literal loopback. The client ignores environment proxies and does not follow redirects.
3. Run the installed package as the dedicated account. The worker holds an exclusive lock on the account's runtime directory and accepts one claim at a time.

```sh
export FORGE_API_URL=https://ci.example.test
export FORGE_WORKER_TOKEN_FILE=/etc/forge-ci/worker.token
export FORGE_WORKER_CAPABILITIES=linux
python -m forge_worker
```

The daemon registers even when runtime admission fails. A worker with missing credentials, invalid transport settings or no private runtime directory exits before registration. The readiness codes are listed below.

| Code | Meaning |
|---|---|
| ready | The supervisor can request work. Per-container checks still run before source enters the guest. |
| pressure | Available memory is below 7 GiB, host root has less than 50 GiB free, runtime store has less than 64 MiB free, or one-minute load exceeds host logical CPU count. |
| containment | Required socket, ownership, cgroup, storage or reservation checks could not be established. |
| runtime | A Docker operation failed or timed out. |

## Host and image requirements

- Use cgroup v2 with a systemd-managed `forge-ci.slice` under `forge.slice`. Both supervisor and rootless daemon must be descendants, as must the matching `docker-<full-id>.scope`. Require CPU quota at most two cores, memory.high at most 4 GiB, memory.max at most 5 GiB, zero swap, and CPU and I/O weights below 100. Put all CI services, including the API and runtime helpers, under that aggregate budget on a shared machine. Qualification must verify those other services too. The worker checks its own, the daemon's and the job's hierarchy.
- Mount a dedicated filesystem at `/var/lib/forge-ci-worker` for Docker data and the worker's 32 MiB preallocated reserve. Its capacity cannot exceed 13 GiB. This leaves 4 GiB for the largest in-memory workspace and 13 GiB for logs, artifacts and caches within the 30 GiB policy. Put runtime image and snapshot storage on that filesystem. Verify external snapshotters, system logs, API quotas and physical host free space separately during host qualification. This worker neither fills a dependency cache nor runs global pruning.
- Provide `/usr/bin/docker` and an account-owned `/run/user/<uid>/docker.sock` served directly by rootless dockerd with systemd cgroups and seccomp. Preload reviewed images by full canonical repository digest. They must have no volumes or baked-in secrets and must provide `/bin/sleep`, `/bin/sh`, GNU `/bin/tar` and `/usr/bin/python3`. The supervisor disables pulls, health checks, CLI proxy forwarding and Docker logs. Dependency acquisition belongs outside execution.
- Jobs run as 65532 with a read-only root, no capabilities, no privilege escalation, private namespaces, loopback only, and a fresh size-limited tmpfs at `/work`. Workspace use counts toward memory. Before copying any source, the worker checks effective PID, CPU, memory and swap limits plus guest mounts, interfaces, namespace identities, seccomp, UID and capability state. A missing check fails the attempt. No job receives a host bind, worker environment or Docker socket.

## Lifecycle and evidence

The [worker protocol](worker-protocol.md) defines requests. A heartbeat renews the lease during source transfer, execution and collection. Local monotonic deadlines and the container's finite-lived PID 1 bound execution. HTTP 409 ends writes. A lost lease stops work, and the API owns expiry and requeue. Paused or draining workers finish existing leases and skip claims. On exit and before admission, cleanup targets only the dedicated daemon's containers labelled `org.forge-ci.worker=dedicated-v1`. Never share that label or daemon. After a hard crash the next start recovers remaining labelled containers.

The worker checks the full tar SHA-256 and reconstructs ordinary entries in memory, then streams them into the verified container. It sends complete lines with sequence numbers and marks truncation. The server handles durable redaction and retention. Each declared artifact and JUnit file is read inside the guest through directory-relative descriptors with symlink following disabled. Only single-link regular files up to 4 MiB qualify. Declared outputs must match `forge-outputs.json` exactly. A failed transfer or cleanup prevents success.

## Local checks

```sh
PYTHONPATH=apps/worker/src uv run --no-sync pytest -q apps/worker/tests
uv run --no-sync ruff check apps/worker
uv run --no-sync mypy --strict apps/worker/src apps/worker/tests
```

The integration test requires unprivileged user namespaces, Bubblewrap and static BusyBox. The adapter under `apps/worker/tests` accepts only the fixed `forge-smoke` command and known message bytes. It is excluded from the installed package. There is no production option for this adapter or for host execution.
