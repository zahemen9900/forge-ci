# Extra workers

Add another VPS to an existing Forge CI, so independent jobs and matrix shards run side by side.

## Decisions

- **The login to a new VPS never leaves the owner's computer.** The dashboard asks for a name and an address, shows one `forge workers add` command and follows the result. It never asks for a password or key. The command does the work over SSH, as `forge setup` does.
- **A worker reaches the main VPS through SSH.** The API keeps listening on loopback only. No port, domain or certificate is added.
- **Each VPS still runs one job at a time.** More workers, not more slots, give parallel jobs.

## Adding a worker

1. `forge workers add` logs in to the new VPS and shows the same limits as `forge setup`.
2. The new VPS creates its own worker token and its own SSH key. Only the token's digest and the public key leave it.
3. The main VPS stores both in SQLite and writes the key for `forge-tunnel`, an account without a shell or password. The key can open one connection, to `127.0.0.1:8420`. It cannot run commands, listen on the main VPS or reach anything else there.
4. The main VPS's host keys travel through the owner's own SSH sessions, so the worker never trusts an unknown server.
5. The new VPS tests the connection before anything large is installed. A failure undoes step 3.
6. The installer runs without the API. A tunnel service offers the API on the worker's own `127.0.0.1:8420`, so the worker and its firewall rules need no change.

The API reads tokens from the table on each request. It is not restarted, and running jobs are not touched.

## Names

A name is lowercase letters, digits and dashes. `vps` is the main worker. Adding an existing name again replaces its token and key after a question. This is also how a worker is repaired.

## Removing and upgrading

`forge workers remove NAME` takes away access on the main VPS first, then uninstalls the worker. A VPS that no longer exists can still be removed. `forge workers upgrade` brings every worker to the version of the command. The API must accept older workers, because the main VPS is upgraded first.

## Errors

| Situation | Result |
|---|---|
| Main VPS is older than the command | Stop before any change and name `forge setup` |
| New VPS cannot reach the main VPS | Stop before installing. Suggest `--main-address` |
| Main SSH server refuses the account | Stop before installing. Name `AllowUsers`, `AllowGroups` and `AllowTcpForwarding` |
| New VPS already runs the API | Refuse. It would lose its own installation |
| `forge setup` on an extra worker | Refuse. It would lose its connection |
| Connection drops later | The tunnel reconnects. A job survives a gap of up to one minute |
