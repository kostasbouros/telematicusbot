"""Ticket mirror (decided 2026-12-16): when a customer's request for a person becomes a ticket, the same ticket is also
created in Zoho Desk through the evabotticketing MCP server (Zoho MCP, streamable HTTP, JSON-RPC).

- Only escalation.create_handoff calls notify(); a repeated request that returns an existing ticket is sent once.
- The local ticket stays the source of truth. Sending runs in a background thread with a short timeout: a slow or
  broken server never delays or breaks the chat. Nothing here reaches the customer screen or a model.
- HANDOFF_MCP_URL holds the access key, so it is a secret: it is never logged. httpx logs every request URL at INFO, so
  its loggers are held at WARNING here. A failure is logged as its exception class only (no URL, body or reply).
- The body carries personal data (name, phone, plate): https only, certificates always verified.
"""
import json
import logging
import ssl
import threading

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
_LABELS = (("kind", "Kind"), ("urgency", "Urgency"), ("request_type", "Request type"), ("reason", "Reason"),
           ("summary", "Summary"), ("preferred_contact_time", "Preferred time"), ("language", "Language"),
           ("product", "Product"), ("contact_name", "Customer name"), ("contact_phone", "Phone"),
           ("plate", "Plate"))


def enabled():
    return bool(config.HANDOFF_MCP_URL and config.HANDOFF_MCP_DEPARTMENT_ID and config.HANDOFF_MCP_CONTACT_ID)


def compose(request_number, conversation_id, details):
    """The ZohoDesk_createTicket arguments for one ticket. Staff-only fields (IP, user agent, staff actor) never get here."""
    lines = [f"Request: {request_number or '-'}", f"Conversation: #{conversation_id}"]
    lines += [f"{label}: {details[key]}" for key, label in _LABELS if details.get(key)]
    lines += ["", "Created by the Eva chat bot. Open the staff Inbox to see the conversation."]
    body = {"subject": f"Eva: customer asks for a person ({request_number or 'new request'})"[:255],
            "departmentId": config.HANDOFF_MCP_DEPARTMENT_ID, "contactId": config.HANDOFF_MCP_CONTACT_ID,
            "description": "\n".join(lines), "channel": "Chat",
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


def _deliver(ticket_id, arguments):
    try:
        _send(arguments)
    except Exception as exc:  # never raise into the chat; log the class name only
        with _SENT_LOCK:
            _SENT.discard(ticket_id)
        log.error("handoff ticket mirror failed: %s", type(exc).__name__,
                  extra={"error_code": "handoff_mcp_failed", "source": "tool"})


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
