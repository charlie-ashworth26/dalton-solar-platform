"""
Monthly usage rules.

services/perch/usage_rules.py is pure arithmetic over the `constraints` Perch
publishes on a utility's monthly_usages field. It is the ONLY place in UBS that
knows how far back a market looks, which months count as recent, what day the
current month becomes usable, or what an annualized figure is - so it is the
only place those rules can be got wrong, and it is tested on its own.

EVERY DATE IS INJECTED. `today` is a parameter of every function that needs
one, never read from the clock, because a rule that says "the current month is
usable after day 20" cannot be tested at all if the test has to be run on the
right day. That design is the reason this suite can pin the cutoff from both
sides in the same run.

The constraints used here are the ones the live Minnesota probe returned for
Xcel Energy Minnesota on 2026-11-22: a three-month recent window, twelve
months back, a cutoff on day 20, monthly collection and a 1,000 kWh annual
floor with no ceiling. They are written out as data, once, rather than being
reached for per check.

Run: python test/test_monthly_usage_rules.py
"""
import os
import sys
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import _code_only
from services.perch import usage_rules as ur

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RULES_SRC = open(os.path.join(ROOT, "services", "perch", "usage_rules.py"),
                 encoding="utf-8").read()

# ── the live Xcel Energy MN constraints, verbatim ──
LIVE = {
    "recent_window_months": 3,
    "max_months_back": 12,
    "current_month_cutoff_day": 20,
    "customer_types": [{
        "customer_type": None,
        "usage_collection_type": "monthly",
        "min_annual_usage_kwh": 1000,
        "max_annual_usage_kwh": None,
    }],
}

LIVE_FIELDS = [
    {"field_type": "account_number", "field_name": "Account Number"},
    {"field_type": "secondary_account_identifier",
     "field_name": "Premises Number"},
    {"field_type": "monthly_usages", "field_name": "Monthly Usages",
     "constraints": LIVE},
]

# A NY utility publishes no monthly_usages field at all.
NY_FIELDS = [{"field_type": "account_number", "field_name": "Account Number"}]


def section(t):
    print(f"\n{'='*72}\n{t}\n{'='*72}")


def check(label, cond):
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    if not cond:
        raise AssertionError(label)


def months(*pairs):
    """[(year, month, value), ...] -> the list shape validate() takes."""
    return [{"year": y, "month": m, "usage_value": v} for y, m, v in pairs]


def main():
    # ═══════════════════════════════════════════════════════
    section("1. IS THIS A MARKET THAT COLLECTS MONTHLY USAGE?")
    # ═══════════════════════════════════════════════════════
    # The answer is the PRESENCE of the field, exactly as the account-field
    # rules work elsewhere: absent means not required.
    check("a market publishing the field collects it",
          ur.collects_monthly_usage(LIVE_FIELDS) is True)
    check("a market that publishes no such field does not",
          ur.collects_monthly_usage(NY_FIELDS) is False)
    check("  ...nor does an empty field list", ur.collects_monthly_usage([]) is False)
    check("  ...nor does None", ur.collects_monthly_usage(None) is False)
    check("the field is found by field_type, not position",
          (ur.monthly_usage_field(LIVE_FIELDS) or {}).get("field_name")
          == "Monthly Usages")

    # TWO DIFFERENT QUESTIONS, DELIBERATELY NOT ONE.
    #
    # collects_monthly_usage() asks whether the UTILITY has the field at all,
    # which is what decides whether the usage section exists on the screen.
    # accepts_monthly_usage() asks whether a given CUSTOMER TYPE sends months,
    # which cannot be the gate for the screen: on the merged Customer & Bill
    # step the rep fills the account fields before choosing a program, so the
    # customer type is not known yet when the section has to render.
    #
    # A market that publishes the field but whose only customer type collects
    # annually therefore shows the section and refuses the set at validation,
    # with a sentence saying so - rather than hiding a field Perch published.
    annual = [{"field_type": "monthly_usages", "constraints": {
        "customer_types": [{"customer_type": None,
                            "usage_collection_type": "annual"}]}}]
    check("the utility publishing the field still COLLECTS it",
          ur.collects_monthly_usage(annual) is True)
    check("  ...but that customer type does not ACCEPT months",
          ur.accepts_monthly_usage(
              annual[0]["constraints"], None) is False)

    # ═══════════════════════════════════════════════════════
    section("2. WHICH MONTHS MAY A REP ENTER")
    # ═══════════════════════════════════════════════════════
    # THE CUTOFF, FROM BOTH SIDES OF THE SAME MONTH. The current month is
    # offered only after current_month_cutoff_day; before it, Perch does not
    # accept the month, so offering it would invite a rejection the rep cannot
    # do anything about.
    before = ur.selectable_months(LIVE, today=date(2026, 11, 15))
    after = ur.selectable_months(LIVE, today=date(2026, 11, 25))
    check("before the cutoff the newest month offered is LAST month",
          (before[0]["year"], before[0]["month"]) == (2026, 10))
    check("  ...labelled for a human", before[0]["label"] == "October 2026")
    check("after the cutoff the current month is offered",
          (after[0]["year"], after[0]["month"]) == (2026, 11))
    check("ON the cutoff day itself it is still not offered",
          (lambda m: (m[0]["year"], m[0]["month"]))(
              ur.selectable_months(LIVE, today=date(2026, 11, 20))) == (2026, 10))

    check("max_months_back months are offered", len(after) == 12)
    check("  ...newest first",
          [(m["year"], m["month"]) for m in after[:3]]
          == [(2026, 11), (2026, 10), (2026, 9)])
    check("  ...and the oldest is eleven months behind the newest",
          (after[-1]["year"], after[-1]["month"]) == (2025, 12))

    # THE YEAR BOUNDARY. A window reaching back across January is where
    # month arithmetic done by hand goes wrong.
    jan = ur.selectable_months(LIVE, today=date(2027, 1, 5))
    check("a January window crosses into the previous year correctly",
          [(m["year"], m["month"]) for m in jan[:3]]
          == [(2026, 12), (2026, 11), (2026, 10)])
    check("  ...and reaches back twelve months without a gap",
          (jan[-1]["year"], jan[-1]["month"]) == (2026, 1))

    check("the recent window is the newest recent_window_months",
          [(m["year"], m["month"])
           for m in ur.recent_window(LIVE, today=date(2026, 11, 25))]
          == [(2026, 11), (2026, 10), (2026, 9)])
    check("  ...and it moves with the cutoff like the selectable list does",
          [(m["year"], m["month"])
           for m in ur.recent_window(LIVE, today=date(2026, 11, 15))]
          == [(2026, 10), (2026, 9), (2026, 8)])

    # ═══════════════════════════════════════════════════════
    section("3. THE LIMITS THAT APPLY TO A CUSTOMER TYPE")
    # ═══════════════════════════════════════════════════════
    # Minnesota publishes ONE entry whose customer_type is null, which the spec
    # means as "every customer type". A null entry must therefore answer for a
    # named type as well, or Residential would come back with no limits at all.
    check("the null entry answers for an unnamed customer type",
          (ur.limits_for(LIVE, None) or {}).get("min_annual_usage_kwh") == 1000)
    check("  ...and for a NAMED one, since null means every type",
          (ur.limits_for(LIVE, "Residential") or {}).get("min_annual_usage_kwh")
          == 1000)
    check("monthly usage is accepted for that type",
          ur.accepts_monthly_usage(LIVE, "Residential") is True)

    # A market that names its types is matched on the name.
    named = {"customer_types": [
        {"customer_type": "Residential", "usage_collection_type": "monthly",
         "min_annual_usage_kwh": 500, "max_annual_usage_kwh": 30000},
        {"customer_type": "LMI", "usage_collection_type": "annual"},
    ]}
    check("a named entry is matched by name",
          (ur.limits_for(named, "LMI") or {}).get("usage_collection_type")
          == "annual")
    check("  ...and a type whose collection is not monthly refuses months",
          ur.accepts_monthly_usage(named, "LMI") is False)
    check("  ...while the monthly one accepts them",
          ur.accepts_monthly_usage(named, "Residential") is True)

    # ═══════════════════════════════════════════════════════
    section("4. ANNUALIZED IS PERCH'S OWN DEFINITION")
    # ═══════════════════════════════════════════════════════
    # The mean of the months supplied, times twelve - NOT the sum, and not the
    # sum scaled to twelve months. Three months of 1,000 is 12,000 a year.
    check("the mean times twelve", ur.annualized(months(
        (2026, 9, 1000), (2026, 10, 1000), (2026, 11, 1000))) == 12000)
    check("  ...so an uneven set is averaged, not summed", ur.annualized(months(
        (2026, 10, 500), (2026, 11, 1500))) == 12000)
    check("  ...one month annualizes to twelve times itself",
          ur.annualized(months((2026, 11, 100))) == 1200)
    check("  ...and no months is zero, not an error", ur.annualized([]) == 0)

    # ═══════════════════════════════════════════════════════
    section("5. VALIDATION — every message is written for a rep")
    # ═══════════════════════════════════════════════════════
    TODAY = date(2026, 11, 25)      # past the cutoff, so November is usable

    def problems(*pairs, **kw):
        return ur.validate(months(*pairs), LIVE,
                           kw.get("customer_type"), TODAY)

    check("a sound set has no problems",
          problems((2026, 9, 900), (2026, 10, 900), (2026, 11, 900)) == [])
    check("  ...and one recent month on its own is enough",
          problems((2026, 11, 1000)) == [])

    check("no months at all is refused",
          problems() == ["Enter at least one month of usage."])

    # ── the shape of a row ──
    bad_value = problems((2026, 11, 0))
    check("zero usage is refused", len(bad_value) == 1
          and "whole number of kWh above 0" in bad_value[0])
    check("  ...and the month is NAMED in the message",
          "November 2026" in bad_value[0])
    check("a fractional value is refused",
          any("whole number" in p for p in problems((2026, 11, 912.5))))
    check("a negative value is refused",
          any("whole number" in p for p in problems((2026, 11, -5))))
    check("a month entered twice is refused",
          any("entered twice" in p
              for p in problems((2026, 11, 900), (2026, 11, 900))))
    check("a nonsense month number is refused",
          any("valid month and year" in p for p in problems((2026, 13, 900))))

    # ── the window ──
    future = problems((2026, 12, 900))
    check("a future month is refused", any("is in the future" in p for p in future))
    too_old = problems((2025, 11, 900), (2026, 11, 900))
    check("a month beyond max_months_back is refused",
          any("more than 12 months back" in p for p in too_old))

    # THE CUTOFF, WORDED AS A CUTOFF. Before day 20, the current month is not
    # "in the future" - it exists - so saying so would be wrong and useless.
    early = ur.validate(months((2026, 11, 900)), LIVE, None, date(2026, 11, 15))
    check("before the cutoff the current month is refused",
          any("cannot be used until after day 20" in p for p in early))
    check("  ...and it is NOT called a month in the future",
          not any("future" in p for p in early))
    # The window moved with the cutoff, so the one month the rep entered is
    # also no longer a recent one - and being told which months ARE is the
    # part they can act on.
    check("  ...and the months they CAN use are named",
          any("October 2026" in p and "recent months" in p for p in early))

    # ── the recent window ──
    stale = problems((2026, 6, 900), (2026, 7, 900), (2026, 8, 900))
    check("a set with no recent month is refused",
          any("at least one of these recent months" in p for p in stale))
    check("  ...and the acceptable months are listed by name",
          any("September 2026" in p and "November 2026" in p for p in stale))

    # ── continuity ──
    gap = problems((2026, 4, 900), (2026, 7, 900), (2026, 11, 900))
    check("a gap in the months is refused",
          any("must run without a gap" in p for p in gap))
    check("  ...and the MISSING months are named, not merely counted",
          any("May 2026" in p and "June 2026" in p for p in gap))
    check("  ...a long gap is summarised rather than listing twenty months",
          any("and 1 more" in p or "more." in p
              for p in problems((2026, 1, 900), (2026, 11, 900))))

    # ── the annual floor ──
    low = problems((2026, 11, 50))
    check("a set below the annual floor is refused",
          len(low) == 1 and "below the 1,000 kWh minimum" in low[0])
    check("  ...stating the figure it worked out", "600 kWh a year" in low[0])
    check("a set at the floor is accepted", problems((2026, 11, 84)) == [])

    ceiling = dict(LIVE, customer_types=[dict(LIVE["customer_types"][0],
                                              max_annual_usage_kwh=6000)])
    high = ur.validate(months((2026, 11, 1000)), ceiling, None, TODAY)
    check("a market WITH a ceiling refuses a set above it",
          len(high) == 1 and "above the 6,000 kWh maximum" in high[0])
    check("Minnesota publishes no ceiling, so nothing is capped",
          LIVE["customer_types"][0]["max_annual_usage_kwh"] is None
          and problems((2026, 11, 99999)) == [])

    # ── ONE COMPLAINT PER MISTAKE ──
    # The annual figure is checked LAST and only when the set is otherwise
    # sound. A floor complaint computed from months that are themselves wrong
    # is a second, confusing sentence about the same mistake.
    only_gap = problems((2026, 9, 10), (2026, 11, 10))
    check("a broken set is not ALSO told its annual figure is too low",
          any("gap" in p for p in only_gap)
          and not any("minimum" in p for p in only_gap))

    # ── a type that does not use monthly usage ──
    refused = ur.validate(months((2026, 11, 900)), named, "LMI", TODAY)
    check("a customer type that does not collect monthly usage refuses months",
          len(refused) == 1 and "does not use monthly usage" in refused[0])

    # ═══════════════════════════════════════════════════════
    section("6. NOTHING HERE KNOWS ABOUT A MARKET")
    # ═══════════════════════════════════════════════════════
    # The whole point of this module is that the numbers live in the market's
    # response. A default exists for a constraint the market omits, which is
    # not the same as a value written in for a utility.
    # SEARCHED AS CODE, NOT AS TEXT. Docstrings and comments name Xcel MN
    # because naming the market that drove the module is how a later reader
    # finds out why it exists; what must not happen is a market name reaching
    # a branch, a default or a message. So the module is parsed, its
    # docstrings removed and the rest unparsed - which keeps every ordinary
    # string literal in scope, since a market name in one of those WOULD be
    # the leak this check is for.
    RULES_CODE = _code_only.code_only_py(RULES_SRC)
    for term in ("xcel", "minnesota", "\"mn\"", "'mn'", "dominion", "nyseg"):
        check(f"no '{term}' in usage_rules.py code",
              term not in RULES_CODE.lower())
    check("it reads no clock of its own",
          "date.today()" in RULES_SRC
          and RULES_SRC.count("date.today()") == RULES_SRC.count("today or date.today()"))
    check("  ...and performs no I/O",
          not any(k in RULES_SRC for k in ("requests", "import db", "from db ",
                                           "query(", "execute(", "_client()")))

    # Defaults, for a market that publishes an incomplete constraint block.
    # Permissive on the window, because inventing a tighter rule than the
    # market stated would refuse months Perch would have taken.
    bare = ur.selectable_months({}, today=date(2026, 11, 25))
    check("with no constraints at all, twelve months back is the default",
          len(bare) == 12)
    check("  ...and with no cutoff published the current month is NOT offered",
          (bare[0]["year"], bare[0]["month"]) == (2026, 10))

    print(f"\n{'='*72}\nMONTHLY USAGE RULES - ALL CHECKS PASSED\n{'='*72}")


if __name__ == "__main__":
    main()
