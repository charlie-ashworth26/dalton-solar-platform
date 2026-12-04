"""
Minnesota enrollment-flow support (Xcel Energy Minnesota).

Covers the Minnesota behaviour needed before a first real staging enrollment:
the market-driven account format our local length model cannot express, the
secondary identifier under the name Xcel gives it, monthly usage, the two
self-attestation source types Minnesota requires, its own proof-document list,
and the capacity rule that an LMI card appears only when LMI capacity is
actually returned.

NEW YORK AND VIRGINIA ARE ASSERTED IN THE SAME RUN, deliberately. Almost every
change Minnesota needed was to a shared decision - which utilities a dropdown
offers, which proof documents are accepted, whose rule validates the second
identifier - so the protection against breaking the live market is a check
sitting next to the Minnesota one, not in a different file.

Does NOT perform a real Perch call. Perch is stubbed at the CLIENT boundary,
so the adapter builds its payload for real and the exact dict that would be
serialised is asserted - the only way to prove a key is ABSENT rather than
merely None.

EVERY MINNESOTA VALUE HERE WAS READ FROM PERCH STAGING on 2026-11-22 by
probe_mn_market_rules.py. Where the OpenAPI examples disagreed with staging -
the account number above all - staging is what is pinned, and the disagreement
is recorded where it matters.

Run: python test/test_minnesota_enrollment.py
"""
import os
import sys
from contextlib import contextmanager

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import _code_only
import _ubs_test_db  # noqa: F401  - throwaway database; see test/_ubs_test_db.py
os.environ.setdefault("PERCH_API_MODE", "mock")

from app import app
from db import init_db, query_one
import seed
from services import zip_state
from services.perch import (adapter, markets, usage_rules, utilities,
                            workflow, client as perch_client)
from services.perch.mock_client import PerchMockClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JS = open(os.path.join(ROOT, "static", "js", "app.js"), encoding="utf-8").read()
HTML = open(os.path.join(ROOT, "templates", "index.html"), encoding="utf-8").read()
WORKFLOW_SRC = open(os.path.join(ROOT, "services", "perch", "workflow.py"),
                    encoding="utf-8").read()

BASE = "https://staging.api.perchenergy.com/affiliate_partners/v1/enrollments"

# ── CONFIRMED staging values (2026-11-22) ──
MN_SLUG = "xcel-energy-mn"
MN_ZIP = "55401"                 # Minneapolis - the mock's "554" fixture
MN_ZIP_WITH_LMI = "55102"        # the "551" fixture: Residential AND LMI
MN_ACCT_HYPHEN = "51-12345678"   # the form printed on the bill
MN_ACCT_PLAIN = "5112345678"
MN_PREMISES = "123456789"        # nine digits
MN_COUNTY = "Hennepin County"

# The eight proof documents Minnesota accepts, exactly as staging listed them.
MN_PROOF_DOCS = {
    "proof_doc_medicaid",
    "proof_doc_medicare_d_snp",
    "proof_doc_minnesota_care",
    "proof_doc_minnesota_family_investment_program",
    "proof_doc_section_8",
    "proof_doc_snap",
    "proof_doc_ssi",
    "proof_doc_liheap",
}
# In the NY list and NOT in Minnesota's - the reason a hardcoded list fails.
NY_ONLY_PROOF_DOCS = {"proof_doc_lifeline_usac",
                      "proof_doc_free_reduced_school_lunch_letter"}

MN_SELF_ATTESTATION_SOURCES = ["self_attestation_qualifying_income",
                               "self_attestation_assistance_programs"]

SENT = []
_real_call_with_refresh = adapter._call_with_refresh


def section(t):
    print(f"\n{'='*72}\n{t}\n{'='*72}")


def check(label, cond):
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    if not cond:
        raise AssertionError(label)


class CapturingClient:
    """Captures the EXACT dict the adapter hands to the client."""

    def submit_self_attestation(self, token, entry):
        SENT.append({"op": "generate", "entry": entry})
        return {"next_step_url": BASE + "/lmi/self_attestation/accept",
                "document_available": True,
                "raw": {"self_attestation": {
                    "url": "https://s3/presigned?X-Amz-Expires=3600"}}}

    def accept_self_attestation(self, token, metadata):
        SENT.append({"op": "accept", "metadata": metadata})
        return {"next_step_url": BASE + "/contracts", "message": "ok"}


def stub_client_boundary():
    def fake(eid, uid, op, path, method, meta, fn, files=None):
        return fn(CapturingClient(), "stub-token"), False, 1
    adapter._call_with_refresh = fake


@contextmanager
def env(**values):
    """Run a block with environment variables set, then restore them.

    SCOPED AND RESTORED, both. PERCH_API_VERSION and UBS_MARKETS are read by
    the whole process, and a suite that sets either one and leaves it set
    changes the behaviour of every suite that runs after it in the same pytest
    session - which has happened here before and turned one real failure into
    a dozen unrelated ones.
    """
    saved = {k: os.environ.get(k) for k in values}
    try:
        for k, v in values.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def main():
    """Wrapped so the adapter stub is ALWAYS removed, and so UBS_MARKETS is
    restored - this suite switches Minnesota on, and a later suite in the same
    pytest run must not inherit that."""
    before = os.environ.get("UBS_MARKETS")
    try:
        _main()
    finally:
        adapter._call_with_refresh = _real_call_with_refresh
        markets.set_client_factory(None)
        markets.invalidate()
        if before is None:
            os.environ.pop("UBS_MARKETS", None)
        else:
            os.environ["UBS_MARKETS"] = before


def _main():
    init_db(reset=True)
    seed.seed()
    markets.set_client_factory(PerchMockClient)
    markets.invalidate()
    c = app.test_client()
    rep = {"Authorization": "Bearer " + c.post(
        "/api/auth/signin", json={"email": "charlie@daltonsolar.com",
                                  "password": "RepPass1!"}).get_json()["token"]}

    # ═══════════════════════════════════════════════════════════════════
    section("1. THE UTILITY EXISTS, AND ONLY WHERE MINNESOTA IS SWITCHED ON")
    # ═══════════════════════════════════════════════════════════════════
    # Migration 017 put a second market's utility into perch_utilities, which
    # had held New York rows only - market_routes.py still calls it "New York's
    # reference table". Everything that reads that table unscoped therefore
    # became a leak, and that is what this section is about.
    with app.app_context():
        row = utilities.by_slug(MN_SLUG)
    check("xcel-energy-mn is in the utility table", row is not None)
    check("  ...marked as a Minnesota row", (row["state"] or "").upper() == "MN")
    check("  ...requiring a secondary identifier of nine digits",
          bool(row["requires_pod_id"]) and row["pod_id_length"] == 9)
    check("  ...and with NO account_number_length",
          row["account_number_length"] is None)

    # THE LABEL CARRIES NO STATE. Migration 017 seeded "Xcel Energy Minnesota",
    # which put the state into a rep-facing label - the one thing
    # display_name_for_slug() exists to strip, since a label that shows the
    # state token reads like the raw slug. 018 corrects it.
    check("the label a rep reads is 'Xcel Energy'",
          row["display_name"] == "Xcel Energy")
    with app.app_context():
        check("  ...which is what the label layer serves",
              utilities.display_name_for_slug(MN_SLUG) == "Xcel Energy")
        # And the derivation agrees with the row, so an unknown Minnesota slug
        # would be labelled the same way rather than differently.
        check("  ...and what it would DERIVE for an unseeded MN slug",
              utilities.display_name_for_slug("some-new-utility-mn")
              == "Some New Utility")
        # Every NY label is untouched, including the one with an ampersand.
        check("NY labels are unchanged",
              utilities.display_name_for_slug("central-hudson-gas-electric")
              == "Central Hudson Gas & Electric")

    # WHY THE LENGTH IS NULL. The column is one integer. Xcel's published
    # format is a required prefix, an optional hyphen and a range of lengths,
    # so any integer there would be wrong - and a wrong local rule would
    # reject a correct account number before Perch ever saw it.
    with app.app_context():
        check("so no local length rule is applied to it",
              utilities.account_number_lengths(MN_SLUG) == ())
        check("  ...and the hyphenated bill form is not refused locally",
              utilities.validate_account_number(MN_SLUG, MN_ACCT_HYPHEN) is None)
        check("  ...nor the unhyphenated one",
              utilities.validate_account_number(MN_SLUG, MN_ACCT_PLAIN) is None)
        # The NY rules this did not touch.
        check("National Grid still requires exactly ten digits",
              utilities.account_number_lengths("national-grid-ny") == (10,))
        check("Central Hudson still requires eleven",
              utilities.account_number_lengths("central-hudson-gas-electric")
              == (11,))
        check("Orange & Rockland still accepts either",
              utilities.account_number_lengths("orange-and-rockland") == (10, 11))

        # THE DROPDOWNS. Unscoped, a Minnesota utility appeared in a New York
        # rep's list.
        ny = [o["value"] for o in utilities.select_options(state="NY")]
        check(f"the NY list is still the seven NY utilities (got {len(ny)})",
              len(ny) == 7)
        check("  ...and does NOT contain the Minnesota utility",
              MN_SLUG not in ny)
        check("the MN list is the Minnesota utility alone",
              [o["value"] for o in utilities.select_options(state="MN")]
              == [MN_SLUG])
        check("asked for both, both appear",
              set(o["value"] for o in utilities.select_options(
                  states=["NY", "MN"])) == set(ny) | {MN_SLUG})

    # ═══════════════════════════════════════════════════════════════════
    section("1b. THE SCREEN THE REP ACTUALLY USES")
    # ═══════════════════════════════════════════════════════════════════
    # WHAT THIS IS FOR. Everything in section 1 passed while Minnesota was
    # unusable on the actual New Enrollment screen: a Minnesota ZIP showed
    # "No utilities available" and "UBS does not currently enroll customers in
    # MN", and Check Availability stayed disabled. The cause was configuration
    # - UBS_MARKETS said NY,VA - but the gap that let it reach a rep was that
    # nothing here drove /api/markets/utility-options, which is the ONE
    # endpoint that screen calls when a ZIP is typed. So it is driven now,
    # from both sides of the gate.
    MN_UI_ZIP = "55412"            # Minneapolis - the ZIP that was reported

    def utility_options(zip_code):
        with env(PERCH_API_VERSION="v2"):
            markets.invalidate()
            return c.get("/api/markets/utility-options?zip="
                         + zip_code, headers=rep).get_json()

    # ── the gate CLOSED: MN not named in UBS_MARKETS ──
    with env(UBS_MARKETS="NY,VA"):
        body = utility_options(MN_UI_ZIP)
    check("with MN absent from UBS_MARKETS the ZIP still resolves to MN",
          body["state"] == "MN")
    check("  ...but no utility is offered", body["options"] == [])
    check("  ...the reason says so explicitly",
          "does not currently enroll" in (body.get("message") or ""))
    check("  ...and it is reported as the market gate, not a Perch failure",
          body["source"] == "not_enabled")
    # THE GATE IS CORRECT AND STAYS. It is what stops a ZIP in an unreleased
    # market from reaching Perch and offering a rep a utility this deployment
    # does not enroll. The fix for Minnesota was to NAME the market, never to
    # weaken this.
    check("  ...and no Perch market lookup was attempted",
          body.get("markets") == ["NY", "VA"])

    # ── the gate OPEN: MN named, which is the fixed configuration ──
    with env(UBS_MARKETS="NY,VA,MN"):
        body = utility_options(MN_UI_ZIP)
        check("with MN enabled, the same ZIP offers a utility",
              len(body["options"]) == 1)
        check("  ...and it is Xcel, by slug",
              body["options"][0]["value"] == MN_SLUG)
        check("  ...labelled for a rep, with no state in the name",
              body["options"][0]["label"] == "Xcel Energy")
        check("  ...preselected, since exactly one utility serves MN",
              body["auto_select"] == MN_SLUG)
        check("  ...with no gate message left over",
              not body.get("message"))
        check("  ...answered by the market rather than the local table",
              body["source"] != "not_enabled")

        # NEW YORK AND VIRGINIA THROUGH THE SAME ENDPOINT, same run.
        ny_body = utility_options("13348")
        check("a NY ZIP still offers the NY utilities",
              ny_body["state"] == "NY" and len(ny_body["options"]) >= 1)
        check("  ...and none of them is the Minnesota utility",
              MN_SLUG not in [o["value"] for o in ny_body["options"]])
        va_body = utility_options("24588")
        check("a VA ZIP still offers Dominion",
              va_body["state"] == "VA"
              and [o["value"] for o in va_body["options"]] == ["dominion-energy-va"])

        # A ZIP in a state nobody named is still refused, which is the gate
        # doing its job rather than a Minnesota special case.
        tx = utility_options("78701")
        check("a ZIP in an unreleased market is still gated",
              tx["options"] == [] and tx["source"] == "not_enabled")

    # The rules endpoint the browser validates against is scoped the same way.
    os.environ.pop("UBS_MARKETS", None)
    markets.invalidate()
    slugs = {u["slug"] for u in
             c.get("/api/perch/utilities", headers=rep).get_json()["utilities"]}
    check(f"with no UBS_MARKETS set, /utilities serves 7 (got {len(slugs)})",
          len(slugs) == 7)
    check("  ...and Minnesota is not among them", MN_SLUG not in slugs)

    os.environ["UBS_MARKETS"] = "NY,VA,MN"
    markets.invalidate()
    served = c.get("/api/perch/utilities", headers=rep).get_json()["utilities"]
    slugs = {u["slug"] for u in served}
    check("with MN enabled, /utilities serves it too", MN_SLUG in slugs)
    check("  ...without dropping any NY utility", len(slugs) == 8)
    check("  ...and every entry names its market",
          {u["state"] for u in served} == {"NY", "MN"})
    xcel = [u for u in served if u["slug"] == MN_SLUG][0]
    check("  ...with no account-number length claimed for Xcel",
          xcel["account_number_lengths"] == []
          and xcel["account_number_description"] is None)

    # WORKFLOW MUST NOT REACH THE MARKET LAYER. That boundary is pinned by
    # test_market_rules_service.py and exists so the enrollment state machine
    # cannot start depending on market lookups. The utility dropdown needed
    # widening anyway, so it is widened the way the County field already was:
    # workflow declares, the routes layer fills.
    check("workflow still does not import the markets layer",
          not any(("markets" in l and "perch" in l)
                  for l in WORKFLOW_SRC.splitlines()
                  if l.strip().startswith(("import ", "from "))))
    check("  ...so it defaults the dropdown to one market",
          "DEFAULT_UTILITY_STATE = \"NY\"" in WORKFLOW_SRC)
    check("  ...and the routes layer widens it",
          "def fill_utility_options" in WORKFLOW_SRC
          and "workflow.fill_utility_options" in open(
              os.path.join(ROOT, "routes", "perch_routes.py"),
              encoding="utf-8").read())

    # ═══════════════════════════════════════════════════════════════════
    section("2. THE ACCOUNT FORMAT COMES FROM THE MARKET, NOT THE SPEC")
    # ═══════════════════════════════════════════════════════════════════
    r = c.get(f"/api/markets/utility-account-fields?utility={MN_SLUG}",
              headers=rep)
    body = r.get_json()
    fields = body["fields"]
    by_type = {f["field_type"]: f for f in fields}
    check("Xcel account fields come from market rules", r.status_code == 200)
    check("  ...an account number", "account_number" in by_type)
    check("  ...a secondary identifier", "secondary_account_identifier" in by_type)
    check("  ...and monthly usage", "monthly_usages" in by_type)
    check("  ...and NO meter number - Xcel does not require one",
          "meter_number" not in by_type)

    # THE OPENAPI EXAMPLE WAS WRONG. It gave ^[0-9]{10}$ for this field. Live
    # staging gives a "51" prefix with an optional hyphen and a range, and a
    # ten-digit number with no prefix does NOT match it. Pinned both ways so
    # the spec's example cannot quietly come back.
    patterns = by_type["account_number"]["patterns"]
    check(f"the account number has more than one published pattern "
          f"(got {len(patterns)})", len(patterns) > 1)
    check("  ...and the spec's bare ten-digit example is NOT one of them",
          "^[0-9]{10}$" not in patterns)

    with app.app_context():
        def acct_problem(value):
            return markets.validate_account_value(MN_SLUG, "account_number", value)

        check("the hyphenated bill form is accepted",
              acct_problem(MN_ACCT_HYPHEN) is None)
        check("  ...and the unhyphenated form too",
              acct_problem(MN_ACCT_PLAIN) is None)
        check("a ten-digit number without the prefix is REFUSED",
              acct_problem("1234567890") is not None)
        check("  ...and so is the prefix with too short a tail",
              acct_problem("51-1234") is not None)

        check("the secondary identifier is named by the market",
              by_type["secondary_account_identifier"]["field_name"]
              == "Premises Number")
        check("  ...nine digits are accepted", markets.validate_account_value(
            MN_SLUG, "secondary_account_identifier", MN_PREMISES) is None)
        check("  ...eight are refused", markets.validate_account_value(
            MN_SLUG, "secondary_account_identifier", "12345678") is not None)

    # ═══════════════════════════════════════════════════════════════════
    section("3. MONTHLY USAGE — the rules are the market's, not ours")
    # ═══════════════════════════════════════════════════════════════════
    constraints = by_type["monthly_usages"].get("constraints") or {}
    check("the constraints are served to the browser, not just read privately",
          constraints.get("recent_window_months") == 3
          and constraints.get("max_months_back") == 12
          and constraints.get("current_month_cutoff_day") == 20)
    check("  ...and the annual floor with them",
          (usage_rules.limits_for(constraints, None) or {})
          .get("min_annual_usage_kwh") == 1000)
    check("  ...with no ceiling, which is what staging returned",
          (usage_rules.limits_for(constraints, None) or {})
          .get("max_annual_usage_kwh") is None)

    # THE DERIVED PLAN. The browser must not re-derive a window, a cutoff or
    # a floor; the endpoint hands it the months and the limits, computed from
    # the published constraints by the same module the enroll path validates
    # with. Same arrangement as `sends_status` on /self-attestation-options.
    plan = body.get("usage_plan")
    check("a usage plan is derived for this market", plan is not None)
    check(f"  ...offering max_months_back months (got {len(plan['months'])})",
          len(plan["months"]) == 12)
    check("  ...newest first", usage_rules._month_index(
        plan["months"][0]["year"], plan["months"][0]["month"])
        > usage_rules._month_index(plan["months"][1]["year"],
                                   plan["months"][1]["month"]))
    check("  ...each with a label a rep can read",
          all(m.get("label") for m in plan["months"]))
    check("  ...and the recent window marked on them",
          sum(1 for m in plan["months"] if m["recent"]) == 3)
    check("  ...the recent ones being the newest",
          [m["recent"] for m in plan["months"][:4]] == [True, True, True, False])
    check("  ...carrying the annual floor", plan["min_annual_usage_kwh"] == 1000)

    r_ny = c.get("/api/markets/utility-account-fields?utility=national-grid-ny",
                 headers=rep)
    check("a NY utility gets NO usage plan at all",
          "usage_plan" not in (r_ny.get_json() or {}))

    # THE MULTIPART. Keys appear per month, indexed, and NOT AT ALL when
    # there are none - which is what keeps every NY request body unchanged.
    base_account = {
        "utility_account_number": MN_ACCT_HYPHEN,
        "secondary_account_identifier": MN_PREMISES,
        "service_address": {"address_1": "20 Main St", "city": "Minneapolis",
                            "state": "MN", "zip": MN_ZIP},
        "utility_bills": [],
    }
    form, _files = perch_client.build_enrollment_multipart({
        "email_address": "mn@example.com", "first_name": "Jane",
        "last_name": "Doe", "phone_number": "5185550100",
        "billing_address": base_account["service_address"],
        "utility_accounts": [dict(base_account, monthly_usages=[
            {"month": 9, "year": 2026, "usage_value": 900},
            {"month": 10, "year": 2026, "usage_value": 1000}])],
    })
    check("each month is sent under its own index",
          form["utility_accounts[0][monthly_usages][0][month]"] == "9"
          and form["utility_accounts[0][monthly_usages][1][month]"] == "10")
    check("  ...with its year and value",
          form["utility_accounts[0][monthly_usages][0][year]"] == "2026"
          and form["utility_accounts[0][monthly_usages][1][usage_value]"] == "1000")
    check("  ...and the secondary identifier beside them",
          form["utility_accounts[0][secondary_account_identifier]"] == MN_PREMISES)

    ny_form, _ = perch_client.build_enrollment_multipart({
        "email_address": "ny@example.com", "first_name": "Jane",
        "last_name": "Doe", "phone_number": "5185550100",
        "billing_address": base_account["service_address"],
        "utility_accounts": [{
            "utility_account_number": "1234567890",
            "service_address": base_account["service_address"],
            "utility_bills": []}],
    })
    check("an account with no months emits NO monthly_usages key at all",
          not any("monthly_usages" in k for k in ny_form))

    # ═══════════════════════════════════════════════════════════════════
    section("4. MINNESOTA'S OWN PROOF-DOCUMENT LIST")
    # ═══════════════════════════════════════════════════════════════════
    # perch_proof_doc_types (migration 004) is New York's list and was also
    # the validator, so a Minnesota proof would have been refused with
    # "Select a supported proof-document type" - a message about the rep's
    # choice for a problem that was entirely ours.
    r = c.get(f"/api/markets/proof-doc-source-types?utility_slug={MN_SLUG}",
              headers=rep)
    published = {t["value"] for t in r.get_json()["source_types"]}
    check("the market publishes Minnesota's list", r.status_code == 200)
    check(f"  ...all eight documents (got {len(published)})",
          published == MN_PROOF_DOCS)
    check("  ...including the three the NY table has never held",
          {"proof_doc_minnesota_care",
           "proof_doc_minnesota_family_investment_program",
           "proof_doc_medicare_d_snp"} <= published)
    check("  ...and NOT the two that are New York's only",
          not (NY_ONLY_PROOF_DOCS & published))

    with app.app_context():
        ny_table = {r_["source_type"] for r_ in query_one.__globals__["query"](
            "SELECT source_type FROM perch_proof_doc_types "
            "WHERE category = 'proof_doc' AND is_active = 1")}
    check("the local NY table still holds its own list, untouched",
          NY_ONLY_PROOF_DOCS <= ny_table)
    check("  ...and really does lack the Minnesota-only documents",
          not ({"proof_doc_minnesota_care",
                "proof_doc_minnesota_family_investment_program"} & ny_table))

    # ═══════════════════════════════════════════════════════════════════
    section("5. SELF-ATTESTATION — Minnesota requires BOTH source types")
    # ═══════════════════════════════════════════════════════════════════
    r = c.get("/api/markets/self-attestation-options?state=MN", headers=rep)
    opts = r.get_json()
    check("MN self-attestation options come from the market", r.status_code == 200)
    check("  ...requiring both documented source types",
          sorted(opts["required_source_types"]) == sorted(MN_SELF_ATTESTATION_SOURCES))
    check("  ...explicitly NOT single-source", opts["single_source_type"] is False)
    check("  ...with an empty status list", opts["status"] == [])
    check("  ...so no status is sent for MN", opts["sends_status"] is False)
    check("  ...and LMI programs derived from the proof document",
          opts["lmi_programs"] == "derived_from_proof_doc")

    with app.app_context():
        check("the adapter reads both for MN",
              adapter.self_attestation_sources("MN") == MN_SELF_ATTESTATION_SOURCES)
        # THE REGRESSION GUARD THAT MATTERS. NY and VA send exactly one value,
        # and the fallback is that one value - so an unreachable markets API
        # cannot empty this field or add a source Perch did not publish.
        check("NY still sends exactly the one documented value",
              adapter.self_attestation_sources("NY")
              == ["self_attestation_qualifying_income"])
        check("  ...and so does VA",
              adapter.self_attestation_sources("VA")
              == ["self_attestation_qualifying_income"])
        check("  ...and an unknown market falls back to it rather than none",
              adapter.self_attestation_sources("ZZ")
              == ["self_attestation_qualifying_income"])

    # ═══════════════════════════════════════════════════════════════════
    section("6. CAPACITY — an LMI card only when LMI capacity is returned")
    # ═══════════════════════════════════════════════════════════════════
    # Live staging returned Residential capacity for 55401 and ZERO entries
    # for lmi, lmi_ira, mass_market and commercial_and_industrial. The rule we
    # were given is that the card follows the response: Residential when
    # Residential comes back, LMI only when LMI actually does.
    # MINNESOTA IS A v2 MARKET, and the whole suite's capacity work says so.
    # The per-customer-type capacity shape this market returns - and the
    # county restrictions in it - exist only in v2; v1's flat shape cannot
    # express "Residential here, nothing for LMI". PERCH_API_VERSION defaults
    # to v1, so each helper enters v2 explicitly and leaves it again, rather
    # than the suite setting it once and leaking it into the rest of the run.
    # THE COUNTY IS STORED, NOT PASSED. 55401's capacity carries
    # county-restricted entries, and the E2.1 rule is that a location with any
    # county restriction offers nothing until the rep has said which county
    # the customer is in - so the county goes in through POST /county, where a
    # rep puts it, before the programs are asked for.
    def programs(zip_code, email, county=MN_COUNTY):
        with env(PERCH_API_VERSION="v2"):
            eid = c.post("/api/perch/enrollments/capacity", headers=rep,
                         json={"email": email, "zip_code": zip_code,
                               "utility_name": MN_SLUG}).get_json()["enrollment_id"]
            if county:
                c.post(f"/api/perch/enrollments/{eid}/county", headers=rep,
                       json={"county": county})
            return eid, c.get(f"/api/perch/enrollments/{eid}/programs",
                              headers=rep).get_json()

    eid_res, got = programs(MN_ZIP, "mnres@example.com")
    types = [p["customer_type"] for p in got["available_programs"]]
    check(f"55401 offers Residential (got {types})", "Residential" in types)
    check("  ...and NO LMI, because staging returned none", "LMI" not in types)
    check("  ...and no other program type either", set(types) == {"Residential"})
    check("  ...so the rep is not asked to choose a program at all",
          got["selection_required"] is False)

    # NOTHING FORCES A CARD. The absence above is the live response, and the
    # presence below is a fixture - the runtime rule is the same either way,
    # which is the whole point of pinning both.
    eid_lmi, got = programs(MN_ZIP_WITH_LMI, "mnlmi@example.com", county=None)
    types = [p["customer_type"] for p in got["available_programs"]]
    check("a ZIP whose capacity DOES carry LMI offers both",
          set(types) == {"Residential", "LMI"})
    check("  ...and asks the rep to choose", got["selection_required"] is True)

    # County-restricted Residential capacity, which 55401 also returned.
    _eid, got = programs(MN_ZIP, "mncounty@example.com", county=MN_COUNTY)
    rates = sorted(r_ for p in got["available_programs"]
                   for r_ in p["savings_percents"])
    _eid2, elsewhere = programs(MN_ZIP, "mnother@example.com",
                                county="Ramsey County")
    other_rates = sorted(r_ for p in elsewhere["available_programs"]
                         for r_ in p["savings_percents"])
    check(f"a county-restricted rate appears in its own county (got {rates})",
          12.0 in rates)
    check("  ...and NOT in another county", 12.0 not in other_rates)
    check("  ...while the unrestricted rates appear in both",
          {5.0, 8.0} <= set(rates) and {5.0, 8.0} <= set(other_rates))
    check("  ...and the county list offered is Perch's own",
          MN_COUNTY in (got.get("county_options") or []))

    # A location with county restrictions offers nothing until the rep says
    # which county - E2.1, and it must hold for a new market too.
    _eid3, unanswered = programs(MN_ZIP, "mnnocounty@example.com", county=None)
    check("with no county chosen, 55401 offers nothing yet",
          unanswered["available_programs"] == []
          and unanswered["awaiting_county"] is True)
    check("  ...rather than reporting no capacity",
          unanswered["capacity_available"] is True)

    # ═══════════════════════════════════════════════════════════════════
    section("7. ENROLL — the adapter validates before any Perch call")
    # ═══════════════════════════════════════════════════════════════════
    from services.perch.errors import (PerchValidationError as _PVE,
                                       PerchNotImplementedError as _PNI)

    def adapter_enroll(email, acct=MN_ACCT_HYPHEN, premises=MN_PREMISES,
                       usages=None, zip_code=MN_ZIP, county=MN_COUNTY):
        with env(PERCH_API_VERSION="v2"):
            eid = c.post("/api/perch/enrollments/capacity", headers=rep,
                         json={"email": email, "zip_code": zip_code,
                               "utility_name": MN_SLUG}).get_json()["enrollment_id"]
            # THE COUNTY AND THE RATE ARE BOTH STORED CHOICES, and the adapter
            # re-reads them from the database rather than trusting the payload
            # - E3's rule, because a retried or resumed enrollment must send
            # what the rep actually chose. 55401 in Hennepin offers three
            # rates, so one has to be chosen here or the adapter correctly
            # refuses before reaching any of the Minnesota checks below.
            if county:
                c.post(f"/api/perch/enrollments/{eid}/county", headers=rep,
                       json={"county": county})
            c.post(f"/api/perch/enrollments/{eid}/program", headers=rep,
                   json={"customer_type": "Residential"})
            c.post(f"/api/perch/enrollments/{eid}/savings-rate", headers=rep,
                   json={"savings_percent": 5.0})
            addr = {"address_1": "20 Main St", "city": "Minneapolis",
                    "state": "MN", "zip": zip_code}
            acct_dict = {
                "utility_account_number": acct,
                "secondary_account_identifier": premises,
                "service_address": addr,
                "utility_bills": [],
            }
            if usages is not None:
                acct_dict["monthly_usages"] = usages
            payload = {"email_address": email, "first_name": "Jane",
                       "last_name": "Doe", "phone_number": "5185550100",
                       "customer_type": "Residential", "county": county,
                       "savings_percent": 5.0,
                       "billing_address": addr, "utility_accounts": [acct_dict]}
            # A value that PASSES validation reaches the transport, which the
            # mock does not implement for /enroll - so PerchNotImplementedError
            # means "validation passed", and only PerchValidationError means
            # "rejected".
            try:
                with app.app_context():
                    adapter.create_enrollment(eid, payload)
                return None
            except _PVE as e:
                return str(e)
            except _PNI:
                return None

    # The months have to be current to pass, so they are derived from the same
    # plan the screen is built from rather than written as dates here.
    with app.app_context():
        recent = usage_rules.recent_window(constraints)
    good_usages = [{"month": m["month"], "year": m["year"], "usage_value": 1000}
                   for m in recent]

    msg = adapter_enroll("mnok@example.com", usages=good_usages)
    check(f"a correct Minnesota account passes validation ({msg!r})", msg is None)
    check("  ...and so does the unhyphenated account form",
          adapter_enroll("mnok2@example.com", acct=MN_ACCT_PLAIN,
                         usages=good_usages) is None)

    msg = adapter_enroll("mnbadacct@example.com", acct="1234567890",
                         usages=good_usages)
    check(f"a ten-digit account with no prefix is refused ({(msg or '')[:46]!r})",
          msg is not None)

    msg = adapter_enroll("mnbadprem@example.com", premises="12345678",
                         usages=good_usages)
    check("an eight-digit premises number is refused", msg is not None)
    check("  ...and the message calls it what Xcel calls it, not a POD ID",
          "Premises Number" in (msg or "") and "POD ID" not in (msg or ""))

    msg = adapter_enroll("mnnousage@example.com", usages=[])
    check(f"no monthly usage at all is refused ({(msg or '')[:46]!r})",
          msg is not None)
    check("  ...telling the rep to enter a month",
          "at least one month" in (msg or ""))

    stale = [{"month": m["month"], "year": m["year"], "usage_value": 1000}
             for m in usage_rules.selectable_months(constraints)[-3:]]
    msg = adapter_enroll("mnstale@example.com", usages=stale)
    check("months entirely outside the recent window are refused",
          msg is not None and "recent months" in (msg or ""))

    low = [{"month": m["month"], "year": m["year"], "usage_value": 10}
           for m in recent]
    msg = adapter_enroll("mnlow@example.com", usages=low)
    check("usage below the published annual floor is refused",
          msg is not None and "1,000 kWh minimum" in (msg or ""))

    # ═══════════════════════════════════════════════════════════════════
    section("7b. THE SERVICE STATE THE BACKEND SERVES AND REQUIRES")
    # ═══════════════════════════════════════════════════════════════════
    # The Customer Information state field used to be preselected NY in the
    # markup, which silently relabelled a VA or MN enrollment. Removing that
    # default needs two things from the backend: the already-resolved state
    # must be SERVED, so the browser never re-derives it from a ZIP; and a
    # blank one must be REFUSED, because blank is now reachable for the first
    # time and the service address is what Perch sites the subscription from.
    def service_state_for(zip_code, email):
        with env(PERCH_API_VERSION="v2", UBS_MARKETS="NY,VA,MN"):
            markets.invalidate()
            eid = c.post("/api/perch/enrollments/capacity", headers=rep,
                         json={"email": email, "zip_code": zip_code,
                               "utility_name": _slug_for(zip_code)}).get_json()[
                                   "enrollment_id"]
            body = c.get(f"/api/enrollments/{eid}", headers=rep).get_json()
            return (body.get("enrollment") or body).get("service_state")

    def _slug_for(zip_code):
        return {"13348": "national-grid-ny", "24588": "dominion-energy-va",
                "55412": MN_SLUG}[zip_code]

    # NY ZIP -> NY, VA ZIP -> VA, MN ZIP -> MN, from the server, derived by the
    # same zip_state table the market gate reads.
    for zip_code, want in (("13348", "NY"), ("24588", "VA"), ("55412", "MN")):
        got = service_state_for(zip_code, f"state{zip_code}@example.com")
        check(f"{zip_code} is served as service_state {want} (got {got!r})",
              got == want)

    # Not yet known is NOT New York. An enrollment with no Availability ZIP
    # has no market, and the frontend renders that as a blank field.
    with app.app_context():
        check("an unresolvable ZIP resolves to nothing, not NY",
              zip_state.state_for_zip("00000") in (None, ""))
        check("  ...and so does a missing ZIP",
              zip_state.state_for_zip(None) in (None, ""))
        # A ZIP IN A REAL BUT UNRELEASED STATE IS REPORTED HONESTLY. 99999 is
        # Alaska; the resolver says AK rather than nothing, and it is the
        # market GATE that refuses the enrollment, not the state field
        # pretending the ZIP is somewhere else.
        check("a ZIP in an unreleased state still reports its real state",
              zip_state.state_for_zip("99999") == "AK")

    # A BLANK SERVICE STATE IS REFUSED AT /enroll. Nothing checked this: the
    # billing address had been validated since it was written, and the service
    # address went into the payload unexamined because the browser could not
    # send a blank one.
    def enroll_with_service_state(email, svc_state):
        with env(PERCH_API_VERSION="v2", UBS_MARKETS="NY,VA,MN"):
            markets.invalidate()
            eid = c.post("/api/perch/enrollments/capacity", headers=rep,
                         json={"email": email, "zip_code": "13348",
                               "utility_name": "national-grid-ny"}).get_json()[
                                   "enrollment_id"]
            c.patch(f"/api/enrollments/{eid}", headers=rep, json={
                "customer": {"first_name": "Dana", "last_name": "Reyes",
                             "email": email, "phone": "5185550100"},
                "service_address": {"street": "742 Example Way", "unit": "",
                                    "city": "Albany", "state": svc_state,
                                    "zip": "13348"},
                "billing_address": {"same_as_service": True,
                                    "street": "742 Example Way", "unit": "",
                                    "city": "Albany", "state": "NY",
                                    "zip": "13348"},
                "utility_account": {"utility_name": "national-grid-ny",
                                    "account_number": "1234567890"}})
            r = c.post(f"/api/perch/enrollments/{eid}/enroll", headers=rep,
                       json={"document_id": 1})
            return r.status_code, (r.get_json() or {}).get("error") or ""

    status, err = enroll_with_service_state("blankst@example.com", "")
    check(f"/enroll refuses a blank service state ({status})", status == 400)
    check(f"  ...naming the field a rep must fix ({err[:60]!r})",
          "service address" in err.lower() and "state" in err.lower())
    # And it does NOT refuse a complete one for this reason - the request gets
    # past this check and fails later on the stubbed bill, which is a
    # different message.
    status, err = enroll_with_service_state("fullst@example.com", "NY")
    check("  ...and does not refuse a complete one for that reason",
          "service address is incomplete" not in err.lower())

    # ═══════════════════════════════════════════════════════════════════
    section("8. NEW YORK AND VIRGINIA, IN THE SAME RUN")
    # ═══════════════════════════════════════════════════════════════════
    # Everything above changed a shared decision. These are the live markets
    # those decisions are shared with.
    def ny_enroll(email, acct, pod=None):
        eid = c.post("/api/perch/enrollments/capacity", headers=rep,
                     json={"email": email, "zip_code": "13348",
                           "utility_name": "national-grid-ny"}).get_json()[
                                "enrollment_id"]
        addr = {"address_1": "20 Main St", "city": "Albany",
                "state": "NY", "zip": "13348"}
        acct_dict = {"utility_account_number": acct, "service_address": addr,
                     "utility_bills": []}
        if pod is not None:
            acct_dict["secondary_account_identifier"] = pod
        try:
            with app.app_context():
                adapter.create_enrollment(eid, {
                    "email_address": email, "first_name": "Jane",
                    "last_name": "Doe", "phone_number": "5185550100",
                    # 13348 is a dual-program NY location, so a program has to
                    # be named - unchanged behaviour, and the reason it is
                    # named here rather than being a failure of this suite.
                    "customer_type": "Residential",
                    "billing_address": addr, "utility_accounts": [acct_dict]})
            return None
        except _PVE as e:
            return str(e)
        except _PNI:
            return None

    msg = ny_enroll("nyok@example.com", "1234567890")
    check(f"a ten-digit National Grid account still passes ({msg!r})",
          msg is None)
    msg = ny_enroll("nybad@example.com", "123456789")
    check("  ...and a nine-digit one is still refused", msg is not None)
    check("  ...by the LOCAL rule, in the words a NY rep already reads",
          "10 digits" in (msg or ""))

    # THE SECOND IDENTIFIER'S RULE, FOR A UTILITY THE MARKET SAYS NOTHING
    # ABOUT. The adapter now lets the market's rule speak where one is
    # published, which is what gets Xcel's field called a Premises Number -
    # and the risk in that change is NYSEG, where the market publishes nothing
    # and the local rule must still be the one doing the rejecting.
    #
    # Asserted on the rule itself rather than through an enrollment, because
    # the mock serves no NYSEG capacity for any ZIP: a create_enrollment()
    # call would be refused for the missing capacity check and would report a
    # pass here while proving nothing at all about the POD rule.
    with app.app_context():
        nyseg_rule = utilities.pod_id_rule("nyseg")
        check("NYSEG still requires its POD ID",
              nyseg_rule and nyseg_rule["required"] is True)
        check("  ...of the same length and prefix as before",
              nyseg_rule["length"] == 15 and nyseg_rule["prefix"] == "N01")
        short = utilities.validate_pod_id("nyseg", "123")
        check(f"  ...a short one is refused ({(short or '')[:46]!r})",
              short is not None)
        check("  ...and it is still CALLED a POD ID, its name there",
              "POD ID" in (short or ""))
        check("  ...and a correct one is accepted",
              utilities.validate_pod_id("nyseg", "N01" + "0" * 12) is None)
        # AND THE MARKET LOOKUP FOR NYSEG RAISES, which is the case that makes
        # the adapter's fallback load-bearing rather than decorative: asking
        # the market whether it publishes this field is not a question that
        # merely answers "no" for a NY utility, it fails outright. An adapter
        # that let that propagate would have turned "the market says nothing
        # about NYSEG" into a failed enrollment.
        raised = None
        try:
            markets.field_is_required("nyseg", "secondary_account_identifier")
        except Exception as e:                       # noqa: BLE001
            raised = type(e).__name__
        check(f"asking the market about NYSEG raises ({raised})",
              raised is not None)
        check("  ...so the adapter catches it and uses the local rule",
              "except Exception:  # noqa: BLE001 - an outage keeps the local rule"
              in open(os.path.join(ROOT, "services", "perch", "adapter.py"),
                      encoding="utf-8").read())

    r = c.get("/api/markets/utility-account-fields?utility=dominion-energy-va",
              headers=rep)
    va_types = {f["field_type"] for f in r.get_json()["fields"]}
    check("Dominion still publishes a meter number", "meter_number" in va_types)
    check("  ...and collects no monthly usage",
          "monthly_usages" not in va_types)

    # ═══════════════════════════════════════════════════════════════════
    section("9. THE FRONTEND READS THE RULE AND KEEPS NONE OF ITS OWN")
    # ═══════════════════════════════════════════════════════════════════
    # The runtime behaviour is proven in test/minnesota_usage_harness.js;
    # these are the structural facts that make a second opinion impossible.
    check("the account check defers to the market's pattern when published",
          "if(marketFieldRule('account_number')){" in JS
          and "return validateMarketAccountField('account_number', raw) === null;"
          in JS)
    check("  ...and the secondary identifier does the same",
          "const published = marketFieldRule('secondary_account_identifier');"
          in JS)
    check("  ...keeping the local rule for a market that publishes none",
          "if(!rule || !rule.requires_pod_id) return true;" in JS)
    check("the second identifier is labelled by the market",
          "function refreshSecondaryIdLabel(" in JS
          and "label.textContent = name || DEFAULT_SECONDARY_ID_LABEL;" in JS)
    check("  ...defaulting to the name every NY utility uses",
          "DEFAULT_SECONDARY_ID_LABEL = 'POD ID'" in JS)
    check("the usage section is rendered from the server's plan",
          "usagePlan = body.usage_plan || null;" in JS
          and "function renderMonthlyUsage(" in JS)
    # The markup holds the container and nothing else - no month name, no
    # window length, no floor. Comments are stripped first, because the
    # comment explaining that the rules come from the market necessarily
    # mentions them, and it is the MARKUP that must not carry a value.
    import re as _re

    html_markup = _code_only.markup_only(HTML)
    usage_block = _re.search(
        r'<div class="fd full" id="monthly-usage-field".*?</div>\s*</div>',
        html_markup, _re.S)
    check("the usage section is in the markup as an empty container",
          usage_block is not None
          and 'id="monthly-usage-rows"' in usage_block.group(0))
    check("  ...holding no month, window or limit of its own",
          not any(k in usage_block.group(0)
                  for k in ("recent_window", "max_months_back", "kWh",
                            "cutoff", "January", "December", "2026")))
    check("  ...and no constraint key anywhere in the markup",
          not any(k in html_markup for k in ("recent_window_months",
                                             "max_months_back",
                                             "current_month_cutoff_day",
                                             "min_annual_usage_kwh")))
    check("the usage rows are cleared between enrollments",
          "usagePlan = null;" in JS and "delete monthlyUsage[k]" in JS)
    check("monthly usage is sent only where the market collects it",
          "usagePlan ? {monthly_usages:monthlyUsageEntries()} : {}" in JS)

    print(f"\n{'='*72}\nMINNESOTA ENROLLMENT - ALL CHECKS PASSED\n{'='*72}")


if __name__ == "__main__":
    main()
