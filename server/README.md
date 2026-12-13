# Prompter server

Sync of scripts between devices and the phone remote (WebSocket). Node 18+, Postgres.
Without `DATABASE_URL` it keeps everything in memory (local runs and tests).

```bash
cd server && npm install && npm start      # http://localhost:8080
```

## Deploy on Railway

1. New Project → Deploy from GitHub repo → `alekseikirov/prompter`.
2. Service → Settings → Source → Root Directory: `server`. Railway runs `npm start` by itself.
3. In the project: New → Database → PostgreSQL.
4. Service → Variables → add `DATABASE_URL` = `${{Postgres.DATABASE_URL}}` (reference to the database).
5. Service → Settings → Networking → Generate Domain. Health check: `GET /` answers `{"ok":true}`.
6. Put the domain into `config.js` in the repo root: `window.PROMPTER_SERVER = window.PROMPTER_SERVER || 'https://<domain>';` and push to `main`.

Tables are created on start. One instance is enough: pairing codes and remote rooms live in memory
(a restart drops live codes and makes pages reconnect, nothing else is lost).
