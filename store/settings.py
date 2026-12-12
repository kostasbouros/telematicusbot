"""Settings domain: GET /v1/settings/version (the only slice routed so far). Same name, arguments and return as db."""
from store import client, codec


def settings_version():
    return codec.field(client.get().request("GET", "/v1/settings/version"), "version", int)
