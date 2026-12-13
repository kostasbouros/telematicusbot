"""The OpenAPI document: FastAPI's, adjusted so errors are problem+json as in docs/api/openapi.yaml."""
from fastapi.openapi.utils import get_openapi

DESCRIPTIONS = {400: "Malformed request", 401: "Missing or invalid token", 403: "Wrong scope, role or locked setting",
                404: "Not found (also: not authorised for this conversation)",
                409: "Refused by a business rule or a trigger (code says which)", 413: "Body too large",
                422: "Validation failed, or idempotency key reused with a different body",
                429: "API rate limit (Retry-After)", 500: "Unexpected error (generic text only)",
                503: "Database busy or unreachable (Retry-After when retryable)"}
PROBLEM_SCHEMA = {"type": "object", "required": ["type", "title", "status", "code", "request_id"], "properties": {
    "type": {"type": "string", "description": "urn:eva:problem:<code>"}, "title": {"type": "string"},
    "status": {"type": "integer"}, "code": {"type": "string"}, "detail": {"type": "string"},
    "request_id": {"type": "string"}, "retryable": {"type": "boolean"},
    "errors": {"type": "array", "items": {"type": "object", "properties": {
        "field": {"type": "string"}, "message": {"type": "string"}}}}}}


def problems_for(*statuses):
    """`responses=` entries for the problem+json errors a route can return."""
    return {s: {"description": DESCRIPTIONS[s], "content": {"application/problem+json": {
        "schema": {"$ref": "#/components/schemas/Problem"}}}} for s in statuses}


def build(app):
    if app.openapi_schema:
        return app.openapi_schema
    schema = get_openapi(title="Eva data API", version="1.0.0", openapi_version="3.1.0", routes=app.routes,
                         description="Wraps the public db.* functions. Contract and rules: docs/api/DESIGN.md; "
                                     "design-time route table: docs/api/openapi.yaml.")
    schema.setdefault("components", {}).setdefault("securitySchemes", {})["bearerAuth"] = {
        "type": "http", "scheme": "bearer",
        "description": "Service token. Scopes: chat, admin:read, admin:write. Only SHA-256 hashes are configured on the API."}
    schemas = schema["components"].setdefault("schemas", {})
    schemas["Problem"] = PROBLEM_SCHEMA
    schemas.pop("HTTPValidationError", None)
    schemas.pop("ValidationError", None)
    for operations in schema["paths"].values():
        for operation in operations.values():
            if "422" in operation.get("responses", {}):  # FastAPI's default 422 is not our error shape
                operation["responses"]["422"] = problems_for(422)[422]
    app.openapi_schema = schema
    return schema
