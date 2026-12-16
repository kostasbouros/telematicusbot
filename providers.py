"""Gemini and Ollama behind the stream interface ChatBot already uses for Claude.

History is stored as Anthropic content blocks for every provider. These converters translate it on the way
out and turn the reply back into the same block shape, so storage stays append-only and a conversation can
move between providers. Only chatbot.ChatBot calls this module. The SDKs are imported lazily.

O2: classify() sorts any provider's exception into retryable / non_retryable / provider_disabled, and BREAKER
holds the per-(provider, model) circuit breakers and the disabled providers. ChatBot decides what to do with them.
"""
import base64
import functools
import json
import random
import threading
import time
import uuid
from types import SimpleNamespace

import config
import tools as tools_module

_GEMINI_STOP = {"MAX_TOKENS": "max_tokens", "SAFETY": "refusal", "PROHIBITED_CONTENT": "refusal",
                "BLOCKLIST": "refusal", "SPII": "refusal"}


@functools.cache
def _gemini():
    from google import genai
    from google.genai import types
    # Reads GEMINI_API_KEY from the environment; never passed in code. One attempt per call: ChatBot retries (O2),
    # so every attempt gets its own usage_log row.
    return genai.Client(http_options=types.HttpOptions(retry_options=types.HttpRetryOptions(attempts=1)))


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
            elif kind == "image":  # C08: the local model reads no images; the turn with one went to a vision model
                texts.append("[image]")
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
            elif kind == "image":
                source = _get(b, "source")
                parts.append(types.Part.from_bytes(data=base64.b64decode(source["data"]), mime_type=source["media_type"]))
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


def _usage(input_tokens, output_tokens, cache_read=0, thinking=None):
    """thinking: tokens the provider reports as thinking (already inside output_tokens), for O3 (e)."""
    return {"input_tokens": input_tokens, "output_tokens": output_tokens, "cache_read_tokens": cache_read,
            "cache_write_tokens": 0, "estimated": False, "thinking_tokens": thinking}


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
            for t in tools_module.active()])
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
                           (meta.candidates_token_count or 0) + (meta.thoughts_token_count or 0), cached,
                           meta.thoughts_token_count)
        stop = _GEMINI_STOP.get(str(getattr(finish, "value", finish)))
        if not text and not calls:  # blocked or empty: the same prompt would be blocked again, so fail over
            raise EmptyResponse(f"Gemini returned no text and no tool call (stop: {stop})")
        self.final = _final(text, calls, stop, usage)


class OllamaStream(_Stream):
    def _run(self):
        tools = [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                   "parameters": t["input_schema"]}} for t in tools_module.active()]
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


# --- O2: error classification, backoff, circuit breaker -------------------------------------------------------

RETRYABLE, NON_RETRYABLE, DISABLED = "retryable", "non_retryable", "provider_disabled"
# Anthropic retries 408, 409, 429 and 5xx (529 = overloaded); Gemini advises retrying 429 and 503.
_RETRY_STATUS = {408, 409, 429, 500, 502, 503, 504, 529}
# Anthropic's error.type, which is all an error inside a stream (after HTTP 200) carries.
_RETRY_TYPES = {"overloaded_error", "api_error", "rate_limit_error", "timeout_error"}
# Transport failures by class name, so httpx, httpx2 and the SDK wrappers match without importing them.
_TRANSPORT = {"APIConnectionError", "APITimeoutError", "TransportError", "ConnectError", "ReadError",
              "RemoteProtocolError", "ReadTimeout", "ConnectTimeout", "WriteError", "PoolTimeout"}


class EmptyResponse(Exception):
    """The provider answered with no text and no tool call (e.g. a Gemini safety block)."""


def status_of(exc):
    for name in ("status_code", "code"):  # Anthropic and Ollama: status_code; google-genai: code
        value = getattr(exc, name, None)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return None


def _retry_after(exc):
    """Seconds from a retry-after header, or None (absent, or the HTTP-date form, which is not parsed)."""
    headers = getattr(getattr(exc, "response", None), "headers", None)
    try:
        return max(0.0, float(headers.get("retry-after")))
    except (AttributeError, TypeError, ValueError):
        return None


def classify(exc):
    """(kind, retry_after_s). kind: RETRYABLE (retry with backoff), NON_RETRYABLE (do not repeat the same call; another
    model may still take the turn) or DISABLED (spend cap or billing: the whole provider is off for a cooldown)."""
    if isinstance(exc, EmptyResponse):
        return NON_RETRYABLE, None
    status, error_type = status_of(exc), getattr(exc, "type", None)
    if status == 402 or error_type == "billing_error" or getattr(exc, "error_code", None) in config.SPEND_CAP_CODES:
        return DISABLED, None
    if status in _RETRY_STATUS or error_type in _RETRY_TYPES or (status or 0) >= 500:
        return RETRYABLE, _retry_after(exc)
    if (status or 0) >= 400:
        return NON_RETRYABLE, None
    if isinstance(exc, (ConnectionError, TimeoutError)) or _TRANSPORT & {c.__name__ for c in type(exc).__mro__}:
        return RETRYABLE, None
    return NON_RETRYABLE, None


def backoff(attempt, rand=random.random):
    """Full jitter: a random wait in [0, min(cap, base * 2^attempt)). attempt 0 is the first retry."""
    return rand() * min(config.BACKOFF_CAP_S, config.BACKOFF_BASE_S * 2 ** attempt)


class Breaker:
    """In-process circuit breakers per (provider, model), plus providers disabled after a spend-cap error.
    closed -> open after BREAKER_FAILURES failures within BREAKER_WINDOW_S -> after BREAKER_COOLDOWN_S one
    half-open probe -> closed on success, open again on failure. Only retryable / disabled failures count:
    a 400 means the provider is up. shortcut: per process; a multi-worker deployment needs shared state."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self._lock = threading.Lock()
        self._keys = {}  # key -> {"failures": [times], "opened": time or None, "probing": bool}
        self._disabled = {}  # provider -> time it is enabled again

    def state(self, key):
        with self._lock:
            entry = self._keys.get(key)
            if not entry or entry["opened"] is None:
                return "closed"
            return "open" if self.clock() - entry["opened"] < config.BREAKER_COOLDOWN_S else "half_open"

    def allow(self, key):
        """May an attempt start now? In half-open, only the first caller gets the probe."""
        with self._lock:
            entry = self._keys.get(key)
            if not entry or entry["opened"] is None:
                return True
            if self.clock() - entry["opened"] < config.BREAKER_COOLDOWN_S or entry["probing"]:
                return False
            entry["probing"] = True
            return True

    def success(self, key):
        with self._lock:
            self._keys.pop(key, None)

    def release(self, key):
        """An attempt ended with no verdict (cancelled): free the half-open probe."""
        with self._lock:
            if key in self._keys:
                self._keys[key]["probing"] = False

    def failure(self, key):
        now = self.clock()
        with self._lock:
            entry = self._keys.setdefault(key, {"failures": [], "opened": None, "probing": False})
            if entry["opened"] is not None:  # the half-open probe failed: open again
                entry["opened"], entry["probing"] = now, False
                return
            entry["failures"] = [t for t in entry["failures"] if now - t < config.BREAKER_WINDOW_S] + [now]
            if len(entry["failures"]) >= config.BREAKER_FAILURES:
                entry["opened"], entry["failures"] = now, []

    def disable(self, provider):
        with self._lock:
            self._disabled[provider] = self.clock() + config.PROVIDER_DISABLE_S

    def disabled(self, provider):
        with self._lock:
            return self.clock() < self._disabled.get(provider, float("-inf"))


BREAKER = Breaker()
