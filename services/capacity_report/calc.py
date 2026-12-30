"""
kW -> estimated annual kWh -> estimated remaining enrollments.

    annual_kwh   = available_kw x kwh_per_kw
    enrollments  = floor(annual_kwh / household_kwh)   (rounded DOWN, per bucket)

WHAT EACH FIGURE CLAIMS
    Perch reports capacity in kW only. Turning it into kWh needs a generation
    factor (kWh per kW per year) that Perch has not yet confirmed, and turning
    kWh into customers needs a household consumption assumption (Dalton's,
    7,000 kWh/yr by default). So every estimate carries a BASIS:

      confirmed     every factor used is marked Perch-confirmed
      illustrative  at least one factor is an unverified planning assumption
      unavailable   no factor applies, so no kWh or enrollment figure exists

    An 'illustrative' figure must always be presented as an estimate from
    unverified assumptions. An 'unavailable' figure is None - never zero, never
    a default. Household consumption is always a Dalton assumption and is
    reported alongside, whatever the basis.

    Every figure is MARKET capacity as Perch reports it: not an allocation to
    Dalton, not a guarantee that a customer can be enrolled.

WHICH FACTOR APPLIES
    Most specific first: bucket > utility > state > global. Household
    consumption resolves the same way. Rows that leave a value empty fall
    through to the next scope.

TOTALS NEVER DOUBLE-COUNT
    A total adds buckets, never programs: one bucket's kW, kWh and enrollments
    are counted once however many UBS programs can use it (Mass Market capacity
    serves Residential and Mass Market). Totals take only the buckets the
    caller passes - the report passes utility-wide buckets only, so county-
    restricted buckets, which may overlap, are never added in. Enrollment
    totals are the sum of per-bucket estimates, each rounded down.
"""
import math

ASSUMPTION_ORDER = ("bucket", "utility", "state", "global")
BASIS_CONFIRMED = "confirmed"
BASIS_ILLUSTRATIVE = "illustrative"
BASIS_UNAVAILABLE = "unavailable"
CAPACITY_BASIS = "market_reported"   # never a Dalton allocation unless Perch says so


class Assumptions:
    """Resolves household consumption and kWh-per-kW for a bucket."""

    def __init__(self, rows):
        self._rows = {}
        for r in rows or []:
            self._rows[(r["scope"], r["scope_key"])] = r

    def _resolve(self, field, bucket_key, utility_slug, state):
        keys = {"bucket": bucket_key, "utility": utility_slug, "state": state, "global": "*"}
        for scope in ASSUMPTION_ORDER:
            row = self._rows.get((scope, keys[scope]))
            if row and row.get(field) is not None:
                return row, scope
        return None, None

    def household(self, bucket_key=None, utility_slug=None, state=None):
        row, scope = self._resolve("household_kwh", bucket_key, utility_slug, state)
        return (float(row["household_kwh"]), scope) if row else (None, None)

    def factor(self, bucket_key=None, utility_slug=None, state=None):
        row, scope = self._resolve("kwh_per_kw", bucket_key, utility_slug, state)
        if not row:
            return None, None, None
        return float(row["kwh_per_kw"]), row["status"], scope

    def mode(self):
        """Overall: 'confirmed' if every factor present is Perch-confirmed,
        'illustrative' if any is unverified, 'none' if there are none."""
        statuses = {r["status"] for r in self._rows.values() if r.get("kwh_per_kw") is not None}
        if not statuses:
            return "none"
        return BASIS_CONFIRMED if statuses == {"perch_confirmed"} else BASIS_ILLUSTRATIVE


def estimate_bucket(bucket, assumptions):
    """Estimate for one bucket. `bucket` needs available_kw, capacity_available,
    bucket_key, utility_slug, state."""
    kw = bucket.get("available_kw")
    is_open = bool(bucket.get("capacity_available")) and isinstance(kw, (int, float)) and kw > 0
    household, household_scope = assumptions.household(
        bucket.get("bucket_key"), bucket.get("utility_slug"), bucket.get("state"))
    factor, status, factor_scope = assumptions.factor(
        bucket.get("bucket_key"), bucket.get("utility_slug"), bucket.get("state"))
    out = {
        "available_kw": float(kw) if isinstance(kw, (int, float)) else None,
        "household_kwh": household, "household_scope": household_scope,
        "kwh_per_kw": factor, "factor_status": status, "factor_scope": factor_scope,
        "annual_kwh": None, "enrollments": None,
        "basis": BASIS_UNAVAILABLE, "capacity_basis": CAPACITY_BASIS,
    }
    if not is_open:
        # A closed bucket has no capacity to convert: zero is a fact here.
        out["available_kw"] = 0.0 if out["available_kw"] is None else out["available_kw"]
        if factor is not None:
            out.update(annual_kwh=0.0, enrollments=0,
                       basis=BASIS_CONFIRMED if status == "perch_confirmed"
                       else BASIS_ILLUSTRATIVE)
        return out
    if factor is None:
        return out
    annual = float(kw) * factor
    out["annual_kwh"] = round(annual, 2)
    if household:
        out["enrollments"] = int(math.floor(annual / household + 1e-9))
    out["basis"] = BASIS_CONFIRMED if status == "perch_confirmed" else BASIS_ILLUSTRATIVE
    return out


def total(estimates):
    """Add per-bucket estimates. kW always adds. kWh and enrollments add over
    the buckets that have them; 'complete' says whether every OPEN bucket had
    one. The basis is the weakest of the parts."""
    kw = 0.0
    kwh = 0.0
    enrollments = 0
    have = missing = have_enrollments = 0
    bases = set()
    for e in estimates:
        if e.get("available_kw"):
            kw += e["available_kw"]
        if e.get("available_kw") and e["basis"] == BASIS_UNAVAILABLE:
            missing += 1
            continue
        if e["annual_kwh"] is not None:
            kwh += e["annual_kwh"]
            have += 1
            bases.add(e["basis"])
        if e["enrollments"] is not None:
            enrollments += e["enrollments"]
            have_enrollments += 1
    if have == 0:
        basis = BASIS_UNAVAILABLE
    elif BASIS_ILLUSTRATIVE in bases:
        basis = BASIS_ILLUSTRATIVE
    else:
        basis = BASIS_CONFIRMED
    return {
        "available_kw": round(kw, 2),
        "annual_kwh": round(kwh, 2) if have else None,
        "enrollments": enrollments if have_enrollments else None,
        "basis": basis,
        "complete": missing == 0,
        "buckets_without_factor": missing,
        "capacity_basis": CAPACITY_BASIS,
    }
