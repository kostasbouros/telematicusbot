"""The support form's checks on what the customer types: a phone number (with or without an international code) and an
email address. Plain functions with no Streamlit, so they can be tested alone. They decide only "does this look like
one"; nothing here calls a phone or mail service."""
import re

_LABEL = r"[^\W_](?:[\w-]{0,61}[^\W_])?"  # a domain label: starts and ends with a letter or digit, at most 63 characters
_EMAIL = re.compile(rf"[\w%+-]+(?:\.[\w%+-]+)*@(?:{_LABEL}\.)+[^\W\d_]{{2,}}")
_BRACKETS = re.compile(r"\((\d[\d ]*)\)")


def valid_email(email):
    """name@domain.tld: no spaces or commas, no empty or doubled dots, a domain that ends in a real-looking suffix."""
    email = email.strip()
    local = email.partition("@")[0]
    return len(email) <= 120 and len(local) <= 64 and bool(_EMAIL.fullmatch(email))


def valid_phone(phone):
    """A phone number, written locally (6912345678, 210 123 4567) or with an international code (+30 691 234 5678 or
    0030 691 234 5678). Digits with spaces, dots, dashes, slashes and (area) brackets between them; a + only at the
    very start; 7 to 15 digits without the country prefix mark (E.164 allows at most 15); not all one digit."""
    phone = phone.strip()
    if not phone or phone.count("+") > 1 or "+" in phone[1:] or re.search(r"[^\d\s.()/+-]", phone):
        return False
    if re.search(r"[.\-/]{2,}", phone) or "(" in _BRACKETS.sub(r"\1", phone) or ")" in _BRACKETS.sub(r"\1", phone):
        return False
    digits = re.sub(r"\D", "", phone)
    if digits.startswith("00") and not phone.startswith("+"):
        digits = digits[2:]  # the 00 prefix is the international call prefix, not part of the number
    return 7 <= len(digits) <= 15 and len(set(digits)) > 1
