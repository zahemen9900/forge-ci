<h1><img src="https://raw.githubusercontent.com/zahemen9900/forge-ci/main/apps/dashboard/public/forge.svg" alt="" width="36" align="center"> Forge CI</h1>

Run your GitHub Actions jobs on a VPS you already pay for.

Install one command on your computer and point it at your VPS. Then change `runs-on` in a workflow. Your other services on that VPS keep priority, and no port is opened.

> **Status: early.** Forge CI is available under the [MIT license](https://github.com/zahemen9900/forge-ci/blob/main/LICENSE). It runs real GitHub Actions jobs on Ubuntu 24.04. Debian 12 was only installed in a VM, and Ubuntu 22.04 is untested. See [what has been tested](https://github.com/zahemen9900/forge-ci/blob/main/docs/superpowers/plans/2026-12-27-forge-ci-v1.md#execution-record).

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/zahemen9900/forge-ci/main/docs/images/overview-dark.png">
  <img src="https://raw.githubusercontent.com/zahemen9900/forge-ci/main/docs/images/overview-light.png" alt="Forge CI showing the job that runs now, the queue and recent job durations, with sample data">
</picture>

## What you need

- A VPS with Ubuntu 22.04, Ubuntu 24.04 or Debian 12, on x86-64 with cgroup v2.
- At least 2 cores, 2 GiB of RAM and about 20 GiB of free disk.
- SSH access with `sudo`.
- Docker's own packages or no Docker at all. If `docker.io` from Ubuntu or Debian is installed, setup stops, because replacing it could stop your containers.
- A **private** GitHub repository. Public ones are refused because a stranger's pull request could run code on your VPS.

## Install

Use Linux, or WSL on Windows, with [uv](https://docs.astral.sh/uv/getting-started/installation/):

```sh
uv tool install --python 3.12 forge-ci
```

To update later:

```sh
forge update
```

It upgrades the command with uv, then brings your VPS and any [extra workers](#add-another-vps) to the same version. It keeps your limits, skips servers that are up to date and asks before it stops a running job. Version 0.1.3 and older do not have it yet, so run `uv tool upgrade forge-ci` once first.

Before each update, your main VPS saves a snapshot of the program, its data and its settings. If the update fails, go back with:

```sh
forge update --undo
```

Snapshots stay on the VPS, so they do not help if you lose it. Read about [what a snapshot holds](https://github.com/zahemen9900/forge-ci/blob/main/docs/architecture.md#snapshots).

## Set it up

```sh
forge
```

It asks how you log in to your VPS, shows what CI would be allowed to use, installs after you agree, connects GitHub in your browser and opens the dashboard. Paste an address or your whole `ssh` command. Run `forge` again to see the [commands](#commands) you need day to day.

<img src="https://raw.githubusercontent.com/zahemen9900/forge-ci/main/docs/images/setup.png" alt="The forge command connected to a VPS, showing its system and the processor, memory and disk that CI would be limited to" width="560">

To connect GitHub, pick your personal account or an organization on GitHub's own page, select private repositories, then confirm in the terminal. You never type a name. Run `forge github` to add another account later. Existing connections keep working. For an older installation, run `forge update` first. Read about [who can install the app](https://github.com/zahemen9900/forge-ci/blob/main/docs/security.md#the-app-is-public).

Then change one line in a workflow:

```yaml
runs-on: [self-hosted, forge]
```

Or choose **Run CI on a new project** in the dashboard. Pick a repository and copy the prompt to your own coding agent. The agent opens a pull request from the `forge-ci/setup` branch, and the page shows that pull request, its jobs and how long they take. Forge CI itself never writes to your repositories.

Remove steps that store npm or pip downloads with `actions/cache` or `cache: npm`. Forge already keeps those downloads on the VPS, and fetching a large cache from GitHub can take longer than the job.

## Use the dashboard

`forge open` opens it in your browser and keeps it running after you close the terminal. After a restart of your computer, run it again.

| Page | What you can do there |
|---|---|
| **Overview** | See the job that runs now, the queue and how long recent jobs took |
| **Runs** | Search all jobs, or choose a workflow to see it as a graph that you can move and zoom |
| **Pull requests** | See open pull requests, and closed ones that ran here, with their runs |
| **Workers** | Choose a server to see its state, storage, network use and recent jobs. Administrators can pause, drain, add or remove one. |
| **Settings** | Change the theme and see every connected repository. The menu in the sidebar lists only those where CI has run. |

**Open run** fills the page with one run. Choose a job in the graph for its log, the time left or taken, and the server it ran on. Select a step for its output or **All logs** for the whole job. The page address keeps the run and the job, so you can bookmark them. While a job runs, Forge checks GitHub for its log every 15 seconds. If the log is still processing or has expired, the link to GitHub stays available.

- GitHub does not say which job waits for which, so the lines in a graph are worked out from job times. One can be wrong.
- Only jobs that use Forge are listed, for 30 days. GitHub keeps its own history.

## Add another VPS

One VPS runs one job at a time. Add more to run jobs and matrix shards side by side:

```sh
forge workers add
```

It asks how you log in to the new VPS, shows what CI may use there and installs after you agree. Or choose **Add worker** on the **Workers** page, which gives you the command and follows the installation. The page never asks for a server login.

Every worker takes jobs from all enabled repositories. Nothing changes in your workflows. Your main VPS keeps an SSH connection to each worker, so it must be able to reach the worker's SSH port. No other port is opened. Use `--address` if the main VPS needs another address than you do.

When several servers are free, your main VPS takes the next job and the others take what is left. To change that, open a server on the **Workers** page and choose **Prefer**, or **Stop preferring** to let any free server go first.

Each worker has its own caches, so the first job of a repository on a new worker is slower. Read about [what the connection allows](https://github.com/zahemen9900/forge-ci/blob/main/docs/security.md#extra-workers).

## Commands

Every command explains its options with `--help`.

| Command | What it does |
|---|---|
| `forge` | Set up Forge CI the first time. Later, show the commands you need day to day. |
| `forge open` | Open the dashboard. `--no-browser` only prints the sign-in link, and `--local-port` picks the port. |
| `forge close` | Stop the dashboard on your computer. CI keeps running. |
| `forge status` | Show services and recent messages |
| `forge update` | Update the command, your VPS and extra workers. `--servers-only` keeps the version on your computer. `--undo` returns your main VPS to the version before. |
| `forge setup` | Go through setup again to change limits or use another VPS |
| `forge github` | Pick a personal account or organization on GitHub and select repositories |
| `forge repos` | Refresh the list after you change the app's repositories on GitHub. `--all` shows every name. |
| `forge uninstall` | Remove Forge CI from the VPS. `--purge` deletes history and credentials too. |

For [extra workers](#add-another-vps):

| Command | What it does |
|---|---|
| `forge workers` | Show every worker and whether it is online |
| `forge workers add` | Add a VPS. `--name` sets its name in the dashboard. |
| `forge workers upgrade` | Bring them to the version of your command. `forge update` does this too. |
| `forge workers remove NAME` | Stop new jobs there and uninstall it. Works for a VPS that is gone too. |

For scripts and a [hosted dashboard](https://github.com/zahemen9900/forge-ci/blob/main/docs/hosting.md):

| Command | What it does |
|---|---|
| `forge check me@my-vps` | Report what setup would do, without changing the VPS |
| `forge connect me@my-vps --yes` | Install without questions. Run it again to upgrade or resize. |
| `forge github --organization NAME --admin YOUR-LOGIN` | Start a private app for one organization |
| `forge host cloudflare` or `forge host vercel` | Prepare a dashboard with GitHub sign-in. Needs `--url` and `--vps-url`. |
| `forge public-url URL` | Allow GitHub sign-in at a hosted address |

`forge check`, `forge connect` and `forge workers add` accept `--port` and `--identity` for SSH, and `--memory-mb`, `--cpus`, `--disk-gb` and `--reserve-gb` for the limits. `forge connect` keeps the limits you do not change, and the runner disk keeps its first size.

## What a job gets

Each job runs on Ubuntu with GitHub's own runner. Git, the GitHub CLI, Python 3, uv, Node 22 and 24, ffmpeg, jq and a C compiler are installed. Other versions come from the usual `setup-` actions.

Downloads and build caches of common tools stay on the VPS, separately for each repository. These include npm, pnpm, Yarn, pip, uv, Go, Cargo, Gradle, Maven, Playwright and Turborepo. See the [full list](https://github.com/zahemen9900/forge-ci/blob/main/docs/worker-runtime.md#what-the-worker-checks).

## Limits of this version

- No Docker inside jobs, so `services:`, `container:` and `docker build` steps do not work.
- Each VPS runs one job at a time. [Add another](#add-another-vps) for parallel jobs.
- Linux x86-64 jobs only. Keep Windows and macOS jobs on GitHub.
- Jobs share the VPS kernel. Use it for people you trust, not for hostile code.

## How it works

The API, scheduler and worker run on the VPS and ask GitHub for queued jobs. Each job gets a new container that is deleted afterwards. Your computer is only needed to look at the dashboard. Read more about the [architecture](https://github.com/zahemen9900/forge-ci/blob/main/docs/architecture.md), [security](https://github.com/zahemen9900/forge-ci/blob/main/docs/security.md) and [worker](https://github.com/zahemen9900/forge-ci/blob/main/docs/worker-runtime.md).

## Develop

Use Linux, Make, rsync, `bubblewrap`, `busybox-static`, uv with Python 3.12, Node 24.20.0 (see `apps/dashboard/.nvmrc`) and npm 11.19.0.

1. Run `make setup` to install locked dependencies and Chromium.
2. Run `make migrate` to create the local database.
3. Start `make dev-api`. In a second terminal run `make dev-dashboard`.
4. Open [Overview](http://127.0.0.1:5173). Expect **Operational** and **database: ok**.
5. To try the dashboard with sample data and no API, run `npm run demo` in `apps/dashboard`.
6. Run `make dashboard` once before setting up a VPS from a checkout. `uv tool install --editable .` then makes `forge` a normal command.

The API reads process variables first, then an optional `.env` in the working directory.

| Variable | Default | Meaning |
|---|---|---|
| FORGE_CI_ENVIRONMENT | development | development, test or production. Production disables interactive docs. |
| FORGE_CI_HOST | 127.0.0.1 | API bind address |
| FORGE_CI_PORT | 8420 | TCP port from 1 to 65535 |
| FORGE_CI_DATABASE_PATH | var/forge-ci/forge-ci.db | Local SQLite file |
| FORGE_CI_LOG_LEVEL | INFO | DEBUG, INFO, WARNING or ERROR |
| FORGE_CI_PUBLIC_BASE_URL | unset | HTTPS origin of a hosted dashboard |
| FORGE_CI_GITHUB | unset | Private JSON written by `forge github`. See the [GitHub guide](https://github.com/zahemen9900/forge-ci/blob/main/docs/github-app.md). |
| FORGE_CI_ACTIONS | unset | Private JSON written by the installer. Enables Actions jobs. |
| FORGE_CI_PROXY_TARGET | http://127.0.0.1:8420 | Vite process only. Where the development dashboard finds the API. |

`make verify` runs everything below. Stop Vite first or set `TEST_WEB_PORT` to an unused port.

| Command | Coverage |
|---|---|
| `make lint`, `make typecheck` | Python and dashboard static checks |
| `make test`, `make test-integration` | Unit tests, migrations and server checks |
| `make test-security` | Bandit static scan |
| `make build` | Dashboard and package, installed once to check it |
| `make test-e2e` | Browser tests, including recovery of an installed wheel |

To publish a version, see [releasing](https://github.com/zahemen9900/forge-ci/blob/main/docs/releasing.md).

Readiness returns 503 until the database is migrated. Never reset a database to fix a revision mismatch. Back it up before upgrading.
