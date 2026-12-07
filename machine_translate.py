"""LibreTranslate client (https://docs.libretranslate.com/api/) for the Pre-translate button.

Default: the in-project server (`.venv\\Scripts\\libretranslate`, http://127.0.0.1:5000), free and local.
Only staff-written English screen text is sent, never customer or model text. Stdlib only.
"""
import json
import unicodedata
import urllib.request

import config

BATCH = 50
TIMEOUT_S = 60  # ~3.5 s per 50 lines on CPU once warm; the first call after start loads the model
KEEP = ("Eva", "Telematix")  # names the models translate otherwise ("Eva" -> "Εύα")


def _call(path, payload=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(config.LIBRETRANSLATE_URL + path, data=data,
                                     headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as response:
        return json.load(response)


def emoji(text):
    """Symbols (emoji included) the models drop or turn into '?': kept via the glossary and checked afterwards."""
    return {c for c in text if unicodedata.category(c) == "So"}


def translate(texts, target):
    """English texts -> `target`, same order. Raises on any failure or an answer of the wrong shape."""
    if not config.LIBRETRANSLATE_URL.startswith(("http://", "https://")):
        raise ValueError("LIBRETRANSLATE_URL is not set.")
    keep = set(KEEP).union(*(emoji(t) for t in texts))
    payload = {"q": list(texts), "source": "en", "target": target, "format": "text",
               "glossary": {word: word for word in sorted(keep)}}  # LibreTranslate >= 1.10: kept as written
    if config.LIBRETRANSLATE_API_KEY:
        payload["api_key"] = config.LIBRETRANSLATE_API_KEY
    out = _call("/translate", payload).get("translatedText")
    if not isinstance(out, list) or len(out) != len(texts) or not all(isinstance(t, str) for t in out):
        raise ValueError("LibreTranslate returned an unexpected answer.")
    return out


def supported(target):
    """Can the server translate English into `target`? False when it cannot be reached."""
    try:
        return any(lang.get("code") == "en" and target in lang.get("targets", []) for lang in _call("/languages"))
    except Exception:  # shown as a hint only; translate() reports real failures
        return False
