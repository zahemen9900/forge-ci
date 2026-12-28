# Security

## What this protects, and what it does not

Forge CI is for private repositories whose contributors you trust. It keeps their jobs from harming your other services by accident, and makes deliberate misuse harder. Containers share the VPS kernel, so a kernel exploit could escape. Do not run hostile code.

Anyone who can push a workflow to an enabled repository can run commands in a job container.

## Controls

| Risk | Control |
|---|---|
| A stranger runs code on the VPS | Public repositories and forks are refused, both when enabling and before each job. |
| A job reaches your other services | Host firewall rules reject traffic from the `forge-runner` account to loopback, private, link-local and the host's own addresses. DNS and the local API are the only exceptions. The worker tests this rule before each job and stops if it is missing. |
| A job uses up the VPS | One systemd slice has hard CPU, memory, swap and process limits and low priority. The worker reads the limits back from the kernel. Jobs wait when memory or disk is low. |
| A job fills the disk | Docker, workspaces and caches live on one preallocated filesystem. |
| A job reads the GitHub key | A separate account holds it. A job gets a configuration that works once. |
| One repository reads another's cache | Each has its own cache volume. |
| Someone opens the dashboard | The API listens on loopback only. A one-use link sent over SSH signs you in and expires in two minutes. |
| Someone opens a hosted dashboard | GitHub sign-in with PKCE, limited to listed accounts. Sign-in lasts seven days, and roles are checked on every request. Browser writes need an origin and CSRF check. |

Jobs may use `sudo` inside their container, because workflows expect it. That user maps to an unprivileged account on the host.

## Things to know

- A cache volume is shared by all branches of a repository. A collaborator could poison it for later jobs. For Cargo, Gradle and Maven only download folders are shared, so credentials saved in their settings files are not kept.
- Jobs can use the public internet, so a job can send out anything it can read, including the secrets its workflow receives.
- GitHub requires the Administration permission to add a repository runner. Protect root access to the VPS accordingly.
- The runner image is rebuilt weekly from GitHub's published `latest` tag, because GitHub rejects old runners. It is not pinned to a digest.
- The API stores session and credential values only as digests. Validation errors and logs use fixed messages without request contents.

## Remove access

Run `forge uninstall --purge`, then delete the App in your GitHub settings. To stop CI at once, suspend the App's installation on GitHub.
