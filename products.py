"""Product-scoped chat (MVP): the fixed product list and its rules, shared by db, the data API and the app. No data
access here. The list is config.PRODUCTS (Admin > Settings); empty = scoping off, every chat gets all content as before.
Customer-facing names are screen text (name_key) on the Translations page; the ids are never shown when a name exists."""
import re

import config
from guardrails import _norm

UNSURE = "unsure"  # "I'm not sure": the shared content only; reserved, never a product id
ID = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$")
ID_RULE = "A product id is 1-40 lowercase letters, digits or hyphens."
MAX_PRODUCTS = 12


def ids():
    """The configured product ids, in the order staff listed them (read at call time)."""
    return list(config.PRODUCTS)


def enabled():
    return bool(config.PRODUCTS)


def valid(product):
    """A product a customer may pick now: a configured id, or UNSURE."""
    return product == UNSURE or product in config.PRODUCTS


def split(tag):
    """The product ids in a content item's tag: "a,b" -> ["a", "b"]; None or "" (shared by every product) -> []."""
    return [p for p in (tag or "").split(",") if p]


def join(value):
    """A content item's tag from one id, a "a,b" string or a list of ids: validated, de-duplicated, sorted, comma-
    separated; "" = shared by every product. ValueError(ID_RULE) for a bad id. Ids never contain a comma, so
    db matches one with LIKE '%,id,%' on the tag wrapped in commas."""
    parts = value.split(",") if isinstance(value, str) else list(value or [])
    ids = sorted({p.strip() for p in parts if p and p.strip()})
    if not all(ID.fullmatch(p) for p in ids):
        raise ValueError(ID_RULE)
    return ",".join(ids)


def name_key(product):
    return f"product_name_{product}"


def default_name(product):
    """The English first-run name: "product-a" -> "Product A". Staff replace it on the Translations page."""
    return " ".join(word.capitalize() for word in product.split("-"))


def keywords():
    """{product id: [normalised keyword phrases]} from config.PRODUCT_KEYWORDS, for the configured products only."""
    found = {}
    for entry in config.PRODUCT_KEYWORDS.split(";"):
        product, _, words = entry.partition(":")
        product = product.strip()
        if product in config.PRODUCTS:
            found[product] = [phrase for phrase in (" ".join(re.findall(r"\w+", _norm(w))) for w in words.split(","))
                              if phrase]
    return found


def match(text):
    """The product ids whose keywords appear in `text` as whole words (case and accents ignored). Code only: no model
    call, so it costs nothing and gives the same answer every time. The caller asks the customer to confirm."""
    words = " ".join(re.findall(r"\w+", _norm(text or "")))
    padded = f" {words} "
    return [product for product, phrases in keywords().items() if any(f" {phrase} " in padded for phrase in phrases)]


def check_keywords(text):
    """(normalised text, None) or (None, a message): Admin > Settings validation of PRODUCT_KEYWORDS."""
    entries = []
    for entry in (text or "").split(";"):
        if not entry.strip():
            continue
        product, colon, words = entry.partition(":")
        product = product.strip()
        phrases = [w.strip() for w in words.split(",") if w.strip()]
        if not colon or not ID.match(product) or product == UNSURE or not phrases:
            return None, f"Write each entry as “product-id: word, another word”, separated by semicolons; “{entry.strip()}” is not."
        if any(len(p) > 40 for p in phrases):
            return None, "Keep each keyword under 40 characters."
        entries.append(f"{product}: {', '.join(phrases)}")
    return "; ".join(entries), None


def check_list(values):
    """(ids, None) or (None, a message saying what is wrong): Admin > Settings validation of PRODUCTS."""
    seen = []
    for value in values:
        if not ID.match(value):
            return None, f"{ID_RULE} “{value}” is not."
        if value == UNSURE:
            return None, f"“{UNSURE}” is reserved for the “I'm not sure” button."
        if value in seen:
            return None, f"“{value}” is listed twice."
        seen.append(value)
    if len(seen) > MAX_PRODUCTS:
        return None, f"At most {MAX_PRODUCTS} products: the picker has to fit on a phone screen."
    return seen, None
