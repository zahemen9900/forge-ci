# Forge CI architecture

Everything that must keep working while your computer sleeps runs on the VPS.

| Part | Where | Job |
|---|---|---|
| `forge` command (`apps/cli`) | Your computer | Checks, installs and removes over SSH. Creates the GitHub App. Opens a tunnel to the dashboard. |
| API (`apps/api`) | VPS, account `forge-ci`, loopback port 8420 | Stores state in SQLite, talks to GitHub, serves the dashboard and hands out work. |
| Worker (`apps/worker`) | VPS, account `forge-runner` | Checks the host has room, starts one container per job, proves its limits and removes it. |
| Dashboard (`apps/dashboard`) | Served by the API, optionally [hosted](hosting.md) | Shows jobs, workers and storage. |
| Contracts (`packages/contracts`) | Shared | Request and response models. |

## A GitHub Actions job

1. The API polls each enabled repository for queued jobs labelled `forge`. Unchanged answers are cached with ETags. Repositories with unfinished jobs are read every cycle. The others take turns, five per cycle from each of three groups: pushed to in the last ten minutes, used Forge before, and the rest. One listing per 100 repositories shows the pushes.
2. The worker polls the API and reports whether the host has room. If it does and a job waits, the API asks GitHub for a just-in-time runner configuration. It works for one job and is never stored.
3. The worker starts a container and reads its real limits back from the kernel. Only then does it pass in the configuration, through stdin.
4. GitHub's own runner takes one job and exits. The worker deletes the container and reports the result.
5. GitHub keeps the logs. The inspector requests steps and job or step output for the selected repository and job. The API checks session access, repository visibility, run ID and commit before following a short-lived download link without forwarding credentials. The preview is redacted on a best-effort basis, limited to the first 512 KiB and never written to SQLite. Do not print secrets in workflows.

A runner that gets no job in two minutes is stopped. After a crash, the worker removes containers left on its own Docker daemon, and the API deletes the unused runner from GitHub.

## Extra workers

`forge workers add` installs only the worker on another VPS. `forge-ci-tunnel@NAME` on the main VPS keeps an SSH connection to it and offers the API on the worker's own `127.0.0.1:8420`. The worker therefore runs unchanged, with the same address and firewall rules. Its token is in SQLite, so adding or removing one restarts nothing.

Each free worker asks for the next job. One can be preferred, at first the main VPS: while it is free, the others leave one waiting job for it and take the rest. They do not wait for one that is paused, short of resources, silent for 15 seconds or that failed to run a job in the last two minutes. The API never starts more runners for a repository than it has waiting jobs. If a connection drops, the tunnel tries again every few seconds. A job survives a gap of up to one minute.

## Native pipelines

The API also contains its own pipeline engine with approvals, dependencies, retries, live logs and artifacts. Jobs run without network access from an operator-defined pipeline list. It is off by default, and automatic triggers and published checks are not built. Set `FORGE_WORKER_NATIVE=1` on the worker to try it. See the [worker protocol](worker-protocol.md). Both engines share one job slot.

## Storage

SQLite in WAL mode holds state. Use one API process per database. Migrations are explicit and run before the API starts. Native job logs and artifacts are files beside the database with size limits and retention. Docker data, workspaces and dependency caches live on a separate fixed-size filesystem, so a job cannot fill the host disk.

GitHub keeps the logs and artifacts of Actions jobs. What a repository stores on a worker is its cache volume. The files belong to the container's accounts, so the worker asks its Docker daemon to add up their sizes. It does this in the background at start-up and after jobs, when no job is waiting. The answer is the sum of file sizes, and many small files take more disk than that.

For network use, the worker reads the counters of the job container's own network interface until the container stops. They include everything the job sends and receives, such as checkouts, packages and log uploads. They leave out image downloads, the worker's own requests and up to the last fifth of a second. SQLite keeps the sizes per worker and the network use per runner, for 30 days.

## Snapshots

An older version cannot start on a database that a newer version has changed. So the installer saves the old state before its first change, on the main VPS only:

- the database, through SQLite's own backup, so the API keeps running
- `/etc/forge-ci`, with the GitHub App's key and the connections to extra workers
- the installed program and its service files, so going back downloads nothing

It is about 75 MB plus the database, in `/var/lib/forge-ci-snapshots/VERSION`. The last three versions are kept. If there is no room or the database is damaged, the update stops before it changes anything. After a failed update, trying again keeps the snapshot from before the first try. Changing the limits with `forge setup` saves one too.

`forge update --undo` stops the services, puts everything from the snapshot back and starts the older version. If it is interrupted, the same command continues. After a successful update it returns to the version before that. It does not change the runner disk, the caches, the version on your computer or the extra workers. It refuses while an extra worker runs a newer version than the main VPS would, because the older API may not understand it.

Runs, accounts and workers from after the snapshot are gone from the dashboard. The API reads open jobs from GitHub again. The data from just before the undo is kept in `/var/lib/forge-ci-snapshots/undone`, until the next undo.

## GitHub

The App's private key stays with the API account. An app that any account can install carries a list of approved accounts, and the API refuses to load a repository outside it. Tokens are short-lived. A token that can read jobs or add a runner is limited to one repository. The listing token covers the installation but can read metadata only. Pull requests are read by polling. Signed webhooks are supported but optional. See the [GitHub guide](github-app.md).
