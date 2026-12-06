from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import config
import db
from fakes import go_live

PAGE = str(Path(__file__).parent.parent / "pages" / "admin.py")
FEEDBACK = str(Path(__file__).parent.parent / "pages" / "feedback.py")


def _logged_in(sign_in, page=PAGE, role="editor"):
    sign_in("ana@example.com", role)
    at = AppTest.from_file(page).run(timeout=30)
    assert not at.exception
    return at


def _category_id(name):
    return next(c["id"] for c in db.list_categories() if c["name"] == name)


def test_password_mode_needs_the_password(monkeypatch):
    monkeypatch.setattr(config, "STAFF_AUTH", "password")
    monkeypatch.setattr(config, "STAFF_PASSWORD", "s3cret")
    at = AppTest.from_file(PAGE).run(timeout=30)
    at.text_input[0].set_value("wrong").run(timeout=30)
    assert at.error and not at.tabs


@pytest.mark.parametrize("dev_online, editors, can_edit", [
    (False, {"ana@example.com"}, False),
    (True, {"ana@example.com"}, True),
    (True, {"ana@example.com", "bob@example.com"}, False),  # no single person to attribute saves to
])
def test_password_mode_edits_only_with_dev_online_and_one_editor(monkeypatch, dev_online, editors, can_edit):
    import staff
    monkeypatch.setattr(config, "STAFF_AUTH", "password")
    monkeypatch.setattr(config, "STAFF_PASSWORD", "s3cret")
    monkeypatch.setattr(config, "DEV_ONLINE", dev_online)
    monkeypatch.setattr(config, "STAFF_EDITORS", editors)
    at = AppTest.from_file(PAGE).run(timeout=30)
    at.text_input[0].set_value("s3cret").run(timeout=30)
    assert not at.exception and at.tabs
    assert any(b.label == "Add category" for b in at.button) == can_edit
    assert staff.staff_email() == ("ana@example.com" if can_edit else None)


def test_add_category_and_item(monkeypatch, sign_in):
    at = _logged_in(sign_in)
    new_category = next(t for t in at.text_input if t.label.startswith("New category"))
    new_category.set_value("Price list")
    next(b for b in at.button if b.label == "Add category").click().run(timeout=30)
    assert "Price list" in [c["name"] for c in db.list_categories()]

    at.selectbox(key="admin_category").set_value(_category_id("Products")).run(timeout=30)
    form_inputs = [t for t in at.text_input if t.label == "Title"]
    form_inputs[-1].set_value("Tracker X1")
    [a for a in at.text_area if a.label == "Content (markdown)"][-1].set_value("Battery backup: 8 hours.")
    next(b for b in at.button if b.label == "Add item").click().run(timeout=30)
    assert not at.exception
    added = next(i for i in db.list_items(_category_id("Products")) if i["title"] == "Tracker X1")
    assert added["status"] == "draft" and added["author"] == "ana@example.com"
    assert not any(c["title"] == "Tracker X1" for c in db.current_content())  # K1: live only after publish


def test_knowledge_block_over_threshold_warns_staff(monkeypatch, sign_in):
    """K3: a synthetic large published block raises the admin warning; below the threshold there is none."""
    monkeypatch.setattr(config, "KNOWLEDGE_WARN_TOKENS", 100_000)  # the default content alone is ~51k
    at = _logged_in(sign_in)
    assert not any("warning threshold" in w.value for w in at.warning)
    item = db.create_item(_category_id("FAQ"), "Synthetic bulk", "lorem ipsum " * (config.KNOWLEDGE_WARN_TOKENS // 2))
    go_live(item)
    at = _logged_in(sign_in)
    assert any("warning threshold" in w.value for w in at.warning)
    assert any(m.label == "Knowledge block" for m in at.metric)


def test_edit_adds_revision_and_archive_hides_item(monkeypatch, sign_in):
    item = db.create_item(_category_id("Products"), "Tracker X1", "Battery backup: 8 hours.")
    go_live(item)
    at = _logged_in(sign_in)
    at.selectbox(key="admin_category").set_value(_category_id("Products")).run(timeout=30)
    [a for a in at.text_area if a.value == "Battery backup: 8 hours."][0].set_value("Battery backup: 12 hours.")
    next(b for b in at.button if b.label == "Save").click().run(timeout=30)
    assert [r["body"] for r in db.list_revisions(item)] == ["Battery backup: 12 hours.", "Battery backup: 8 hours."]

    at.button(key=f"toggle_{item}").click().run(timeout=30)
    assert not any(c["title"] == "Tracker X1" for c in db.current_content())


def test_confirm_setting_is_a_radio_that_adds_a_revision(monkeypatch, sign_in):
    from prompts import CONFIRM_ITEMS, confirm_mode
    item = next(i for i in db.list_items(_category_id("Guardrails")) if i["title"] == CONFIRM_ITEMS)
    at = _logged_in(sign_in)
    at.selectbox(key="admin_category").set_value(_category_id("Guardrails")).run(timeout=30)
    at.radio(key=f"confirm_mode_{item['id']}").set_value("mark").run(timeout=30)
    at.button(key=f"confirm_save_{item['id']}").click().run(timeout=30)
    assert not at.exception
    body = db.list_revisions(item["id"])[0]["body"]
    assert body.startswith("mark\n") and confirm_mode([{"title": CONFIRM_ITEMS, "body": body}]) == "mark"


def test_feedback_page_lists_unsupported_figures_until_reviewed(monkeypatch, sign_in):
    cid = db.create_conversation("t")
    db.append_messages(cid, [{"role": "assistant", "content": [{"type": "text", "text": "It costs €89."}]}],
                       grounding_flags=["€89"])
    at = _logged_in(sign_in, FEEDBACK)
    assert any("€89" in m.value for m in at.markdown) and any("It costs €89." in t.value for t in at.text)
    next(b for b in at.button if b.label == "Reviewed").click().run(timeout=30)
    assert not at.exception and db.list_grounding_flags() == []


def test_feedback_page_labels_echoed_figures_and_can_hide_echo_only_rows(monkeypatch, sign_in):
    cid = db.create_conversation("t")
    db.append_messages(cid, [{"role": "assistant", "content": [{"type": "text", "text": "You paid €50."}]}],
                       grounding_flags=["echoed: €50"])
    db.append_messages(cid, [{"role": "assistant", "content": [{"type": "text", "text": "€50 now, €70 later."}]}],
                       grounding_flags=["echoed: €50", "€70"])
    at = _logged_in(sign_in, FEEDBACK)
    assert any(m.value == "**The customer said it:** €50" for m in at.markdown)
    assert sum("You paid €50." in t.value for t in at.text) == 1  # shown by default: echoes can hide a G3 claim
    at.checkbox(key="hide_echo_only").check().run(timeout=30)
    assert not any("You paid €50." in t.value for t in at.text)
    assert any("€70 later." in t.value for t in at.text)  # a row with an invented figure always stays


AUDIT = str(Path(__file__).parent.parent / "pages" / "audit.py")


def test_audit_page_shows_usage_and_transcript(monkeypatch, sign_in):
    cid = db.create_conversation("Battery alerts")
    message_id = db.append_messages(cid, [{"role": "user", "content": "battery?"},
                                          {"role": "assistant", "content": [{"type": "text", "text": "Checking."}]}],
                                    model="claude-haiku-5-5")
    db.record_usage([{"conversation_id": cid, "message_id": message_id, "provider": "anthropic",
                      "model": "claude-haiku-5-5", "purpose": "reply", "input_tokens": 100, "output_tokens": 20,
                      "cache_read_tokens": 0, "cache_write_tokens": 0, "cost_usd": 0.0012, "estimated": False}])
    at = _logged_in(sign_in, AUDIT)
    assert not at.exception
    assert at.metric[0].value == "$0.0012"
    at.selectbox[0].set_value(cid).run(timeout=30)
    assert not at.exception
    assert any("Checking." in m.value for m in at.markdown)
    assert any("claude-haiku-5-5" in c.value and "UTC" in c.value for c in at.caption)


def test_audit_page_reliability_counts_errors_and_retries(monkeypatch, sign_in):
    base = {"conversation_id": None, "message_id": None, "provider": "anthropic", "model": "claude-haiku-5-5",
            "purpose": "reply", "input_tokens": 100, "output_tokens": 20, "cache_read_tokens": 300,
            "cache_write_tokens": 0, "cost_usd": 0.001, "estimated": False}
    zero = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0}  # failed calls log _NO_USAGE
    sonnet = base | zero | {"model": "claude-sonnet-5-5"}
    db.record_usage([
        # t1 (haiku): screen, a failed reply, an automatic retry that asks for a tool (no text), then the text round
        base | zero | {"purpose": "screen", "turn_id": "t1", "status": "ok", "attempt_no": 1, "total_ms": 50},
        base | zero | {"turn_id": "t1", "status": "error", "attempt_no": 2, "total_ms": 2000},
        base | {"turn_id": "t1", "status": "ok", "attempt_no": 3, "total_ms": 1000, "stop_reason": "tool_use",
                "cache_write_tokens": 400},
        base | {"turn_id": "t1", "status": "ok", "attempt_no": 4, "ttft_ms": 300, "total_ms": 800},
        # t2: haiku fails, sonnet takes over and answers
        base | zero | {"turn_id": "t2", "status": "error", "attempt_no": 1, "total_ms": 500},
        sonnet | {"turn_id": "t2", "status": "ok", "attempt_no": 2, "ttft_ms": 200, "total_ms": 700,
                  "escalated_from": "claude-haiku-5-5"},
        # t3: the customer's retry button, answered by sonnet
        sonnet | {"turn_id": "t3", "status": "ok", "attempt_no": 1, "ttft_ms": 100, "total_ms": 400,
                  "reason": "Manual retry. Routed to claude-sonnet-5-5."},
        # t4: haiku fails, sonnet is tried as a fallback but the customer leaves: not a takeover, no answered turn
        base | zero | {"turn_id": "t4", "status": "error", "attempt_no": 1, "total_ms": 300},
        sonnet | {"turn_id": "t4", "status": "cancelled", "attempt_no": 2, "escalated_from": "claude-haiku-5-5"},
        # t5: haiku fails, sonnet's tool round is ok but its text round ends partial: no fallback, no answered turn
        base | zero | {"turn_id": "t5", "status": "error", "attempt_no": 1, "total_ms": 300},
        sonnet | {"turn_id": "t5", "status": "ok", "attempt_no": 2, "stop_reason": "tool_use", "total_ms": 500,
                  "escalated_from": "claude-haiku-5-5"},
        sonnet | zero | {"turn_id": "t5", "status": "partial", "attempt_no": 3, "total_ms": 200,
                         "escalated_from": "claude-haiku-5-5"}])
    at = _logged_in(sign_in, AUDIT)
    assert not at.exception
    table = next(d.value for d in at.dataframe if "Retries" in d.value.columns).set_index("Model")
    haiku, son = table.loc["claude-haiku-5-5"], table.loc["claude-sonnet-5-5"]
    assert (haiku["Calls"], haiku["Errors"], haiku["Retries"], haiku["Manual retries"]) == (7, 4, 1, 0)
    assert (haiku["Fallback turns"], haiku["Answered turns"]) == (0, 1)
    # t1 as the customer felt it: TTFT = 2000 + 1000 + 300, total = 2000 + 1000 + 800
    assert (haiku["Median TTFT ms (turn)"], haiku["p95 turn ms"]) == (3300, 3800)
    assert haiku["Cache-read share"] == "50%"  # 300 + 300 read of (100+300+400) + (100+300) prompt tokens
    assert (son["Calls"], son["Errors"], son["Partial"], son["Cancelled"], son["Retries"], son["Manual retries"]) == (
        5, 0, 1, 1, 0, 1)
    assert (son["Fallback turns"], son["Answered turns"]) == (1, 2)  # t5's escalated tool round is not a takeover
    # t2 (500 + 200 TTFT, 1200 total) and t3 (100, 400); inclusive p95 of [1200, 400] = 1160
    assert (son["Median TTFT ms (turn)"], son["p95 turn ms"]) == (400, 1160)


def test_upload_box_is_on_the_content_tab(monkeypatch, sign_in):  # AppTest cannot drive file_uploader
    at = _logged_in(sign_in)
    assert any(m.value == "**:material/upload_file: Upload files**" for m in at.markdown)


def test_feedback_page_creates_tables_on_an_empty_database(monkeypatch, tmp_path, sign_in):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "fresh.db"))  # as after a cloud restart
    at = _logged_in(sign_in, FEEDBACK)
    assert not at.exception


def test_feedback_item_shows_model_visitor_cost_and_reason(monkeypatch, sign_in):
    cid = db.create_conversation("t", client_ip="94.66.12.34",
                                 user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 18_0) Version/18.0 Mobile Safari/604.1")
    message_id = db.append_messages(cid, [{"role": "assistant", "content": "hi"}], model="claude-haiku-5-5")
    db.record_usage([{"conversation_id": cid, "message_id": message_id, "provider": "anthropic",
                      "model": "claude-haiku-5-5", "purpose": "reply", "input_tokens": 1000, "output_tokens": 234,
                      "cache_read_tokens": 0, "cache_write_tokens": 0, "cost_usd": 0.0012, "estimated": False,
                      "reason": "Screen: simple → tier 1 needed. Chose claude-haiku-5-5."}])
    db.save_feedback(message_id, cid, "q", "hi", "claude-haiku-5-5", -1, "wrong")
    at = _logged_in(sign_in, FEEDBACK)
    captions = " | ".join(c.value for c in at.caption)
    for expected in ("claude-haiku-5-5", "IP 94.66.12.34", "Safari on iOS", "1,234 tokens", "$0.0012",
                     "**Why this model:** Screen: simple"):
        assert expected in captions


def test_browser_labels():
    from staff import browser
    assert browser("Mozilla/5.0 (Windows NT 10.0; Win64) AppleWebKit/537.36 Chrome/130.0 Safari/537.36 Edg/130.0") \
        == "Edge on Windows"
    assert browser("Mozilla/5.0 (Linux; Android 14) AppleWebKit/537.36 Chrome/130.0 Mobile Safari/537.36") \
        == "Chrome on Android"
    assert browser("Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5; rv:133.0) Gecko/20100101 Firefox/133.0") \
        == "Firefox on macOS"
    assert browser(None) == "—" and browser("curl/8.4") == "curl/8.4"


def test_overview_warns_about_a_model_near_retirement(monkeypatch, sign_in):
    import datetime
    soon = (datetime.date.today() + datetime.timedelta(days=30)).isoformat()
    models = {k: dict(v) for k, v in config.MODELS.items()}
    models["claude-haiku-5-5"]["retire_after"] = soon
    monkeypatch.setattr(config, "MODELS", models)
    at = _logged_in(sign_in)
    assert any("claude-haiku-5-5" in w.value and soon in w.value for w in at.warning)
