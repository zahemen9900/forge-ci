# GitHub integration pilot guide

Milestone 2 is verified locally using signed synthetic deliveries, a generated temporary RSA key, mocked provider responses and Chromium fixtures. No live registration, webhook, GitHub Checks write, runner execution or deployment has been verified. Keep the integration disabled until the operator approves those steps.

## Local verification

1. Run `make setup` and `make migrate`. Existing baseline databases upgrade to `0002_github`. Back up persistent databases before changes. Downgrading to the baseline drops all integration tables.
2. Leave `FORGE_CI_GITHUB` unset to keep the foundation dashboard. The webhook returns 503 and no provider consumer starts.
3. Run `uv run pytest apps/api/tests/test_github.py -q` for signed requests, permissions and the durable consumer. Run `make verify` for the full suite. Set `TEST_WEB_PORT` to an unused port if a dashboard is open.

## After explicit approval

Use one GitHub App on selected repositories only. Plan metadata, contents and pull requests read permissions. The current snapshot client requests only pull request read access for a single repository. Checks write access is for a later approved publishing pilot. Do not grant administration, Actions or deployment rights. Subscribe to push, pull_request, installation and installation_repositories events. Check rerun handling is limited to rerequests for the configured App. Other check notifications are ignored.

Use a single trusted HTTPS origin serving the built dashboard with SPA fallback and proxying `/api/`, `/health/` and `/webhooks/` to the control plane. Preserve request bytes, disable query logging, and rate-limit sign-in and webhook requests. Do not expose the Vite development server. Configure the App callback as `/api/v1/auth/callback` and webhook as `/webhooks/github` on that origin. Request JSON deliveries. Never put the callback behind a proxy that logs OAuth codes.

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

Sign in through `GET /api/v1/auth/github`. The callback exchanges a one-time challenge for identity, discards the provider token and redirects to Pull requests. A maintainer or administrator can request an initial refresh. An installation or PR event also starts synchronization. Refresh queues an authoritative snapshot, so the list may take a few seconds to update.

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

The initial implementation stores event identities and audit metadata locally. Plan retention and backup before any sustained live intake. Restrict database file and parent directory permissions. Verify real OAuth, App permissions, signed deliveries, revocation and provider limits in an approved private sandbox before exposing this service.
