"""Tool input checks. Values arrive already PII-redacted, so a token like [PLATE] counts as present."""
import re

import config

_VIN = re.compile(r"\[VIN\]|\b[A-HJ-NPR-Z0-9]{17}\b")

MISSING_PHONE = ("Missing contact phone: ask the customer for a phone number. "
                 "/ Λείπει το τηλέφωνο επικοινωνίας: ζητήστε ένα τηλέφωνο.")
MISSING_PLATE = ("Missing vehicle plate: ask the customer for the registration plate (for an install, a VIN is "
                 "enough). / Λείπει η πινακίδα του οχήματος: ζητήστε τον αριθμό κυκλοφορίας.")


def validate_request(params):
    """An error message for the model, or None if the request can be filed."""
    if not params.get("contact_phone", "").strip():
        return MISSING_PHONE
    kind = params.get("request_type")
    if kind in config.PLATE_REQUIRED and not params.get("plate", "").strip():
        if not (kind == "install" and _VIN.search(params.get("summary", ""))):
            return MISSING_PLATE
    return None
