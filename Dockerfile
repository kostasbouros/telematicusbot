# One image, two roles (API prompt 8; docker-compose.yml, docs/api/RUNBOOK.md):
#   app (default CMD): Streamlit chat + staff portal on 8501. It holds NO database variable: boot_guard refuses to start
#       it when DB_PATH (with data) or any DATABASE_*URL is set. It reaches its data only through EVA_API_URL + tokens.
#   api: `python -m uvicorn eva_api.app:create_app --factory --host 0.0.0.0 --port 8000 --workers 1` (2+ on PostgreSQL).
#       The only role with DB_PATH (persistent disk at /app/data) or DATABASE_URL. With SQLite: exactly one API container.
# The app keeps in-process breakers and the model-call limit: one app instance.
# Secrets (.env, .streamlit/secrets.toml) are never baked in: pass them at run time (README "Deploy with Docker").
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# pg_dump and pg_restore for `python ops.py backup` and `restore-test` in the api role (DATABASE_URL). Their major
# version must match the server (docker-compose.yml postgres:16): pg_restore 17 sends `SET transaction_timeout`, which
# a 16 server rejects, and pg_restore 16 cannot read a pg_dump 17 file. Debian's own postgresql-client is 17, so the
# client comes from the PostgreSQL apt repository. tests/test_image_versions.py keeps the two numbers equal.
# extra_ca (optional, see pip below) is used for the downloads of this step only and never stored in the image.
ARG PG_MAJOR=16
RUN --mount=type=secret,id=extra_ca,required=false \
    apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && CA=/etc/ssl/certs/ca-certificates.crt \
    && if [ -s /run/secrets/extra_ca ]; then cat "$CA" /run/secrets/extra_ca > /tmp/ca.pem && CA=/tmp/ca.pem; fi \
    && install -d /usr/share/postgresql-common/pgdg \
    && curl -fsSL --cacert "$CA" -o /usr/share/postgresql-common/pgdg/apt.postgresql.org.asc \
        https://www.postgresql.org/media/keys/ACCC4CF8.asc \
    && . /etc/os-release \
    && echo "deb [signed-by=/usr/share/postgresql-common/pgdg/apt.postgresql.org.asc] https://apt.postgresql.org/pub/repos/apt ${VERSION_CODENAME}-pgdg main" \
        > /etc/apt/sources.list.d/pgdg.list \
    && apt-get -o Acquire::https::CAInfo="$CA" update \
    && apt-get -o Acquire::https::CAInfo="$CA" install -y --no-install-recommends postgresql-client-${PG_MAJOR} \
    && rm -f /tmp/ca.pem \
    && apt-get purge -y --auto-remove curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
# Optional build secret extra_ca: a root certificate to trust while installing packages, for a build machine whose
# antivirus or proxy re-signs HTTPS (docker build --secret id=extra_ca,src=root.pem .). It is added to pip's own
# bundle for this step only and never stored in the image; without it the install is unchanged.
RUN --mount=type=secret,id=extra_ca,required=false \
    if [ -s /run/secrets/extra_ca ]; then \
        cat "$(python -c 'import pip._vendor.certifi as c; print(c.where())')" /run/secrets/extra_ca > /tmp/ca.pem \
        && PIP_CERT=/tmp/ca.pem pip install -r requirements.txt \
        && rm /tmp/ca.pem; \
    else \
        pip install -r requirements.txt; \
    fi

COPY . .
RUN useradd --create-home --uid 10001 eva \
    && mkdir -p /app/data \
    && chown -R eva /app/data

USER eva
EXPOSE 8501 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8501/_stcore/health', timeout=4)"

# The pre-check stops the container before Streamlit starts; app.py checks again on every run (Streamlit secrets too).
CMD ["sh", "-c", "python -m boot_guard && exec streamlit run app.py --server.address=0.0.0.0 --server.port=8501 --server.headless=true"]
