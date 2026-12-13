"""Redact personal data before report text leaves the application."""

import re

_PATTERNS = [
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    # Aadhaar-style 12-digit identifiers (optionally grouped 4-4-4).
    ("ID_NUMBER", re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b")),
    # Indian and international phone numbers.
    ("PHONE", re.compile(r"(?:\+?\d{1,3}[\s-]?)?(?:\(?\d{2,5}\)?[\s-]?)?\d{3,5}[\s-]?\d{4,5}\b")),
    ("VEHICLE_REG", re.compile(r"\b[A-Z]{2}[\s-]?\d{1,2}[\s-]?[A-Z]{1,3}[\s-]?\d{3,4}\b")),
]


def redact(text):
    """Return (redacted_text, list_of_redacted_types)."""
    found = []
    for label, pattern in _PATTERNS:
        text, count = pattern.subn(f"[{label}]", text)
        if count:
            found.append(label)
    return text, found
