"""A mocked Anthropic client: scripted replies, every request recorded."""
import copy
from types import SimpleNamespace

import db
from prompts import seed_messages


def text(t):
    return SimpleNamespace(type="text", text=t)


def tool_use(name, input, id="toolu_1"):
    return SimpleNamespace(type="tool_use", id=id, name=name, input=input)


def thinking():
    return SimpleNamespace(type="thinking", thinking="", signature="sig")


def message(*blocks, stop_reason=None):
    if stop_reason is None:
        stop_reason = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    return SimpleNamespace(content=list(blocks), stop_reason=stop_reason)


class _Stream:
    def __init__(self, msg):
        self.msg = msg

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    @property
    def text_stream(self):
        return iter([b.text for b in self.msg.content if b.type == "text"])

    def get_final_message(self):
        return self.msg


class FakeClient:
    def __init__(self, *replies, error=None):
        self.replies = list(replies)
        self.error = error
        self.calls = []
        self.messages = self
        self.beta = self  # client.beta.messages.stream -> self.stream

    def stream(self, **params):
        self.calls.append(params | {"messages": copy.deepcopy(params["messages"])})
        if self.error:
            raise self.error
        return _Stream(self.replies.pop(0))

    def create(self, **params):
        self.calls.append(params)
        return self.replies.pop(0)


def session():
    return SimpleNamespace()


def default_seed(lessons=()):
    """The seed a new conversation gets from the current staff-managed content."""
    return seed_messages(db.current_content(), lessons)
