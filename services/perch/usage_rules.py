"""
Monthly usage: which months to send, and whether a set of them is acceptable.

Xcel Energy MN is the first utility that collects monthly usage. Perch
publishes the rules rather than documenting them as prose, in the
`constraints` of the `monthly_usages` field of

    GET /markets/utility_account_fields?utility=xcel-energy-mn

and this module is the only place that interprets them. NOTHING HERE IS
HARDCODED: every number comes from the response. The live staging values on
2026-11-22 were a 3-month recent window, 12 months back, a cutoff on day 20,
and a single customer-type entry with a 1000 kWh annual floor and no ceiling -
but reading them from the response means Perch can change them without a
deploy, which is the whole point of the brief.

THE RULES, as the spec states them:

  - Each entry is a `month` (1-12), a `year`, and a `usage_value` in whole
    kWh above 0.
  - At least one of the last `recent_window_months` FULL calendar months must
    be included. The current month counts as one of those only AFTER
    `current_month_cutoff_day`; before that day it is not accepted at all.
  - Any other month up to `max_months_back` back is optional. Older months,
    future months, and the same month twice are rejected.
  - The months must be CONTINUOUS: every month from the oldest one sent
    through the most recent. A gap is a 422 naming the missing months.
  - The annualized usage - the mean of the months sent, times 12, rounded -
    must be at least `min_annual_usage_kwh` and, when `max_annual_usage_kwh`
    is not null, at most that. The limits come from the `customer_types` entry
    matching the account's customer type, falling back to the entry whose
    `customer_type` is null. Months are NOT checked individually, so a low
    month beside a high one is fine.
  - When the applicable entry's `usage_collection_type` is not `monthly`, or
    no entry applies at all, monthly usage is not accepted for that customer.

WHY VALIDATE LOCALLY AT ALL, when Perch validates anyway: so the rep is told
at the point of entry instead of after an enrollment attempt, and so the
message names the actual problem. Perch stays authoritative - this never
accepts something Perch would reject, and a 422 from Perch is still the final
word.

Pure functions, no I/O, no database, no clock of its own: `today` is always
passed in, so every case is testable without mocking time.
"""
from calendar import month_name
from datetime import date

#: The field that carries these rules in utility_account_fields.
FIELD_TYPE = "monthly_usages"

#: What `usage_collection_type` must say for monthly usage to apply.
COLLECTION_MONTHLY = "monthly"


class UsageRulesUnavailable(Exception):
    """This utility publishes no monthly-usage rules, so none can be applied."""


def _as_int(value, default=None):
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def monthly_usage_field(fields):
    """The `monthly_usages` field from a utility_account_fields response.

    Accepts either the whole response dict or its `fields` list. Returns None
    when the utility does not collect monthly usage, which is every utility
    except Xcel MN today - and the reason callers must treat None as "do not
    show the usage UI", never as an error.
    """
    if isinstance(fields, dict):
        fields = fields.get("fields") or []
    for field in fields or []:
        if isinstance(field, dict) and field.get("field_type") == FIELD_TYPE:
            return field
    return None


def collects_monthly_usage(fields):
    """Whether this utility collects monthly usage at all."""
    return monthly_usage_field(fields) is not None


def limits_for(constraints, customer_type):
    """The usage limits that apply to one customer type.

    The entry whose `customer_type` matches, else the entry whose
    `customer_type` is null. Returns None when neither exists, which the spec
    says means monthly usage is not accepted for that customer.
    """
    entries = (constraints or {}).get("customer_types") or []
    wanted = (customer_type or "").strip().lower()
    fallback = None
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        ctype = entry.get("customer_type")
        if ctype is None:
            fallback = entry
        elif wanted and str(ctype).strip().lower() == wanted:
            return entry
    return fallback


def accepts_monthly_usage(constraints, customer_type):
    """Whether this customer may send monthly usage."""
    entry = limits_for(constraints, customer_type)
    if not entry:
        return False
    return (entry.get("usage_collection_type")
            or COLLECTION_MONTHLY) == COLLECTION_MONTHLY


def _month_index(year, month):
    """Months since year 0, so two months can be compared and subtracted."""
    return int(year) * 12 + (int(month) - 1)


def _label(year, month):
    try:
        return f"{month_name[int(month)]} {int(year)}"
    except (IndexError, ValueError, TypeError):
        return f"{month}/{year}"


def selectable_months(constraints, today=None):
    """Every month a rep may enter, newest first.

    This is what the UI builds its rows from, so the shape of the form follows
    the API rather than a number written into a template.

    The current month is included only after `current_month_cutoff_day`;
    before that day Perch does not accept it, so offering it would invite a
    rejection. `max_months_back` full months are offered behind it.
    """
    today = today or date.today()
    max_back = _as_int((constraints or {}).get("max_months_back"), 12)
    cutoff = _as_int((constraints or {}).get("current_month_cutoff_day"), 0)

    newest = _month_index(today.year, today.month)
    if not (cutoff and today.day > cutoff):
        # The current month is not yet countable: start at last full month.
        newest -= 1

    out = []
    for i in range(max_back):
        idx = newest - i
        out.append({"year": idx // 12, "month": (idx % 12) + 1,
                    "label": _label(idx // 12, (idx % 12) + 1)})
    return out


def recent_window(constraints, today=None):
    """The months, newest first, at least one of which must be included."""
    today = today or date.today()
    window = _as_int((constraints or {}).get("recent_window_months"), 3)
    cutoff = _as_int((constraints or {}).get("current_month_cutoff_day"), 0)

    newest = _month_index(today.year, today.month)
    if not (cutoff and today.day > cutoff):
        newest -= 1
    return [{"year": (newest - i) // 12, "month": ((newest - i) % 12) + 1}
            for i in range(window)]


def annualized(months):
    """Mean of the usage values times 12, rounded - Perch's own definition."""
    values = [float(m["usage_value"]) for m in months if m.get("usage_value") is not None]
    if not values:
        return 0
    return round(sum(values) / len(values) * 12)


def validate(months, constraints, customer_type=None, today=None):
    """Check a set of months. Returns a list of rep-facing problems.

    An empty list means the set is acceptable. Every message names what to do
    about it, because each one is shown to a rep mid-enrollment.

    `months` is a list of {"month", "year", "usage_value"}.
    """
    today = today or date.today()
    problems = []

    if not accepts_monthly_usage(constraints, customer_type):
        return ["This customer type does not use monthly usage, so these "
                "months cannot be sent."]

    if not months:
        return ["Enter at least one month of usage."]

    # ── each entry on its own ──
    seen = {}
    parsed = []
    for raw in months:
        month = _as_int(raw.get("month"))
        year = _as_int(raw.get("year"))
        value = raw.get("usage_value")
        if month is None or not 1 <= month <= 12 or year is None:
            problems.append("Every row needs a valid month and year.")
            continue
        ivalue = _as_int(value)
        if ivalue is None or ivalue <= 0 or float(value) != ivalue:
            problems.append(
                f"{_label(year, month)}: usage must be a whole number of kWh "
                f"above 0.")
            continue
        idx = _month_index(year, month)
        if idx in seen:
            problems.append(f"{_label(year, month)} is entered twice.")
            continue
        seen[idx] = ivalue
        parsed.append({"month": month, "year": year, "usage_value": ivalue,
                       "_idx": idx})

    if not parsed:
        return problems or ["Enter at least one month of usage."]

    # ── the window the months must sit in ──
    max_back = _as_int((constraints or {}).get("max_months_back"), 12)
    cutoff = _as_int((constraints or {}).get("current_month_cutoff_day"), 0)
    newest_allowed = _month_index(today.year, today.month)
    if not (cutoff and today.day > cutoff):
        newest_allowed -= 1
    oldest_allowed = newest_allowed - (max_back - 1)

    for m in parsed:
        if m["_idx"] > newest_allowed:
            current = _month_index(today.year, today.month)
            if m["_idx"] == current and cutoff:
                problems.append(
                    f"{_label(m['year'], m['month'])} cannot be used until "
                    f"after day {cutoff} of the month.")
            else:
                problems.append(
                    f"{_label(m['year'], m['month'])} is in the future.")
        elif m["_idx"] < oldest_allowed:
            problems.append(
                f"{_label(m['year'], m['month'])} is more than {max_back} "
                f"months back.")

    # ── at least one month from the recent window ──
    window = [_month_index(w["year"], w["month"])
              for w in recent_window(constraints, today)]
    if window and not any(m["_idx"] in window for m in parsed):
        names = ", ".join(_label(w["year"], w["month"])
                          for w in recent_window(constraints, today))
        problems.append(f"Include at least one of these recent months: {names}.")

    # ── continuity ──
    indices = sorted(m["_idx"] for m in parsed)
    missing = [i for i in range(indices[0], indices[-1] + 1)
               if i not in set(indices)]
    if missing:
        names = ", ".join(_label(i // 12, (i % 12) + 1) for i in missing[:6])
        more = "" if len(missing) <= 6 else f" and {len(missing) - 6} more"
        problems.append(
            f"The months must run without a gap. Add: {names}{more}.")

    # ── the annual limits ──
    # Checked last, and only when the set is otherwise sound: an annualized
    # figure computed from months that are themselves wrong would be a second,
    # confusing complaint about the same mistake.
    if not problems:
        entry = limits_for(constraints, customer_type) or {}
        total = annualized(parsed)
        low = _as_int(entry.get("min_annual_usage_kwh"))
        high = _as_int(entry.get("max_annual_usage_kwh"))
        if low is not None and total < low:
            problems.append(
                f"These months work out to about {total:,} kWh a year, below "
                f"the {low:,} kWh minimum for this program.")
        elif high is not None and total > high:
            problems.append(
                f"These months work out to about {total:,} kWh a year, above "
                f"the {high:,} kWh maximum for this program.")

    return problems
