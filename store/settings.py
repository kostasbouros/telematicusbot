"""Settings domain. These wrappers keep db's names, arguments and return shapes."""
import uuid

from store import client, codec


def settings_version():
    body = client.get().cached_get("/v1/settings/version", ttl=0)
    return codec.field(body, "version", int)


def settings_overrides():
    from store import uidata
    return uidata.settings_overrides()


def settings_history(limit=200):
    body = client.get().cached_get("/v1/settings/history", params={"limit": limit}, ttl=0, admin=True)
    return codec.field(body, "items", list)


def set_setting(name, value, old_display, new_display, actor, reason):
    client.require_staff_actor(actor)
    body = {"old_display": old_display, "new_display": new_display, "reason": reason}
    if value is None:
        client.get().request("DELETE", f"/v1/settings/{name}", body=body, admin=True)
    else:
        client.get().request("PUT", f"/v1/settings/{name}", body={"value": value, **body}, admin=True)
    client.get().forget_cache()
