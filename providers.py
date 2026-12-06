"""Gemini and Ollama behind the stream interface ChatBot already uses for Claude.

History is stored as Anthropic content blocks for every provider. These converters translate it on the way
out and turn the reply back into the same block shape, so storage stays append-only and a conversation can
move between providers. Only chatbot.ChatBot calls this module. The SDKs are imported lazily.
"""
import functools
import json
import uuid
from types import SimpleNamespace

import config

_GEMINI_STOP = {"MAX_TOKENS": "max_tokens", "SAFETY": "refusal", "PROHIBITED_CONTENT": "refusal",
                "BLOCKLIST": "refusal", "SPII": "refusal"}


@functools.cache
def _gemini():
    from google import genai
    return genai.Client()  # reads GEMINI_API_KEY from the environment; never passed in code


@functools.cache
def _ollama():
    import ollama
    return ollama.Client(host=config.OLLAMA_HOST)


def _blocks(content):
    return [{"type": "text", "text": content}] if isinstance(content, str) else content


def _get(block, key):
    """History mixes stored dicts and the current turn's in-memory blocks."""
    return block.get(key) if isinstance(block, dict) else getattr(block, key, None)


def _tool_names(messages):
    return {_get(b, "id"): _get(b, "name") for m in messages if m["role"] == "assistant"
            for b in _blocks(m["content"]) if _get(b, "type") == "tool_use"}


def _as_dict(text):
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        value = None
    return value if isinstance(value, dict) else {"result": text}


def to_ollama(messages, system):
    names = _tool_names(messages)
    out = [{"role": "system", "content": system}]
    for m in messages:
        texts, calls = [], []
        for b in _blocks(m["content"]):
            kind = _get(b, "type")
            if kind == "text":
                texts.append(_get(b, "text"))
            elif kind == "tool_use":
                calls.append({"function": {"name": _get(b, "name"), "arguments": _get(b, "input")}})
            elif kind == "tool_result":
                out.append({"role": "tool", "tool_name": names.get(_get(b, "tool_use_id"), ""),
                            "content": _get(b, "content")})
        if texts or calls:  # thinking blocks are Claude-only and are skipped
            out.append({"role": m["role"], "content": "".join(texts)} | ({"tool_calls": calls} if calls else {}))
    return out


def to_gemini(messages):
    from google.genai import types
    names = _tool_names(messages)
    contents = []
    for m in messages:
        parts = []
        for b in _blocks(m["content"]):
            kind = _get(b, "type")
            if getattr(b, "gemini_part", None) is not None:  # this turn's call: keeps its thought signature
                parts.append(b.gemini_part)
            elif kind == "text" and _get(b, "text"):
                parts.append(types.Part(text=_get(b, "text")))
            elif kind == "tool_use":
                parts.append(types.Part(function_call=types.FunctionCall(name=_get(b, "name"), args=_get(b, "input"))))
            elif kind == "tool_result":
                parts.append(types.Part(function_response=types.FunctionResponse(
                    name=names.get(_get(b, "tool_use_id"), ""), response=_as_dict(_get(b, "content")))))
        if parts:
            contents.append(types.Content(role="model" if m["role"] == "assistant" else "user", parts=parts))
    return contents


def _final(text, calls, stop, usage):
    """Reply -> the shape of an Anthropic final message. Tool ids look like Claude's so Claude can replay them."""
    joined = "".join(text)
    content = [SimpleNamespace(type="text", text=joined)] if joined.strip() else []
    for name, args, part in calls:
        content.append(SimpleNamespace(type="tool_use", id=f"toolu_{uuid.uuid4().hex}", name=name,
                                       input=args, gemini_part=part))
    return SimpleNamespace(content=content, stop_reason=stop or ("tool_use" if calls else "end_turn"), usage=usage)


def _usage(input_tokens, output_tokens, cache_read=0):
    return {"input_tokens": input_tokens, "output_tokens": output_tokens, "cache_read_tokens": cache_read,
            "cache_write_tokens": 0, "estimated": False}


class _Stream:
    """Context manager with .text_stream and .get_final_message(), like the Anthropic SDK's stream."""

    def __init__(self, model, system, messages, max_tokens):
        self.model, self.system, self.messages, self.max_tokens = model, system, messages, max_tokens
        self.final = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    @property
    def text_stream(self):
        yield from self._run()

    def get_final_message(self):
        return self.final


class GeminiStream(_Stream):
    def _run(self):
        if not config.GEMINI_PAID_TIER_CONFIRMED:  # last line of defence behind routing: never send on unpaid terms
            raise RuntimeError("Gemini is off: GEMINI_PAID_TIER_CONFIRMED is not true")
        from google.genai import types
        tools = types.Tool(function_declarations=[types.FunctionDeclaration(
            name=t["name"], description=t["description"], parameters_json_schema=t["input_schema"])
            for t in config.TOOLS])
        settings = types.GenerateContentConfig(system_instruction=self.system, tools=[tools],
                                               max_output_tokens=self.max_tokens)
        text, calls, meta, finish = [], [], None, None
        for chunk in _gemini().models.generate_content_stream(
                model=self.model, contents=to_gemini(self.messages), config=settings):
            for candidate in chunk.candidates or []:
                finish = candidate.finish_reason or finish
                for part in (candidate.content.parts if candidate.content else None) or []:
                    if part.function_call:
                        calls.append((part.function_call.name, dict(part.function_call.args or {}), part))
                    elif part.text and not part.thought:
                        text.append(part.text)
                        yield part.text
            meta = chunk.usage_metadata or meta
        usage = None
        if meta:
            cached = meta.cached_content_token_count or 0
            usage = _usage((meta.prompt_token_count or 0) - cached,
                           (meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0), cached)
        self.final = _final(text, calls, _GEMINI_STOP.get(str(getattr(finish, "value", finish))), usage)


class OllamaStream(_Stream):
    def _run(self):
        tools = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                   "parameters": t["input_schema"]}} for t in config.TOOLS]
        text, calls, usage, stop = [], [], None, None
        for chunk in _ollama().chat(model=self.model, messages=to_ollama(self.messages, self.system), tools=tools,
                                    stream=True, options={"num_ctx": config.OLLAMA_NUM_CTX,
                                                          "num_predict": self.max_tokens}):
            if chunk.message.content:
                text.append(chunk.message.content)
                yield chunk.message.content
            calls += [(c.function.name, dict(c.function.arguments), None) for c in chunk.message.tool_calls or []]
            if chunk.done:
                usage = _usage(chunk.prompt_eval_count or 0, chunk.eval_count or 0)
                stop = "max_tokens" if chunk.done_reason == "length" else None
        self.final = _final(text, calls, stop, usage)


def stream(provider, model, system, messages, max_tokens):
    return {"gemini": GeminiStream, "ollama": OllamaStream}[provider](model, system, messages, max_tokens)
