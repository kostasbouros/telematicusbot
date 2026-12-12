# Eva in one container: Streamlit on port 8501. One instance only: SQLite (DB_PATH) and the in-process breakers and
# model-call limit need a single long-running process with a persistent disk mounted at /app/data.
# Secrets (.env, .streamlit/secrets.toml) are never baked in: pass them at run time (README "Deploy with Docker").
FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# postgresql-client: pg_dump and pg_restore for `python ops.py backup` and `restore-test` when DATABASE_URL is set.
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client \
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
EXPOSE 8501

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8501/_stcore/health', timeout=4)"

CMD ["streamlit", "run", "app.py", "--server.address=0.0.0.0", "--server.port=8501", "--server.headless=true"]
