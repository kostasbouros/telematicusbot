"""Stdlib JSON logging (O1). request_id is the current turn's usage_log.turn_id, so log lines join the trace.
Only ids, enums and numbers go in `extra`: never customer or model text."""
import contextvars
import json
import logging

request_id = contextvars.ContextVar("request_id", default=None)
# The only `extra` keys a log line carries; anything else passed in extra is dropped.
FIELDS = ("model", "purpose", "attempt_no", "status", "error_class", "http_status", "ttft_ms", "total_ms",
          "provider_request_id", "response_model", "stop_reason", "tool_calls_count", "input_tokens",
          "output_tokens", "cache_read_tokens", "cache_write_5m_tokens", "cache_write_1h_tokens", "cost_usd",
          "escalated_from", "price_version", "error_kind", "retry_after_ms", "knowledge_tokens",
          "error_code", "source", "conversation_id")


class JsonFormatter(logging.Formatter):
    def format(self, record):
        line = {"ts": self.formatTime(record), "level": record.levelname, "logger": record.name,
                "msg": record.getMessage(), "request_id": request_id.get()}
        line.update({k: getattr(record, k) for k in FIELDS if hasattr(record, k)})
        return json.dumps(line, ensure_ascii=False, default=str)


def setup(level=logging.INFO):
    """One JSON handler on the root logger; safe to call on every Streamlit rerun."""
    root = logging.getLogger()
    if not any(isinstance(h.formatter, JsonFormatter) for h in root.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        root.addHandler(handler)
    root.setLevel(level)
