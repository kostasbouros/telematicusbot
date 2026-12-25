# Eva data API: operations runbook

For the people who install, upgrade and run MatiX. Since API prompt 8 (cutover, 2026-12-14) MatiX is **two processes**:

| process | what it is | holds | never holds |
|---|---|---|---|
| **api** (`eva_api`, uvicorn, port 8000) | the only door to the database | `DB_PATH` (SQLite) or `DATABASE_URL` + `DATABASE_MIGRATOR_URL` / `DATABASE_BACKUP_URL` / `DATABASE_ADMIN_URL` (PostgreSQL), the SHA-256 hashes of the service tokens, `STAFF_*` allowlists | model provider keys, raw tokens |
| **app** (Streamlit, port 8501) | customer chat + staff portal | `EVA_API_URL`, `EVA_API_TOKEN` (chat), `EVA_API_ADMIN_TOKEN` (portal), provider keys (or set them in Admin > Settings: the portal value wins and reaches this process within seconds), the same `STAFF_*` values | **any** database variable: it refuses to start with `DB_PATH` (naming a file with data) or any `DATABASE_*URL` set (`boot_guard.py`); the message names the variable, never its value |

There is no direct mode any more: `DATA_ACCESS` is gone, and `store/` only talks HTTP. The API runs the schema
migrations, the first-run defaults (knowledge, screen texts) and the retention purge (at start-up, then daily).
Operator tools that need the database (`ops.py`, `evals/`, `tools/`) run **on the API host**, with the API's
environment.

The two processes use separate environment files: `.env.api` and `.env.app` (templates `.env.api.example`,
`.env.app.example`). Locally, choose the file with `EVA_ENV_FILE`. The default `.env` is still read when
`EVA_ENV_FILE` is unset, so do not keep database variables in a `.env` the app would read.

Keep these settings identical in both files: `STAFF_AUTH`, `STAFF_ADMINS/EDITORS/VIEWERS/TRANSLATORS/TRANSLATION_ADMINS`,
`CONTENT_TWO_PERSON`, `REDACT_STORED`. The app uses them for display, and the API uses them to decide.

---

## 1. Fresh install
On Google Cloud (Cloud Run + Cloud SQL, or one VM): [docs/DEPLOY_GCP.md](../DEPLOY_GCP.md). The steps below are the
same layout on any machine with Docker.

### With Docker Compose (api + app + postgres)
1. Copy the three templates and fill them from your secret store:
   `cp .env.api.example .env.api; cp .env.app.example .env.app; cp .env.postgres.example .env.postgres`.
   Generate each password with `python -c "import secrets; print(secrets.token_urlsafe(24))"`.
2. Mint two tokens: `python -m eva_api.mint_token`, run twice. Put each **raw** token in `.env.app`
   (`EVA_API_TOKEN`, `EVA_API_ADMIN_TOKEN`) and each **sha256** in `.env.api` (`EVA_API_CHAT_TOKEN_SHA256`,
   `EVA_API_ADMIN_TOKEN_SHA256`). Each token is shown only once.
3. Choose the database in `.env.api`:
   - SQLite: keep `DB_PATH=data/eva.db` and leave every `DATABASE_*URL` empty. The file lives in the `eva-data` volume.
     Keep `--workers 1`.
   - PostgreSQL: set `DATABASE_URL=postgresql://eva_app:<pw>@127.0.0.1:5432/eva` and
     `DATABASE_MIGRATOR_URL=postgresql://eva_migrator:<pw>@127.0.0.1:5432/eva`. The passwords are the ones in
     `.env.postgres`. `deploy/postgres-init.sh` creates the roles and the `eva` database the first time the volume
     starts.
4. Staff sign-in: with `STAFF_AUTH=oidc`, put the `[auth]` block in `.streamlit/secrets.toml`. It holds no database
   setting. Compose mounts it into the app, so the file must exist before `docker compose up`. With
   `STAFF_AUTH=password`, an empty file is enough.
   With `STAFF_AUTH=password`, wrap `STAFF_PASSWORD_HASHES` in **single quotes** in both files
   (`STAFF_PASSWORD_HASHES='you@company.com=scrypt$...$...'`). Docker Compose reads `$` in an env file as a variable
   and would blank the hash out without an error. The same applies to any password that contains `$`.
5. `docker compose up -d --build`. The api turns healthy when `/readyz` answers 200 (schema migrated). Only then does
   the app start. Open http://127.0.0.1:8501. Put HTTPS (Caddy or a load balancer) in front of 8501 for real use.
6. Check: `docker compose exec api python ops.py health` prints `"healthy": true`. `docker compose logs app` shows no
   `refuses to start` line.

All three services share one network namespace (the small `net` service). The app therefore reaches the API at
`http://127.0.0.1:8000`, and the API reaches PostgreSQL at `127.0.0.1:5432`. Plain HTTP to the API, and a database
connection without TLS, are accepted only on loopback. Only port 8501 is published. The API and database ports never
are.

### Update the Compose VM to the latest `master` (eva-vm)
Public address: https://matix.telematix.gr/

Merge the pull request on GitHub first (the PR shows **Merged**). Then, from your own machine:
```bash
ssh -t eva-vm ~/deploy.sh
```
`~/deploy.sh` lives on the VM, outside the checkout, so `git pull` never changes it. In order it: refuses to run if
`~/telematicusbot` has local edits; stops with `Already up to date` if `master` has nothing new; takes a backup
(`ops.py backup --dir data/backups`); fast-forwards to `origin/master`; builds the new image while the old one keeps
serving; restarts with `docker compose up -d --wait` and checks `https://matix.telematix.gr/_stcore/health`. The
database volume (`eva_eva-pg`), the backups (`eva_eva-data`) and the `.env` files are never touched; the API applies
new migrations at start-up.
- `Deployed <commit> ... Public site healthy.`: done.
- `!! Not healthy ...`: the message prints the rollback command (`git checkout <old> && sudo docker compose up -d
  --build --wait`). A migration may already have run: restore a backup only if data is damaged.
- `ssh -t eva-vm "~/deploy.sh --force"` rebuilds and restarts without new commits.

Optional, after a deploy: check that the newest backup restores (section 5):
```bash
ssh eva-vm "cd ~/telematicusbot && sudo docker compose exec -T api python ops.py restore-test --dir data/backups"
```
`"integrity": "ok"` and `"mismatch": {}` mean it restored with the same row counts. Then copy the backup off the VM.

Never run `docker compose down -v` (it deletes the database volume), and never edit files in the VM's checkout (the
next deploy refuses to run). Avoid VS Code Remote-SSH on this 2 GB VM: its server once starved Postgres of memory
and froze the machine.

### Without Docker (one machine, two terminals)
```bash
EVA_ENV_FILE=.env.api python -m uvicorn eva_api.app:create_app --factory --host 127.0.0.1 --port 8000 --workers 1
EVA_ENV_FILE=.env.app streamlit run app.py
```
(Windows PowerShell: `$env:EVA_ENV_FILE=".env.api"; .venv\Scripts\python.exe -m uvicorn ...` in one terminal, and
`$env:EVA_ENV_FILE=".env.app"; .venv\Scripts\python.exe -m streamlit run app.py` in the other.)

## 2. Upgrade an existing single-process install (SQLite) to the two-process layout
The database file does not change shape. The only schema change since the last single-process release is the
additive migration 30 (`api_idempotency`). The API applies it at start-up.

1. **Back up first**, with the old release: `python ops.py backup --dir backups`, then copy the file off the machine.
2. Move the database variables out of the app's environment: `DB_PATH` (and any `DATABASE_*URL`) go into `.env.api`
   only. Point `DB_PATH` at the **existing** file (Docker: mount the old `/srv/eva/data` as the api's `/app/data`).
3. Add the tokens (section 1, step 2) and `EVA_API_URL`. Remove `DATA_ACCESS` from both files. It is ignored now, but
   leaving it there misleads the next reader.
4. Start the api and wait for `/readyz` = 200. Then start the app.
5. Check: an old chat link (`?chat=`) still reopens, the staff pages list old conversations, and
   `python ops.py health` (on the API host) is healthy.

If the app was started with the old environment, it stops with
`Eva app refuses to start: database settings are present in its environment (DB_PATH)`. Remove the named variable
from the app's environment. Never copy its value anywhere.

## 3. Switch to PostgreSQL (API only)
The app does not change: same `EVA_API_URL`, same tokens.
1. Create the roles and the database (compose: automatic; Cloud SQL: docs/postgres/schema.sql part 0, as the
   administrator).
2. Stop the app (customers see "MatiX is unavailable"), then stop the api.
3. Copy the data: `python tools/sqlite_to_pg.py`, on the API host with the API's environment (see
   docs/postgres/DRILLS.md drill 2).
4. In `.env.api` set `DATABASE_URL` and `DATABASE_MIGRATOR_URL` (and `DATABASE_BACKUP_URL` for backups). Keep
   `DB_PATH`: it is ignored while `DATABASE_URL` is set, and it is the way back.
5. Start the api, wait for `/readyz`, then start the app. With PostgreSQL the api may run `--workers 2`, as long as
   workers x `DB_POOL_MAX` stays below `max_connections` minus a reserve.
6. Production: `ENVIRONMENT=production` requires TLS verify-full to the database (`DB_SSLMODE=verify-full`,
   `DB_SSLROOTCERT`). Without it the pool never opens.

## 4. Token rotation (no downtime)
1. `python -m eva_api.mint_token` makes a new token.
2. On the api: put its sha256 in `EVA_API_CHAT_TOKEN_SHA256_NEXT` (or `EVA_API_ADMIN_TOKEN_SHA256_NEXT`), then restart
   the api. Old and new tokens are now both valid.
3. On the app: replace `EVA_API_TOKEN` (or `EVA_API_ADMIN_TOKEN`) with the new raw token, then restart the app.
4. On the api: move the new hash into `EVA_API_CHAT_TOKEN_SHA256` (or `..._ADMIN_...`), empty `_NEXT`, then restart.
   The old token stops working.

The chat token hash may also be set in Admin > Settings > Data API. The admin token hashes live in the environment
only, because that token can act as any staff email. A leaked token: run steps 1 to 4 at once. Requests with the old
token then get 401.

**Provider keys and the SMTP password** (decided 2026-12-15): an admin pastes a new key in Admin > Settings
(Providers, Translations, Notifications). It applies within seconds, no restart; **Reset** goes back to `.env.app`.
These values sit in plain text in the database and in every backup: after a backup or database leak, revoke and
replace every key that was set in the portal, at the provider first.

## 5. Backups, restore test, health (on the API host)
`ops.py` reads the database directly (decision D9). It therefore runs where the database settings are: on the api,
never on the app.
- Compose: `docker compose exec api python ops.py backup --dir data/backups`, `... ops.py restore-test --dir
  data/backups`, `... ops.py health --dir data/backups`.
- One VM: `docker exec eva-api python ops.py backup --dir data/backups`. Copy every backup off the machine, for
  example to a Cloud Storage bucket.
- PostgreSQL: backup uses `DATABASE_BACKUP_URL` (the read-only `eva_backup` role) and `pg_dump`. The image ships
  `postgresql-client-16` from the PostgreSQL apt repository, the server's major version (`ARG PG_MAJOR` in the
  Dockerfile; tests/test_image_versions.py). Change both together: pg_restore 17 cannot restore into a 16 server.
  restore-test needs `DATABASE_ADMIN_URL`: a role with LOGIN CREATEDB only (on the compose VM: `eva_restore`). Its
  index check reports `amcheck: unavailable` unless the role is a superuser; the restore and row counts still run.
- `python ops.py migrate` brings the schema to the code's version. The api also does this at start-up.

## 6. Rollback
- **To the previous release** (from before the cutover): stop both containers, then start the previous image as one
  container with the old single `.env`, which includes `DB_PATH` / `DATABASE_URL`, and `DATA_ACCESS=direct` or
  nothing. Migration 30 is additive, and the old code ignores the `api_idempotency` table. No data step is needed.
  Rehearsed (section 8).
- **From PostgreSQL back to SQLite**: stop the app, empty `DATABASE_URL` / `DATABASE_MIGRATOR_URL` in `.env.api`,
  restart the api. It reads the SQLite file at `DB_PATH` as it was **before** the switch. Writes made on PostgreSQL
  stay on PostgreSQL: there is no reverse ETL.
- **A bad release of the same layout**: redeploy the previous image tag for both services. Restore a backup only if
  a migration damaged data, and take a fresh backup before restoring.

## 7. Incidents

| what you see | likely cause | steps |
|---|---|---|
| Chat says "MatiX is unavailable"; staff pages show the API error | api down, or the database behind it | `docker compose ps`; `curl -s 127.0.0.1:8000/healthz` (process) and `/readyz` (database + schema) from the api container; `docker compose logs api --tail 100` (no URLs or values are logged; look for the error class name) |
| `/healthz` 200, `/readyz` 503 | database unreachable or schema older than the code | PostgreSQL: is it up, and are the credentials valid? Then `python ops.py migrate` on the api. SQLite: is the volume mounted, with free disk? |
| App container exits with code 78 | `boot_guard`: a database variable is in the app's environment | remove the variable it names from `.env.app` / secrets.toml; never paste its value into a ticket |
| 401 in the api log for every call | token and hash do not match (rotation half done) | section 4; compare hashes with `python -c "import hashlib,sys; print(hashlib.sha256(sys.argv[1].encode()).hexdigest())" <token>` on the app host, never in a shared terminal |
| 429 from the api | the API's own rate limit (per token and route class) | Admin > Settings > Data API (`EVA_API_RATE_*`); look for a loop in the app first |
| Staff role looks wrong (viewer sees placeholders) | `STAFF_*` differ between `.env.app` and `.env.api` | make both identical, then restart both |
| No ticket appears in Zoho Desk | settings incomplete, or Desk/MCP refuses | Admin > Settings > Notifications: `HANDOFF_MCP_URL`, `HANDOFF_MCP_DEPARTMENT_ID`, `HANDOFF_MCP_CONTACT_ID` all set? Admin > Errors shows `handoff_mcp_failed` with the error class only (`HTTPStatusError` 401/403: the MCP key was revoked or the URL is wrong; `RuntimeError`: Desk refused the ticket, usually a wrong department or contact ID; `ConnectError`/`ReadTimeout`: network). The local ticket and the Inbox are unaffected |
| No handoff email arrives | settings incomplete, or the mail server refuses | Admin > Settings > Notifications: `HANDOFF_NOTIFY_EMAILS`, `SMTP_HOST`, `SMTP_FROM` all set? `docker compose logs app \| grep handoff_mail` shows the error class only (e.g. `SMTPAuthenticationError`: wrong account or password; `TimeoutError`: host or port). Tickets are still created and listed in the Inbox |
| Every visitor IP in Inbox / Feedback is the same private address (e.g. 172.x, the Docker bridge) | no proxy header reaches the app, or `TRUSTED_PROXY_HOPS` is 0 | the reverse proxy in front of Streamlit must send `X-Forwarded-For`; set Admin > Settings > Rate limits > `TRUSTED_PROXY_HOPS` to the number of proxies in front of Streamlit (1 for one proxy), then check a new chat's IP. Left at 0 the header is ignored on purpose, because a visitor could forge it; the same IP also feeds the per-IP rate limit, so every visitor shares one bucket until it is set |
| Suspected data leak / compromised app host | the app host holds both tokens | rotate both tokens now (section 4) and every provider key and the SMTP password (they reach the app host); the app host holds no database credentials, so the database itself does not need new passwords unless the API host was also exposed |

## 8. Rehearsal log

### Rehearsal, 2026-12-14
This was run on one Windows machine with Docker Desktop. The compose project was a copy of `docker-compose.yml`, and the
env files were generated with random synthetic secrets. The data was synthetic only: the real `data/eva.db` was never
opened or copied. The "old" SQLite file was made by the release before the API (6b0e55f, schema 29), with synthetic
chats and tickets. Images were built from three commits: the new release, the previous release (30a7463, which still has
the direct path) and the old one (6b0e55f).

| step | what was done | result |
|---|---|---|
| 1. Fresh install (SQLite) | `docker compose up -d` on empty volumes | api healthy, schema 30, 0 chats. The app's environment has no database variable. A chat was created and read back through store/, and the portal lists the 7 default categories. From the app container, `init_db` and `store.direct()` are refused. `python -m boot_guard` exits 78 for `DATABASE_URL`=… and for `DB_PATH` naming a file with data. `ops.py backup`, `restore-test` and `health` work in the api container. |
| 2. Upgrade from the current SQLite file | the schema 29 file put on the api volume, then `up -d` | migrated to 30 on start. Staff see the old chat (timeline 2 rows) and its ticket, and new chats work. Old chats have no resume hash, so the chat scope cannot reopen them (D11, by design); staff can. |
| 3. Switch to PostgreSQL, on the API only | section 3: backup, stop, `ops.py migrate`, `tools/sqlite_to_pg.py` (26 checks, 0 differences), `DATABASE_URL`/`DATABASE_MIGRATOR_URL` in `.env.api`, restart | api backend postgres, schema 30. `.env.app` was not changed (hash compared before and after). Staff see the migrated chat, a new chat works, and `ops.py backup` writes a `.dump`. |
| 4. Rollback | (a) emptied the `DATABASE_*` URLs in `.env.api` and restarted; (b) the previous image, alone, in direct mode, on the same volume; (c) forward again to the new image | (a) SQLite again, with its pre-switch data; writes made on PostgreSQL stay there. (b) healthy, reads schema 30 and the old chat with its 2 messages (migration 30 is additive). (c) healthy, same data. |

Findings, already reflected above:
- Compose interpolates `$` in env files and blanked the scrypt hashes in `STAFF_PASSWORD_HASHES`. Single-quote any value
  that contains `$`.
- dbcore refuses a non-loopback PostgreSQL host without TLS verify-full. Compose service names such as `postgres` are not
  loopback, so the stack shares one network namespace (the `net` service) and uses 127.0.0.1.
- `ops.py migrate` on PostgreSQL printed a `PythonFinalizationError` from the connection pool at exit, but exited 0. The
  previous release does the same. Fixed: `ops.py` now closes the pool before it exits.
- Test-suite findings from making the API path the only one: a translator could not sign in (the staff-session routes
  needed a viewer), and a viewer or translator could not finish a password sign-in (clearing their own login counter
  needed an editor). Both are fixed (role `staff`, own bucket only).
