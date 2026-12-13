"""Eva data API (API prompt 2: skeleton). The only process that may hold the database once the cutover is done.

It wraps the public db.* functions; it never reimplements them. Design: docs/api/DESIGN.md, contract: docs/api/openapi.yaml.
Run: uvicorn eva_api.app:create_app --factory --host 127.0.0.1 --port 8000 (SQLite: exactly one worker).
"""
