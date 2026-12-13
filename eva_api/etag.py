"""Weak ETags for the read-heavy chat routes (DESIGN 6.5): the tag is a hash of the answer itself, so it needs no db support
and a 304 can never hide a change. A 304 still costs the database read; it saves the body and the client's parsing."""
import hashlib
import json

from fastapi import Request, Response
from fastapi.responses import JSONResponse


def respond(request: Request, payload):
    tag = 'W/"' + hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()).hexdigest()[:24] + '"'
    if request.headers.get("if-none-match") == tag:
        return Response(status_code=304, headers={"ETag": tag})
    return JSONResponse(payload, headers={"ETag": tag})
