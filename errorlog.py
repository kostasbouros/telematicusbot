"""Error log capture (Admin > Errors): a logging handler that stores critical and functional failures only.

ERROR and above become a row in error_events; INFO and WARNING never do. A row holds severity, a source, a fixed code,
class names, the conversation id and the request id. It never holds the log message, str(exc) or a traceback: the
record's text is not read at all, only the whitelisted `extra` fields (logs.FIELDS) and the exception's class name.

    log.error("handoff email failed: %s", type(exc).__name__, extra={"error_code": "handoff_mail_failed", "source": "mail"})

The write goes in a daemon thread (a chat turn never waits for it). The chat app writes over HTTP through store; the
API writes to its own database. A failed write is dropped: the stderr JSON line (logs.py) is still there.
"""
import logging
import re
import threading
import time

import logs
import store

CODE = re.compile(r"[A-Za-z0-9_]{1,60}")
CLASS = re.compile(r"[A-Za-z0-9_.]{1,80}")
SOURCES = ("chat", "api", "model", "tool", "mail", "data")
# These log about the very path an error row travels (HTTP to the data API), so they must never feed it back.
IGNORED = ("store", "httpx", "httpcore", "urllib3", "errorlog")
THROTTLE_S = 60          # the same (source, code, class) is stored once per minute
MAX_PER_MINUTE = 30      # and no more than this many rows in total, so one bad loop cannot flood the table

_busy = threading.local()
_lock = threading.Lock()
_recent = {}             # fingerprint -> monotonic time it was last stored
_window = []             # monotonic times of the rows stored in the last minute


def _spawn(target, *args):
    threading.Thread(target=target, args=args, daemon=True, name="error-log").start()


def _class_name(record):
    name = getattr(record, "error_class", None)
    if not (isinstance(name, str) and CLASS.fullmatch(name)) and record.exc_info and record.exc_info[0]:
        name = record.exc_info[0].__name__
    return name if isinstance(name, str) and CLASS.fullmatch(name) else None


def _int(value):
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def fields_of(record, default_source):
    """The row for a log record. Only whitelisted extras and class names: never the message."""
    code, source = getattr(record, "error_code", None), getattr(record, "source", None)
    return {"severity": "critical" if record.levelno >= logging.CRITICAL else "functional",
            "source": source if source in SOURCES else default_source,
            "code": code.lower() if isinstance(code, str) and CODE.fullmatch(code) else "logged_error",
            "error_class": _class_name(record),
            "conversation_id": _int(getattr(record, "conversation_id", None)),
            "request_id": logs.request_id.get()}


def _allowed(fields, now=None):
    """The throttle: once per minute per fingerprint, and a cap on the total."""
    now = time.monotonic() if now is None else now
    key = (fields["source"], fields["code"], fields["error_class"])
    with _lock:
        _window[:] = [t for t in _window if now - t < 60]
        if len(_window) >= MAX_PER_MINUTE or now - _recent.get(key, -THROTTLE_S) < THROTTLE_S:
            return False
        _recent[key] = now
        _window.append(now)
        return True


def _deliver(writer, fields):
    _busy.on = True  # anything this thread logs while writing (a retry warning, a driver error) is not an error row
    try:
        (writer or store.record_error)(**fields)
    except Exception:  # noqa: BLE001  a lost row is acceptable; the stderr line remains. Nothing here may raise.
        pass
    finally:
        _busy.on = False


class ErrorHandler(logging.Handler):
    def __init__(self, default_source, writer=None):
        super().__init__(level=logging.ERROR)
        self.default_source, self.writer = default_source, writer

    def emit(self, record):
        try:
            if getattr(_busy, "on", False) or record.name.split(".")[0] in IGNORED:
                return
            fields = fields_of(record, self.default_source)
            if _allowed(fields):
                _spawn(_deliver, self.writer, fields)
        except Exception:  # noqa: BLE001  logging must never break the code that logs
            pass


def install(default_source, writer=None):
    """One handler on the root logger; safe to call on every Streamlit rerun. default_source: 'chat' or 'api'.
    writer: how a row is stored; the default is store.record_error (HTTP, the chat app). The API passes its own,
    which writes to its database (only eva_api/ may use store.direct())."""
    root = logging.getLogger()
    if not any(isinstance(h, ErrorHandler) for h in root.handlers):
        root.addHandler(ErrorHandler(default_source, writer))
