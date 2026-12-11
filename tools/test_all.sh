#!/usr/bin/env bash
# Run the test suite on both backends and print one summary line per backend (PostgreSQL prompt 2).
#
#   bash tools/test_all.sh            sqlite run, then a postgres run against a local postgres:16 container
#   bash tools/test_all.sh --stop     remove the test container and exit
#   PYTEST_ARGS="-x" bash tools/test_all.sh   extra pytest arguments for both runs
#
# The container (eva-pg16-test, 127.0.0.1:15432; see docs/postgres/INVENTORY.md section 8) is started if it is not
# running, with a generated password that is never printed; a running one is reused and its password read back from
# the container. It holds throw-away test databases only and is left running for the next run. Exit status is
# non-zero if either run failed.
set -u
cd "$(dirname "$0")/.."

CONTAINER=eva-pg16-test
PORT=15432
IMAGE=postgres:16
if [ -x .venv/Scripts/python.exe ]; then PY=.venv/Scripts/python.exe
elif [ -x .venv/bin/python ]; then PY=.venv/bin/python
else PY=python; fi

if [ "${1:-}" = "--stop" ]; then
  docker rm -f "$CONTAINER" >/dev/null 2>&1 && echo "removed $CONTAINER" || echo "$CONTAINER was not running"
  exit 0
fi

summary() {  # $1 backend, $2 log file, $3 exit status
  local last reasons
  last=$(grep -E "^(=+ )?[0-9]+ (passed|failed|skipped|error)|no tests ran" "$2" | tail -1 | sed -E 's/^=+ //; s/ =+$//')
  reasons=$(grep -E "^SKIPPED \[[0-9]+\]" "$2" | sed -E 's/^SKIPPED \[([0-9]+)\] [^:]+:[0-9]+: (.*)$/\1 \2/' |
            awk '{n=$1; $1=""; sub(/^ /,""); c[$0]+=n} END {for (r in c) printf "%s%d x %s", (i++ ? "; " : ""), c[r], r}')
  printf '%-8s %s (exit %s)%s\n' "$1:" "${last:-no summary}" "$3" "${reasons:+ | skipped: $reasons}"
}

LOGS=$(mktemp -d)
trap 'rm -rf "$LOGS"' EXIT

EVA_TEST_BACKEND=sqlite "$PY" -m pytest -q -rs ${PYTEST_ARGS:-} >"$LOGS/sqlite.log" 2>&1
SQLITE_STATUS=$?

if ! docker info >/dev/null 2>&1; then
  echo "docker is not running: postgres run skipped" >"$LOGS/postgres.log"
  POSTGRES_STATUS=1
else
  if [ -z "$(docker ps -q -f name="^${CONTAINER}$")" ]; then
    docker rm -f "$CONTAINER" >/dev/null 2>&1
    PW=$("$PY" -c "import secrets; print(secrets.token_urlsafe(24))")
    docker run -d --name "$CONTAINER" -e POSTGRES_PASSWORD="$PW" -p "127.0.0.1:${PORT}:5432" "$IMAGE" >/dev/null
  fi
  PW=$(docker exec "$CONTAINER" printenv POSTGRES_PASSWORD)
  for _ in $(seq 1 60); do
    docker exec "$CONTAINER" pg_isready -U postgres -h 127.0.0.1 >/dev/null 2>&1 && break
    sleep 1
  done
  DATABASE_URL_TEST="postgresql://postgres:${PW}@127.0.0.1:${PORT}/postgres" EVA_TEST_BACKEND=postgres \
    "$PY" -m pytest -q -rs ${PYTEST_ARGS:-} >"$LOGS/postgres.log" 2>&1
  POSTGRES_STATUS=$?
  unset PW
fi

summary sqlite "$LOGS/sqlite.log" "$SQLITE_STATUS"
summary postgres "$LOGS/postgres.log" "$POSTGRES_STATUS"
for backend in sqlite postgres; do
  status_var="$(echo "$backend" | tr a-z A-Z)_STATUS"
  if [ "${!status_var}" -ne 0 ]; then
    echo "--- $backend: last lines of the log ---"
    tail -25 "$LOGS/$backend.log"
  fi
done
[ "$SQLITE_STATUS" -eq 0 ] && [ "$POSTGRES_STATUS" -eq 0 ]
