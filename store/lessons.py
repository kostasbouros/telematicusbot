"""Staff lesson lifecycle functions; policy and caps remain enforced by db.py."""
import uuid

from store import client, codec


def lesson_usage():
    values = codec.field(client.get().request("GET", "/v1/lesson-usage", admin=True), "usage", list)
    if len(values) != 2 or any(not isinstance(value, int) or isinstance(value, bool) for value in values):
        import db
        raise db.DBError("unexpected API response")
    return tuple(values)


def list_lessons():
    body = client.get().request("GET", "/v1/lessons", params={"status": "all"}, admin=True)
    return codec.field(body, "items", list)


def propose_lesson(text, owner, token_estimate, source_conversation_id=None, feedback_id=None, product=None):
    client.require_staff_actor(owner)
    result = client.get().request(
        "POST", "/v1/lessons", body={"text": text, "token_estimate": token_estimate,
                                    "source_conversation_id": source_conversation_id, "feedback_id": feedback_id,
                                    "product": product},
        key=uuid.uuid4().hex, admin=True)
    return codec.field(result, "lesson_id", int)


def link_lesson_case(lesson_id, case_id):
    client.get().request("PUT", f"/v1/lessons/{lesson_id}/case", body={"case_id": str(case_id)}, admin=True)


def approve_lesson(lesson_id, actor):
    client.require_staff_actor(actor)
    client.get().request("POST", f"/v1/lessons/{lesson_id}/approval", admin=True)


def activate_lesson(lesson_id, actor, now=None):
    client.require_staff_actor(actor)
    client.get().request("POST", f"/v1/lessons/{lesson_id}/activation", body={"now": now}, admin=True)


def retire_lesson(lesson_id, actor):
    client.require_staff_actor(actor)
    client.get().request("POST", f"/v1/lessons/{lesson_id}/retirement", admin=True)


def promote_lesson(lesson_id, category_id, actor):
    client.require_staff_actor(actor)
    result = client.get().request("POST", f"/v1/lessons/{lesson_id}/promotion",
                                  body={"category_id": category_id}, key=uuid.uuid4().hex, admin=True)
    return codec.field(result, "revision_id", int)
