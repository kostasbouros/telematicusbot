# Deploy MatiX on Google Cloud

For the person who puts MatiX online. You need a Google Cloud account with billing, the `gcloud` CLI (or Cloud Shell,
which has it), and this repository. Every command can be copied as is after you replace the UPPER_CASE values.

MatiX is **two programs from one image**:
- **app**: Streamlit, which runs the customer chat and the staff pages. It never touches the database and refuses to start
  if it is given database settings (`boot_guard.py`).
- **api**: the data API (`eva_api`), the only program that holds the database.

Two ways to run it. Pick one.

| | **A. Cloud Run + Cloud SQL** (recommended) | **B. One VM + docker compose** |
|---|---|---|
| You look after | nothing below the app: Google patches, scales and restarts it | the VM: OS updates, disk, HTTPS, backups copy |
| Database | Cloud SQL PostgreSQL 16 (managed backups, point-in-time recovery) | SQLite on the VM disk, or PostgreSQL in a container |
| HTTPS | automatic (`*.run.app`), custom domain through a load balancer | Caddy on the VM |
| Rough cost (Dec 2026, europe-west1) | ~$50/month Cloud Run (1 instance always on) + Cloud SQL ~$10-60/month depending on tier + ~$18/month load balancer if you use a custom domain | ~$15-25/month (e2-small + disk) |
| Good for | production | a pilot, a demo, a tight budget |

Prices change: check https://cloud.google.com/run/pricing and the Cloud SQL page of the Google Cloud pricing calculator
before you commit. The Cloud Run figure is from the official price list (instance-based billing, $0.000018 per vCPU-second
and $0.000002 per GiB-second, after the monthly free tier); the Cloud SQL figures are estimates, not read from a price list.

Not done for you here: this guide was checked against the Google Cloud documentation and the image was rehearsed with
docker compose (docs/api/RUNBOOK.md section 8), but it has **not** been run against a live Google Cloud project yet. Do
the first deployment in a test project.

---

## Part A: Cloud Run + Cloud SQL

How it fits: **one Cloud Run service with two containers** in each instance. `app` receives the web traffic on port
8501; `api` runs beside it as a *sidecar* on `127.0.0.1:8000`. Containers of one instance share localhost, so the app
reaches the API exactly as in docker compose, and the API is never reachable from the internet. Cloud SQL is reached
over a private IP inside your VPC, with TLS verified against its certificate.

```
browser ──https──> Cloud Run service "eva" ┌ app  :8501 (Streamlit) ──http://127.0.0.1:8000──┐
                                            └ api  :8000 (eva_api)  <──────────────────────────┘
                                                     │ private IP, TLS verify-full
                                                     └──> Cloud SQL PostgreSQL 16
```

### A1. Project and APIs
```bash
gcloud config set project PROJECT_ID
gcloud config set run/region europe-west1
gcloud services enable run.googleapis.com sqladmin.googleapis.com artifactregistry.googleapis.com \
  secretmanager.googleapis.com servicenetworking.googleapis.com dns.googleapis.com
```

### A2. Build the image
Create the registry once, then build the image from the `Dockerfile` on your machine (or the VM) and push it. The repo
has no Cloud Build config.
```bash
gcloud artifacts repositories create eva --repository-format=docker --location=europe-west1
gcloud auth configure-docker europe-west1-docker.pkg.dev
IMAGE=europe-west1-docker.pkg.dev/PROJECT_ID/eva/eva:$(git rev-parse --short HEAD)
docker build -t "$IMAGE" .
# the app role must refuse database settings: this must print 78
docker run --rm -e DATABASE_URL=postgresql://synthetic.invalid/eva "$IMAGE" python -m boot_guard; echo $?
docker push "$IMAGE"
```
The image is `europe-west1-docker.pkg.dev/PROJECT_ID/eva/eva:<sha>`.

### A3. Private network for the database
Cloud SQL with a private IP needs *private services access* on your VPC (done once per project). This guide uses the
`default` network.
```bash
gcloud compute addresses create google-managed-services-default --global --purpose=VPC_PEERING \
  --prefix-length=16 --network=default
gcloud services vpc-peerings connect --service=servicenetworking.googleapis.com \
  --ranges=google-managed-services-default --network=default
```

### A4. Cloud SQL PostgreSQL 16
Why the certificate setting matters: with `ENVIRONMENT=production`, MatiX connects only with TLS `verify-full` and a CA
file (`dbcore/pg_backend.py`, `check_tls`); it checks the server's **name**. Cloud SQL's *shared CA* mode
(`GOOGLE_MANAGED_CAS_CA`) puts the instance's DNS name in its certificate, so verify-full works by that name.
```bash
gcloud beta sql instances create eva-pg --database-version=POSTGRES_16 --edition=enterprise \
  --cpu=1 --memory=3840MB --region=europe-west1 \
  --network=default --no-assign-ip --server-ca-mode=GOOGLE_MANAGED_CAS_CA \
  --enable-point-in-time-recovery --backup-start-time=02:00
gcloud sql users set-password postgres --instance=eva-pg --prompt-for-password
```
- `--network` is a beta-only flag, which is why the command starts with `gcloud beta`. `--no-assign-ip` means no public IP.
- To save money in a pilot, `--tier=db-g1-small` (shared core, no SLA) replaces `--cpu`/`--memory`.
- PostgreSQL 16 defaults to the Enterprise Plus edition. `--edition=enterprise` keeps it on the cheaper edition.

Then get the name and the certificate, and give the name an address in a private DNS zone. For a shared-CA instance on
private IP **you** create this record:
```bash
gcloud sql instances describe eva-pg --format="value(dnsNames)"        # e.g. UID.PROJECT.europe-west1.sql-psa.goog
gcloud sql instances describe eva-pg --format="value(ipAddresses[0].ipAddress)"   # the private IP
gcloud sql ssl server-certs list --instance=eva-pg --format="value(ca_cert.cert)" > server-ca.pem
gcloud dns managed-zones create eva-sql --dns-name="sql-psa.goog." --visibility=private --networks=default \
  --description="Cloud SQL private names"
gcloud dns record-sets create DNS_NAME. --zone=eva-sql --type=A --ttl=300 --rrdatas=PRIVATE_IP
```
Use the DNS name from the first command as the host in every database URL below, **not** the IP.

### A5. Roles and the database
`deploy/postgres-init.sh` (in the image) creates the roles `eva_migrator`, `eva_app`, `eva_ro`, `eva_backup` and the
`eva` database. Run it once as a Cloud Run *job* inside the VPC (the database has no public IP, so Cloud Shell cannot
reach it). First store the passwords (generate each with `python -c "import secrets; print(secrets.token_urlsafe(24))"`):
```bash
for s in eva-pg-postgres-password eva-pg-migrator-password eva-pg-app-password eva-pg-ro-password eva-pg-backup-password; do
  printf '%s' "$(python -c 'import secrets; print(secrets.token_urlsafe(24))')" | gcloud secrets create $s --data-file=-
done
gcloud secrets create eva-db-server-ca --data-file=server-ca.pem
```
Set the `postgres` password to the value of `eva-pg-postgres-password` (`gcloud secrets versions access latest
--secret=eva-pg-postgres-password`, then `gcloud sql users set-password postgres --instance=eva-pg --password=...`
typed on your own machine), then:
```bash
gcloud run jobs create eva-pg-init --image=europe-west1-docker.pkg.dev/PROJECT_ID/eva/eva:TAG \
  --command=bash --args=deploy/postgres-init.sh \
  --network=default --subnet=default --vpc-egress=private-ranges-only \
  --set-env-vars=PGHOST=DNS_NAME,PGSSLMODE=verify-full,PGSSLROOTCERT=/secrets/db-ca/server-ca.pem \
  --set-secrets=PGPASSWORD=eva-pg-postgres-password:latest,EVA_MIGRATOR_PASSWORD=eva-pg-migrator-password:latest,EVA_APP_PASSWORD=eva-pg-app-password:latest,EVA_RO_PASSWORD=eva-pg-ro-password:latest,EVA_BACKUP_PASSWORD=eva-pg-backup-password:latest,/secrets/db-ca/server-ca.pem=eva-db-server-ca:latest \
  --max-retries=0
gcloud run jobs execute eva-pg-init --wait
```
Cloud SQL's `postgres` user is not a superuser. The script handles that: it makes itself a member of `eva_migrator`
(PostgreSQL 16 requires that before it can create a database owned by that role). If it may not grant
`pg_read_all_data`, the log shows a NOTICE and `eva_backup` reads through default privileges instead (read-only). Both
paths were tested on PostgreSQL 16, as a superuser and as a non-superuser with only CREATEROLE and CREATEDB, which is
the Cloud SQL case.

### A6. Secrets for the service
Build the two database URLs from the DNS name and the passwords (on your own machine, not in a shared terminal):
`postgresql://eva_app:APP_PW@DNS_NAME:5432/eva` and `postgresql://eva_migrator:MIGRATOR_PW@DNS_NAME:5432/eva`.
```bash
printf '%s' 'postgresql://eva_app:...@DNS_NAME:5432/eva'      | gcloud secrets create eva-database-url --data-file=-
printf '%s' 'postgresql://eva_migrator:...@DNS_NAME:5432/eva' | gcloud secrets create eva-database-migrator-url --data-file=-
```
Mint the two service tokens (`python -m eva_api.mint_token`, run twice; each is shown once). The **raw** tokens go to
the app, the **sha256** values to the api:
```bash
printf '%s' 'RAW_CHAT_TOKEN'   | gcloud secrets create eva-api-chat-token --data-file=-
printf '%s' 'RAW_ADMIN_TOKEN'  | gcloud secrets create eva-api-admin-token --data-file=-
printf '%s' 'CHAT_SHA256'      | gcloud secrets create eva-api-chat-token-sha256 --data-file=-
printf '%s' 'ADMIN_SHA256'     | gcloud secrets create eva-api-admin-token-sha256 --data-file=-
printf '%s' 'sk-ant-...'       | gcloud secrets create eva-anthropic-key --data-file=-
printf '%s' 'GEMINI_KEY'       | gcloud secrets create eva-gemini-key --data-file=-
gcloud secrets create eva-streamlit-secrets --data-file=.streamlit/secrets.toml    # the [auth] block for staff sign-in
```
A service account for the service, allowed to read the secrets (the database is reached by private IP with its own
passwords, so no Cloud SQL role is needed):
```bash
gcloud iam service-accounts create eva-run
gcloud projects add-iam-policy-binding PROJECT_ID \
  --member=serviceAccount:eva-run@PROJECT_ID.iam.gserviceaccount.com --role=roles/secretmanager.secretAccessor
```
The Claude and Gemini keys above are optional here: an admin can instead paste them in Admin > Settings after the first
sign-in (the portal value wins over the secret; stored in plain text in the database, so it is in every backup). The
handoff email settings (recipients, mail server, sender, account, password) are entered the same way, under
Notifications: nothing is sent until they are filled in, and the staff address belongs there, never in a file.
Give the same service account to the jobs in A5 and A10 (`--service-account=eva-run@...`).

### A7. Deploy
Open [deploy/cloudrun-service.yaml](../deploy/cloudrun-service.yaml), replace `PROJECT_ID`, `REGION`, `TAG` and the
staff email lists, then:
```bash
gcloud run services replace deploy/cloudrun-service.yaml --region=europe-west1
gcloud run services add-iam-policy-binding eva --region=europe-west1 --member=allUsers --role=roles/run.invoker
gcloud run services describe eva --region=europe-west1 --format="value(status.url)"
```
What the file sets, and why:
| setting | value | why |
|---|---|---|
| `container-dependencies` | app after api | the app waits until the api's startup probe (`/readyz`, schema migrated) passes |
| database env | **api container only** | the app's boot guard stops it if it sees any |
| `cpu-throttling: 'false'` | instance-based billing | the api polls settings every few seconds and purges daily, outside requests |
| `minScale 1` / `maxScale 3` | | no cold start for the first visitor; `maxScale × DB_POOL_MAX` stays under Cloud SQL's connection limit |
| `sessionAffinity` | true | Streamlit keeps each visitor's session on one instance (best effort; a reconnect elsewhere reopens the chat from its link) |
| `timeoutSeconds` | 3600 | Streamlit talks over a WebSocket, which Cloud Run ends at the request timeout (maximum 60 minutes) |
| secrets.toml | mounted at `/home/eva/.streamlit/` | mounting at `/app/.streamlit` would hide the image's `config.toml` |

Check: open the URL; the chat answers. `gcloud run services logs read eva --region=europe-west1 --limit=50` shows no
`refuses to start` line.

### A8. Custom domain and staff sign-in
Cloud Run's own domain mapping is still *Preview* and "not production-ready". For production, put a **global external
Application Load Balancer** with a serverless NEG and a Google-managed certificate in front
(https://docs.cloud.google.com/load-balancing/docs/https/setup-global-ext-https-serverless). Then set the service's
ingress to `internal-and-cloud-load-balancing` (in the YAML) so only the load balancer reaches it.
- At your OIDC provider, add `https://YOUR_DOMAIN/oauth2callback` as a redirect URI and set the same `redirect_uri`
  in `secrets.toml` (then `gcloud secrets versions add eva-streamlit-secrets --data-file=.streamlit/secrets.toml` and
  redeploy).
- Website widget: `<script src="https://YOUR_DOMAIN/app/static/eva-widget.js" defer ...>` (USER_GUIDE, "Put MatiX on the website").

### A8b. Identity-Aware Proxy (IAP): not on this service
Many Cloud Run + Streamlit guides add IAP (`gcloud run deploy ... --no-allow-unauthenticated --iap`), so only signed-in
Google accounts reach the app. **Do not enable it on the `eva` service.** IAP protects a whole service, not some of its
paths, and the same Streamlit app serves the public customer chat and the website widget. With IAP on, every customer
would have to sign in with a Google account that you allowed.

Staff pages are already protected by MatiX's own sign-in (OIDC or password, the `STAFF_*` allowlists, re-checked on
every run, with an idle timeout).

IAP becomes useful once the staff portal runs as its own Cloud Run service. docs/api/DESIGN.md lists that split as the
recommended next step, because today one process holds both the chat token and the admin token. Then put IAP on the
portal service only:
```bash
gcloud run services update eva-portal --region=europe-west1 --no-allow-unauthenticated --iap
gcloud run services add-iam-policy-binding eva-portal --region=europe-west1 \
  --member=serviceAccount:service-PROJECT_NUMBER@gcp-sa-iap.iam.gserviceaccount.com --role=roles/run.invoker
gcloud iap web add-iam-policy-binding --resource-type=cloud-run --service=eva-portal --region=europe-west1 \
  --member=user:STAFF_EMAIL --role=roles/iap.httpsResourceAccessor
```
Check these points first:
- IAP has to be either on the service or on a load balancer in front of it, never both.
- Staff outside your Google organisation need a custom OAuth client with an External audience.
- Google's IAP pages say nothing about WebSockets, which Streamlit depends on. Test the portal through IAP before
  you rely on it.

Source: https://docs.cloud.google.com/run/docs/securing/identity-aware-proxy-cloud-run.

### A9. Check the visitor IP (rate limits)
MatiX's per-IP limits and the staff audit use the visitor's IP from `X-Forwarded-For`, trusting `TRUSTED_PROXY_HOPS`
proxies. The YAML sets 1 (Google's front end). Google's docs don't say how many entries the front end adds, and a load
balancer may add more. Check it once: open the chat from your phone on mobile data, leave a thumbs-down, and look at
Admin > Feedback. The IP shown must be your phone's public IP (search "what is my IP" on the phone). If it shows a
Google address instead, raise `TRUSTED_PROXY_HOPS` by one and redeploy.

### A10. Backups
- **Cloud SQL** takes daily backups and keeps point-in-time recovery (set in A4). That is the main safety net:
  restore with `gcloud sql backups restore` or a clone to a time.
- **Logical dump and restore test** (MatiX's `ops.py`, optional, monthly): run as a job with the backup URL
  (`DATABASE_BACKUP_URL`, role `eva_backup`) and, for `restore-test`, a role that may create databases
  (`DATABASE_ADMIN_URL`). The job's disk is memory, so write the dump to a Cloud Storage bucket mounted into the job
  (`--add-volume=name=backups,type=cloud-storage,bucket=BUCKET --add-volume-mount=volume=backups,mount-path=/backups`,
  then `--command=python --args=ops.py,backup,--dir,/backups`; the service account needs `roles/storage.objectUser` on
  that bucket). Schedule it with Cloud Scheduler.

### A11. Update and roll back
- Update: build a new tag (A2), change `TAG` in the YAML, `gcloud run services replace ...`. The api migrates the
  schema when it starts; the app starts once `/readyz` passes. Migrations only add, so the previous release still
  runs on the new schema.
- Roll back: send all traffic to the previous revision.
  `gcloud run revisions list --service=eva --region=europe-west1`, then
  `gcloud run services update-traffic eva --region=europe-west1 --to-revisions=PREVIOUS_REVISION=100`.
- Rotate a token: docs/api/RUNBOOK.md section 4 (add the `_NEXT` hash as a secret and env var, deploy, switch the app,
  deploy, remove the old one).

### A12. Moving an existing SQLite database in
Run `tools/sqlite_to_pg.py` (README, "Moving a SQLite database into PostgreSQL") from a machine that can reach Cloud SQL,
for example a job with the SQLite file in a Cloud Storage volume. Take a backup first. The RUNBOOK section 3 order
applies: stop the service (`maxScale 0` or delete traffic), migrate, ETL, deploy.

---

## Part B: one VM with docker compose
Cheaper, and what was rehearsed end to end (docs/api/RUNBOOK.md section 8). You maintain the VM.

1. Build the image as in A2.
2. Create the VM and open only the web ports:
   ```bash
   gcloud compute instances create eva-vm --zone=europe-west1-b --machine-type=e2-small \
     --image-family=debian-12 --image-project=debian-cloud --boot-disk-size=30GB \
     --tags=https-server,http-server --scopes=cloud-platform
   gcloud compute firewall-rules create eva-web --allow=tcp:80,tcp:443 --target-tags=https-server,http-server
   ```
   Do **not** open 8501, 8000 or 5432. Give the VM's service account `roles/artifactregistry.reader`.
3. On the VM (`gcloud compute ssh eva-vm`): install Docker and the compose plugin (Docker's Debian instructions), then
   `gcloud auth configure-docker europe-west1-docker.pkg.dev`.
4. Copy `docker-compose.yml` and `deploy/` to `/srv/eva`, and create `.env.api`, `.env.app`, `.env.postgres` from the
   `.example` files plus `.streamlit/secrets.toml` (RUNBOOK section 1 explains every value). In `docker-compose.yml`
   replace `build: .` / `image: eva:local` with your registry image. `docker compose up -d`. The services restart on
   their own after a reboot.
5. HTTPS with Caddy on the VM: point your domain's A record at the VM's external IP, then a `Caddyfile` with
   `eva.example.com { reverse_proxy 127.0.0.1:8501 }`. Set `TRUSTED_PROXY_HOPS=1` in `.env.app`.
6. Backups: `docker compose exec api python ops.py backup --dir data/backups` from cron, then copy them off the VM
   (`gcloud storage cp` to a bucket). Also snapshot the disk weekly (`gcloud compute resource-policies create
   snapshot-schedule`).
7. Update and roll back: RUNBOOK sections 2 and 6.

---

## Appendix: compared with the video
Reference: "Deploy your Streamlit app with a Docker image in Google Cloud Run!" (Avi Patel, YouTube), its companion
repository github.com/mktaop/googlecloudrun (Dockerfile, requirements.txt, app.py) and that repository's
`gcp_instructions.pdf`. Checked on 2026-12-14 against the repository files, the PDF and the current Google Cloud
documentation. The video itself could not be played by the checking tools.

The video's pattern is sound and MatiX follows it: build a Docker image, store it in Artifact Registry,
deploy it to Cloud Run. Each step of the PDF, checked:

| step in the PDF | verdict | note |
|---|---|---|
| `git clone`, then `python3 -m venv gemini_mtgcalc`, `source gemini-trial/bin/activate`, `pip install -r requirements.txt` | **error, and not needed** | The venv is created as `gemini_mtgcalc` but activated as `gemini-trial`, so the activate line fails. A local venv is not used for the deploy anyway: the Dockerfile installs the packages inside the image. The `git clone` line has no URL. |
| `export AR_REPO='gemini_mtgcalc_repo'`, `export SERVICE_NAME='gemini_mtgcalc_streamlit_app'` | **likely to fail** | Use lowercase letters, digits and hyphens (`eva`, `eva-app`). The Google pages checked do not list the allowed characters, but Cloud Run service names are DNS-style names and refuse underscores. Service names must be 49 characters or fewer (documented). |
| `gcloud artifacts repositories create ... --repository-format=Docker` | correct | The docs write `docker` in lowercase. MatiX's guide does the same (A2). |
| `gcloud auth configure-docker REGION-docker.pkg.dev` | not needed here | Needed here: A2 pushes from your own machine with `docker push`. |
| `gcloud builds submit --tag REGION-docker.pkg.dev/...` | correct | The PDF breaks this line after `$GCP_REGION-`. Copied as shown, the line break splits the command: keep it on one line. With no tag, the image is `:latest`; MatiX tags each build with the commit (A2) so a rollback can name the previous one. |
| `gcloud run deploy --port=8080 ...` with the Dockerfile running `streamlit run app.py --server.port=8080 --server.address=0.0.0.0` | correct | The ports match, and Cloud Run requires listening on `0.0.0.0` (documented). MatiX listens on 8501, so it uses `containerPort: 8501`. |
| `--allow-unauthenticated` | correct for a public chat | MatiX grants the same (`allUsers` as invoker, A7). Staff pages are protected by MatiX's own sign-in. |
| `--platform=managed` | harmless | The only Cloud Run platform today. |
| `--set-env-vars=GCP_PROJECT=...,GCP_REGION=...` | fine for non-secrets | Keys and passwords must not go there: anyone who can view the service sees them. MatiX uses Secret Manager (A6). |
| *(not in the video)* request timeout | **missing** | The default is 5 minutes. Streamlit keeps a WebSocket open, so the page disconnects and reloads every 5 minutes. Set `--timeout=3600` (the maximum). MatiX: `timeoutSeconds: 3600`. |
| *(not in the video)* `gcloud services enable ...` | **missing** | A new project needs the Cloud Run, Artifact Registry and Cloud Build APIs enabled first (A1). |
| *(not in the video)* session affinity, minimum instances | recommended | Without them a visitor's session can land on another instance, and the first visitor waits for a cold start (A7). |
| Dockerfile `FROM python:3.10`, runs as root | works | MatiX's image uses a current Python, runs as a non-root user, keeps secrets and data out of the image (`.dockerignore`) and checks itself at start-up (`boot_guard`). |

What MatiX adds because it has a database and staff data, which the video's app does not: a second container (the data
API, A7), Cloud SQL with verified TLS (A3, A4), Secret Manager (A6), backups (A10), and a rollback by revision (A11).
