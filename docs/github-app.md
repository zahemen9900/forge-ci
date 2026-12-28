# GitHub App guide

`forge github` creates a private GitHub App that you own, stores its key on your VPS and enables the private repositories you select. This page explains the settings behind it.

| Permission | Why |
|---|---|
| Actions: read | Read jobs, steps and log output |
| Administration: write | GitHub requires this to add a repository runner |
| Pull requests: read | Show open pull requests |
| Metadata: read | Required by GitHub |

Each token Forge CI requests covers one repository. The dashboard's pull request reads ask for pull request access only. Webhooks are off because the VPS polls. The automated tests use a simulated GitHub.

## Personal and organization repositories

1. Run `forge github` in a terminal. Choose personal repositories, organizations or both. Enter each organization name separately. For an organization-only setup, give your personal GitHub username as the Forge administrator.
2. Complete the browser prompts for each owner. Select only private repositories whose contributors you trust. If an organization requires approval, run `forge repos` after approval.
3. Later, use `forge github --organization NAME` to add another organization. For an existing app, change the selected repositories in GitHub's installation settings and run `forge repos`.

Each owner has a separate private app and signing key. The first app remains responsible for hosted sign-in and optional webhooks. Additional apps use polling. All repositories share the VPS and runner slot. The original administrator manages all installations. Organization membership by itself grants no dashboard access. Refresh replaces the repository list only after reading every installation successfully. Public, suspended and deselected repositories are excluded.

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
| GET /projects/{id}/pulls?limit=50&offset=0 | Active repository, open PRs by descending number, up to 100 per page |
| GET /projects/{id}/pulls/{number} | Active repository, including previously observed closed PRs |
| POST /projects/{id}/sync | Maintainer or administrator. Reuse Idempotency-Key on retry. |
| GET or POST /projects/{id}/credentials | Administrator browser session. POST accepts a scope of read or sync. |
| POST /projects/{id}/credentials/{key}/rotate or DELETE /projects/{id}/credentials/{key} | Administrator browser session |

The issue and rotation responses contain a one-time bearer value. Keep it in a secret manager. Send it only in Authorization as Bearer. Read tokens can list one repository and its PRs. Sync adds refresh. Neither can manage credentials. Rotation revokes the old key atomically. If an issue response is lost, inspect the credential list and revoke the unused ID before issuing again.

Inspect project sync status after a failed request. Pending work retries transient failures up to five attempts with backoff and installation-wide cooldowns for provider rate limits. An expired processing lease is eligible after 180 seconds. Explicit access denial hides cached PRs. Check installation permissions, repository ID, current full name and key access, then request a new refresh. A repeated delivery ID cannot enqueue the same event again. The snapshot limit is 50 pages of 100 PRs. Incomplete fetches never replace the previous snapshot.

The database keeps event identities and audit records. Back it up and keep its folder private.
