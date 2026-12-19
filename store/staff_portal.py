"""Staff-portal API wrappers. Public signatures and values match db.py."""
import uuid

import db
from store import client, codec

PAGE = 200
MAX_ROWS = 1000


def _request(method, path, **kwargs):
    return client.get().request(method, path, admin=True, **kwargs)


def _collect(path, params=None, *, target=None, key="id"):
    rows, cursor = [], None
    requested = MAX_ROWS if target is None or target < 0 else min(target, MAX_ROWS)
    while len(rows) < requested:
        page_size = min(PAGE, requested - len(rows))
        query = dict(params or {}, limit=page_size)
        if cursor is not None:
            query["cursor"] = cursor
        body = _request("GET", path, params=query)
        items = codec.field(body, "items", list)
        rows.extend(items)
        cursor = codec.field(body, "next_cursor", (str, type(None)))
        if cursor is None or not items:
            break
    return rows[:requested]


def open_handoffs():
    return _collect("/v1/handoffs", key="conversation_id")


def pickup(conversation_id, actor):
    client.require_staff_actor(actor)
    body = _request("POST", f"/v1/conversations/{conversation_id}/takeover-claims",
                    absent={"takeover_held": {"held": False}})
    return body["held"]


def staff_reply(conversation_id, actor, text):
    client.require_staff_actor(actor)
    body = _request("POST", f"/v1/conversations/{conversation_id}/staff-replies",
                    body={"text": text}, key=uuid.uuid4().hex,
                    absent={"not_holder": None})
    return None if body is None else codec.field(body, "message_id", int)


def reply_templates(topic, language):
    return codec.field(_request("GET", "/v1/reply-templates", params={"topic": topic, "language": language}), "items", list)


def add_reply_template(actor, topic, language, title, body):
    client.require_staff_actor(actor)
    result = _request("POST", "/v1/reply-templates", key=uuid.uuid4().hex,
                      body={"topic": topic, "language": language, "title": title, "text": body})
    return codec.field(result, "id", int)


def archive_reply_template(template_id, actor):
    client.require_staff_actor(actor)
    return _request("POST", f"/v1/reply-templates/{template_id}/archive", absent={"not_found": False}) is not False


def grid_layout(actor, grid_id):
    client.require_staff_actor(actor)
    return _request("GET", f"/v1/grid-layouts/{grid_id}").get("layout")


def save_grid_layout(actor, grid_id, layout):
    client.require_staff_actor(actor)
    _request("PUT", f"/v1/grid-layouts/{grid_id}", body={"layout": layout})


def reset_grid_layout(actor, grid_id):
    client.require_staff_actor(actor)
    _request("DELETE", f"/v1/grid-layouts/{grid_id}")


def create_staff_session(actor, token_hash):
    client.require_staff_actor(actor)
    _request("POST", "/v1/staff-login-sessions", body={"token_hash": token_hash})


def resume_staff_session(token_hash, idle_minutes):
    """Before anyone is signed in: the admin token only, no actor."""
    body = client.get().request("POST", "/v1/staff-login-sessions/resume", admin=True, admin_unattributed=True,
                                body={"token_hash": token_hash, "idle_minutes": idle_minutes}, never_retry=True)
    return codec.field(body, "email", (str, type(None)))


def end_staff_session(actor, token_hash):
    client.require_staff_actor(actor)
    _request("POST", "/v1/staff-login-sessions/end", body={"token_hash": token_hash})


def past_staff_replies(topic, language, exclude_conversation=None, limit=8):
    params = {"topic": topic, "language": language, "limit": limit}
    if exclude_conversation is not None:
        params["exclude_conversation"] = exclude_conversation
    return codec.field(_request("GET", "/v1/reply-suggestions", params=params), "items", list)


def handback(conversation_id, actor):
    client.require_staff_actor(actor)
    result = _request("POST", f"/v1/conversations/{conversation_id}/handbacks",
                      absent={"not_holder": False})
    return result is not False


def takeover_events(conversation_id):
    return codec.field(_request("GET", f"/v1/conversations/{conversation_id}/takeover-events"), "items", list)


def conversation_continuations(conversation_id):
    return codec.field(_request("GET", f"/v1/conversations/{conversation_id}/continuations"), "items", list)


def list_tickets(conversation_id=None, limit=-1):
    if conversation_id is not None:
        from store import conversations
        return conversations.list_tickets(conversation_id, limit)
    if limit == 0:
        return []
    return _collect("/v1/tickets", target=limit)


def count_tickets():
    return codec.field(_request("GET", "/v1/counts/tickets"), "count", int)


def count_feedback(status="new"):
    return codec.field(_request("GET", "/v1/counts/feedback", params={"status": status}), "count", int)


def list_feedback(status="new", limit=100):
    if limit == 0:
        return []
    return _collect("/v1/feedback", {"status": status}, target=limit)


def get_feedback(feedback_id):
    return _request("GET", f"/v1/feedback/{feedback_id}")


def dismiss_feedback(feedback_id):
    _request("POST", f"/v1/feedback/{feedback_id}/dismissal")


def list_grounding_flags(limit=100):
    if limit == 0:
        return []
    return _collect("/v1/grounding-flags", target=limit)


def mark_grounding_reviewed(message_id):
    _request("POST", f"/v1/messages/{message_id}/grounding-review")


def accuracy_stats():
    return codec.field(_request("GET", "/v1/accuracy"), "items", list)


def outcome_stats():
    return codec.field(_request("GET", "/v1/conversation-outcomes"), "outcomes", dict)


def list_ratings(limit=50):
    if limit == 0:
        return []
    return _collect("/v1/ratings", target=limit, key="conversation_id")


def add_review(row):
    client.require_staff_actor(row.get("reviewer"))
    body = _request("POST", "/v1/reviews", body={"row": row}, key=uuid.uuid4().hex)
    return codec.field(body, "review_id", int)


def current_reviews(conversation_ids=None):
    if conversation_ids is None:
        return _collect("/v1/reviews")
    ids = list(conversation_ids)
    results = []
    for offset in range(0, len(ids), PAGE):
        results.extend(_collect("/v1/reviews", {"conversation_ids": ",".join(str(i) for i in ids[offset:offset + PAGE])}))
    return results


def review_history(conversation_id):
    return _collect(f"/v1/conversations/{conversation_id}/reviews")


def latest_scores():
    return _collect("/v1/scores", key="conversation_id")


def score_spend_since(start):
    return codec.field(_request("GET", "/v1/score-spend", params={"start": start}), "usd", (int, float))


def admin_conversations(start, end, limit=500):
    return _collect("/v1/audit/conversations", {"start": start, "end": end}, target=limit)


def message_timeline(conversation_id):
    return codec.field(_request("GET", f"/v1/conversations/{conversation_id}/timeline"), "items", list)


def usage_by_model(start, end):
    return codec.field(_request("GET", "/v1/analytics/usage-by-model", params={"start": start, "end": end}),
                       "items", list)


def usage_by_day(start, end):
    return codec.field(_request("GET", "/v1/analytics/usage-by-day", params={"start": start, "end": end}), "items", list)


def usage_rows(start, end):
    return _collect("/v1/analytics/usage-rows", {"start": start, "end": end})


def usage_breakdown(start, end):
    return codec.field(_request("GET", "/v1/analytics/usage-breakdown", params={"start": start, "end": end}),
                       "items", list)


def thinking_billing_stats(start, end):
    return codec.field(_request("GET", "/v1/analytics/thinking-billing", params={"start": start, "end": end}),
                       "items", list)


def tool_counts(start, end):
    return codec.field(_request("GET", "/v1/analytics/tool-counts", params={"start": start, "end": end}), "items", list)


def reply_sources(start, end):
    return codec.field(_request("GET", "/v1/analytics/reply-sources", params={"start": start, "end": end}), "items", list)


def conversation_facts(start, end):
    return _collect("/v1/analytics/conversation-facts", {"start": start, "end": end})


def repeat_contacts(start, end, days):
    body = _request("GET", "/v1/analytics/repeat-contacts",
                    params={"start": start, "end": end, "days": days, "by": "contact"})
    return body["repeats"], body["base"]


def repeat_contacts_by_device(start, end, days):
    body = _request("GET", "/v1/analytics/repeat-contacts",
                    params={"start": start, "end": end, "days": days, "by": "device"})
    return body["repeats"], body["base"]


def list_budget_alerts(limit=20):
    return codec.field(_request("GET", "/v1/budget-alerts", params={"limit": limit}), "items", list)


def list_errors(start, end, severity=None, source=None, status=None, limit=500):
    params = {"start": start, "end": end, "limit": limit}
    params.update({k: v for k, v in (("severity", severity), ("source", source), ("status", status)) if v})
    return codec.field(_request("GET", "/v1/error-events", params=params), "items", list)


def acknowledge_error(error_id, actor, note=""):
    identity = client.staff_identity()
    client.require_staff_actor(actor or (identity[0] if identity else None))
    body = _request("POST", f"/v1/error-events/{error_id}/acknowledgement", body={"note": note or ""})
    return codec.field(body, "acknowledged", bool)


def list_eval_runs():
    return _collect("/v1/eval-runs")


def get_eval_result(cache_key):
    return _request("GET", f"/v1/eval-results/{cache_key}")["result"]


def find_conversations(conversation_id=None, contact=None, customer_id=None):
    body = _request("POST", "/v1/conversation-searches",
                    body={"conversation_id": conversation_id, "contact": contact, "customer_id": customer_id},
                    safe=True)
    return codec.field(body, "conversation_ids", list)


def verified_customer_ids(conversation_ids):
    body = _request("POST", "/v1/verified-customer-lookups",
                    body={"conversation_ids": list(conversation_ids)}, safe=True)
    return set(codec.field(body, "customer_ids", list))


def export_conversations(ids):
    body = _request("POST", "/v1/exports", body={"ids": list(ids)}, long=True)
    return codec.field(body, "items", list)


def export_datasets(datasets, start, end, actor, fmt, limit=None):
    """The API takes the person from the signed-in session and owns the row cap: neither is sent from here."""
    if limit is not None:
        raise ValueError("The row cap is set by the API.")
    client.require_staff_actor(actor)
    body = _request("POST", "/v1/export-datasets",
                    body={"datasets": list(datasets), "start": start, "end": end, "format": fmt}, long=True)
    return codec.field(body, "tables", dict)


def erase_conversations(ids, actor=None):
    identity = client.staff_identity()
    actor = actor or (identity[0] if identity else None)
    client.require_staff_actor(actor)
    body = _request("POST", "/v1/erasures", body={"ids": list(ids)}, key=uuid.uuid4().hex)
    return codec.field(body, "counts", dict)


def list_erasures(limit=50):
    return codec.field(_request("GET", "/v1/erasures", params={"limit": limit}), "items", list)


def purge_older_than(days):
    identity = client.staff_identity()
    client.require_staff_actor(identity[0] if identity else None)
    body = _request("POST", "/v1/retention/purges", body={"days": days}, key=uuid.uuid4().hex)
    return codec.field(body, "purged", int)


def staff_seen(email, idle_minutes):
    client.require_staff_actor(email)
    return codec.field(_request("PUT", "/v1/staff-sessions/current",
                                params={"idle-minutes": idle_minutes}), "active", bool)


def staff_idle(email, idle_minutes):
    identity = client.staff_identity()
    if not identity:
        raise PermissionError("actor_required")
    if email is not None:
        client.require_staff_actor(email)
    return codec.field(_request("GET", "/v1/staff-sessions/current",
                                params={"email": email or "", "idle-minutes": idle_minutes}), "idle", bool)


def reset_bucket(key):
    _request("POST", "/v1/rate-limit-resets", body={"key": key})


# --- RBAC (docs/decisions/0001-db-driven-rbac.md) ---------------------------------------------------------------------

def _present(**fields):
    return {name: value for name, value in fields.items() if value is not None}


def _items(path, params=None):
    return codec.field(_request("GET", path, params=params), "items", list)


def rbac_events(limit=200):
    return _items("/v1/rbac/events", {"limit": limit})


def rbac_users():
    return _items("/v1/rbac/users")


def rbac_create_user(actor, email, display_name=""):
    client.require_staff_actor(actor)
    return codec.field(_request("POST", "/v1/rbac/users", key=uuid.uuid4().hex,
                                body={"email": email, "display_name": display_name}), "email", str)


def rbac_update_user(actor, email, display_name=None, status=None):
    client.require_staff_actor(actor)
    _request("PATCH", f"/v1/rbac/users/{email}", body=_present(display_name=display_name, status=status))


def rbac_set_user_roles(actor, email, role_ids):
    client.require_staff_actor(actor)
    _request("PUT", f"/v1/rbac/users/{email}/roles", body={"ids": list(role_ids or ())})


def rbac_roles(include_archived=True):
    return _items("/v1/rbac/roles", {"include_archived": include_archived})


def rbac_create_role(actor, name, tier):
    client.require_staff_actor(actor)
    return codec.field(_request("POST", "/v1/rbac/roles", key=uuid.uuid4().hex, body={"name": name, "tier": tier}), "id", int)


def rbac_update_role(actor, role_id, name=None, tier=None, archived=None):
    client.require_staff_actor(actor)
    _request("PATCH", f"/v1/rbac/roles/{role_id}", body=_present(name=name, tier=tier, archived=archived))


def rbac_set_role_templates(actor, role_id, template_ids):
    client.require_staff_actor(actor)
    _request("PUT", f"/v1/rbac/roles/{role_id}/templates", body={"ids": list(template_ids or ())})


def rbac_templates(include_archived=True):
    return _items("/v1/rbac/templates", {"include_archived": include_archived})


def rbac_create_template(actor, name, permissions):
    client.require_staff_actor(actor)
    return codec.field(_request("POST", "/v1/rbac/templates", key=uuid.uuid4().hex,
                                body={"name": name, "permissions": list(permissions or ())}), "id", int)


def rbac_update_template(actor, template_id, name=None, archived=None):
    client.require_staff_actor(actor)
    _request("PATCH", f"/v1/rbac/templates/{template_id}", body=_present(name=name, archived=archived))


def rbac_set_template_permissions(actor, template_id, permissions):
    client.require_staff_actor(actor)
    _request("PUT", f"/v1/rbac/templates/{template_id}/permissions", body={"permissions": list(permissions or ())})


def rbac_groups(include_archived=True):
    return _items("/v1/rbac/groups", {"include_archived": include_archived})


def rbac_create_group(actor, name):
    client.require_staff_actor(actor)
    return codec.field(_request("POST", "/v1/rbac/groups", key=uuid.uuid4().hex, body={"name": name}), "id", int)


def rbac_update_group(actor, group_id, name=None, archived=None):
    client.require_staff_actor(actor)
    _request("PATCH", f"/v1/rbac/groups/{group_id}", body=_present(name=name, archived=archived))


def rbac_set_group_members(actor, group_id, emails):
    client.require_staff_actor(actor)
    _request("PUT", f"/v1/rbac/groups/{group_id}/members", body={"emails": list(emails or ())})


def rbac_set_group_roles(actor, group_id, role_ids):
    client.require_staff_actor(actor)
    _request("PUT", f"/v1/rbac/groups/{group_id}/roles", body={"ids": list(role_ids or ())})


def rbac_seed_from_env(actor):
    client.require_staff_actor(actor)
    result = _request("POST", "/v1/rbac/seed")
    return {name: codec.field(result, name, int) for name in ("users", "roles", "templates")}


def resolve_access(email):
    """Before anyone has a role (sign-in): the admin token only, no actor, like resume_staff_session."""
    body = client.get().request("GET", "/v1/rbac/access", admin=True, admin_unattributed=True, params={"email": email})
    return codec.field(body, "tier", (str, type(None))), frozenset(codec.field(body, "permissions", list))
