"""Ticket mirror (decided 2026-12-16): when a customer's request for a person becomes a ticket, the same ticket is also
created in Zoho Desk through the evabotticketing MCP server (Zoho MCP, streamable HTTP, JSON-RPC).

- Only escalation.create_handoff calls notify(); a repeated request that returns an existing ticket is sent once.
- The local ticket stays the source of truth. Sending runs in a background thread with a short timeout: a slow or
  broken server never delays or breaks the chat. Nothing here reaches the customer screen or a model.
- HANDOFF_MCP_URL holds the access key, so it is a secret: it is never logged. httpx logs every request URL at INFO, so
  its loggers are held at WARNING here. A failure is logged as its exception class only (no URL, body or reply).
- The body carries personal data (name, phone, plate): https only, certificates always verified.
"""
import html
import json
import logging
import random
import ssl
import threading
import time

import httpx

import config

log = logging.getLogger("eva.handoff_mcp")
for _name in ("httpx", "httpcore"):  # their INFO lines carry the full request URL, which holds the key
    logging.getLogger(_name).setLevel(logging.WARNING)
TIMEOUT_S = 10
PROTOCOL = "2025-03-26"
SERVICE, TOOL = "ZohoDesk", "ZohoDesk_createTicket"
_LOOPBACK = {"localhost", "127.0.0.1", "[::1]"}
_SENT = set()  # ticket ids sent by this process
_SENT_LOCK = threading.Lock()
_PRIORITY = {"urgent": "High", "high": "High", "medium": "Medium", "low": "Low"}
# Desk shows the description as HTML, so a plain newline would run the lines together: sections of <br> lines instead.
_SECTIONS = (("Details", (("kind", "Kind"), ("urgency", "Urgency"), ("request_type", "Request type"),
                          ("reason", "Reason"), ("product", "Product"))),
             ("Summary", (("summary", None),)),
             ("Customer", (("contact_name", "Name"), ("contact_phone", "Phone"), ("contact_email", "Email"),
                           ("plate", "Plate"),
                           ("preferred_contact_time", "Preferred time"), ("language", "Language"))))
MAX_DESCRIPTION = 30000  # Desk accepts 32000 characters in a description; leave room for the rest of the ticket
DIGEST_BUDGET, SHORT = 6000, 100  # a too-long chat: room for the shortened older messages, and their length each
RETRIES, RETRY_WAIT_S = 3, 2  # after the first try: waits of about 2, 4, 8 seconds, each with jitter
_FOOTER = "Created by the MatiX chat bot. Open the staff Inbox to see the conversation."


def enabled():
    return bool(config.HANDOFF_MCP_URL and config.HANDOFF_MCP_DEPARTMENT_ID and config.HANDOFF_MCP_CONTACT_ID)


def _html(value):
    """Customer text as safe HTML: escaped, with its own line breaks kept."""
    return "<br>".join(html.escape(line.strip()) for line in str(value).splitlines() if line.strip())


def _section(title, rows):
    return f"<p><b>{title}</b><br>" + "<br>".join(rows) + "</p>" if rows else ""


def _newest_that_fit(lines, budget):
    """The newest of `lines` that fit in `budget` characters, oldest first."""
    kept, size = [], 0
    for line in reversed(lines):
        if size + len(line) + 4 > budget:
            break
        kept.append(line)
        size += len(line) + 4
    return kept[::-1]


def _conversation(rows, budget):
    """The Conversation section: every message when it fits in `budget` characters. A chat too long for a Desk
    description keeps its newest messages in full and the older ones as a one-line digest each (SHORT characters of
    text); only messages that do not fit even in the digest are left out, and the section says how many."""
    rows = [(who, text) for who, text in rows if _html(text)]
    full = [f"<b>{html.escape(who)}:</b> {_html(text)}" for who, text in rows]
    kept = _newest_that_fit(full, budget)
    if len(kept) == len(full):
        return _section("Conversation", kept)
    kept = _newest_that_fit(full, budget - DIGEST_BUDGET)
    older = rows[:len(rows) - len(kept)]
    short = [f"<b>{html.escape(who)}:</b> {_html(text[:SHORT])}{'…' if len(text) > SHORT else ''}" for who, text in older]
    digest = _newest_that_fit(short, DIGEST_BUDGET)
    notes = []
    if len(digest) < len(older):
        notes.append(f"<i>({len(older) - len(digest)} earlier messages left out: too long for a ticket)</i>")
    if digest:
        notes.append("<i>Earlier part of the conversation, shortened:</i>")
    return _section("Conversation", notes + digest + (["<i>Latest messages in full:</i>"] if digest else []) + kept)


def _description(request_number, conversation_id, details):
    first = [f"<b>Request:</b> {_html(request_number or '-')}", f"<b>Conversation:</b> #{int(conversation_id)}"]
    parts = []
    for title, fields in _SECTIONS:
        rows = [(f"<b>{label}:</b> " if label else "") + _html(details[key])
                for key, label in fields if details.get(key) and _html(details[key])]
        parts.append(_section(title, (first if title == "Details" else []) + rows))
    head, foot = "".join(parts), f"<p>{_FOOTER}</p>"
    return head + _conversation(details.get("transcript") or [], MAX_DESCRIPTION - len(head) - len(foot)) + foot


def compose(request_number, conversation_id, details):
    """The ZohoDesk_createTicket arguments for one ticket. Staff-only fields (IP, user agent, staff actor) never get here."""
    body = {"subject": f"MatiX: customer asks for a person ({request_number or 'new request'})"[:255],
            "departmentId": config.HANDOFF_MCP_DEPARTMENT_ID, "contactId": config.HANDOFF_MCP_CONTACT_ID,
            "description": _description(request_number, conversation_id, details), "channel": "Chat",
            "priority": _PRIORITY.get(str(details.get("urgency", "")).lower(), "Medium")}
    if details.get("contact_phone"):
        body["phone"] = str(details["contact_phone"])
    arguments = {"body": body}
    if config.HANDOFF_MCP_ORG_ID:
        arguments["query_params"] = {"orgId": config.HANDOFF_MCP_ORG_ID}
    return arguments


def _check_url(url):
    host = httpx.URL(url).host
    if not url.startswith("https://") and not (url.startswith("http://") and host in _LOOPBACK):
        raise ValueError("HANDOFF_MCP_URL must be https")


def _payload(response):
    """The JSON-RPC message in a plain JSON or text/event-stream reply."""
    text = response.text
    if "text/event-stream" in response.headers.get("content-type", ""):
        text = "".join(line[5:].strip() for line in text.splitlines() if line.startswith("data:"))
    return json.loads(text) if text.strip() else {}


def _rpc(client, url, headers, body):
    response = client.post(url, json=body, headers=headers)
    response.raise_for_status()
    return response, _payload(response)


def _send(arguments):
    """initialize -> initialized -> tools/call. Raises on any failure; the caller logs the class only."""
    url = config.HANDOFF_MCP_URL
    _check_url(url)
    headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
    with httpx.Client(timeout=TIMEOUT_S, verify=ssl.create_default_context()) as client:
        init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": PROTOCOL, "capabilities": {}, "clientInfo": {"name": "eva", "version": "1"}}}
        response, _ = _rpc(client, url, headers, init)
        if response.headers.get("mcp-session-id"):
            headers["Mcp-Session-Id"] = response.headers["mcp-session-id"]
        _rpc(client, url, headers, {"jsonrpc": "2.0", "method": "notifications/initialized"})
        call = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "ZohoMCP_executeTool", "arguments": {
            "body": {"tool_name": TOOL, "service_name": SERVICE, "arguments": arguments}}}}
        _, reply = _rpc(client, url, headers, call)
    result = reply.get("result") or {}
    if "error" in reply or result.get("isError") or (result.get("structuredContent") or {}).get("status") == "failure":
        raise RuntimeError("ticket tool refused the call")


def _sleep(seconds):
    time.sleep(seconds)


def _transient(exc):
    """A failure that may pass: the network, a timeout, 429 or a 5xx. Anything else (401, a refused call, bad URL) is permanent."""
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code == 429 or exc.response.status_code >= 500
    return isinstance(exc, httpx.TransportError)


def _deliver(ticket_id, arguments):
    for attempt in range(RETRIES + 1):
        try:
            _send(arguments)
            return
        except Exception as exc:  # never raise into the chat; log the class name only
            if attempt < RETRIES and _transient(exc):
                _sleep(RETRY_WAIT_S * 2 ** attempt * random.uniform(0.8, 1.2))
                continue
            with _SENT_LOCK:
                _SENT.discard(ticket_id)
            log.error("handoff ticket mirror failed: %s", type(exc).__name__,
                      extra={"error_code": "handoff_mcp_failed", "source": "tool"})
            return


def _spawn(target, *args):
    threading.Thread(target=target, args=args, daemon=True, name="handoff-mcp").start()


def notify(ticket_id, request_number, conversation_id, details):
    """Create the ticket in Zoho Desk, once per ticket. Returns True when a send was started."""
    if not ticket_id or not enabled():
        return False
    with _SENT_LOCK:
        if ticket_id in _SENT:
            return False
        _SENT.add(ticket_id)
    try:
        arguments = compose(request_number, conversation_id, details)
    except Exception as exc:
        log.error("handoff ticket mirror not composed: %s", type(exc).__name__,
                  extra={"error_code": "handoff_mcp_not_composed", "source": "tool"})
        return False
    _spawn(_deliver, ticket_id, arguments)
    return True
