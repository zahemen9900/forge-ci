# Security

## What this protects, and what it does not

Forge CI is for private repositories whose contributors you trust. It keeps their jobs from harming your other services by accident, and makes deliberate misuse harder. Containers share the VPS kernel, so a kernel exploit could escape. Do not run hostile code.

Anyone who can push a workflow to an enabled repository can run commands in a job container.

## Controls

| Risk | Control |
|---|---|
| A stranger runs code on the VPS | Public repositories and forks are refused, both when enabling and before each job. |
| A stranger installs your GitHub App | Forge uses only accounts the administrator approved. It checks the account at every refresh and before each job. |
| A job reaches your other services | Host firewall rules reject traffic from the `forge-runner` account to loopback, private, link-local and the host's own addresses. DNS and the local API are the only exceptions. The worker tests this rule before each job and stops if it is missing. |
| A job uses up the VPS | One systemd slice has hard CPU, memory, swap and process limits and low priority. The worker reads the limits back from the kernel. Jobs wait when memory or disk is low. |
| A job fills the disk | Docker, workspaces and caches live on one preallocated filesystem. |
| A job reads the GitHub key | A separate account holds it. A job gets a configuration that works once. |
| One repository reads another's cache | Each has its own cache volume. |
| Someone opens the dashboard | The API listens on loopback only. A one-use link sent over SSH signs you in and expires in two minutes. |
| Someone opens a hosted dashboard | GitHub sign-in with PKCE, limited to listed accounts. Sign-in lasts seven days, and roles are checked on every request. Browser writes need an origin and CSRF check. |

Jobs may use `sudo` inside their container, because workflows expect it. That user maps to an unprivileged account on the host.

## The app is public

GitHub shows a list of your accounts only for a public app. Anyone who finds the app's page can therefore install it and see who owns it. That gives Forge access to their repositories. It gives them no access to yours, to your VPS or to the dashboard.

GitHub does not keep strangers away from a public app, so Forge does:

- Installing the app does nothing by itself. The administrator has to approve the account in the terminal.
- To learn which installations are yours, Forge asks GitHub after you sign in as the administrator. It never uses an installation number from a browser address.
- GitHub also lists organizations where you are only a collaborator. Forge asks before it connects an organization, so say no to a name you do not expect.
- Forge stores the numeric account and installation. It reads only those at each refresh and never lists other installations. The API does not start with a repository outside them.
- Before each job, Forge checks again that the repository is private and still belongs to the approved account. Workflow runs from forks are refused.

One key covers every account you connect this way. GitHub does not let you make the app private while other accounts have it installed. If you prefer a private app and a separate key for each account, use [separate private apps](github-app.md#separate-private-apps).

## Extra workers

An extra worker runs jobs from every enabled repository, so use only a VPS that you control. Root there can read the source code and secrets of the jobs it runs.

- The main VPS connects to the worker over SSH, never the other way. It accepts no new login and opens no port.
- The connection uses its own key. On the worker, that key belongs to `forge-tunnel`, an account without a password. It cannot open a shell or reach another service. It can only listen on `127.0.0.1:8420`, or close its own older connections. `/etc/ssh/sshd_config.d/00-forge-ci.conf` holds the limits that a key cannot express, such as staying on that address when `GatewayPorts` is on. It applies to this account only.
- The worker's host keys arrive through your own SSH session, so the main VPS refuses a different server at that address.
- The worker creates its own token. The main VPS stores only the digest. `forge workers remove` deletes it first, so removal works even when the worker does not answer.
- The connection offers the worker the same API that `forge open` uses. Apart from its health check, every request there still needs a token or a session.
- Your computer keeps the login to each worker in `~/.config/forge-ci/workers.json`: an address and the path of a key, never a password. The main VPS and the dashboard never receive it.

## Things to know

- A cache volume is shared by all branches of a repository. A collaborator could poison it for later jobs. For Cargo, Gradle and Maven only download folders are shared, so credentials saved in their settings files are not kept.
- Jobs can use the public internet, so a job can send out anything it can read, including the secrets its workflow receives.
- GitHub requires the Administration permission to add a repository runner. Protect root access to the VPS accordingly.
- The runner image is rebuilt weekly from GitHub's published `latest` tag, because GitHub rejects old runners. It is not pinned to a digest.
- [Snapshots](architecture.md#snapshots) hold copies of the GitHub App's key and other credentials. Only root can read them. `forge uninstall` keeps them with the rest of your data, and `--purge` deletes them.
- `forge update --undo` also brings back accounts and extra workers that you removed after the snapshot. Remove them again if you use it.
- The API stores session and credential values only as digests. Validation errors and logs use fixed messages without request contents.

## Remove access

Run `forge uninstall --purge`, then delete each Forge App in your GitHub settings. To stop CI at once, suspend the App's installation on GitHub.
