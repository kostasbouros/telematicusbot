"""Admin settings: validation messages, who may change what, live apply, secrets masked, append-only history."""
import importlib
import os
from pathlib import Path

import pytest
from streamlit.testing.v1 import AppTest

import app_settings as aps
import config
import db
import store
from tests.support import raw
from tests.support.grids import pick

PAGE = str(Path(__file__).parent.parent / "pages" / "admin.py")
KEY = "test-admin-token-hash-" + "x" * 20 + "ab12"


@pytest.fixture(autouse=True)
def restore_env():
    """Undo applied overrides: the environment and config go back to what they were before the test."""
    yield
    for name, value in aps._ORIGINAL.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value
    if aps._ORIGINAL:
        importlib.reload(config)  # monkeypatch then restores the conftest pins
    aps._ORIGINAL.clear()
    aps._STATE.update(key=None, active=False)


def test_validation_messages_name_the_rule_and_the_typed_value():
    assert aps.validate("MAX_TOOL_ROUNDS", "2.5") == (None, "Needs a whole number between 1 and 20; you typed “2.5”.")
    assert aps.validate("MAX_TOOL_ROUNDS", "7") == ("7", None)
    assert aps.validate("RATE_IP_PER_MIN", "12.5") == ("12.5", None)
    assert "0 switches it off" in aps.validate("DAILY_BUDGET_USD", "-3")[1]
    assert "sk-ant-" in aps.validate("ANTHROPIC_API_KEY", "x" * 40)[1]
    assert "http://" in aps.validate("OLLAMA_HOST", "localhost:11434")[1]
    assert aps.validate("SCREEN_INPUTS", "on") == ("true", None)
    assert aps.validate("GEMINI_LONG_ABOVE", "") == ("", None)  # optional: empty = not used


def test_gmail_app_password_is_accepted_with_its_display_spaces():
    # Gmail shows a 16-character app password in four groups; the spaces are not part of it
    assert aps.validate("SMTP_PASSWORD", "abcd efgh ijkl mnop") == ("abcdefghijklmnop", None)
    assert aps.validate("SMTP_PASSWORD", "abcdefghijklmnop") == ("abcdefghijklmnop", None)
    assert aps.validate("SMTP_PASSWORD", "   ")[1].startswith("Paste the key")
    assert "whole key" in aps.validate("SMTP_PASSWORD", "abc def")[1]  # still too short after the spaces go
    assert "whole key" in aps.validate("GOOGLE_TRANSLATE_API_KEY", "abcd efgh ijkl mnop")[1]  # other keys keep the rule


def test_cross_checks_explain_the_conflict():
    base = aps.effective()
    assert aps.cross_check(base) == []
    problems = aps.cross_check(base | {"DAILY_BUDGET_USD": "50", "MONTHLY_BUDGET_USD": "20"})
    assert problems and "daily budget ($50) is higher than the monthly budget ($20)" in problems[0]
    assert "all three" in aps.cross_check(base | {"GEMINI_LONG_ABOVE": "200000"})[0]
    assert "must be different" in aps.cross_check(base | {"MODEL": base["FAST_MODEL"]})[0]


def test_mail_port_and_tls_must_match():
    """Port 465 speaks SSL from the first byte, 587 upgrades with STARTTLS: the wrong pair fails at the handshake, so
    the page refuses it and says which value to change. No mail host = mail is off = nothing to check."""
    base = aps.effective() | {"SMTP_HOST": "smtp.gmail.com"}
    for port, tls in (("587", "starttls"), ("465", "ssl"), ("25", "none"), ("2525", "starttls"), ("587", "none")):
        assert aps.cross_check(base | {"SMTP_PORT": port, "SMTP_TLS": tls}) == [], (port, tls)
    wrong_587 = aps.cross_check(base | {"SMTP_PORT": "587", "SMTP_TLS": "ssl"})
    assert len(wrong_587) == 1 and "587" in wrong_587[0] and "starttls" in wrong_587[0] and "465" in wrong_587[0]
    wrong_465 = aps.cross_check(base | {"SMTP_PORT": "465", "SMTP_TLS": "starttls"})
    assert len(wrong_465) == 1 and "465" in wrong_465[0] and "ssl" in wrong_465[0]
    assert aps.cross_check(base | {"SMTP_HOST": "", "SMTP_PORT": "587", "SMTP_TLS": "ssl"}) == []


def test_a_wrong_mail_pair_can_be_fixed_from_either_side():
    """Port 587 with ssl was saved before the check existed. The page must still let the admin fix it, and refuse a new
    wrong pair."""
    aps.save("SMTP_HOST", "smtp.gmail.com", "boss@example.com", "mail on", is_admin=True)
    db.set_setting("SMTP_TLS", "ssl", "starttls", "ssl", "boss@example.com", "saved before the check")
    assert aps.preview("SMTP_PORT", "465")[0] == "465"  # fix by port
    assert aps.preview("SMTP_TLS", "starttls")[0] == "starttls"  # or fix by TLS mode
    with pytest.raises(ValueError, match="587"):
        aps.preview("SMTP_PORT", "587")
    assert aps.save("SMTP_PORT", "465", "boss@example.com", "gmail ssl port", is_admin=True)
    with pytest.raises(ValueError, match="465"):
        aps.preview("SMTP_TLS", "starttls")


def test_only_admins_change_settings_and_locked_ones_never(monkeypatch):
    with pytest.raises(PermissionError, match="STAFF_ADMINS"):
        aps.save("RATE_IP_PER_MIN", "20", "ed@example.com", "busy", is_admin=False)
    for locked in ("STAFF_ADMINS", "STAFF_EDITORS", "CONTENT_TWO_PERSON", "DB_PATH", "REDACT_STORED"):
        with pytest.raises(ValueError, match="Locked|Read once"):
            aps.save(locked, "x@example.com", "boss@example.com", "why not", is_admin=True)
    with pytest.raises(ValueError, match="reason"):
        aps.save("RATE_IP_PER_MIN", "20", "boss@example.com", "  ", is_admin=True)
    with pytest.raises(ValueError, match="whole number"):
        aps.save("MAX_TOOL_ROUNDS", "2.5", "boss@example.com", "test", is_admin=True)
    assert db.settings_history() == []


def test_a_saved_setting_applies_live_and_reset_brings_back_env(tmp_path):
    db_path = config.DB_PATH
    assert aps.save("RATE_IP_PER_MIN", "20", "boss@example.com", "lunch peak", is_admin=True)
    assert config.RATE_IP_PER_MIN == 20.0
    assert config.DB_PATH == db_path  # locked values survive the reload: tests never reach the real database
    row = db.settings_history()[0]
    assert (row["name"], row["new_display"], row["actor"], row["reason"]) == (
        "RATE_IP_PER_MIN", "20", "boss@example.com", "lunch peak")
    assert aps.current("RATE_IP_PER_MIN") == ("20", "override")
    assert aps.reset("RATE_IP_PER_MIN", "boss@example.com", "back to normal", is_admin=True)
    original = (aps._ORIGINAL["RATE_IP_PER_MIN"] or "30").split("#")[0].strip()
    assert config.RATE_IP_PER_MIN == float(original)
    assert "RATE_IP_PER_MIN" not in db.settings_overrides()


def test_other_processes_pick_up_a_change_on_their_next_run():
    db.set_setting("MAX_TOOL_ROUNDS", "9", "5", "9", "boss@example.com", "set elsewhere")
    assert aps.refresh() is True
    assert config.MAX_TOOL_ROUNDS == 9
    assert aps.refresh() is False  # nothing new: no reload


def test_provider_keys_are_managed_in_the_portal_and_reach_the_app(monkeypatch):
    """Decided 2026-12-15 (reverses D10): provider keys and the SMTP password are editable in Admin > Settings, the
    portal wins over .env, resetting goes back to .env, and the app process (which calls the providers) receives them
    while history and display stay masked."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-from-env-" + "e" * 20)
    portal_key = "sk-ant-from-portal-" + "p" * 20 + "cd34"
    keys = {"ANTHROPIC_API_KEY": portal_key, "GEMINI_API_KEY": KEY, "GOOGLE_TRANSLATE_API_KEY": KEY,
            "SMTP_PASSWORD": KEY}
    cleared = []
    monkeypatch.setattr(aps, "_clear_clients", lambda: cleared.append(True))
    for name, value in keys.items():
        assert not aps.SETTINGS[name].lock and name in aps.RUNTIME_SECRETS
        with pytest.raises(PermissionError):
            aps.save(name, value, "ed@example.com", "rotated", is_admin=False)
        assert aps.save(name, value, "boss@example.com", "rotated", is_admin=True)
    assert os.environ["ANTHROPIC_API_KEY"] == portal_key and cleared  # model clients rebuilt with the new key
    assert config.GOOGLE_TRANSLATE_API_KEY == KEY and config.SMTP_PASSWORD == KEY
    assert aps.display("ANTHROPIC_API_KEY", portal_key) == "set, ends …cd34"
    history = repr(db.settings_history())
    assert portal_key not in history and KEY not in history
    assert aps.reset("ANTHROPIC_API_KEY", "boss@example.com", "back to .env", is_admin=True)
    assert os.environ["ANTHROPIC_API_KEY"] == "sk-ant-from-env-" + "e" * 20


def test_admin_token_hashes_are_environment_only_and_a_stored_row_is_ignored(monkeypatch):
    """The admin token may act as any staff email: a hash planted in the database must never reach the API."""
    monkeypatch.setenv("EVA_API_ADMIN_TOKEN_SHA256", "from-env")
    for name in ("EVA_API_ADMIN_TOKEN_SHA256", "EVA_API_ADMIN_TOKEN_SHA256_NEXT"):
        assert name not in aps.EDITABLE
        with pytest.raises(ValueError, match="Locked"):
            aps.save(name, KEY, "boss@example.com", "planted", is_admin=True)
    db.set_setting("EVA_API_ADMIN_TOKEN_SHA256_NEXT", KEY, "", "set", "boss@example.com", "planted")
    db.set_setting("RETENTION_DAYS", "60", "90", "60", "boss@example.com", "forces a reload")
    aps.refresh(on_secrets_changed=lambda: None)
    assert os.environ.get("EVA_API_ADMIN_TOKEN_SHA256_NEXT", "") != KEY
    assert aps.current("EVA_API_ADMIN_TOKEN_SHA256") == ("from-env", ".env")


def test_api_secret_hashes_are_masked_in_history_and_reach_the_environment():
    aps.save("EVA_API_CHAT_TOKEN_SHA256", KEY, "boss@example.com", "rotated", is_admin=True)
    # The app's own settings read never carries a secret value (it travels only inside the API process): the environment
    # that must hold the new hash is the API's, filled by the API's own refresh (eva_api.app._refresh_direct).
    with store.direct():
        aps.refresh(on_secrets_changed=lambda: None)
    assert os.environ["EVA_API_CHAT_TOKEN_SHA256"] == KEY
    assert db.settings_history()[0]["new_display"] == "set, ends …ab12"
    with db.connect() as conn:
        dumped = "\n".join(str(tuple(r)) for r in conn.execute("SELECT * FROM settings_revisions"))
    assert KEY not in dumped
    assert aps.display("STAFF_PASSWORD_HASHES", "a@b.c=scrypt$00$11") == "set"


def test_settings_history_is_append_only():
    db.set_setting("MAX_TOOL_ROUNDS", "9", "5", "9", "boss@example.com", "x")
    with pytest.raises(db.IntegrityError, match="append-only"), raw.connect() as conn:
        conn.execute("UPDATE settings_revisions SET reason = 'edited'")
    with pytest.raises(db.IntegrityError, match="append-only"), raw.connect() as conn:
        conn.execute("DELETE FROM settings_revisions")


def _page(sign_in, monkeypatch, admin):
    sign_in("boss@example.com", "viewer")
    if admin:
        monkeypatch.setattr(config, "STAFF_ADMINS", {"boss@example.com"})
    at = AppTest.from_file(PAGE).run(timeout=30)
    at.segmented_control(key="admin_section").set_value("Settings").run(timeout=30)
    assert not at.exception
    return at


def test_viewer_sees_settings_read_only(sign_in, monkeypatch):
    at = _page(sign_in, monkeypatch, admin=False)
    assert any("only administrators" in i.value for i in at.info)
    field = at.text_input(key="set_RATE_IP_PER_MIN")
    assert field.disabled
    assert not [b for b in at.button if b.label == "Review change"]


def test_admin_gets_an_inline_error_then_confirms_a_change(sign_in, monkeypatch):
    at = _page(sign_in, monkeypatch, admin=True)
    at.text_input(key="set_MAX_TOOL_ROUNDS").set_value("2.5").run(timeout=30)
    assert any("whole number between 1 and 20" in e.value for e in at.error)
    at.text_input(key="set_MAX_TOOL_ROUNDS").set_value("7").run(timeout=30)
    next(b for b in at.button if b.label == "Review change").click().run(timeout=30)
    apply = next(b for b in at.button if b.label == "Apply")
    assert apply.disabled  # no reason yet
    at.text_input(key="conf_reason").set_value("longer tool chains").run(timeout=30)
    next(b for b in at.button if b.label == "Apply").click().run(timeout=30)
    assert not at.exception
    assert any("MAX_TOOL_ROUNDS updated" in s.value for s in at.success)
    assert db.settings_overrides() == {"MAX_TOOL_ROUNDS": "7"}
    assert db.settings_history()[0]["actor"] == "boss@example.com"


def _group_open(at, setting):
    """Whether the expander that holds this setting's field is open on screen."""
    holder = next(e for e in at.expander if any(t.key == f"set_{setting}" for t in e.text_input))
    return holder.proto.expanded


def test_the_group_stays_open_after_review_and_after_apply(sign_in, monkeypatch):
    """The page used to jump to the bottom with the group closed: applying emptied the staged list, the group no
    longer 'held a pending change' and its title changed ('· 1 changed here'), so Streamlit rebuilt it closed."""
    at = _page(sign_in, monkeypatch, admin=True)
    at.text_input(key="set_MAX_TOOL_ROUNDS").set_value("7").run(timeout=30)
    next(b for b in at.button if b.label == "Review change").click().run(timeout=30)
    assert _group_open(at, "MAX_TOOL_ROUNDS")
    at.text_input(key="conf_reason").set_value("longer tool chains").run(timeout=30)
    next(b for b in at.button if b.label == "Apply").click().run(timeout=30)
    assert any("MAX_TOOL_ROUNDS updated" in s.value for s in at.success)
    assert _group_open(at, "MAX_TOOL_ROUNDS")


def test_admins_count_as_editors(sign_in, monkeypatch):
    import staff
    sign_in("boss@example.com", None)
    monkeypatch.setattr(config, "STAFF_ADMINS", {"boss@example.com"})
    at = AppTest.from_file(PAGE).run(timeout=30)
    assert not at.exception and not any("not allowed" in e.value for e in at.error)
    assert not any("Read-only access" in i.value for i in at.info)
    assert staff.is_admin.__doc__


def test_several_settings_are_applied_together_with_one_reason(sign_in, monkeypatch):
    at = _page(sign_in, monkeypatch, admin=True)
    at.text_input(key="set_MAX_TOOL_ROUNDS").set_value("7").run(timeout=30)
    next(b for b in at.button if b.label == "Review change").click().run(timeout=30)
    at.text_input(key="set_RATE_IP_PER_MIN").set_value("40").run(timeout=30)
    next(b for b in at.button if b.key == "rev_RATE_IP_PER_MIN").click().run(timeout=30)
    assert at.button(key="conf_drop_MAX_TOOL_ROUNDS") and next(b for b in at.button if b.label == "Apply all 2").disabled
    at.text_input(key="conf_reason").set_value("tuning the limits").run(timeout=30)
    next(b for b in at.button if b.label == "Apply all 2").click().run(timeout=30)
    assert not at.exception and any("2 settings updated" in s.value for s in at.success)
    assert db.settings_overrides() == {"MAX_TOOL_ROUNDS": "7", "RATE_IP_PER_MIN": "40"}
    assert {r["reason"] for r in db.settings_history()} == {"tuning the limits"}


def test_a_staged_change_can_be_removed_before_applying(sign_in, monkeypatch):
    at = _page(sign_in, monkeypatch, admin=True)
    for name, value in (("MAX_TOOL_ROUNDS", "7"), ("RATE_IP_PER_MIN", "40")):
        at.text_input(key=f"set_{name}").set_value(value).run(timeout=30)
        next(b for b in at.button if b.key == f"rev_{name}").click().run(timeout=30)
    at.button(key="conf_drop_RATE_IP_PER_MIN").click().run(timeout=30)
    at.text_input(key="conf_reason").set_value("one only").run(timeout=30)
    next(b for b in at.button if b.label == "Apply").click().run(timeout=30)
    assert db.settings_overrides() == {"MAX_TOOL_ROUNDS": "7"}


def test_clicking_a_history_row_offers_the_revert_or_says_why_not(sign_in, monkeypatch):
    db.set_setting("MAX_TOOL_ROUNDS", "7", "5", "7", "boss@example.com", "more")
    db.set_setting("ANTHROPIC_API_KEY", "k" * 20, "(empty)", "masked", "boss@example.com", "new key")
    secret, plain = [r["id"] for r in db.settings_history()]
    at = _page(sign_in, monkeypatch, admin=True)
    revert = lambda: [b for b in at.button if b.label == "Review revert"]
    assert revert() == []
    pick(at, "settings.1", secret).run(timeout=30)
    assert revert() == [] and any("Secrets cannot be reverted" in c.value for c in at.caption)
    pick(at, "settings.1", plain).run(timeout=30)
    revert()[0].click().run(timeout=30)
    assert not at.exception
    assert at.session_state["settings_staged"] == {"MAX_TOOL_ROUNDS": {"raw": "5"}}
