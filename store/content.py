"""Staff-managed content and publication functions, with the same interfaces and return shapes as db."""
import uuid

from store import client, codec


def list_categories(include_archived=True):
    body = client.get().request("GET", "/v1/content/categories",
                                params={"include-archived": str(bool(include_archived)).lower()}, admin=True)
    return codec.field(body, "items", list)


def create_category(name, position=None, purpose="knowledge"):
    body = {"name": name, "position": position, "purpose": purpose}
    result = client.get().request("POST", "/v1/content/categories", body=body, key=uuid.uuid4().hex, admin=True)
    return codec.field(result, "category_id", int)


def update_category(category_id, name=None, position=None, active=None):
    client.get().request("PATCH", f"/v1/content/categories/{category_id}",
                         body={"name": name, "position": position, "active": active}, admin=True)


def list_items(category_id, include_archived=True):
    body = client.get().request("GET", f"/v1/content/categories/{category_id}/items",
                                params={"include-archived": str(bool(include_archived)).lower()}, admin=True)
    return codec.field(body, "items", list)


def create_item(category_id, title, body, position=None, actor=None, flags=None, status="draft"):
    if actor is not None:
        client.require_staff_actor(actor)
    result = client.get().request(
        "POST", f"/v1/content/categories/{category_id}/items",
        body={"title": title, "body": body, "position": position, "flags": flags},
        key=uuid.uuid4().hex, admin=True)
    return codec.field(result, "item_id", int)


def update_item(item_id, title=None, position=None, active=None, category_id=None, language=None, tags=None,
                product=None):
    if product is not None and not isinstance(product, str):
        product = ",".join(product)  # db takes a list too; the wire format is the comma-separated tag
    client.get().request("PATCH", f"/v1/content/items/{item_id}",
                         body={"title": title, "position": position, "active": active, "category_id": category_id,
                               "language": language, "tags": tags, "product": product}, admin=True)


def add_revision(item_id, body, actor=None, flags=None):
    if actor is not None:
        client.require_staff_actor(actor)
    result = client.get().request("POST", f"/v1/content/items/{item_id}/revisions",
                                  body={"body": body, "flags": flags}, key=uuid.uuid4().hex, admin=True)
    revision_id = result.get("revision_id") if isinstance(result, dict) else _unexpected()
    if revision_id is not None and (not isinstance(revision_id, int) or isinstance(revision_id, bool)):
        return _unexpected()
    return revision_id


def move_revision(revision_id, action):
    client.get().request("POST", f"/v1/content/revisions/{revision_id}/transitions",
                         body={"action": action}, admin=True)


def approve_revision(revision_id, actor, review_due=None, expires_at=None, confidence=None, source_ref=None):
    client.require_staff_actor(actor)
    client.get().request("POST", f"/v1/content/revisions/{revision_id}/approval",
                         body={"review_due": review_due, "expires_at": expires_at,
                               "confidence": confidence, "source_ref": source_ref}, admin=True)


def publish(actor, reason):
    client.require_staff_actor(actor)
    result = client.get().request("POST", "/v1/content/publications", body={"reason": reason},
                                  key=uuid.uuid4().hex, admin=True)
    return codec.field(result, "publication_id", int)


def list_publications(limit=20):
    body = client.get().request("GET", "/v1/content/publications", params={"limit": limit}, admin=True)
    return codec.field(body, "items", list)


def publish_preview():
    body = client.get().request("GET", "/v1/content/publication-preview", admin=True)
    return codec.field(body, "items", list)


def expiry_queue(now=None, warn_days=14):
    params = {"warn-days": warn_days}
    if now is not None:
        params["now"] = now
    return codec.field(client.get().request("GET", "/v1/content/expiring", params=params, admin=True), "items", list)


def unverified_items():
    return codec.field(client.get().request("GET", "/v1/content/unverified", admin=True), "items", list)


def never_verified():
    return codec.field(client.get().request("GET", "/v1/content/never-verified", admin=True), "items", list)


def list_revisions(item_id):
    body = client.get().request("GET", f"/v1/content/items/{item_id}/revisions", admin=True)
    return codec.field(body, "items", list)


def _unexpected():
    import db
    raise db.DBError("unexpected API response")
