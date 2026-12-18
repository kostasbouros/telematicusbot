"""Evaluation 2026-12-18 #1: a ticket's summary and reason stay redacted in storage, but editors read the real values.
Each ticket keeps a small token map (only the tokens its text uses); the API gives it to editors only."""
import json

import db
import escalation

PII = {"[NAME_1]": "Maria Test", "[PHONE_1]": "6912345678", "[PLATE_1]": "ΙΚΧ-1234", "[PHONE_2]": "6900000000"}


def test_token_map_holds_only_the_tokens_the_ticket_text_uses():
    cid = db.create_conversation("c")
    payload = json.dumps({"customer_words": ["plate [PLATE_1]"]})
    escalation.create_handoff(cid, "escalation", {"reason": "[NAME_1] is angry", "summary": "call [PHONE_1]",
                                                  "payload": payload}, pii=PII)
    row = db.list_tickets(cid)[0]
    assert json.loads(row["token_map"]) == {"[NAME_1]": "Maria Test", "[PHONE_1]": "6912345678",
                                            "[PLATE_1]": "ΙΚΧ-1234"}  # not [PHONE_2], which no text uses
    assert "Maria Test" not in row["summary"] + row["reason"]  # the stored text itself stays redacted


def test_a_ticket_with_no_tokens_has_no_token_map():
    cid = db.create_conversation("c")
    escalation.create_handoff(cid, "escalation", {"reason": "theft", "summary": "Vehicle stolen"}, pii=PII)
    assert db.list_tickets(cid)[0]["token_map"] is None
