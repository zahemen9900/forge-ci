# Extra workers

Add another VPS to an existing Forge CI, so independent jobs and matrix shards run side by side.

## Decisions

- **The login to a new VPS never leaves the owner's computer.** The dashboard asks for a name and an address, shows one `forge workers add` command and follows the result. It never asks for a password or key. The command does the work over SSH, as `forge setup` does.
- **The two servers are joined by SSH, and the main VPS connects out to the worker.** The API keeps listening on loopback only. No port, domain or certificate is added, and the main VPS, which may run production services, accepts no new login. The cost is that a worker behind a home router needs a reachable SSH port.
- **Each VPS still runs one job at a time.** More workers, not more slots, give parallel jobs.

## Adding a worker

1. `forge workers add` logs in to the new VPS and shows the same limits as `forge setup`.
2. The main VPS creates one SSH key for all its workers. The new VPS accepts it for `forge-tunnel`, an account without a password. The key can listen on `127.0.0.1:8420` there. It cannot open a shell or reach anything else.
3. The new VPS creates its own worker token. Only the digest leaves it, together with its SSH host keys. They travel through the owner's own SSH sessions, so the main VPS never trusts an unknown server.
4. The main VPS tries the connection before anything is saved or installed. Then it stores the digest in SQLite and starts `forge-ci-tunnel@NAME`.
5. The installer runs on the new VPS without the API. The tunnel offers the API on the worker's own `127.0.0.1:8420`, so the worker and its firewall rules need no change.

After a network failure, the worker's SSH server can hold the old connection and its port for minutes. The key's one fixed command closes such connections, and the tunnel runs it before each start.

The API reads tokens from the table on each request. It is not restarted, and running jobs are not touched.

## Names

A name is lowercase letters, digits and dashes. `vps` is the main worker. Adding an existing name again replaces it after a question. This is also how a worker is repaired.

## Removing and upgrading

`forge workers remove NAME` takes away access on the main VPS first, then uninstalls the worker. A VPS that no longer exists can still be removed. `forge workers upgrade` brings every worker to the version of the command. The API must accept older workers, because the main VPS is upgraded first.

## Errors

| Situation | Result |
|---|---|
| Main VPS is older than the command | Stop before any change and name `forge setup` |
| Main VPS cannot reach the new one | Stop before installing. Suggest `--address` |
| The new VPS refuses the account | Stop before installing. Name `AllowUsers`, `AllowGroups` and `AllowTcpForwarding` |
| New VPS already runs the API | Refuse. It would lose its own installation |
| `forge setup` on an extra worker | Refuse. It would lose its connection |
| Connection drops later | The tunnel reconnects. A job survives a gap of up to one minute |
