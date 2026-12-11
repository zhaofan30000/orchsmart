# Irrigation dashboard

The Next.js dashboard manages irrigation requests and displays probe readings. Its server connects to CouchDB. It forwards field operations to the FastAPI service on loopback. Browser clients use same-origin API routes and receive row labels in place of probe identifiers.

## Configuration

Install the field runtime and CouchDB as described in the root README. Install the additional Python packages in the environment used by the field API.

```sh
python -m pip install fastapi uvicorn pandas CouchDB
mkdir -p "$HOME/.config/orchsmart"
(umask 077; touch "$HOME/.config/orchsmart/web.env")
```

On a new installation, populate `~/.config/orchsmart/web.env` with one `NAME=value` per line. If the file already exists, edit it in place. Keep it readable only by the service account. Both servers read this configuration.

| Variable | Purpose |
| --- | --- |
| `COUCH_DB_USER`, `COUCH_DB_PASS` | CouchDB account with access to `app_users`, `aquaspy_data`, `site_settings`, `weekly_irr_settings` and `irrigation_schedules`. |
| `JWT_SECRET` | Session signing secret of at least 32 bytes. Generate a new value locally with `openssl rand -hex 32`. |
| `ORCHSMART_ROW{N}_SITE_ID` | Same per-row probe identifiers used by the field services. Set them for rows 1, 2, 3, 5, 7, 8 and 9 to display all seven rows. Rows without a configured probe are omitted. |
| `COUCH_DB_URL` | CouchDB base URL, defaults to `http://localhost:5984`. Supply credentials separately. |
| `ORCHSMART_PYTHON` | Absolute path to the field Python interpreter for systemd. Defaults to `python3`. |
| `ORCHSMART_API_PORT`, `ORCHSMART_API_URL` | Optional overrides. FastAPI binds to loopback port 8000 by default. If changing the port, set the Next.js server's URL to match. |
| `ORCHSMART_ALLOW_SIGNUP` | Set to `true` during operator enrollment on a restricted dashboard. Disable after creating the required accounts. Existing accounts can sign in while enrollment is closed. |

The field API invokes the shared valve scheduler and OFF scripts from the same checkout. Those scripts use the field runtime configuration described in the root README. The field API is intended to be accessible only from the dashboard server.

## Start the services

Install the Python API user service from a checkout at `~/code/OrchSmart`. Adjust `ExecStart` in the installed unit if the checkout is elsewhere.

```sh
cd "$HOME/code/OrchSmart"
mkdir -p "$HOME/.config/systemd/user"
cp code/web/systemd/ucm-kare-backend.service "$HOME/.config/systemd/user/"
systemctl --user daemon-reload
systemctl --user enable --now ucm-kare-backend.service
```

Install the dashboard with Node.js 20 and npm. Use an HTTPS reverse proxy for a production dashboard. Session cookies are secure in production. For local development, use `npm run dev` on a trusted host.

```sh
cd "$HOME/code/OrchSmart/code/web/ucm-kearney"
npm ci --legacy-peer-deps
set -a
. "$HOME/.config/orchsmart/web.env"
set +a
npm run build
npm start -- --hostname localhost
```
