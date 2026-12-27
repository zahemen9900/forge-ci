# Security and trust boundaries

## Current local scope

The default configuration serves local health and an empty shell. GitHub integration requires explicit configuration. Signed events are limited to 2 MiB and verified before parsing. Repository access requires installation and repository bindings plus an allowlisted numeric GitHub user. Raw payloads are discarded after normalization. The database retains private PR metadata and must remain private. There is no executor. Keep the development servers on loopback.

OAuth uses a 10-minute one-use browser-bound PKCE challenge. Secure HttpOnly SameSite cookies expire after eight hours. Browser writes require origin and CSRF checks. Verified GitHub user tokens are discarded. High-entropy session and credential values are stored only as digests. Project keys expire in 30 days. Privileges are checked on each request. The audit table records sign-in, sign-out, refresh and credential mutations. See the [access guide](github-app.md).

The API validates request IDs and replaces malformed, duplicate or oversized values. IDs aid correlation and confer no authority. Validation responses use fixed messages and transport locations. Unexpected failures before response start return a generic envelope. The provided launcher disables access logging to avoid query-string capture. Do not add secrets to URLs, headers used as identifiers, error messages or log fields. Tests check both responses and server output with synthetic sentinels. Bandit is a static check only.

## Required controls before enabling CI

| Asset and threat | Planned enforcement and verification |
|---|---|
| Private source and GitHub permissions. Forged, replayed or reordered events | Validate raw-body signatures with constant-time comparison, check installation and repository IDs, deduplicate delivery IDs and reject stale events. Keep App keys in the control plane. Use short-lived read tokens in a trusted fetcher, verify exact SHA and remove credentials and Git metadata before staging. |
| Host and Work OS data. Malicious PRs, dependencies or compromised workers | Deny forks and untrusted sources by default. Bind approval to the source SHA and trusted pipeline version. Never accept privilege policy from a PR. Use separate service accounts, non-root containers, restricted mounts, capabilities and egress. Deny runtime sockets, host namespaces, private networks, metadata and production files. Use a dedicated builder for image operations and disposable VMs for untrusted work. |
| Service availability. Resource exhaustion or orphaned work | Enforce aggregate systemd and cgroup limits across descendants, hard storage boundaries, timeouts and admission checks. Test cancellation, pressure pauses and worker recovery on disposable infrastructure. Remove only owned resources. |
| Project data. Cross-project reads or unauthorized retries | Authenticate users with GitHub and explicit allowlists. Enforce project roles on every operation, secure HttpOnly SameSite cookies, CSRF checks, revocable scoped API credentials and audit records. Authenticate remote workers over encrypted links. Never provide arbitrary shell operations. |
| Logs, artifacts and caches. Leakage, traversal or poisoning | Redact before persistence, bound output, render plain text and restrict downloads. Reject unsafe names, symlinks and extraction paths. Bind content digests to immutable attempts. Partition caches by project, trust, runtime digest, architecture and dependency inputs. Test access across projects. |

Rootless containers still share a kernel. Hostinger runtime availability, cgroup delegation, egress restrictions, disk quotas and image headroom need verification before any pilot. Leave existing production services and release controls intact. No GitHub, DNS, provisioning or deployment changes are authorized by this document.
