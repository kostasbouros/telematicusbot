"""Staff UI translation functions, preserving the db signatures and return shapes."""
import uuid

from store import client, codec


def ui_translation_rows(lang):
    body = client.get().request("GET", "/v1/ui-translations", params={"lang": lang}, admin=True)
    return codec.field(body, "items", list)


def ui_translation(revision_id):
    body = client.get().request("GET", f"/v1/ui-translations/{revision_id}", admin=True)
    value = body.get("translation") if isinstance(body, dict) else _unexpected()
    if value is not None and not isinstance(value, dict):
        return _unexpected()
    return value


def add_ui_translation(key, lang, text, actor, status="pending"):
    client.require_translation_actor(actor)
    body = {"lang": lang, "text": text, "status": status}
    result = client.get().request("POST", f"/v1/ui-strings/{key}/translations", body=body,
                                  key=uuid.uuid4().hex, admin=True)
    return codec.field(result, "translation_id", int)


def set_ui_translation_status(revision_id, status, actor):
    client.require_translation_actor(actor)
    client.get().request("PATCH", f"/v1/ui-translations/{revision_id}",
                         body={"status": status}, admin=True)


def add_ui_language(code, label, name_en, actor):
    client.require_translation_actor(actor)
    client.get().request("POST", "/v1/ui-languages", body={"code": code, "label": label, "name_en": name_en},
                         key=uuid.uuid4().hex, admin=True)


def set_ui_language_enabled(code, enabled):
    client.get().request("PATCH", f"/v1/ui-languages/{code}", body={"enabled": enabled}, admin=True)


def _unexpected():
    import db
    raise db.DBError("unexpected API response")
