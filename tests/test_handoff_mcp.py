"""Ticket mirror (handoff_mcp.py, decided 2026-12-16): each new handoff ticket is also created in Zoho Desk through the
evabotticketing MCP server, once, in the background; the URL holds the access key and never leaks; a failure never
breaks the chat. The server is always faked (httpx.MockTransport): no test reaches the network."""
import json
import logging
import re

import httpx
import pytest

import app_settings
import config
import handoff_mcp
from fakes import FakeClient, session
from chatbot import ChatBot

URL = "https://desk-mcp.example.com/mcp/synthetic-key-0123456789/message"  # synthetic: the real one lives in Admin > Settings


@pytest.fixture
def mcp_on(monkeypatch):
    monkeypatch.setattr(config, "HANDOFF_MCP_URL", URL)
    monkeypatch.setattr(config, "HANDOFF_MCP_ORG_ID", "111")
    monkeypatch.setattr(config, "HANDOFF_MCP_DEPARTMENT_ID", "222")
    monkeypatch.setattr(config, "HANDOFF_MCP_CONTACT_ID", "333")
    started = []
    monkeypatch.setattr(handoff_mcp, "_spawn", lambda target, *args: started.append(args))
    monkeypatch.setattr(handoff_mcp, "_SENT", set())
    monkeypatch.setattr(handoff_mcp, "_sleep", lambda seconds: None)  # no real waiting between retries
    return started


def _fake_server(monkeypatch, handler):
    """Route handoff_mcp's httpx.Client through a MockTransport; returns the list of requests seen."""
    seen = []

    def serve(request):
        seen.append(request)
        return handler(request)
    real = httpx.Client
    monkeypatch.setattr(handoff_mcp.httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(serve), **{
        k: v for k, v in kw.items() if k != "verify"}))
    return seen


def _ok(request):
    body = json.loads(request.content)
    if body.get("method") == "initialize":
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {}})
    if "id" not in body:
        return httpx.Response(202)
    return httpx.Response(200, json={"jsonrpc": "2.0", "id": 2, "result": {
        "isError": False, "structuredContent": {"status": "success", "data": {}}}})


def _bot():
    ss = session()
    ss.lang = "en"
    ss.disclosure_shown_at = "2026-12-16T10:00:00+00:00"
    bot = ChatBot(ss, FakeClient())
    ss.pii.update({"[PHONE_1]": "6912345678", "[NAME_1]": "Maria Test", "[PLATE_1]": "ΙΚΧ-1234"})
    return ss, bot


def test_off_by_default_sends_nothing(monkeypatch):
    assert not handoff_mcp.enabled()
    started = []
    monkeypatch.setattr(handoff_mcp, "_spawn", lambda *a: started.append(a))
    _, bot = _bot()
    bot.request_human("customer_button")
    assert started == []


def test_needs_department_and_contact(monkeypatch):
    monkeypatch.setattr(config, "HANDOFF_MCP_URL", URL)
    assert not handoff_mcp.enabled()  # URL alone is not enough


def test_button_ticket_is_mirrored_once_with_full_details(mcp_on):
    ss, bot = _bot()
    ticket = bot.request_human("customer_button")
    assert len(mcp_on) == 1
    ticket_id, arguments = mcp_on[0]
    body = arguments["body"]
    assert ticket_id == ticket and arguments["query_params"] == {"orgId": "111"}
    assert body["departmentId"] == "222" and body["contactId"] == "333" and body["phone"] == "6912345678"
    assert "REQ-" in body["subject"] and "Maria Test" in body["description"] and "ΙΚΧ-1234" in body["description"]
    bot.request_human("customer_button")  # the same ticket again: no second Desk ticket
    assert len(mcp_on) == 1


def test_description_is_readable_html_in_sections():
    """Desk shows the description as HTML, so plain newlines would run together: sections, <br> per line, bold labels."""
    text = handoff_mcp.compose("REQ-ABC123", 19, {
        "kind": "escalation", "urgency": "high", "request_type": "other", "reason": "customer_form",
        "summary": "line one\nline two", "preferred_contact_time": "09:00", "language": "el", "product": "product-a",
        "contact_name": "Kostas Bouros", "contact_phone": "+306900000000", "plate": "ABC1234"})["body"]["description"]
    assert "\n" not in text
    for heading in ("Details", "Summary", "Customer"):
        assert f"<p><b>{heading}</b><br>" in text
    assert "<b>Request:</b> REQ-ABC123<br><b>Conversation:</b> #19" in text
    assert "<b>Phone:</b> +306900000000" in text and "<b>Plate:</b> ABC1234" in text
    assert "line one<br>line two" in text
    assert text.index("Details</b>") < text.index("Summary</b>") < text.index("Customer</b>")
    assert text.endswith("Created by the MatiX chat bot. Open the staff Inbox to see the conversation.</p>")


def test_description_escapes_customer_text():
    text = handoff_mcp.compose("REQ-1", 1, {"summary": "<script>alert(1)</script> & <b>x</b>",
                                            "contact_name": '"><img src=x>'})["body"]["description"]
    assert "<script>" not in text and "<img" not in text and "<b>x</b>" not in text
    assert "&lt;script&gt;" in text and "&amp;" in text


def _chat(ss):
    ss.messages = [{"role": "user", "content": "seed"}, {"role": "assistant", "content": "Understood"},
                   {"role": "user", "content": "My tracker stopped. Call me on [PHONE_1]"},
                   {"role": "assistant", "content": [{"type": "thinking", "thinking": "hidden"},
                                                     {"type": "text", "text": "Sorry to hear that. [sources: r12]"},
                                                     {"type": "tool_use", "id": "t1", "name": "lookup", "input": {}}]},
                   {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "internal"}]},
                   {"role": "assistant", "content": "Let me get a colleague."},
                   {"role": "user", "content": "yes please"}]


def test_whole_conversation_is_attached_in_order(mcp_on):
    """Decided 2026-12-16: the Desk ticket carries the customer's whole discussion with the bot, oldest first: customer
    and MatiX text only (no seed turn, thinking, tool traffic or [sources] marker). Changed 2026-12-18: the agent gets the
    real values (phone, name, plate), not [PHONE_1] tokens."""
    ss, bot = _bot()
    _chat(ss)
    bot.request_human("customer_button")
    text = mcp_on[0][1]["body"]["description"]
    assert "<p><b>Conversation</b>" in text
    lines = text.split("Conversation</b><br>")[1].split("</p>")[0].split("<br>")
    assert lines == ["<b>Customer:</b> My tracker stopped. Call me on 6912345678",
                     "<b>MatiX:</b> Sorry to hear that.", "<b>MatiX:</b> Let me get a colleague.",
                     "<b>Customer:</b> yes please"]
    conversation = text.split("Conversation</b><br>")[1]
    for hidden in ("seed", "Understood", "hidden", "internal", "sources", "[PHONE_1]"):
        assert hidden not in conversation


def test_model_escalation_attaches_the_conversation_too(mcp_on):
    ss, bot = _bot()
    _chat(ss)
    bot.handle_tool_use("escalate_to_human", {"reason": "theft", "summary": "Vehicle stolen", "urgency": "high",
                                              "contact_phone": "[PHONE_1]"})
    assert "<b>Customer:</b> yes please" in mcp_on[0][1]["body"]["description"]


def test_conversation_text_is_escaped_and_a_huge_chat_keeps_the_newest_part():
    big = [("Customer", f"message {n} " + "x" * 400) for n in range(200)] + [("Customer", "<b>last</b>")]
    text = handoff_mcp.compose("REQ-1", 1, {"transcript": big})["body"]["description"]
    assert "&lt;b&gt;last&lt;/b&gt;" in text and "<b>last</b>" not in text
    assert len(text) <= handoff_mcp.MAX_DESCRIPTION and "message 0 " not in text
    assert "earlier messages left out" in text


def test_older_messages_that_do_not_fit_come_as_a_shortened_digest():
    """2026-12-18: a long chat keeps the newest messages in full and the older ones as one short line each; only
    messages that do not fit even in the digest are left out (and counted)."""
    big = [("Customer", f"message {n} " + "x" * 400) for n in range(200)] + [("Customer", "the last one")]
    text = handoff_mcp.compose("REQ-1", 1, {"transcript": big})["body"]["description"]
    assert len(text) <= handoff_mcp.MAX_DESCRIPTION
    assert "Earlier part of the conversation, shortened" in text
    assert re.search(r"message \d+ x{80,95}…", text) and "x" * 400 in text  # digest lines and full newest lines
    assert "the last one" in text and "message 0 " not in text and "earlier messages left out" in text


def test_a_chat_with_no_messages_has_no_conversation_section():
    assert "Conversation</b>" not in handoff_mcp.compose("REQ-1", 1, {"kind": "escalation"})["body"]["description"]


def test_the_customers_email_is_in_the_customer_section():
    text = handoff_mcp.compose("REQ-1", 1, {"contact_email": "maria.k@example.com"})["body"]["description"]
    assert "<b>Email:</b> maria.k@example.com" in text


def test_description_skips_empty_sections():
    text = handoff_mcp.compose("REQ-1", 1, {"kind": "escalation"})["body"]["description"]
    assert "Customer</b>" not in text and "Summary</b>" not in text


def test_model_escalation_is_mirrored_with_priority_and_product(mcp_on):
    ss, bot = _bot()
    ss.product = "product-a"
    bot.handle_tool_use("escalate_to_human", {"reason": "theft", "summary": "Vehicle stolen", "urgency": "high",
                                              "contact_phone": "[PHONE_1]"})
    body = mcp_on[0][1]["body"]
    assert body["priority"] == "High" and "<b>Product:</b> product-a" in body["description"]


def test_desk_summary_and_reason_hold_the_real_values_not_tokens(mcp_on):
    ss, bot = _bot()
    bot.handle_tool_use("escalate_to_human", {
        "reason": "[NAME_1] is angry", "summary": "Customer [NAME_1] reports no GPS on [PLATE_1], call [PHONE_1]",
        "urgency": "high", "contact_phone": "[PHONE_1]"})
    text = mcp_on[0][1]["body"]["description"]
    assert "Customer Maria Test reports no GPS on ΙΚΧ-1234, call 6912345678" in text and "Maria Test is angry" in text
    assert "_1]" not in text


def test_staff_only_data_never_goes_out(mcp_on):
    ss, bot = _bot()
    bot.request_human("customer_button")
    text = json.dumps(mcp_on[0][1])
    for secret in ("client_ip", "user_agent", "staff_actor", "payload"):
        assert secret not in text


def test_handshake_then_one_ticket_call_through_the_gateway(monkeypatch, mcp_on):
    seen = _fake_server(monkeypatch, _ok)
    handoff_mcp._send(handoff_mcp.compose("REQ-1", 7, {"summary": "x"}))
    bodies = [json.loads(r.content) for r in seen]
    assert [b.get("method") for b in bodies] == ["initialize", "notifications/initialized", "tools/call"]
    call = bodies[2]["params"]
    assert call["name"] == "ZohoMCP_executeTool"
    assert call["arguments"]["body"]["tool_name"] == "ZohoDesk_createTicket"
    assert call["arguments"]["body"]["service_name"] == "ZohoDesk"
    assert all(str(r.url) == URL for r in seen)


def test_event_stream_replies_and_session_id_are_handled(monkeypatch, mcp_on):
    def handler(request):
        body = json.loads(request.content)
        if body.get("method") == "initialize":
            return httpx.Response(200, headers={"mcp-session-id": "abc", "content-type": "text/event-stream"},
                                  text='data: {"jsonrpc":"2.0","id":1,"result":{}}\n\n')
        if "id" not in body:
            return httpx.Response(202)
        assert request.headers["mcp-session-id"] == "abc"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, text='data: ' + json.dumps(
            {"jsonrpc": "2.0", "id": 2, "result": {"structuredContent": {"status": "success"}}}) + "\n\n")
    _fake_server(monkeypatch, handler)
    handoff_mcp._send(handoff_mcp.compose("REQ-1", 7, {}))


@pytest.mark.parametrize("reply", [
    {"jsonrpc": "2.0", "id": 2, "error": {"code": -32000, "message": "nope"}},
    {"jsonrpc": "2.0", "id": 2, "result": {"isError": True}},
    {"jsonrpc": "2.0", "id": 2, "result": {"structuredContent": {"status": "failure"}}},
])
def test_a_refused_ticket_is_an_error(monkeypatch, mcp_on, reply):
    def handler(request):
        body = json.loads(request.content)
        return _ok(request) if body.get("method") != "tools/call" else httpx.Response(200, json=reply)
    _fake_server(monkeypatch, handler)
    with pytest.raises(RuntimeError):
        handoff_mcp._send(handoff_mcp.compose("REQ-1", 7, {}))


def test_plain_http_is_refused_except_on_this_machine(monkeypatch, mcp_on):
    monkeypatch.setattr(config, "HANDOFF_MCP_URL", "http://desk-mcp.example.com/mcp/k/message")
    with pytest.raises(ValueError):
        handoff_mcp._send(handoff_mcp.compose("REQ-1", 1, {}))
    monkeypatch.setattr(config, "HANDOFF_MCP_URL", "http://localhost:9/mcp/k/message")
    seen = _fake_server(monkeypatch, _ok)
    handoff_mcp._send(handoff_mcp.compose("REQ-1", 1, {}))
    assert len(seen) == 3


def test_failure_logs_only_the_class_and_allows_a_retry(monkeypatch, mcp_on, caplog):
    def handler(request):
        raise httpx.ConnectError(f"cannot reach {URL} for 6912345678")
    _fake_server(monkeypatch, handler)
    handoff_mcp._SENT.add(41)
    with caplog.at_level(logging.DEBUG):
        handoff_mcp._deliver(41, handoff_mcp.compose("REQ-1", 1, {"contact_phone": "6912345678"}))
    assert "ConnectError" in caplog.text
    assert "synthetic-key" not in caplog.text and "desk-mcp.example.com" not in caplog.text
    assert "6912345678" not in caplog.text
    assert 41 not in handoff_mcp._SENT


def _flaky(fail_times, error):
    """A server whose first `fail_times` requests fail with `error`, then answers like _ok."""
    count = {"n": 0}

    def handler(request):
        if json.loads(request.content).get("method") == "initialize":
            count["n"] += 1
            if count["n"] <= fail_times:
                return error(request)
        return _ok(request)
    return handler, count


def test_a_failed_send_is_retried_up_to_three_times_then_succeeds(monkeypatch, mcp_on, caplog):
    def refuse(request):
        raise httpx.ConnectError("down")
    handler, count = _flaky(3, refuse)
    _fake_server(monkeypatch, handler)
    waits = []
    monkeypatch.setattr(handoff_mcp, "_sleep", waits.append)
    handoff_mcp._SENT.add(7)
    with caplog.at_level(logging.DEBUG):
        handoff_mcp._deliver(7, handoff_mcp.compose("REQ-1", 1, {}))
    assert count["n"] == 4 and len(waits) == 3 and waits == sorted(waits)  # 1 try + 3 retries, growing waits
    assert 7 in handoff_mcp._SENT and "handoff ticket mirror failed" not in caplog.text


def test_it_gives_up_after_three_retries_and_logs_once(monkeypatch, mcp_on, caplog):
    handler, count = _flaky(99, lambda request: httpx.Response(503))
    _fake_server(monkeypatch, handler)
    handoff_mcp._SENT.add(8)
    with caplog.at_level(logging.DEBUG):
        handoff_mcp._deliver(8, handoff_mcp.compose("REQ-1", 1, {}))
    assert count["n"] == 4 and 8 not in handoff_mcp._SENT
    assert caplog.text.count("handoff ticket mirror failed") == 1 and "HTTPStatusError" in caplog.text


@pytest.mark.parametrize("status", [400, 401, 403, 404])
def test_a_permanent_error_is_not_retried(monkeypatch, mcp_on, status):
    handler, count = _flaky(99, lambda request: httpx.Response(status))
    _fake_server(monkeypatch, handler)
    handoff_mcp._deliver(9, handoff_mcp.compose("REQ-1", 1, {}))
    assert count["n"] == 1


def test_http_error_status_is_a_failure_without_the_url_in_the_log(monkeypatch, mcp_on, caplog):
    _fake_server(monkeypatch, lambda request: httpx.Response(401, text="Authentication required"))
    with caplog.at_level(logging.DEBUG):
        handoff_mcp._deliver(5, handoff_mcp.compose("REQ-1", 1, {}))
    assert "HTTPStatusError" in caplog.text and "synthetic-key" not in caplog.text


def test_httpx_loggers_stay_quiet_so_the_key_is_never_logged():
    assert logging.getLogger("httpx").level >= logging.WARNING
    assert logging.getLogger("httpcore").level >= logging.WARNING


def test_a_failing_mirror_never_breaks_the_ticket(monkeypatch, mcp_on):
    monkeypatch.setattr(handoff_mcp, "compose", lambda *a: 1 / 0)
    _, bot = _bot()
    assert bot.request_human("customer_button")  # the local ticket still exists


@pytest.mark.parametrize("name, value, ok", [
    ("HANDOFF_MCP_URL", URL, True),
    ("HANDOFF_MCP_URL", "", True),
    ("HANDOFF_MCP_URL", "http://example.com/mcp/k/message", False),
    ("HANDOFF_MCP_URL", "https://example.com/has space", False),
    ("HANDOFF_MCP_DEPARTMENT_ID", "1234567890123", True),
    ("HANDOFF_MCP_CONTACT_ID", "abc", False),
    ("HANDOFF_MCP_ORG_ID", "", True),
])
def test_settings_validation(name, value, ok):
    _, problem = app_settings.validate(name, value)
    assert (problem is None) is ok
    assert name in app_settings.EDITABLE


def test_the_url_is_a_masked_runtime_secret_and_nothing_real_is_committed():
    assert "HANDOFF_MCP_URL" in app_settings.SECRETS and "HANDOFF_MCP_URL" in app_settings.RUNTIME_SECRETS
    assert app_settings.display("HANDOFF_MCP_URL", URL) == "set, ends …sage"
    for name in ("HANDOFF_MCP_URL", "HANDOFF_MCP_ORG_ID", "HANDOFF_MCP_DEPARTMENT_ID", "HANDOFF_MCP_CONTACT_ID"):
        assert app_settings.SETTINGS[name].default == ""
