"""The image's pg_dump/pg_restore must be the server's major version: pg_restore 17 sends SET transaction_timeout,
which a 16 server rejects, so restore-test (and a real restore) fails on a mismatch."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_client_tools_match_the_postgres_server_version():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    compose = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    client = re.search(r"^ARG PG_MAJOR=(\d+)$", dockerfile, re.M)
    server = re.search(r"^\s*image:\s*postgres:(\d+)", compose, re.M)
    assert client and server, "PG_MAJOR in Dockerfile or the postgres image in docker-compose.yml not found"
    assert client.group(1) == server.group(1)
    assert "postgresql-client-${PG_MAJOR}" in dockerfile
