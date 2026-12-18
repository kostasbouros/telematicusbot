"""Evaluation 2026-12-18 #5: a reply that stops at the output limit is never left cut mid-sentence. It is continued once
(the continuation call is not stored as a customer turn); if that also hits the limit, or fails, the reply ends at its
last complete sentence."""
import pytest

import config
import db
from chatbot import ChatBot
from fakes import FakeClient, message, session, text, tool_use

FIRST = "Η εγκατάσταση γίνεται σε τρία βήματα. Πρώτα συνδέστε το"
REST = " καλώδιο στην μπαταρία. Μετά ανοίξτε την εφαρμογή."


class _FailsOnTheSecondCall(FakeClient):
    def stream(self, **params):
        if self.calls:
            self.calls.append(params)
            raise RuntimeError("down")
        return super().stream(**params)


def _run(client):
    ss = session()
    bot = ChatBot(ss, client)
    chunks = list(bot.stream_reply("πώς γίνεται η εγκατάσταση;", config.MODEL))
    return ss, bot, "".join(chunks)


def _stored_reply(ss):
    return "".join(b["text"] for b in ss.messages[-1]["content"] if b["type"] == "text")


def test_a_reply_cut_by_the_limit_is_continued_once_and_stored_whole():
    client = FakeClient(message(text(FIRST), stop_reason="max_tokens"), message(text(REST)))
    ss, bot, shown = _run(client)
    assert shown == FIRST + REST and _stored_reply(ss) == FIRST + REST and bot.last_reply == FIRST + REST
    assert len(client.calls) == 2
    sent = client.calls[1]["messages"]
    assert sent[-2]["role"] == "assistant" and sent[-1]["role"] == "user" and "Continue" in sent[-1]["content"]
    assert "Continue" not in str(ss.messages)  # the continuation prompt is never part of the stored chat


def test_every_attempt_has_its_own_usage_row_with_its_stop_reason():
    ss, bot, _ = _run(FakeClient(message(text(FIRST), stop_reason="max_tokens"), message(text(REST))))
    with db.connect() as conn:
        rows = [dict(r) for r in conn.execute("SELECT stop_reason, status FROM usage_log ORDER BY id")]
    assert [(r["stop_reason"], r["status"]) for r in rows] == [("max_tokens", "ok"), ("end_turn", "ok")]


@pytest.mark.parametrize("first, second, expected", [
    ("One. Two. Thr", "ee. Four. Fi", "One. Two. Three. Four."),
    ("Πρώτα. Μετά; Και τε", "λος. Και ξανά; Και", "Πρώτα. Μετά; Και τελος. Και ξανά;"),
    ("Steps:\n- one\n- tw", "o\n- thr", "Steps:\n- one\n- two"),
])
def test_when_the_continuation_is_cut_too_the_reply_ends_at_a_complete_sentence(first, second, expected):
    client = FakeClient(message(text(first), stop_reason="max_tokens"), message(text(second), stop_reason="max_tokens"))
    ss, bot, _ = _run(client)
    assert len(client.calls) == 2  # one continuation, never a loop
    assert _stored_reply(ss) == expected and bot.last_reply == expected


def test_when_the_continuation_call_fails_the_reply_ends_at_a_complete_sentence():
    client = _FailsOnTheSecondCall(message(text(FIRST), stop_reason="max_tokens"))
    ss, bot, _ = _run(client)
    assert _stored_reply(ss) == "Η εγκατάσταση γίνεται σε τρία βήματα." == bot.last_reply
    with db.connect() as conn:
        statuses = [r["status"] for r in conn.execute("SELECT status FROM usage_log ORDER BY id")]
    assert statuses == ["ok", "error"]  # the failed continuation is logged like any failed attempt


def test_a_cut_off_tool_call_is_not_continued():
    client = FakeClient(message(text("Let me check."), tool_use("lookup", {}), stop_reason="max_tokens"))
    _run(client)
    assert len(client.calls) == 1


def test_a_reply_that_ended_normally_is_untouched():
    client = FakeClient(message(text(FIRST + REST)))
    ss, _, shown = _run(client)
    assert shown == FIRST + REST and len(client.calls) == 1
