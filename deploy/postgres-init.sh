#!/bin/bash
# Part 0 of docs/postgres/schema.sql for the compose postgres service: the roles and the eva database, once, on the first
# start of an empty volume (docker-entrypoint-initdb.d). Passwords come from .env.postgres and are passed as psql
# variables: never echoed, never in a file in the image. The schema itself is built by the api on start-up
# (init_db as eva_migrator through DATABASE_MIGRATOR_URL) or by `python ops.py migrate`.
set -euo pipefail
for name in EVA_MIGRATOR_PASSWORD EVA_APP_PASSWORD EVA_RO_PASSWORD EVA_BACKUP_PASSWORD; do
  if [ -z "${!name:-}" ]; then echo "postgres-init: $name is not set (.env.postgres)" >&2; exit 1; fi
done
psql -v ON_ERROR_STOP=1 --username postgres --dbname postgres \
  -v migrator_pw="$EVA_MIGRATOR_PASSWORD" -v app_pw="$EVA_APP_PASSWORD" \
  -v ro_pw="$EVA_RO_PASSWORD" -v backup_pw="$EVA_BACKUP_PASSWORD" <<'SQL'
CREATE ROLE eva_migrator LOGIN PASSWORD :'migrator_pw';
CREATE ROLE eva_app      LOGIN PASSWORD :'app_pw';
CREATE ROLE eva_ro       LOGIN PASSWORD :'ro_pw';
CREATE ROLE eva_backup   LOGIN PASSWORD :'backup_pw';
-- Managed PostgreSQL (Cloud SQL) runs this as a non-superuser with CREATEROLE: PG16 lets it own a database for
-- eva_migrator only as a member, and it may not hand out pg_read_all_data (docs/DEPLOY_GCP.md A5). A superuser is unaffected.
GRANT eva_migrator TO CURRENT_USER;
DO $$
BEGIN
  GRANT pg_read_all_data TO eva_backup;
EXCEPTION WHEN insufficient_privilege THEN
  RAISE NOTICE 'pg_read_all_data is not grantable here: eva_backup reads through default privileges instead';
END $$;
CREATE DATABASE eva OWNER eva_migrator TEMPLATE template0 ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C';
REVOKE ALL ON DATABASE eva FROM PUBLIC;
GRANT CONNECT ON DATABASE eva TO eva_app, eva_ro, eva_backup;
ALTER ROLE eva_migrator IN DATABASE eva SET search_path = eva;
ALTER ROLE eva_app      IN DATABASE eva SET search_path = eva;
ALTER ROLE eva_ro       IN DATABASE eva SET search_path = eva;
SQL
psql -v ON_ERROR_STOP=1 --username postgres --dbname eva <<'SQL'
REVOKE CREATE ON SCHEMA public FROM PUBLIC;
-- Whatever eva_migrator creates later (the eva schema, its tables and sequences) is readable by eva_backup, for
-- `ops.py backup` where pg_read_all_data could not be granted. Read-only: SELECT and USAGE, nothing else.
ALTER DEFAULT PRIVILEGES FOR ROLE eva_migrator GRANT USAGE ON SCHEMAS TO eva_backup;
ALTER DEFAULT PRIVILEGES FOR ROLE eva_migrator GRANT SELECT ON TABLES TO eva_backup;
ALTER DEFAULT PRIVILEGES FOR ROLE eva_migrator GRANT SELECT ON SEQUENCES TO eva_backup;
SQL
echo "postgres-init: roles and database eva created"
