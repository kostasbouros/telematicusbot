"""UI text, languages and the chat's view of the settings over HTTP (API prompt 5, slice A). Same names, arguments and results as db.
UI text and the language list are remembered for config.STORE_CACHE_TTL_S seconds (then revalidated by ETag): they are read every turn
and change a few times a month. Nothing that gates a write or that a new chat freezes is cached."""

from store import client, codec


def ui_languages(enabled_only=False):
    body = client.get().cached_get("/v1/ui-languages", params={"enabled_only": "true" if enabled_only else "false"})
    return codec.field(body, "items", list)


def ui_text(lang):
    return codec.field(client.get().cached_get(f"/v1/ui-text/{lang}"), "texts", dict)


def settings_overrides():
    """What this process may apply: raw secrets go only to an allowlisted settings admin, except RUNTIME_SECRETS (provider
    keys, SMTP password), which every caller gets because this process uses them."""
    return codec.field(settings_override_details(), "overrides", dict)


def settings_override_details():
    """The settings page also uses the API's secret_set projection for staff without raw-secret access."""
    return client.get().cached_get("/v1/settings/overrides", ttl=0, admin=client.staff_identity() is not None)


def settings_secret_set():
    if client.staff_identity() is None:
        return set()
    body = settings_override_details()
    values = body.get("secret_set", [])
    return set(values) if isinstance(values, list) and all(isinstance(v, str) for v in values) else set()
