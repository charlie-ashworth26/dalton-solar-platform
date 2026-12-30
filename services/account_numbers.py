"""
Utility account number normalization, per utility.

XCEL ENERGY MN ONLY. Xcel prints account numbers with dashes
("51-0099887766-5"). Perch accepts the account as "51" followed by 8 to 11
digits, with at most one dash after the 51 (^51-?[0-9]{8,11}$, confirmed
against staging), so the printed form with its second dash is rejected - and
a rep who "fixes" it by deleting the trailing "-9" produces a 12-digit value
that passes the format check but is the wrong account.

UBS therefore stores and sends Xcel accounts as digits only: every dash and
formatting space is removed, nothing else. Leading zeros are kept (the value
stays a string), nothing is padded, nothing is cut, and a value containing
anything other than digits, dashes and spaces is returned unchanged so that
validation - not this function - reports it.

Every other utility is returned exactly as given: their formats differ (NJ and
MD publish grouped forms with spaces or hyphens as valid), and this change is
deliberately scoped to Xcel.
"""
import re

#: Utilities whose account numbers are normalized to digits only.
DIGITS_ONLY = frozenset({"xcel-energy-mn"})

_FORMATTING = re.compile(r"[\s\-\u2010\u2011\u2012\u2013\u2014\u2212]")


def normalize_account_number(utility_slug, value):
    """Digits-only Xcel account number; any other utility's value unchanged."""
    if value is None or (utility_slug or "").strip().lower() not in DIGITS_ONLY:
        return value
    raw = str(value)
    stripped = _FORMATTING.sub("", raw)
    if stripped and stripped.isdigit():
        return stripped
    return raw.strip()
