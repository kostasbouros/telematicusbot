"""The rest of the chat's data over HTTP (API prompt 4, slice 2). Same names, arguments and results as db.

Where db answers "nothing" for a chat that is not there (None, 0, []), a chat the proofs do not open answers the same
(404 -> that value); a write that needs the row raises db.IntegrityError like a foreign key, so callers see nothing new."""
import uuid

import db
from store import client, codec

DEVICE = "X-Eva-Device-Hash"
PAGE = 200  # the API's cap on one list


def _key():
    """A fresh Idempotency-Key per call: the client's one retry of this call reuses it, so a timeout never doubles a write."""
    return uuid.uuid4().hex


def _call(method, path, **kwargs):
    return client.get().request(method, path, proofs=True, **kwargs)


def list_conversations(ids=None, limit=50):
    if ids is None:  # every chat: no route (the app lists only its own session's chats); only a data process lists all
        import store
        raise store.NotADataProcess("store.list_conversations() without ids has no route")
    ids = list(ids)
    if limit <= 0:
        return []
    rows = []
    for start in range(0, len(ids), PAGE):  # one request per 200 ids; the API caps a list
        body = _call("GET", "/v1/conversations", params={"ids": ",".join(str(i) for i in ids[start:start + PAGE]),
                                                         "limit": min(limit, PAGE)})
        rows += codec.field(body, "items", list)
    return sorted(rows, key=lambda r: r["id"], reverse=True)[:limit]


def resumable_conversation(resume_hash, minutes):
    return client.get().request("POST", "/v1/resume-lookups", body={"resume_hash": resume_hash, "active_within_minutes": minutes},
                                safe=True)["conversation_id"]


def device_conversations(device_hash, limit=50):
    body = client.get().request("GET", "/v1/device-conversations", params={"limit": limit}, headers={DEVICE: device_hash})
    return codec.field(body, "conversation_ids", list)


def remember_device(conversation_ids, device_hash):
    ids = list(conversation_ids)
    if ids:  # db with no ids changes nothing
        _call("PUT", "/v1/device-conversations", body={"conversation_ids": ids}, headers={DEVICE: device_hash},
              absent={"not_found": None})


def forget_device(device_hash):
    client.get().request("DELETE", "/v1/device-conversations", headers={DEVICE: device_hash})


def conversation_spend(conversation_id):
    return _call("GET", f"/v1/conversations/{conversation_id}/spend", absent={"not_found": {"usd": 0}})["usd"]


def last_staff_message_id(conversation_id):
    return _call("GET", f"/v1/conversations/{conversation_id}/latest-staff-message", absent={"not_found": {"message_id": 0}})["message_id"]


def takeover_holder(conversation_id):
    """db returns the staff email; the chat scope gets "staff" or None (callers only test it for truth)."""
    admin = client.staff_identity() is not None
    return client.get().request("GET", f"/v1/conversations/{conversation_id}/takeover",
                                proofs=not admin, admin=admin,
                                absent={"not_found": {"holder": None}})["holder"]


def record_tool_call(conversation_id, tool, args_hash, status, model):
    if conversation_id is None:  # the route is per chat; the chat always creates its conversation before a tool runs
        import store
        raise store.NotADataProcess("store.record_tool_call() without a conversation has no route")
    body = {"tool": tool, "args_hash": args_hash, "status": status, "model": model}
    if _call("POST", f"/v1/conversations/{conversation_id}/tool-calls", body=body, key=_key(), absent={"not_found": False}) is False:
        raise db.IntegrityError("conversation not found")


def save_rating(conversation_id, value, comment=""):
    _call("PUT", f"/v1/conversations/{conversation_id}/rating", body={"value": value, "comment": comment}, absent={"not_found": None})


def save_feedback(message_id, conversation_id, question, reply, model, value, comment=""):
    body = {"conversation_id": conversation_id, "question": question, "reply": reply, "model": model, "value": value,
            "comment": comment}
    _call("PUT", f"/v1/messages/{message_id}/feedback", body=body, absent={"not_found": None})


def record_usage(rows):
    rows = list(rows)
    for start in range(0, len(rows), 50):  # the API takes at most 50 rows a request; each request has its own key
        if _call("POST", "/v1/usage-records", body={"rows": rows[start:start + 50]}, key=_key(), absent={"not_found": False}) is False:
            raise db.IntegrityError("conversation not found")


def spend_between(start, end):
    return client.get().request("GET", "/v1/spend", params={"start": start, "end": end})["usd"]


def take_token(key, capacity, per_second, now=None):
    """Spends a token: never retried (a second attempt would take a second token)."""
    body = {"key": key, "capacity": capacity, "per_second": per_second, "now": now}
    if key.startswith("login:"):
        return client.get().request("POST", "/v1/rate-limit-checks", body=body, admin=True,
                                    admin_unattributed=client.staff_identity() is None,
                                    never_retry=True)["allowed"]
    return client.get().request("POST", "/v1/rate-limit-checks", body=body)["allowed"]


def record_budget_alert(period, level, spend_usd, cap_usd):
    body = {"period": period, "level": level, "spend_usd": spend_usd, "cap_usd": cap_usd}
    return client.get().request("POST", "/v1/budget-alerts", body=body)["created"]


def record_error(severity, source, code, error_class=None, conversation_id=None, request_id=None):
    """Never retried by the caller (errorlog drops a failed write); one attempt, no Idempotency-Key needed for a log row."""
    body = {"severity": severity, "source": source, "code": code, "error_class": error_class,
            "conversation_id": conversation_id, "request_id": request_id}
    return codec.field(client.get().request("POST", "/v1/error-events", body=body, never_retry=True), "id", int)


def current_content(now=None):
    return codec.field(client.get().request("GET", "/v1/content/current", params=_now(now)), "items", list)


def published_snapshot(now=None):
    body = client.get().request("GET", "/v1/content/snapshot", params=_now(now))
    return body["publication_id"], codec.field(body, "items", list)


def product_snapshot(product, now=None):
    # None and db.PRODUCT_UNSURE mean the same (shared items only); the route reads a missing product as "every product"
    body = client.get().request("GET", "/v1/content/snapshot", params={"product": product or "unsure", **_now(now)})
    return body["publication_id"], codec.field(body, "items", list)


def starter_questions(product, language, now=None):
    params = {"language": language, **({"product": product} if product is not None else {}), **_now(now)}
    return codec.field(client.get().request("GET", "/v1/starter-questions", params=params), "items", list)


def content_by_revision_ids(ids):
    ids = list(ids)
    return codec.field(client.get().request("GET", "/v1/content/revisions", params={"ids": ",".join(str(i) for i in ids)}),
                       "items", list) if ids else []


def active_lessons(now=None):
    return codec.field(client.get().request("GET", "/v1/lessons", params={"status": "active", **_now(now)}), "items", list)


def product_lessons(product, now=None):
    # None means "shared only", the same as "unsure"; an absent query parameter would mean every lesson.
    product = "unsure" if product is None else product
    return codec.field(client.get().request("GET", "/v1/lessons", params={"status": "active", "product": product,
                                                                          **_now(now)}), "items", list)


def lessons_by_ids(ids):
    ids = list(ids)
    return codec.field(client.get().request("GET", "/v1/lesson-texts", params={"ids": ",".join(str(i) for i in ids)}),
                       "texts", list) if ids else []


def _now(now):
    return {} if now is None else {"now": now}
