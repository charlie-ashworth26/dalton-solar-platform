"""
The Capacity Report model: everything the admin screen shows, built from
stored refreshes only. Building it sends no request to Perch.

READING RULES, each enforced here and asserted by the tests

  * Buckets are shown one by one, as Perch returned them. A bucket is an
    unnamed pool of capacity (customer type + savings + optional county list),
    never a named project.
  * Program totals are by PERCH CAPACITY TYPE and include UTILITY-WIDE buckets
    only. A county-restricted bucket may overlap other county buckets and the
    utility-wide one, so it is listed under county opportunities and never
    added to a total.
  * One bucket is counted once, however many UBS programs it can serve.
  * All capacity is MARKET capacity as Perch reports it, not an allocation to
    Dalton, and no figure is a guarantee that a customer can be enrolled.
  * A utility whose latest read failed keeps its previous successful figures,
    marked stale, with the failure shown. A temporary failure never reads as
    zero. Only a confirmed answer (ok, or a 503 carrying Perch's JSON body)
    replaces figures.
  * kWh and enrollment figures exist only where a kWh-per-kW factor is set,
    and say whether that factor is Perch-confirmed or an unverified
    assumption.
"""
from services.perch import adapter, utilities

from . import calc, classify, settings, store

MARKET_DISCLAIMER = ("Market capacity as reported by Perch for each utility. It is "
                     "not an allocation to Dalton and does not guarantee enrollments.")
TOTALS_NOTE = ("Totals include utility-wide buckets only. County-restricted buckets are "
               "listed separately and excluded, because they can overlap.")
COMBINED_NOTE = ("Adds the capacity types together, which assumes Perch's capacity types "
                 "are separate pools. Perch has not confirmed this.")

STATUS_OPEN = "open"
STATUS_NO_CAPACITY = "no_capacity"
STATUS_STALE = "stale"               # latest read failed; showing previous answer
STATUS_UNCONFIRMED = "unconfirmed"   # 503 without Perch's body; previous answer kept
STATUS_UNAVAILABLE = "unavailable"   # never answered successfully
STATUS_NEEDS_SAMPLE_ZIP = "needs_sample_zip"

OUTCOME_TEXT = {
    classify.NO_CAPACITY_UNCONFIRMED: "Perch answered 503 without its usual body; not confirmed as no capacity.",
    classify.PERCH_UNAVAILABLE: "Perch was unavailable.",
    classify.TRANSPORT_ERROR: "The request could not reach Perch.",
    classify.AUTH_FAILED: "Perch rejected the credentials.",
    classify.MALFORMED: "Perch's answer could not be read.",
    classify.NOT_IN_TERRITORY: "The sample ZIP codes are not in this utility's territory.",
    classify.REJECTED: "Perch rejected the request.",
    classify.NEEDS_SAMPLE_ZIP: "No sample ZIP code is set for this utility.",
    classify.NOT_ATTEMPTED: "Not read in the last refresh.",
}


# Admin labels keep Perch's capacity types apart. (The rep-facing labels in
# adapter deliberately call Mass Market "Residential"; an admin report that
# totals by type must not show two rows with the same name.)
TYPE_LABELS = {
    "residential": "Residential",
    "mass_market": "Mass Market",
    "lmi": "LMI",
    "lmi_ira": "LMI (IRA)",
    "commercial_and_industrial": "Commercial & Industrial",
}


def type_label(perch_type):
    return TYPE_LABELS.get(perch_type) or adapter.capacity_type_label(perch_type)


# ───────────────────────────── helpers ────────────────────────────────────
def _programs_for(perch_type, state):
    """UBS programs a bucket of this type can serve in this market.

    Uses the v2 entry-shape rule (Capacity Report data is always v2 entries):
    a program reads its v2_capacity_types where it has them, else its
    capacity_types. Market rules come from offerable_customer_types()."""
    out = []
    for program in adapter.offerable_customer_types(state):
        rule = adapter.PROGRAM_RULES[program]
        types = rule.get("v2_capacity_types") or rule["capacity_types"]
        if perch_type in types:
            out.append({"program": program, "label": rule["label"]})
    return out


def _bucket_view(b, state, assumptions):
    is_open = bool(b["capacity_available"]) and (b["available_kw"] or 0) > 0
    est = calc.estimate_bucket({**b, "state": state}, assumptions)
    counties = b["county_restriction"]
    return {
        "bucket_key": b["bucket_key"],
        "perch_type": b["perch_customer_type"],
        "type_label": type_label(b["perch_customer_type"]),
        "open": is_open,
        "available_kw": round(b["available_kw"] or 0.0, 2),
        "savings_percents": b["savings_percents"],
        "area": "counties" if counties else "utility_wide",
        "counties": counties or [],
        "eligible_programs": _programs_for(b["perch_customer_type"], state),
        "estimate": est,
    }


def _changes(current, previous):
    """Bucket-level change between two capacity answers, matched by bucket_key."""
    if previous is None:
        return {"compared_to_sweep_id": None, "buckets": [], "utility_wide_kw_delta": None}
    prev = {b["bucket_key"]: b for b in previous}
    cur = {b["bucket_key"]: b for b in current}
    rows = []
    wide_delta = 0.0
    for key in list(cur) + [k for k in prev if k not in cur]:
        c, p = cur.get(key), prev.get(key)
        c_kw = (c["available_kw"] if c and c["open"] else 0.0)
        p_kw = (p["available_kw"] if p and p["open"] else 0.0)
        if c and not p:
            kind = "new"
        elif p and not c:
            kind = "gone"
        elif c["open"] and not p["open"]:
            kind = "opened"
        elif p["open"] and not c["open"]:
            kind = "closed"
        elif abs(c_kw - p_kw) >= 0.005:
            kind = "changed"
        else:
            continue
        ref = c or p
        if ref["area"] == "utility_wide":
            wide_delta += c_kw - p_kw
        rows.append({"bucket_key": key, "kind": kind, "type_label": ref["type_label"],
                     "area": ref["area"], "counties": ref["counties"],
                     "previous_kw": round(p_kw, 2), "current_kw": round(c_kw, 2),
                     "delta_kw": round(c_kw - p_kw, 2)})
    return {"buckets": rows, "utility_wide_kw_delta": round(wide_delta, 2)}


def _answer_buckets(answer, assumptions):
    if not answer:
        return []
    return [_bucket_view(b, answer["state"], assumptions)
            for b in store.buckets_for_snapshot(answer["id"])]


def _sweep_brief(sw):
    if not sw:
        return None
    keys = ("id", "status", "data_origin", "started_at", "finished_at", "heartbeat_at",
            "requests_attempted", "requests_sent", "requests_retried", "utilities_total",
            "utilities_ok", "utilities_no_capacity", "utilities_failed", "error_code",
            "error_summary")
    return {k: sw.get(k) for k in keys}


# ───────────────────────────── the report ─────────────────────────────────
def build_report():
    rows = store.get_assumptions()
    assumptions = calc.Assumptions(rows)
    latest = store.latest_answer_per_utility()
    samples = store.sample_zips()
    sweep_times = {}

    def finished_at(sweep_id):
        if sweep_id not in sweep_times:
            sw = store.get_sweep(sweep_id)
            sweep_times[sweep_id] = sw["finished_at"] if sw else None
        return sweep_times[sweep_id]

    utilities_out = []
    slugs = set(latest) | set(samples)
    for slug in slugs:
        item = latest.get(slug, {"answer": None, "latest_attempt": None, "stale": False})
        answer, attempt = item["answer"], item["latest_attempt"]
        state = ((answer or attempt or {}).get("state")
                 or samples.get(slug, {}).get("state"))
        buckets = _answer_buckets(answer, assumptions)

        previous_answers = store.answers_for_utility(slug, limit=2)
        prev_buckets = (_answer_buckets(previous_answers[1], assumptions)
                        if len(previous_answers) > 1 else None)
        changes = _changes(buckets, prev_buckets)
        changes["compared_to_sweep_id"] = (previous_answers[1]["sweep_id"]
                                           if len(previous_answers) > 1 else None)

        latest_outcome = attempt["outcome"] if attempt else None
        if answer is None and latest_outcome == classify.NO_CAPACITY_UNCONFIRMED:
            status = STATUS_UNCONFIRMED
        elif answer is None:
            status = (STATUS_NEEDS_SAMPLE_ZIP if latest_outcome == classify.NEEDS_SAMPLE_ZIP
                      or slug not in samples else STATUS_UNAVAILABLE)
        elif item["stale"]:
            status = (STATUS_UNCONFIRMED if latest_outcome == classify.NO_CAPACITY_UNCONFIRMED
                      else STATUS_STALE)
        elif any(b["open"] for b in buckets):
            status = STATUS_OPEN
        else:
            status = STATUS_NO_CAPACITY

        wide = [b for b in buckets if b["area"] == "utility_wide" and b["open"]]
        county = [b for b in buckets if b["area"] == "counties" and b["open"]]
        wide_total = calc.total([b["estimate"] for b in wide])
        savings = sorted({p for b in wide + county for p in b["savings_percents"]
                          if isinstance(p, (int, float))})
        eligible = []
        for b in wide + county:
            for p in b["eligible_programs"]:
                if p["label"] not in eligible:
                    eligible.append(p["label"])
        utilities_out.append({
            "utility_slug": slug,
            "utility_name": utilities.display_name_for_slug(slug),
            "state": state,
            "status": status,
            "answer_sweep_id": answer["sweep_id"] if answer else None,
            "answer_as_of": finished_at(answer["sweep_id"]) if answer else None,
            "latest_outcome": latest_outcome,
            "latest_outcome_text": OUTCOME_TEXT.get(latest_outcome),
            "latest_attempt_as_of": finished_at(attempt["sweep_id"]) if attempt else None,
            "buckets": buckets,
            "utility_wide": wide_total,
            "county_buckets_open": len(county),
            "savings_percents": savings,
            "eligible_programs": eligible,
            "changes": changes,
        })

    # Totals by Perch type over utility-wide, open buckets only.
    by_type = {}
    for u in utilities_out:
        for b in u["buckets"]:
            if b["area"] != "utility_wide" or not b["open"]:
                continue
            t = by_type.setdefault(b["perch_type"], {
                "perch_type": b["perch_type"], "type_label": b["type_label"],
                "estimates": [], "utilities": set(), "programs": []})
            t["estimates"].append(b["estimate"])
            t["utilities"].add(u["utility_slug"])
            for p in b["eligible_programs"]:
                if p["label"] not in t["programs"]:
                    t["programs"].append(p["label"])
    type_order = ["residential", "mass_market", "lmi", "lmi_ira", "commercial_and_industrial"]
    totals = []
    for key in sorted(by_type, key=lambda k: (type_order.index(k) if k in type_order else 99, k)):
        t = by_type[key]
        totals.append({"perch_type": key, "type_label": t["type_label"],
                       "programs": t["programs"], "utilities_open": len(t["utilities"]),
                       **calc.total(t["estimates"])})
    all_estimates = [e for t in by_type.values() for e in t["estimates"]]
    combined = {**calc.total(all_estimates), "note": COMBINED_NOTE}

    # County opportunities: open county buckets, each on its own line.
    county_ops = []
    for u in utilities_out:
        for b in u["buckets"]:
            if b["area"] == "counties" and b["open"]:
                county_ops.append({"utility_slug": u["utility_slug"],
                                   "utility_name": u["utility_name"], "state": u["state"],
                                   "stale": u["status"] in (STATUS_STALE, STATUS_UNCONFIRMED),
                                   **b})
    county_ops.sort(key=lambda c: (c["state"] or "", c["utility_name"], -c["available_kw"]))

    # Priority: by estimated enrollments when every open utility has a factor,
    # otherwise by utility-wide kW. One ranking basis for the whole list.
    open_utils = [u for u in utilities_out if u["utility_wide"]["available_kw"] > 0]
    rank_by_enrollments = bool(open_utils) and all(
        u["utility_wide"]["enrollments"] is not None for u in open_utils)
    ranked = sorted(open_utils, key=lambda u: (
        -(u["utility_wide"]["enrollments"] if rank_by_enrollments else u["utility_wide"]["available_kw"]),
        u["utility_name"]))
    priority = [{"rank": i + 1, "utility_slug": u["utility_slug"],
                 "utility_name": u["utility_name"], "state": u["state"],
                 "status": u["status"], "available_kw": u["utility_wide"]["available_kw"],
                 "enrollments": u["utility_wide"]["enrollments"],
                 "basis": u["utility_wide"]["basis"],
                 "savings_percents": u["savings_percents"],
                 "eligible_programs": u["eligible_programs"]}
                for i, u in enumerate(ranked)]

    status_order = [STATUS_OPEN, STATUS_STALE, STATUS_UNCONFIRMED, STATUS_NO_CAPACITY,
                    STATUS_UNAVAILABLE, STATUS_NEEDS_SAMPLE_ZIP]
    utilities_out.sort(key=lambda u: (u["state"] or "", status_order.index(u["status"]),
                                      u["utility_name"]))
    markets = {}
    for u in utilities_out:
        m = markets.setdefault(u["state"], {"state": u["state"], "utilities": 0, "open": 0,
                                            "available_kw": 0.0, "enrollments": 0,
                                            "has_enrollments": False})
        m["utilities"] += 1
        if u["utility_wide"]["available_kw"] > 0 or u["county_buckets_open"]:
            m["open"] += 1
        m["available_kw"] = round(m["available_kw"] + u["utility_wide"]["available_kw"], 2)
        if u["utility_wide"]["enrollments"] is not None:
            m["enrollments"] += u["utility_wide"]["enrollments"]
            m["has_enrollments"] = True
    for m in markets.values():
        if not m.pop("has_enrollments"):
            m["enrollments"] = None

    changed = [u for u in utilities_out if u["changes"]["buckets"]]
    last = store.latest_finished_sweep()
    running = store.running_sweep()
    return {
        "disclaimer": MARKET_DISCLAIMER,
        "totals_note": TOTALS_NOTE,
        "capacity_basis": calc.CAPACITY_BASIS,
        "last_refresh": _sweep_brief(last),
        "running_refresh": _sweep_brief(running),
        "cooldown_seconds": settings.cooldown_seconds(),
        "assumptions": assumptions_view(rows, assumptions),
        "markets": sorted(markets.values(), key=lambda m: m["state"] or ""),
        "totals": totals,
        "combined_total": combined,
        "priority": priority,
        "priority_basis": "enrollments" if rank_by_enrollments else "available_kw",
        "county_opportunities": county_ops,
        "utilities": utilities_out,
        "changes_summary": {
            "utilities_changed": len(changed),
            "utility_wide_kw_delta": round(sum(
                u["changes"]["utility_wide_kw_delta"] or 0.0 for u in utilities_out), 2),
            "has_previous": any(u["changes"]["compared_to_sweep_id"] for u in utilities_out),
        },
        "has_data": any(u["answer_sweep_id"] for u in utilities_out),
    }


def assumptions_view(rows=None, assumptions=None):
    rows = rows if rows is not None else store.get_assumptions()
    assumptions = assumptions or calc.Assumptions(rows)
    household, _ = assumptions.household()
    factor, status, _ = assumptions.factor()
    return {
        "mode": assumptions.mode(),       # none | illustrative | confirmed
        "household_kwh": household,
        "household_note": "Dalton planning assumption for annual household consumption.",
        "global_kwh_per_kw": factor,
        "global_factor_status": status,
        "rows": rows,
    }
