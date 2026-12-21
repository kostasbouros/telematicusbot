"""Gemini and Ollama adapters with fake SDK clients (no network)."""
from types import SimpleNamespace

import pytest
from google.genai import types

import config
import providers

HISTORY = [
    {"role": "user", "content": "seed"},
    {"role": "assistant", "content": [{"type": "text", "text": "Understood", "cache_control": {"type": "ephemeral"}}]},
    {"role": "user", "content": "battery alert on [PLATE_1]"},
    {"role": "assistant", "content": [
        {"type": "thinking", "thinking": "", "signature": "sig"},
        {"type": "text", "text": "Opening a request."},
        {"type": "tool_use", "id": "toolu_1", "name": "escalate_to_human", "input": {"urgency": "high"}}]},
    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "toolu_1",
                                  "content": '{"request_number": "REQ-1"}', "is_error": False}]},
]


def test_to_ollama_drops_thinking_and_maps_tools():
    out = providers.to_ollama(HISTORY, "You are MatiX")
    assert out[0] == {"role": "system", "content": "You are MatiX"}
    assert out[4] == {"role": "assistant", "content": "Opening a request.",
                      "tool_calls": [{"function": {"name": "escalate_to_human", "arguments": {"urgency": "high"}}}]}
    assert out[5] == {"role": "tool", "tool_name": "escalate_to_human", "content": '{"request_number": "REQ-1"}'}
    assert "sig" not in str(out)


def test_to_gemini_maps_roles_tools_and_keeps_this_turns_signature():
    signed = types.Part(function_call=types.FunctionCall(name="escalate_to_human", args={}), thought_signature=b"s")
    current = [{"role": "assistant", "content": [SimpleNamespace(type="tool_use", id="toolu_2",
                                                                 name="escalate_to_human", input={}, gemini_part=signed)]}]
    contents = providers.to_gemini(HISTORY + current)
    assert [c.role for c in contents] == ["user", "model", "user", "model", "user", "model"]
    assert contents[3].parts[1].function_call.name == "escalate_to_human"
    assert contents[4].parts[0].function_response.response == {"request_number": "REQ-1"}
    assert contents[5].parts[0] is signed


def _ollama_chunk(content="", tool_calls=None, done=False):
    message = SimpleNamespace(content=content, tool_calls=tool_calls)
    return SimpleNamespace(message=message, done=done, done_reason="stop" if done else None,
                           prompt_eval_count=120 if done else None, eval_count=30 if done else None)


def test_ollama_stream_yields_text_and_returns_tool_blocks(monkeypatch):
    call = SimpleNamespace(function=SimpleNamespace(name="escalate_to_human", arguments={"urgency": "high"}))
    chunks = [_ollama_chunk("Hel"), _ollama_chunk("lo", [call]), _ollama_chunk(done=True)]
    sent = {}
    fake = SimpleNamespace(chat=lambda **kw: sent.update(kw) or iter(chunks))
    monkeypatch.setattr(providers, "_ollama", lambda: fake)
    with providers.stream("ollama", "qwen", "You are MatiX", HISTORY, 512) as s:
        assert list(s.text_stream) == ["Hel", "lo"]
        final = s.get_final_message()
    assert sent["options"]["num_predict"] == 512 and sent["tools"][0]["type"] == "function"
    assert final.stop_reason == "tool_use"
    assert [b.type for b in final.content] == ["text", "tool_use"]
    assert final.content[1].id.startswith("toolu_") and final.content[1].input == {"urgency": "high"}
    assert final.usage == {"input_tokens": 120, "output_tokens": 30, "cache_read_tokens": 0,
                           "cache_write_tokens": 0, "estimated": False, "thinking_tokens": None}


def test_gemini_stream_maps_usage_and_max_tokens(monkeypatch):
    chunk = SimpleNamespace(
        candidates=[SimpleNamespace(finish_reason=types.FinishReason.MAX_TOKENS,
                                    content=types.Content(role="model", parts=[types.Part(text="Γεια")]))],
        usage_metadata=SimpleNamespace(prompt_token_count=1000, cached_content_token_count=800,
                                       candidates_token_count=40, thoughts_token_count=10))
    fake = SimpleNamespace(models=SimpleNamespace(generate_content_stream=lambda **kw: iter([chunk])))
    monkeypatch.setattr(providers, "_gemini", lambda: fake)
    monkeypatch.setattr(config, "GEMINI_PAID_TIER_CONFIRMED", True)
    with providers.stream("gemini", "gemini-x", "You are MatiX", HISTORY, 512) as s:
        assert list(s.text_stream) == ["Γεια"]
        final = s.get_final_message()
    assert final.stop_reason == "max_tokens"
    # O3 (e): the 10 thinking tokens are billed inside output_tokens and also reported on their own.
    assert final.usage == {"input_tokens": 200, "output_tokens": 50, "cache_read_tokens": 800,
                           "cache_write_tokens": 0, "estimated": False, "thinking_tokens": 10}


def test_gemini_stream_refuses_without_the_paid_tier_flag(monkeypatch):
    monkeypatch.setattr(providers, "_gemini", lambda: pytest.fail("the Gemini client must not be built"))
    with pytest.raises(RuntimeError, match="GEMINI_PAID_TIER_CONFIRMED"):
        with providers.stream("gemini", "gemini-x", "You are MatiX", HISTORY, 512) as s:
            list(s.text_stream)
