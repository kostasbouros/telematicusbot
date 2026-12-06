"""An offline stand-in for the Anthropic client, for dry runs of the eval scripts. It never calls a network.

Its verdicts mean nothing about quality: every reply is the same fixed text and the judge always says PASS. It
proves that the pipeline runs (seed, lifecycle, routing, storage, comparison) without spending money.
Mirrors the interface of tests/fakes.FakeClient (the app does not import tests).
"""
from types import SimpleNamespace

MOCK_REPLY = "Mocked reply: no model was called. [sources: none]"
MOCK_VERDICT = "PASS: mocked judge, no model was called"


def _message(text):
    return SimpleNamespace(content=[SimpleNamespace(type="text", text=text)], stop_reason="end_turn")


class _Stream:
    def __init__(self, msg):
        self.msg = msg

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    @property
    def text_stream(self):
        return iter([b.text for b in self.msg.content])

    def get_final_message(self):
        return self.msg


class ScriptedClient:
    """Answers every stream with MOCK_REPLY; the Haiku screen (max_tokens=5) gets 'SIMPLE', the judge MOCK_VERDICT."""

    def __init__(self):
        self.calls = 0
        self.messages = self
        self.beta = self  # client.beta.messages.stream -> self.stream

    def stream(self, **params):
        self.calls += 1
        return _Stream(_message(MOCK_REPLY))

    def create(self, **params):
        self.calls += 1
        return _message("SIMPLE" if params.get("max_tokens") == 5 else MOCK_VERDICT)
