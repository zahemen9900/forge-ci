# Host the dashboard

This is optional. `forge open` already shows the dashboard on your computer without opening a port. Host it when you want to check CI from a phone or share it with a teammate.

Only the dashboard files are hosted. Jobs, history and credentials stay on the VPS. The host forwards API calls, so the browser sees one address and the sign-in cookie stays on it.

## Steps

1. Give the VPS an HTTPS address that forwards to `127.0.0.1:8420`. A [Cloudflare Tunnel](https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/) does this without opening a port. An existing HTTPS proxy also works. Turn off query-string logging for it, because sign-in codes arrive in the query string.
2. Generate the files. Use the address people will open and the address from step 1.

   ```sh
   forge host cloudflare --url https://ci.example.com --vps-url https://forge-api.example.com
   ```

   Use `forge host vercel` for Vercel.
3. In your GitHub App settings add `https://ci.example.com/api/v1/auth/callback` as a callback URL.
4. Run `forge public-url https://ci.example.com`.
5. Deploy from the generated folder with the command it prints.

Forge CI never deploys for you or changes DNS.

## Who can sign in

Only GitHub accounts listed for a project can sign in. `forge github` adds you as administrator. There are no passwords. A one-use link from `forge open` does not work on the hosted address, and a hosted session does not work locally.

To add a teammate, edit `members` for the project in `/etc/forge-ci/github.env` on the VPS, then restart `forge-ci-api`. Use their numeric GitHub ID with `viewer`, `maintainer` or `administrator`. `forge repos` keeps these entries.
