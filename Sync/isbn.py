"""ISBN / EAN-13 helpers for the Shopify variant barcode field (issue #59).

Pure functions only — no I/O, no Shopify — so the sync and the one-off
backfill (Tools/barcode_backfill) share exactly the same rule.
"""

import re

_SEPARATORS = re.compile(r"[\s\-]")


def _ean13_check_digit(first12):
    """Check digit for the first 12 digits of an EAN-13 (weights 1,3,1,3,...)."""
    total = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(first12))
    return str((10 - total % 10) % 10)


def _isbn10_is_valid(isbn10):
    """True when a 10-character ISBN (9 digits + digit or X) has a valid check digit."""
    if not (isbn10[:9].isdigit() and (isbn10[9].isdigit() or isbn10[9] == "X")):
        return False
    total = sum((10 - i) * int(d) for i, d in enumerate(isbn10[:9]))
    total += 10 if isbn10[9] == "X" else int(isbn10[9])
    return total % 11 == 0


def to_ean13(raw):
    """Return a valid EAN-13 string for `raw`, or None.

    - Spaces and hyphens are ignored.
    - A 13-digit code with a valid check digit is returned as-is (any prefix;
      978/979 are books, others are e.g. stationery or gift barcodes).
    - A valid ISBN-10 (check digit may be X) is converted to 978 + ISBN-13.
    - Anything else (bad check digit, wrong length, internal non-numeric
      codes, blank) returns None. Never returns "".
    """
    if raw is None:
        return None
    code = _SEPARATORS.sub("", str(raw)).upper()

    if len(code) == 13 and code.isdigit():
        return code if _ean13_check_digit(code[:12]) == code[12] else None

    if len(code) == 10 and _isbn10_is_valid(code):
        first12 = "978" + code[:9]
        return first12 + _ean13_check_digit(first12)

    return None
