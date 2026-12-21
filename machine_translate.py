"""Google Cloud Translation (Basic, v2 REST: https://cloud.google.com/translate/docs/reference/rest/v2) client for the
Pre-translate button. Needs GOOGLE_TRANSLATE_API_KEY (a project with the Cloud Translation API enabled).
Only staff-written English screen text is sent, never customer or model text. Stdlib only.
"""
import json
import unicodedata
import urllib.request

import config

URL = "https://translation.googleapis.com/language/translate/v2"
BATCH = 50  # v2 allows up to 128 texts per request
TIMEOUT_S = 60
KEEP = ("MatiX", "Telematix")  # names a translator may change ("MatiX" -> "Ματίξ"); v2 has no glossary, so checked after


def _call(path, payload=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    # The key goes in a header, never the URL, so it cannot show up in error text or logs.
    request = urllib.request.Request(URL + path, data=data, headers={
        "Content-Type": "application/json", "X-goog-api-key": config.GOOGLE_TRANSLATE_API_KEY})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
        return json.load(response)


def kept(text):
    """Symbols (emoji included) and KEEP names in `text`: a translation must still contain the same ones."""
    return {c for c in text if unicodedata.category(c) == "So"} | {name for name in KEEP if name in text}


def translate(texts, target):
    """English texts -> `target`, same order. Raises on any failure or an answer of the wrong shape."""
    if not config.GOOGLE_TRANSLATE_API_KEY:
        raise ValueError("GOOGLE_TRANSLATE_API_KEY is not set.")
    answer = _call("", {"q": list(texts), "source": "en", "target": target, "format": "text"})
    try:
        out = [t["translatedText"] for t in answer["data"]["translations"]]
    except (KeyError, TypeError):
        raise ValueError("Google Translate returned an unexpected answer.") from None
    if len(out) != len(texts) or not all(isinstance(t, str) for t in out):
        raise ValueError("Google Translate returned an unexpected answer.")
    return out


def supported(target):
    """Can Google translate into `target`? False when it cannot be reached or the key is refused."""
    try:
        return target in {lang.get("language") for lang in _call("/languages")["data"]["languages"]}
    except Exception:  # shown as a hint only; translate() reports real failures
        return False
