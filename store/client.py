"""The HTTP client behind store/ (docs/api/DESIGN.md 6.5, 7, 8): one pooled httpx.Client per process, connect 2 s / read 10 s,
the retry rules, the request id, and the reverse error mapping.

Retry rules: GETs and writes that carry an Idempotency-Key are retried once (100-300 ms jitter) after a connection failure,
a timeout, a gateway answer that is not problem+json, `db_busy` or `rate_limited`; a keyed write that meets
`idempotency_in_progress` waits 1 s and tries once more. A write without a key is never retried (it may have been applied), and
neither is a call marked `never_retry` (rate-limit checks, staff-session PUTs, takeover claims). Nothing here logs or raises a
URL, a header, a token or a body: log lines and errors carry exception class names and problem codes only."""
import contextvars
import logging
import random
import re
import time
import uuid
from urllib.parse import urlsplit

import httpx

import config
import db
from store import codec, errors

log = logging.getLogger("store")
for _noisy in ("httpx", "httpx2", "httpcore"):  # their INFO line is "HTTP Request: <method> <full URL>": never log URLs (CLAUDE.md)
    logging.getLogger(_noisy).setLevel(logging.WARNING)
JITTER = (0.1, 0.3)
IN_PROGRESS_WAIT = 1.0
_REQUEST_ID = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
_request_id = contextvars.ContextVar("store_request_id", default=None)
_proofs = contextvars.ContextVar("store_proofs", default=())
_ABSENT = object()


def bind_request_id(value):
    """Use `value` as X-Request-Id for the calls made from this context (e.g. the Streamlit session's id), so the app's log
    and the API's log join. An id the API would not accept is ignored. Returns the token for reset_request_id."""
    return _request_id.set(value if isinstance(value, str) and _REQUEST_ID.match(value) else None)


def reset_request_id(token):
    _request_id.reset(token)


def bind_proofs(hashes):
    """The conversation proofs this browser session holds (the resume hashes of its chats and its device hash). They go in
    X-Eva-Proofs on every call that names a conversation; the API opens only the chats they prove (DESIGN 3.3). At most 50."""
    return _proofs.set(tuple(h for h in hashes if isinstance(h, str) and h)[:50])


def reset_proofs(token):
    _proofs.reset(token)


def _check_url(url):
    parts = urlsplit(url)
    loopback = parts.hostname in ("127.0.0.1", "localhost", "::1")
    if parts.scheme not in ("http", "https") or not parts.hostname or (parts.scheme != "https" and not loopback):
        raise db.DBError("data API is not configured")  # the URL is never echoed: it may hold a password
    return url.rstrip("/")


class Client:
    """`http` is an httpx.Client (the tests pass the API's test client or a mock transport); by default one is made from
    config.EVA_API_URL. `sleep` and `jitter` are injectable so the retry tests do not wait."""

    def __init__(self, http=None, token=None, sleep=time.sleep, jitter=random.uniform):
        self._token = token if token is not None else config.EVA_API_TOKEN
        self._sleep, self._jitter = sleep, jitter
        if http is None:
            if not config.EVA_API_URL or not self._token:
                raise db.DBError("data API is not configured")
            http = httpx.Client(base_url=_check_url(config.EVA_API_URL), follow_redirects=False,
                                limits=httpx.Limits(max_connections=20, max_keepalive_connections=10))
        self.http = http

    def request(self, method, path, *, params=None, body=None, key=None, long=False, never_retry=False, absent=None,
                proofs=False, safe=False, headers=None):
        """The decoded JSON body (None for a 204). `key` is the Idempotency-Key of a creating POST. `absent` maps problem
        codes the wrapper answers itself (db returns None/False there) to the value to return, e.g. {"not_found": None}.
        `safe`: a POST that only reads (a lookup whose input must stay out of the URL) may be retried like a GET.
        `headers`: extra request headers (a device hash); like the token they never reach a log or an error."""
        retry_ok = not never_retry and (method in ("GET", "HEAD") or key is not None or safe)
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json",
                   "X-Request-Id": _request_id.get() or uuid.uuid4().hex, **(headers or {})}
        if key is not None:
            headers["Idempotency-Key"] = key
        if proofs and _proofs.get():
            headers["X-Eva-Proofs"] = ",".join(_proofs.get())
        content = None if body is None else codec.dumps(body)
        if content is not None:
            headers["Content-Type"] = "application/json"
        timeout = httpx.Timeout(config.STORE_LONG_READ_TIMEOUT_S if long else config.STORE_READ_TIMEOUT_S,
                                connect=config.STORE_CONNECT_TIMEOUT_S)  # database-managed settings
        retries, waits = 1 if retry_ok else 0, 1 if key is not None else 0
        while True:
            outcome = self._once(method, path, params, content, headers, timeout, retry_ok, absent or {})
            if isinstance(outcome, _Done):
                return outcome.value
            if outcome.long_wait and waits:
                waits -= 1
                self._sleep(IN_PROGRESS_WAIT)
            elif not outcome.long_wait and retries:
                retries -= 1
                self._sleep(min(outcome.wait, 2.0) if outcome.wait else self._jitter(*JITTER))
            else:
                raise outcome.final
            log.warning("data API retry: %s", outcome.why)

    def _once(self, method, path, params, content, headers, timeout, retry_ok, absent):
        # An in-process test client (starlette's, built on the httpx2 package) takes no per-request timeout: only a real one does.
        extra = {"timeout": timeout} if isinstance(self.http, httpx.Client) else {}
        try:
            response = self.http.request(method, path, params=params, content=content, headers=headers, **extra)
        except httpx.TransportError as exc:  # refused, DNS, timeout, reset: the class name is all we keep
            return _Retry(errors.lost(retry_ok), type(exc).__name__)
        if response.status_code < 300:
            return _Done(None if response.status_code == 204 or not response.content else codec.loads(response.content))
        problem = _problem(response)
        if problem is None:  # a gateway or proxy answer: the API did not speak
            if response.status_code >= 500:
                return _Retry(errors.lost(retry_ok), f"http {response.status_code}")
            raise db.DBError("unexpected API response")
        code = problem.get("code")
        if code in absent:
            return _Done(absent[code])
        final = errors.from_problem(code, problem.get("detail"), problem.get("retryable"), retry_ok)
        if code == "idempotency_in_progress":
            return _Retry(final, code, long_wait=True)
        if code == "rate_limited" or (code == "db_busy" and problem.get("retryable")):
            return _Retry(final, code, wait=_retry_after(response))
        raise final


class _Done:
    def __init__(self, value):
        self.value = value


class _Retry:
    def __init__(self, final, why, wait=None, long_wait=False):
        self.final, self.why, self.wait, self.long_wait = final, why, wait, long_wait


def _problem(response):
    if not response.headers.get("content-type", "").startswith("application/problem+json"):
        return None
    try:
        body = codec.loads(response.content)
    except db.DBError:
        return None
    return body if isinstance(body, dict) and isinstance(body.get("code"), str) else None


def _retry_after(response):
    try:
        return max(0.0, float(response.headers.get("retry-after", "")))
    except ValueError:
        return None


_CLIENT = None


def get():
    """The process-wide client, made on first use from config (DATA_ACCESS=api)."""
    global _CLIENT
    if _CLIENT is None:
        _CLIENT = Client()
    return _CLIENT


def install(client):
    """Use `client` for every store call (tests, the harness). Returns the previous one for reset."""
    global _CLIENT
    previous, _CLIENT = _CLIENT, client
    return previous


def close():
    global _CLIENT
    if _CLIENT is not None:
        _CLIENT.http.close()
        _CLIENT = None
