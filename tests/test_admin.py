from pathlib import Path

from streamlit.testing.v1 import AppTest

import config
import db

PAGE = str(Path(__file__).parent.parent / "pages" / "admin.py")


def _logged_in(monkeypatch):
    monkeypatch.setattr(config, "STAFF_PASSWORD", "s3cret")
    at = AppTest.from_file(PAGE).run(timeout=30)
    at.text_input[0].set_value("s3cret").run(timeout=30)
    assert not at.exception
    return at


def _category_id(name):
    return next(c["id"] for c in db.list_categories() if c["name"] == name)


def test_admin_needs_password(monkeypatch):
    monkeypatch.setattr(config, "STAFF_PASSWORD", "s3cret")
    at = AppTest.from_file(PAGE).run(timeout=30)
    at.text_input[0].set_value("wrong").run(timeout=30)
    assert at.error and not at.tabs


def test_add_category_and_item(monkeypatch):
    at = _logged_in(monkeypatch)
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
    assert any(c["title"] == "Tracker X1" and c["category"] == "Products" for c in db.current_content())


def test_edit_adds_revision_and_archive_hides_item(monkeypatch):
    item = db.create_item(_category_id("Products"), "Tracker X1", "Battery backup: 8 hours.")
    at = _logged_in(monkeypatch)
    at.selectbox(key="admin_category").set_value(_category_id("Products")).run(timeout=30)
    [a for a in at.text_area if a.value == "Battery backup: 8 hours."][0].set_value("Battery backup: 12 hours.")
    next(b for b in at.button if b.label == "Save").click().run(timeout=30)
    assert [r["body"] for r in db.list_revisions(item)] == ["Battery backup: 12 hours.", "Battery backup: 8 hours."]

    at.button(key=f"toggle_{item}").click().run(timeout=30)
    assert not any(c["title"] == "Tracker X1" for c in db.current_content())


def test_confirm_setting_is_a_radio_that_adds_a_revision(monkeypatch):
    from prompts import CONFIRM_ITEMS, confirm_mode
    item = next(i for i in db.list_items(_category_id("Guardrails")) if i["title"] == CONFIRM_ITEMS)
    at = _logged_in(monkeypatch)
    at.selectbox(key="admin_category").set_value(_category_id("Guardrails")).run(timeout=30)
    at.radio(key=f"confirm_mode_{item['id']}").set_value("mark").run(timeout=30)
    at.button(key=f"confirm_save_{item['id']}").click().run(timeout=30)
    assert not at.exception
    body = db.list_revisions(item["id"])[0]["body"]
    assert body.startswith("mark\n") and confirm_mode([{"title": CONFIRM_ITEMS, "body": body}]) == "mark"


def test_feedback_page_lists_unsupported_figures_until_reviewed(monkeypatch):
    cid = db.create_conversation("t")
    db.append_messages(cid, [{"role": "assistant", "content": [{"type": "text", "text": "It costs €89."}]}],
                       grounding_flags=["€89"])
    monkeypatch.setattr(config, "STAFF_PASSWORD", "s3cret")
    at = AppTest.from_file(str(Path(__file__).parent.parent / "pages" / "feedback.py")).run(timeout=30)
    at.text_input[0].set_value("s3cret").run(timeout=30)
    assert any("€89" in m.value for m in at.markdown) and any("It costs €89." in t.value for t in at.text)
    next(b for b in at.button if b.label == "Reviewed").click().run(timeout=30)
    assert not at.exception and db.list_grounding_flags() == []


AUDIT = str(Path(__file__).parent.parent / "pages" / "audit.py")


def test_audit_page_shows_usage_and_transcript(monkeypatch):
    cid = db.create_conversation("Battery alerts")
    message_id = db.append_messages(cid, [{"role": "user", "content": "battery?"},
                                          {"role": "assistant", "content": [{"type": "text", "text": "Checking."}]}],
                                    model="claude-haiku-5-5")
    db.record_usage([{"conversation_id": cid, "message_id": message_id, "provider": "anthropic",
                      "model": "claude-haiku-5-5", "purpose": "reply", "input_tokens": 100, "output_tokens": 20,
                      "cache_read_tokens": 0, "cache_write_tokens": 0, "cost_usd": 0.0012, "estimated": False}])
    monkeypatch.setattr(config, "STAFF_PASSWORD", "s3cret")
    at = AppTest.from_file(AUDIT).run(timeout=30)
    at.text_input[0].set_value("s3cret").run(timeout=30)
    assert not at.exception
    assert at.metric[0].value == "$0.0012"
    at.selectbox[0].set_value(cid).run(timeout=30)
    assert not at.exception
    assert any("Checking." in m.value for m in at.markdown)
    assert any("claude-haiku-5-5" in c.value and "UTC" in c.value for c in at.caption)


def test_upload_box_is_on_the_content_tab(monkeypatch):  # AppTest cannot drive file_uploader
    at = _logged_in(monkeypatch)
    assert any(m.value == "**:material/upload_file: Upload files**" for m in at.markdown)


def test_feedback_page_creates_tables_on_an_empty_database(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "DB_PATH", str(tmp_path / "fresh.db"))  # as after a cloud restart
    monkeypatch.setattr(config, "STAFF_PASSWORD", "s3cret")
    at = AppTest.from_file(str(Path(__file__).parent.parent / "pages" / "feedback.py")).run(timeout=30)
    at.text_input[0].set_value("s3cret").run(timeout=30)
    assert not at.exception


def test_feedback_item_shows_model_visitor_cost_and_reason(monkeypatch):
    cid = db.create_conversation("t", client_ip="94.66.12.34",
                                 user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 18_0) Version/18.0 Mobile Safari/604.1")
    message_id = db.append_messages(cid, [{"role": "assistant", "content": "hi"}], model="claude-haiku-5-5")
    db.record_usage([{"conversation_id": cid, "message_id": message_id, "provider": "anthropic",
                      "model": "claude-haiku-5-5", "purpose": "reply", "input_tokens": 1000, "output_tokens": 234,
                      "cache_read_tokens": 0, "cache_write_tokens": 0, "cost_usd": 0.0012, "estimated": False,
                      "reason": "Screen: simple → tier 1 needed. Chose claude-haiku-5-5."}])
    db.save_feedback(message_id, cid, "q", "hi", "claude-haiku-5-5", -1, "wrong")
    monkeypatch.setattr(config, "STAFF_PASSWORD", "s3cret")
    at = AppTest.from_file(str(Path(__file__).parent.parent / "pages" / "feedback.py")).run(timeout=30)
    at.text_input[0].set_value("s3cret").run(timeout=30)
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


def test_overview_warns_about_a_model_near_retirement(monkeypatch):
    import datetime
    soon = (datetime.date.today() + datetime.timedelta(days=30)).isoformat()
    models = {k: dict(v) for k, v in config.MODELS.items()}
    models["claude-haiku-5-5"]["retire_after"] = soon
    monkeypatch.setattr(config, "MODELS", models)
    at = _logged_in(monkeypatch)
    assert any("claude-haiku-5-5" in w.value and soon in w.value for w in at.warning)
