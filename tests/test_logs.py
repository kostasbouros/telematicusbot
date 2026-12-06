import json
import logging

import logs


def test_json_lines_carry_the_request_id_and_only_whitelisted_fields():
    token = logs.request_id.set("turn123")
    try:
        record = logging.LogRecord("chatbot", logging.INFO, __file__, 1, "model_attempt", None, None)
        record.attempt_no, record.status, record.text = 2, "error", "customer words"
        line = json.loads(logs.JsonFormatter().format(record))
    finally:
        logs.request_id.reset(token)
    assert (line["request_id"], line["msg"], line["attempt_no"], line["status"]) == (
        "turn123", "model_attempt", 2, "error")
    assert "text" not in line and "customer words" not in json.dumps(line)
