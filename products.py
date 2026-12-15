"""Product-scoped chat (MVP): the fixed product list and its rules, shared by db, the data API and the app. No data
access here. The list is config.PRODUCTS (Admin > Settings); empty = scoping off, every chat gets all content as before.
Customer-facing names are screen text (name_key) on the Translations page; the ids are never shown when a name exists."""
import re

import config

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


def name_key(product):
    return f"product_name_{product}"


def default_name(product):
    """The English first-run name: "product-a" -> "Product A". Staff replace it on the Translations page."""
    return " ".join(word.capitalize() for word in product.split("-"))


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
