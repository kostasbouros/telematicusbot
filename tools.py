"""Tool input checks. Values arrive already PII-redacted, so a token like [PLATE] counts as present."""
import copy
import re

import config
import products
from guardrails import _norm

_VIN = re.compile(r"\[VIN\]|\b[A-HJ-NPR-Z0-9]{17}\b")

MISSING_PHONE = ("Missing contact phone: ask the customer for a phone number. "
                 "/ Λείπει το τηλέφωνο επικοινωνίας: ζητήστε ένα τηλέφωνο.")
MISSING_PLATE = ("Missing vehicle plate: ask the customer for the registration plate (for an install, a VIN is "
                 "enough). / Λείπει η πινακίδα του οχήματος: ζητήστε τον αριθμό κυκλοφορίας.")
# S4: staff read model-written ticket text as untrusted.
AI_MARK = "[AI-generated] "
SCHEMAS = {t["name"]: t["input_schema"] for t in config.TOOLS + [config.PRODUCT_SWITCH_TOOL]}


def active():
    """The tools the model gets: the two request tools, plus suggest_product_switch while product scoping is on, with
    the configured product ids as its allowed values (config.PRODUCT_SWITCH_TOOL stays as shipped)."""
    if not products.enabled():
        return config.TOOLS
    switch = copy.deepcopy(config.PRODUCT_SWITCH_TOOL)
    switch["input_schema"]["properties"]["product"]["enum"] = products.ids()
    return config.TOOLS + [switch]
# C4: a customer's explicit yes, matched on _norm() text at the start of a short message. [CONFIRM] word list.
_YES = re.compile(r"^\W*(?:yes+|yeah+|yep|ok+(?:ay)?|sure|confirm\w*|correct|go ahead|submit|proceed|ναι+|εντα[ξκ]ει|οκ|σωστα|"
                  r"επιβεβαιων\w*|μαλιστα|καταχωρησ\w*|φυσικα|βεβαια|βεβαιω[σς]|ασφαλω[σς]|προχωρα\w*|προχωρη[σς]τε|προχωρησε|αμε|nai+|entaxei|swsta|sosta)(?!\w)")
# A yes that goes on to change something is not a yes to the readback: "ναι αλλά άλλαξε το τηλέφωνο", "yes but ...".
_BUT = re.compile(r"\b(?:αλλα|ομως|ωστοσο|εκτος|οχι|περιμεν\w*|αλλαξ\w*|διορθωσ\w*|but|however|except|no|wait|change)\b")


def validate_args(name, params):
    """S4: an error message for the model, or None. Rejects unknown tools and keys (identity fields such as a
    customer id included), missing or non-string values, values outside an enum, and oversize strings."""
    schema = SCHEMAS.get(name)
    if schema is None:
        return f"Unknown tool: {name}"
    if not isinstance(params, dict):
        return "Arguments must be an object."
    unknown = sorted(set(params) - set(schema["properties"]))
    if unknown:
        return f"Unknown argument(s): {', '.join(unknown)}. Do not send them."
    for key in schema["required"]:
        if not isinstance(params.get(key), str):
            return f"Argument {key} is required and must be text."
    for key, value in params.items():
        allowed = schema["properties"][key].get("enum")
        if allowed and value not in allowed:
            return f"Argument {key} must be one of: {', '.join(allowed)}."
        if len(value) > config.TOOL_MAX_LEN.get(key, 100):
            return f"Argument {key} is too long (at most {config.TOOL_MAX_LEN.get(key, 100)} characters)."
    return None


def validate_request(params):
    """An error message for the model, or None if the request can be filed."""
    if not params.get("contact_phone", "").strip():
        return MISSING_PHONE
    kind = params.get("request_type")
    if kind in config.PLATE_REQUIRED and not params.get("plate", "").strip():
        if not (kind == "install" and _VIN.search(params.get("summary", ""))):
            return MISSING_PLATE
    return None


def is_yes(text):
    """C4: True when the customer's message is an explicit yes (EL, EN, Greeklish). Deterministic, no model."""
    words = _norm(text)
    return len(text) <= 80 and bool(_YES.search(words)) and not _BUT.search(words)
