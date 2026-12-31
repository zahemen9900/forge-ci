# GitHub App guide

`forge github` creates one GitHub App that you own, stores its key on your VPS and enables the private repositories you select. This page explains the settings behind it.

| Permission | Why |
|---|---|
| Actions: read | Read jobs, steps and log output |
| Administration: write | GitHub requires this to add a repository runner |
| Pull requests: read | Show open pull requests, and closed ones that ran here |
| Metadata: read | Required by GitHub |

Each token that can read jobs or add a runner covers one repository. To notice pushes quickly, Forge CI also uses a token that covers every repository you selected in an account but can read only metadata, such as names and dates. The dashboard's pull request reads ask for pull request access only. Webhooks are off because the VPS polls. The automated tests use a simulated GitHub.

## Connect accounts

1. Run `forge github` in a terminal. The first time, GitHub asks you to create the app. Do this while signed in to your personal account, which then manages Forge CI.
2. GitHub lists your personal account and your organizations. Pick one and select only private repositories whose contributors you trust. If you do not own an organization, GitHub may ask its owner to approve the app first. Run `forge github` again after they do.
3. Return to the terminal and press Enter. GitHub confirms in the browser that it is you. Forge then connects your personal account, or asks before it connects an organization.
4. Answer yes to connect another account, or run `forge github` again later.

To change the selected repositories, run `forge github` and pick the account on GitHub again. If you changed them directly on GitHub, run `forge repos`. With more than 20 repositories it prints a count for each account. Use `forge repos --all` to see every name.

A push is usually noticed within about 15 seconds, even with hundreds of repositories. Forge CI checks five recently pushed repositories at a time, so a burst of pushes to many of them takes longer. In an account with more than 5,000 selected repositories, only the first 5,000 get this priority. Jobs that start without a push, such as scheduled or manual ones, can wait longer the first time a repository uses Forge CI: about 15 seconds for every five repositories. Select only the repositories you need to keep that short.

GitHub shows this list only for a public app, so other people can install the app too. Forge uses only the accounts you approved. See [security](security.md#the-app-is-public). If you remove the app from an account and install it again, approve it again with `forge github`.

The sign-in returns to `127.0.0.1` on one of the ports 8431 to 8435. Forge registers these addresses when it creates the app.

### Separate private apps

Older versions created one private app for each account. Those apps keep working and need no change. `forge github` then first asks whether to pick an account on GitHub or change the repositories of an account you already connected. If you also install the shared app on an account that has its own app, Forge ignores the second installation.

Forge recognises a connected account by its number, so renaming it on GitHub is fine. `forge repos` picks up the new name. Older versions could connect a renamed account twice. In that case the connection you added first keeps each repository that both can reach, and the other adds the rest. To tidy up, uninstall the extra app from the account on GitHub. Do not delete the app itself, because Forge still checks it at each refresh.

For scripts, or if you want GitHub itself to refuse every other account, use `forge github --organization NAME --admin YOUR-LOGIN`. It creates a private app for that organization. You still approve it in the browser, and then run `forge repos`.

The first app remains responsible for hosted sign-in and optional webhooks. Additional apps use polling. All repositories share the VPS and runner slot. One administrator manages all accounts. Organization membership by itself grants no dashboard access. Refresh replaces the repository list only after reading every approved account successfully. Public, suspended and deselected repositories are excluded.

## Manual configuration

You only need this section to run the API without the installer, or to receive webhooks. For webhooks, forward `/webhooks/github` unchanged to the API over HTTPS and subscribe to push, pull_request, installation and installation_repositories events.

Set `FORGE_CI_PUBLIC_BASE_URL` to the HTTPS origin without a path. Inject `FORGE_CI_GITHUB` as one JSON object from a private service environment or secret store. The following illustrates its shape with placeholders. Never store populated settings in source control or browser variables.

```json
{
  "app_id": 123,
  "client_id": "<GitHub App client ID>",
  "client_secret": "<GitHub App user authorization secret>",
  "webhook_secret": "<random secret of at least 32 characters>",
  "private_key": "/etc/forge-ci/github-app.pem",
  "projects": [
    {
      "id": 456,
      "name": "example/repository",
      "installation": 789,
      "lanes": ["SDK quality", "Frontend"],
      "members": {"101": "administrator", "102": "maintainer", "103": "viewer"}
    }
  ]
}
```

Use numeric GitHub repository, installation and user IDs from the authorized account. Keep lane names unique. Restrict the RSA key to the API service account. Use one API process per database. Restart after configuration changes. Without a key, deliveries stay in the inbox. Without OAuth credentials, no new sign-in can start. No default users or development bypass exist.

## Access and recovery

`forge open` signs you in with a one-use local link. A hosted dashboard signs in through `GET /api/v1/auth/github`. The callback exchanges a one-time challenge for identity, discards the provider token and redirects to Pull requests. A maintainer or administrator can request an initial refresh. An installation or PR event also starts synchronization. Refresh queues an authoritative snapshot, so the list may take a few seconds to update.

All routes below use `/api/v1`. Use the secure session cookie for browser access. Supply the configured Origin and the session CSRF value in `X-CSRF-Token` on browser mutations. Sign out with `POST /auth/logout`. Never paste tokens into URLs or logs.

| Operation | Access |
|---|---|
| GET /session | Browser state for the current session |
| GET /projects and /projects/{id} | Current member's allowlisted projects and sync status |
| GET /projects/{id}/pulls?limit=50&offset=0&state=open | Active repository, PRs by descending number with their newest runs, up to 100 per page. `state` is `open`, `closed` or `all`. Closed PRs are listed while a run of theirs is kept, usually 30 days. The newest job of a repository is kept longer. |
| GET /projects/{id}/pulls/{number} | Active repository, including previously observed closed PRs |
| GET /projects/{id}/pulls/{number}/detail | Active repository, live PR description, commits, changed files & diffs, reviews, and comments merged with local Forge CI runs and jobs (parallel GitHub reads, short TTL + ETag cache, `?refresh=1` to revalidate immediately, scoped to `pull_requests: read`, falls back to local data if GitHub is unavailable) |
| POST /projects/{id}/sync | Maintainer or administrator. Reuse Idempotency-Key on retry. |
| GET or POST /projects/{id}/credentials | Administrator browser session. POST accepts a scope of read or sync. |
| POST /projects/{id}/credentials/{key}/rotate or DELETE /projects/{id}/credentials/{key} | Administrator browser session |

The issue and rotation responses contain a one-time bearer value. Keep it in a secret manager. Send it only in Authorization as Bearer. Read tokens can list one repository and its PRs. Sync adds refresh. Neither can manage credentials. Rotation revokes the old key atomically. If an issue response is lost, inspect the credential list and revoke the unused ID before issuing again.

Inspect project sync status after a failed request. Pending work retries transient failures up to five attempts with backoff and installation-wide cooldowns for provider rate limits. An expired processing lease is eligible after 180 seconds. Explicit access denial hides cached PRs. Check installation permissions, repository ID, current full name and key access, then request a new refresh. A repeated delivery ID cannot enqueue the same event again. The snapshot limit is 50 pages of 100 PRs. Incomplete fetches never replace the previous snapshot.

The database keeps event identities and audit records. Back it up and keep its folder private.
