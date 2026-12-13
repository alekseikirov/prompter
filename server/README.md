# Prompter server

The owner's scripts, synced between devices, and the phone remote (WebSocket). Node 18+, Postgres.
One owner: devices log in once with `OWNER_PASSWORD`.
Without `DATABASE_URL` it keeps everything in memory (local runs and tests).

```bash
cd server && npm install && OWNER_PASSWORD=secret npm start      # http://localhost:8080
```

## Deploy on Railway

1. New Project → Deploy from GitHub repo → `alekseikirov/prompter`.
2. Service → Settings → Source → Root Directory: `server`. Railway runs `npm start` by itself.
3. In the project: New → Database → PostgreSQL.
4. Service → Variables → add `DATABASE_URL` = `${{Postgres.DATABASE_URL}}` (reference to the database)
   and `OWNER_PASSWORD` = the password for logging in on devices. Changing it later does not log devices out.
5. Service → Settings → Networking → Generate Domain. Health check: `GET /` answers `{"ok":true, "store":"postgres", "password":true}`.
6. Put the domain into `config.js` in the repo root: `window.PROMPTER_SERVER = window.PROMPTER_SERVER || 'https://<domain>';` and push to `main`.

Tables are created on start. One instance is enough: remote rooms and the list of open prompters live in memory
(a restart makes pages reconnect, nothing is lost). Wrong passwords: 10 per 15 minutes per address.
