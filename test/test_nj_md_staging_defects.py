"""THE DEFECTS REAL NJ / MD STAGING TESTING FOUND.

    1. NJ / PSE&G / 07102. Perch returned several eligible programs. Some of
       that capacity was limited to particular counties, so the server
       correctly offered NOTHING until the county was known - /programs
       returns awaiting_county with an empty list rather than guessing. But
       the County field was declared on the `capacity_result` workflow step,
       and that step's screen no longer renders: after a successful check the
       rep is taken straight to Customer & Bill. So the rep was told to answer
       a question the application had nowhere to ask, and the helper text
       pointed at the Availability step, where the field has never been. The
       enroll-time validator meanwhile reported the ambiguity it sees without
       a county - "more than one available program" - from the same capacity.
       Two true statements, no way to act on either.

    2. MD / BGE. Maryland accepts the assistance-programs route and publishes
       NO programs for it (`lmi_programs: none`, `programs: []`). The rep
       picked that route and nothing appeared.

    3. NJ / PSE&G, Eligibility. On the assistance route the screen still
       showed the household income threshold and the at-or-below answer, and
       "Prepare self-attestation" stayed disabled with household size, county
       and a program all supplied. The income question - its controls, the
       readiness gate, the submission route's validation and the payload's
       verdict - was written when every market's self-attestation WAS an
       income attestation, and was never scoped to the qualification source.
       The assistance route is the first route that does not ask about income,
       so on it the rep was shown a threshold they could not satisfy, the gate
       waited for an answer nobody had been asked for, the route refused the
       submission with "Confirm whether the household meets the income
       requirement shown.", and the browser would have sent
       `qualifies: false` - a household declared NOT to qualify on the
       strength of an unasked question. §8 pins the server half; the browser
       half is driven in test/qualification_income_route_harness.js.

WHAT THIS SUITE PINS

    The server half of both: that /programs publishes everything the county
    question needs, that answering it through the real route is what makes the
    programs appear, that a county outside the restriction still cannot reach
    the restricted program, and that the qualification payload says which
    route is the assistance one so the form can tell "no programs published"
    apart from "wrong question". The browser half - the control itself, the
    cards, the confirmation - is driven in test/county_program_cards_harness.js.

    NY, VA and MN are asserted in the same run, because every decision touched
    here is one all five markets share.

THE CAPACITY THIS RUNS ON IS THE LIVE ONE. Perch seeded NJ/MD staging
capacity on 2026-11-24 and probe_market_rules.py read it (NJ: 8 of 24; MD: 8
of 32). mock_client's "071" fixture now reproduces the live PSE&G 07102
response entry for entry, so this suite drives the real shape rather than an
invented one and nothing here needs to substitute a fixture.

That response is also the answer to a question this suite previously recorded
as unanswerable: the spelling. Live `county_restriction` reads
"Mercer County", and GET /markets/counties?state=NJ reads "Mercer County" -
the suffix is on both sides, so the controlled list and the restriction match
each other exactly. §6 keeps a check that fails loudly if they are ever made
to disagree.

AND IT IS A RATE, NOT A PROGRAM, THAT THE COUNTY DECIDES HERE. Live PSE&G
publishes each of residential and lmi TWICE: unrestricted at 20.0 / 25.0, and
restricted to three counties at 20.01. So both programs are available to
anyone, and the county changes what they are worth. county_decides_options()
is true either way - it compares programs AND their rates - and withholding
the cards until it is answered is what stops UBS quoting a rate the customer
may not be entitled to.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ubs_test_db  # noqa: F401  - throwaway database; see test/_ubs_test_db.py

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from contextlib import contextmanager

import seed
from app import app
from db import execute, init_db, query, query_one
from services.perch import adapter, markets, workflow
from services.perch import self_attestation_rules as sa_rules
from services.perch.errors import PerchValidationError
from services.perch.mock_client import PerchMockClient
import services.perch.mock_client as mock_client

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

INCOME = sa_rules.SOURCE_QUALIFYING_INCOME
ASSIST = sa_rules.SOURCE_ASSISTANCE_PROGRAMS

NJ_ZIP = "07102"
NJ_UTILITY = "pse-g-nj"

_RESULTS = []


def check(label, ok):
    _RESULTS.append((label, bool(ok)))
    print(f"  [{'PASS' if ok else 'FAIL'}] {label}")


def section(title):
    print("\n" + "=" * 72)
    print(title)
    print("=" * 72)


@contextmanager
def env(**values):
    """Set process-wide env vars and restore them. UBS_MARKETS and
    PERCH_API_VERSION change every suite that runs after this one."""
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


# ── THE COUNTIES THE LIVE RESTRICTION NAMES ─────────────────────────────────
#
# CONFIRMED 2026-11-24: live PSE&G 07102 restricts its 20.01% residential and
# lmi entries to exactly these three, spelled exactly like this. Read from the
# fixture rather than retyped, so this cannot drift away from the capacity the
# rest of the suite runs on.
def _restricted_counties():
    return tuple(sorted({
        county
        for entry in mock_client._V2_FIXTURES["071"]["project_details"]
        for county in (entry.get("county_restriction") or ())}))


_RESTRICTED_COUNTIES = _restricted_counties()


def main():
    before_markets = os.environ.get("UBS_MARKETS")
    before_version = os.environ.get("PERCH_API_VERSION")
    try:
        _main()
    finally:
        markets.set_client_factory(None)
        markets.invalidate()
        for key, value in (("UBS_MARKETS", before_markets),
                           ("PERCH_API_VERSION", before_version)):
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _main():
    init_db(reset=True)
    seed.seed()
    markets.set_client_factory(PerchMockClient)
    markets.invalidate()

    # No fixture is substituted. "071" reproduces the live PSE&G 07102
    # response entry for entry, so what follows is the shape staging returns.
    check("the capacity this suite runs on is the live PSE&G 07102 shape",
          mock_client._V2_FIXTURES["071"]["utility_slug"] == NJ_UTILITY
          and len(_RESTRICTED_COUNTIES) == 3)

    c = app.test_client()
    rep = {"Authorization": "Bearer " + c.post(
        "/api/auth/signin", json={"email": "charlie@daltonsolar.com",
                                  "password": "RepPass1!"}).get_json()["token"]}

    with env(PERCH_API_MODE="mock", PERCH_API_VERSION="v2",
             UBS_MARKETS="NY,VA,MN,NJ,MD"):
        markets.invalidate()

        # ════════════════════════════════════════════════════════════════
        section("1. NJ / PSE&G / 07102 - THE SCREEN THE REP SAW")
        # ════════════════════════════════════════════════════════════════
        body = c.post("/api/perch/enrollments/capacity", headers=rep,
                      json={"email": "nj-county@example.com",
                            "zip_code": NJ_ZIP,
                            "utility_name": NJ_UTILITY}).get_json()
        eid = (body or {}).get("enrollment_id")
        check("an NJ enrollment is created for this ZIP and utility",
              eid is not None)

        with app.app_context():
            model = adapter.capacity_model_for(adapter.latest_capacity_check(eid))
            check("Perch returned more than one program at this location",
                  [p["customer_type"] for p in adapter.available_programs(model)]
                  == ["Residential", "LMI"])
            check("  ...and the county decides something about them",
                  adapter.county_decides_options(model) is True)
            # LIVE SHAPE: what the county decides here is the RATE, not which
            # programs exist. Both are available unrestricted; the restricted
            # entries re-offer the same two at 20.01. Asserted explicitly
            # because it is the live case and it is the less obvious one - a
            # fix that only handled "restricted capacity is the only
            # capacity" would pass every other check in this section.
            unrestricted = adapter.available_programs(
                model, include_restricted=False)
            check("  ...and it is a RATE it decides, not a program",
                  [p["customer_type"] for p in unrestricted]
                  == ["Residential", "LMI"])
            check("  ...so the restricted entries add rates the rep would "
                  "otherwise never be offered",
                  sorted(p["savings_percents"] for p in unrestricted)
                  != sorted(p["savings_percents"] for p in
                            adapter.available_programs(model)))

            # BOTH halves of the contradiction, from one capacity row.
            try:
                adapter.resolve_customer_type(model, requested=None, county=None)
                ambiguous = ""
            except PerchValidationError as e:
                ambiguous = str(e)
            check("the enroll validator still reports the ambiguity it sees",
                  "more than one available program" in ambiguous
                  and "Residential" in ambiguous)

        prog = c.get(f"/api/perch/enrollments/{eid}/programs",
                     headers=rep).get_json()
        check("/programs withholds the programs until the county is known",
              prog["awaiting_county"] is True
              and prog["available_programs"] == [])
        check("  ...and says the county is required",
              prog["county_required"] is True)
        check("  ...and publishes the county list the control needs",
              len(prog["county_options"]) > 1
              and all(isinstance(x, str) and x for x in prog["county_options"]))
        check("  ...sourced from Perch, not from a local table",
              prog["county_source"] == "perch")
        check("  ...with no county answered yet",
              prog["selected_county"] is None)
        check("the restricted counties are IN that list, so they are reachable",
              all(x in prog["county_options"] for x in _RESTRICTED_COUNTIES))

        # ════════════════════════════════════════════════════════════════
        section("2. ANSWERING IT IS WHAT MAKES THE CARDS APPEAR")
        # ════════════════════════════════════════════════════════════════
        inside = _RESTRICTED_COUNTIES[0]          # live: Burlington County
        r = c.post(f"/api/perch/enrollments/{eid}/county", headers=rep,
                   json={"county": inside})
        check(f"the county route accepts a restricted county ({inside})",
              r.status_code == 200)
        prog = c.get(f"/api/perch/enrollments/{eid}/programs",
                     headers=rep).get_json()
        check("the county is no longer outstanding",
              prog["awaiting_county"] is False
              and prog["selected_county"] == inside)
        check("BOTH programs are now offered",
              [p["customer_type"] for p in prog["available_programs"]]
              == ["Residential", "LMI"])
        check("  ...and the rep is asked to choose between them",
              prog["selection_required"] is True)
        inside_rates = {p["customer_type"]: sorted(p["savings_percents"])
                        for p in prog["available_programs"]}
        check("  ...each carrying the restricted rate ALONGSIDE the open one",
              inside_rates == {"Residential": [20.0, 20.01],
                               "LMI": [20.01, 25.0]})
        check("  ...and no rate is owed yet, because no program is chosen",
              prog["savings_selection_required"] is False)
        # The rate decision belongs to the CHOSEN program, so it appears only
        # once one is chosen - which in this county means it appears at all,
        # for the first time in New Jersey.
        c.post(f"/api/perch/enrollments/{eid}/program", headers=rep,
               json={"customer_type": "LMI"})
        chosen = c.get(f"/api/perch/enrollments/{eid}/programs",
                       headers=rep).get_json()
        check("  ...and once LMI is chosen the rate becomes a second choice",
              chosen["savings_selection_required"] is True
              and sorted(chosen["savings_options"]) == [20.01, 25.0])

        with app.app_context():
            model = adapter.capacity_model_for(adapter.latest_capacity_check(eid))
            for program in ("Residential", "LMI"):
                try:
                    adapter.resolve_customer_type(model, requested=program,
                                                  county=inside)
                    resolved = True
                except PerchValidationError:
                    resolved = False
                check(f"  {program} can actually be enrolled in {inside}",
                      resolved)
            try:
                adapter.resolve_savings_percent(model, "LMI", county=inside,
                                                selected=20.01)
                rate_ok = True
            except PerchValidationError:
                rate_ok = False
            check("  ...and the restricted 20.01 rate is accepted there",
                  rate_ok)

        # ════════════════════════════════════════════════════════════════
        section("3. THE RESTRICTION IS NOT BYPASSED")
        # ════════════════════════════════════════════════════════════════
        # LIVE SHAPE: both programs exist unrestricted, so what a non-matching
        # county loses is the 20.01 RATE, not a program. The restriction must
        # hold on exactly that.
        outside = next(x for x in prog["county_options"]
                       if x not in _RESTRICTED_COUNTIES)
        r = c.post(f"/api/perch/enrollments/{eid}/county", headers=rep,
                   json={"county": outside})
        check(f"the county can be corrected ({outside})", r.status_code == 200)
        after = c.get(f"/api/perch/enrollments/{eid}/programs",
                      headers=rep).get_json()
        check("both programs are still offered - they are unrestricted",
              [p["customer_type"] for p in after["available_programs"]]
              == ["Residential", "LMI"])
        check("  ...but the restricted RATE is gone from both",
              {p["customer_type"]: sorted(p["savings_percents"])
               for p in after["available_programs"]}
              == {"Residential": [20.0], "LMI": [25.0]})
        check("  ...so no rate choice is demanded any more",
              after["savings_selection_required"] is False)

        with app.app_context():
            model = adapter.capacity_model_for(adapter.latest_capacity_check(eid))
            try:
                adapter.resolve_savings_percent(model, "LMI", county=outside,
                                                selected=20.01)
                leaked = True
            except PerchValidationError:
                leaked = False
            check("  ...and the restricted rate is REFUSED there",
                  leaked is False)
            check("  ...while the open rate for that county resolves",
                  adapter.resolve_savings_percent(
                      model, "LMI", county=outside, selected=25.0)[0] == 25.0)

        r = c.post(f"/api/perch/enrollments/{eid}/county", headers=rep,
                   json={"county": "Kings County"})
        check("a county Perch never published is refused", r.status_code == 400)
        r = c.post(f"/api/perch/enrollments/{eid}/county", headers=rep,
                   json={"county": "essex county"})
        check("matching is case-insensitive, and Perch's spelling is stored",
              r.status_code == 200
              and (r.get_json() or {}).get("selected_county") == "Essex County")

        # ════════════════════════════════════════════════════════════════
        section("4. A MARKET WITH NO COUNTY RESTRICTIONS IS UNAFFECTED")
        # ════════════════════════════════════════════════════════════════
        # Every v1 location and most v2 ones. The county question must not
        # appear, and the programs must be offered the moment capacity is
        # known - which is what this screen has always done.
        for state, zip_code, utility in (
                ("NY", "13348", "national-grid-ny"),
                ("VA", "24588", "dominion-energy-va")):
            b = c.post("/api/perch/enrollments/capacity", headers=rep,
                       json={"email": f"nocounty-{state}@example.com",
                             "zip_code": zip_code,
                             "utility_name": utility}).get_json()
            other = (b or {}).get("enrollment_id")
            check(f"{state}: an enrollment is created", other is not None)
            p = c.get(f"/api/perch/enrollments/{other}/programs",
                      headers=rep).get_json()
            check(f"  {state}: no county is required",
                  p["county_required"] is False
                  and p["awaiting_county"] is False)
            check(f"  {state}: no county list is fetched for it",
                  p["county_options"] == [] and p["county_source"] is None)
            check(f"  {state}: the programs are offered immediately",
                  isinstance(p["available_programs"], list))
            with app.app_context():
                m = adapter.capacity_model_for(
                    adapter.latest_capacity_check(other))
                check(f"  {state}: and the capacity itself has no restrictions",
                      m.has_county_restrictions() is False)

        # ════════════════════════════════════════════════════════════════
        section("4b. THIS WAS NEVER AN NJ DEFECT - MINNESOTA HITS IT TOO")
        # ════════════════════════════════════════════════════════════════
        # The Minnesota capacity Perch publishes for 554xx carries
        # county-restricted residential entries of its own (CONFIRMED
        # 2026-11-22). So the same dead end was reachable in Minnesota, which
        # shipped to staging first: NOT a market-specific bug, and the reason
        # the fix is driven entirely by the capacity response. Asserted here
        # so a fix that only worked for the reported market would fail.
        b = c.post("/api/perch/enrollments/capacity", headers=rep,
                   json={"email": "mn-county@example.com",
                         "zip_code": "55412",
                         "utility_name": "xcel-energy-mn"}).get_json()
        mn_eid = (b or {}).get("enrollment_id")
        check("MN: an enrollment is created", mn_eid is not None)
        with app.app_context():
            m = adapter.capacity_model_for(adapter.latest_capacity_check(mn_eid))
            check("MN: this location's capacity IS county-restricted",
                  m.has_county_restrictions() is True)
            check("  MN: and the county decides what it offers",
                  adapter.county_decides_options(m) is True)
        p = c.get(f"/api/perch/enrollments/{mn_eid}/programs",
                  headers=rep).get_json()
        check("MN: so the same county question is asked",
              p["county_required"] is True and p["awaiting_county"] is True)
        check("  MN: with MN's own county list, from Perch",
              len(p["county_options"]) > 1 and p["county_source"] == "perch"
              and all("County" in x or x for x in p["county_options"]))
        mn_county = p["county_options"][0]
        r = c.post(f"/api/perch/enrollments/{mn_eid}/county", headers=rep,
                   json={"county": mn_county})
        check(f"  MN: answering it is accepted ({mn_county})",
              r.status_code == 200)
        p = c.get(f"/api/perch/enrollments/{mn_eid}/programs",
                  headers=rep).get_json()
        check("  MN: and the programs are then offered",
              p["awaiting_county"] is False
              and len(p["available_programs"]) >= 1)
        check("  MN: through the same fields the same control reads",
              p["selected_county"] == mn_county
              and p["county_required"] is True)

        # ════════════════════════════════════════════════════════════════
        section("5. THE QUALIFICATION PAYLOAD NAMES THE ASSISTANCE ROUTE")
        # ════════════════════════════════════════════════════════════════
        # This is the one field the MD confirmation needs: WHICH route is the
        # assistance one. Without it the form cannot tell "this market
        # publishes no programs" from "programs are not this route's
        # question", and saying "qualifies through an assistance program" on
        # an income attestation would be nonsense.
        import routes.perch_routes as perch_routes
        with app.app_context():
            payloads = {st: perch_routes._qualification_payload(st)
                        for st in ("NY", "VA", "MN", "NJ", "MD")}

        for st in ("NJ", "MD"):
            q = payloads[st]
            by_value = {s["value"]: s for s in q["sources"]}
            check(f"{st}: the rep chooses between two routes",
                  q["source_choice_required"] is True
                  and set(by_value) == {INCOME, ASSIST})
            check(f"  {st}: the assistance route is flagged as such",
                  by_value[ASSIST]["is_assistance"] is True)
            check(f"  {st}: and the income route is not",
                  by_value[INCOME]["is_assistance"] is False)
            check(f"  {st}: nothing is preselected",
                  q["default_sources"] == [])

        md = payloads["MD"]
        check("MD publishes lmi_programs: none",
              md["programs_rule"] == sa_rules.PROGRAMS_NONE)
        check("  ...so it publishes NO programs to pick",
              md["programs"] == [])
        check("  ...and requires one on NEITHER route",
              md["programs_required_for"] == {INCOME: False, ASSIST: False})
        check("  ...and permits one on neither either",
              md["programs_allowed_for"] == {INCOME: False, ASSIST: False})

        nj = payloads["NJ"]
        check("NJ requires a program ON THE ASSISTANCE ROUTE",
              nj["programs_rule"] == sa_rules.PROGRAMS_REQUIRED_WITH_ASSISTANCE
              and nj["programs_required_for"][ASSIST] is True)
        check("  ...and forbids one on the income route",
              nj["programs_required_for"][INCOME] is False
              and nj["programs_allowed_for"][INCOME] is False)
        check("  ...and publishes real programs for the picker",
              len(nj["programs"]) > 1
              and all(p.get("value") and p.get("label") for p in nj["programs"]))
        check("THE ASYMMETRY, in one line: NJ asks, MD does not",
              nj["programs_required_for"][ASSIST] is True
              and md["programs_required_for"][ASSIST] is False)

        # NY, VA and MN: unchanged, and none of them can reach either state.
        check("NY publishes no options at all, exactly as before",
              payloads["NY"] == {"source_choice_required": False,
                                 "sources": [], "default_sources": [],
                                 "programs_rule": None, "programs": [],
                                 "programs_required_for": {},
                                 "programs_allowed_for": {},
                                 # ...and the income answer is still owed. A
                                 # market with no published source rules has
                                 # always been an income attestation.
                                 "income_required_default": True,
                                 "income_required_for": {}})
        va = payloads["VA"]
        check("VA asks nothing: one source, so there is nothing to choose",
              va["source_choice_required"] is False
              and [s["value"] for s in va["sources"]] == [INCOME]
              and va["default_sources"] == [INCOME])
        check("  ...and its one route is not an assistance route",
              all(s["is_assistance"] is False for s in va["sources"]))
        mn = payloads["MN"]
        check("MN asks nothing either: BOTH sources are required",
              mn["source_choice_required"] is False
              and sorted(mn["default_sources"]) == sorted([ASSIST, INCOME]))
        check("  ...and its program is derived from the proof document",
              mn["programs_rule"] == sa_rules.PROGRAMS_DERIVED_FROM_PROOF_DOC
              and mn["programs"] == []
              and mn["programs_allowed_for"] == {INCOME: False, ASSIST: False})
        check("  ...so MN's proof-doc types never become a program picker",
              mn["programs"] == [])

        # BGE's proof-document types are a DIFFERENT list, and stay one.
        with app.app_context():
            md_docs = markets.proof_doc_source_types("baltimore-gas-electric")
        check("BGE does publish proof-document types", len(md_docs) > 0)
        check("  ...and not one of them reaches the self-attestation picker",
              md["programs"] == []
              and not set(_values(md_docs)) & set(_values(md["programs"])))

    # ════════════════════════════════════════════════════════════════════
    section("6. THE RULE IS PERCH'S VOCABULARY, NOT A MARKET NAME")
    # ════════════════════════════════════════════════════════════════════
    check("is_assistance_source answers for the assistance source type",
          sa_rules.is_assistance_source(ASSIST) is True)
    check("  ...and for nothing else",
          sa_rules.is_assistance_source(INCOME) is False
          and sa_rules.is_assistance_source("") is False
          and sa_rules.is_assistance_source(None) is False)
    check("  ...and it needs no market, no options and no state",
          sa_rules.is_assistance_source(ASSIST) is True)

    rules_src = _code_only_py(os.path.join(
        ROOT, "services", "perch", "self_attestation_rules.py"))
    check("the rules module still names no market",
          not any(tok in rules_src for tok in
                  ("Maryland", "New Jersey", "Minnesota", "Virginia",
                   '"MD"', "'MD'", '"NJ"', "'NJ'")))

    js = _code_only(os.path.join(ROOT, "static", "js", "app.js"))
    start = js.find("function countyChoiceHtml")
    end = js.find("function savingsChoiceHtml")
    county_js = js[start:end]
    check("the county renderer exists", start != -1 and end > start)
    check("  ...and names no state, utility or county",
          not any(tok in county_js for tok in
                  ("'NJ'", '"NJ"', "New Jersey", "Maryland", "pse-g",
                   "Essex", "Albany", "baltimore")))
    check("  ...and reads only what the server published",
          all(tok in county_js for tok in
              ("county_required", "county_options", "selected_county")))
    check("the dead pointer to the Availability step is gone from app.js",
          "County field is on the Availability step" not in js)

    # The hazard recorded in the module docstring: if a restriction spelling
    # and the county list ever stop agreeing, this fails rather than silently
    # hiding a program.
    with app.app_context(), env(UBS_MARKETS="NY,VA,MN,NJ,MD"):
        markets.set_client_factory(PerchMockClient)
        markets.invalidate()
        nj_counties = (markets.counties("NJ") or {}).get("counties") or []
    check("every county this fixture restricts to is a county Perch publishes",
          all(x in nj_counties for x in _RESTRICTED_COUNTIES))
    check("  ...so a restricted program is reachable by its own county",
          all(any(c.strip().lower() == x.lower() for c in nj_counties)
              for x in _RESTRICTED_COUNTIES))

    # ════════════════════════════════════════════════════════════════════
    section("7. THE COUNTY FIELD IS STILL DECLARED SERVER-SIDE")
    # ════════════════════════════════════════════════════════════════════
    # The capacity_result descriptor is NOT changed by this fix. It is the
    # server's statement that the question applies, it is what
    # county_decides_options drives, and the resume path still renders it.
    # Removing it to "clean up" would move the rule into the browser.
    check("workflow still declares the field when the county decides",
          workflow.county_field_required(
              {"capacity_entries": None,
               "project_details":
                   mock_client._V2_FIXTURES["071"]["project_details"]}) is True)
    check("  ...and not when it does not",
          workflow.county_field_required(
              {"project_details": mock_client._v2_details(
                  residential=[mock_client._v2_entry(
                      "residential", True, 100, [5.0])])}) is False)
    wf_src = _code_only_py(os.path.join(ROOT, "services", "perch",
                                        "workflow.py"))
    check("workflow.py still does NOT import the markets layer",
          not any(("markets" in line and "perch" in line)
                  for line in wf_src.splitlines()
                  if line.strip().startswith(("import ", "from "))))

    _income_route_section(c, rep)

    failed = [label for label, ok in _RESULTS if not ok]
    print("\n" + "=" * 72)
    print(f"{len(_RESULTS) - len(failed)}/{len(_RESULTS)} checks passed")
    if failed:
        for label in failed:
            print("  FAIL " + label)
        raise AssertionError(f"{len(failed)} check(s) failed")


#: Everything the stubbed Perch client was handed, newest last.
_SENT = []
_REAL_CALL = adapter._call_with_refresh
_STUB_BASE = ("https://staging.api.perchenergy.com/affiliate_partners/v2"
              "/enrollments")


class _CapturingClient:
    """Perch stubbed at the CLIENT boundary, so the adapter runs for real and
    what it would have put on the wire is readable."""

    def submit_self_attestation(self, token, entry):
        _SENT.append(dict(entry))
        return {"next_step_url": _STUB_BASE + "/lmi/self_attestation/accept",
                "document_available": True,
                "raw": {"self_attestation": {"url": "https://s3/presigned"}}}

    def accept_self_attestation(self, token, metadata):
        return {"next_step_url": _STUB_BASE + "/contracts", "message": "ok"}


@contextmanager
def _stubbed_client():
    def fake(eid, uid, op, path, method, meta, fn, files=None):
        return fn(_CapturingClient(), "stub-token"), False, 1
    adapter._call_with_refresh = fake
    try:
        yield
    finally:
        adapter._call_with_refresh = _REAL_CALL


def _income_route_section(c, rep):
    """§8 - THE INCOME QUESTION BELONGS TO THE INCOME ROUTE.

    Driven through the real HTTP route, so what is asserted is what the
    browser would actually get back. The attestation is submitted for a REAL
    enrollment per market, because the route reads the enrollment's state, its
    utility account and its county.
    """
    section("8. THE INCOME QUESTION BELONGS TO THE INCOME ROUTE")

    import routes.perch_routes as perch_routes

    with env(PERCH_API_MODE="mock", PERCH_API_VERSION="v2",
             UBS_MARKETS="NY,VA,MN,NJ,MD"):
        markets.set_client_factory(PerchMockClient)
        markets.invalidate()
        _income_route_checks(c, rep, perch_routes)


def _income_route_checks(c, rep, perch_routes):

    SA = "/lmi/self-attestation"
    ENROLL = {"NY": ("13348", "national-grid-ny"),
              "VA": ("24588", "dominion-energy-va"),
              "MN": ("55412", "xcel-energy-mn"),
              "NJ": (NJ_ZIP, NJ_UTILITY),
              "MD": ("21201", "baltimore-gas-electric")}
    # Each state's county is read from the SAME controlled list the route
    # validates against - the market for NJ/VA/MN/MD, the local reference
    # table for NY - rather than retyped here. A county that is merely
    # plausible gets refused before any of this is exercised.
    with app.app_context():
        COUNTY = {}
        for st in ("VA", "MN", "NJ", "MD"):
            COUNTY[st] = ((markets.counties(st) or {}).get("counties")
                          or [None])[0]
        ny = query_one("SELECT name FROM ny_counties WHERE is_active = 1 "
                       "ORDER BY name LIMIT 1")
        COUNTY["NY"] = ny["name"] if ny else None
    check("a valid county is available for every market under test",
          all(COUNTY.get(st) for st in ("NY", "VA", "MN", "NJ", "MD")))

    made = {}

    def enrollment_for(state):
        """A fresh enrollment, with the account number the route requires."""
        key = (state, len(made.get(state, [])))
        zip_code, utility = ENROLL[state]
        body = c.post("/api/perch/enrollments/capacity", headers=rep,
                      json={"email": f"income-{state}-{key[1]}@example.com",
                            "zip_code": zip_code,
                            "utility_name": utility}).get_json()
        eid = (body or {}).get("enrollment_id")
        made.setdefault(state, []).append(eid)
        # WHAT CUSTOMER & BILL WOULD HAVE LEFT BEHIND.
        #
        # The attestation route reads the market from the enrollment's SERVICE
        # ADDRESS (_enrollment_state), and the rep reaches Eligibility only
        # after Customer & Bill has written one. A capacity check alone leaves
        # service_address_id null, and the route then falls back to its
        # single-market behaviour - which is correct, and is also why this
        # fixture has to supply the address: without it every market below
        # would be tested as New York.
        #
        # Synthetic values throughout. They belong to nobody.
        with app.app_context():
            row = query_one("SELECT customer_id, utility_account_id "
                            "FROM enrollments WHERE id = ?", (eid,))
            cid = row["customer_id"] if row else None
            if not cid:
                execute("INSERT INTO customers (first_name, last_name, email) "
                        "VALUES (?, ?, ?)",
                        ("Test", "Person",
                         f"income-{state}-{key[1]}@example.com"))
                cid = query_one("SELECT id FROM customers "
                                "ORDER BY id DESC LIMIT 1")["id"]
                execute("UPDATE enrollments SET customer_id = ? WHERE id = ?",
                        (cid, eid))
            execute("INSERT INTO service_addresses "
                    "(customer_id, street, city, state, zip) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (cid, "1 Test Street", "Testville", state, zip_code))
            addr = query_one("SELECT id FROM service_addresses "
                             "WHERE customer_id = ? ORDER BY id DESC LIMIT 1",
                             (cid,))
            addr_id = addr["id"] if addr else None
            execute("UPDATE enrollments SET service_address_id = ?, "
                    "service_county = NULL WHERE id = ?", (addr_id, eid))
            # The route refuses without an account number, which Customer &
            # Bill would also have captured by now. Synthetic.
            acct_id = row["utility_account_id"] if row else None
            if acct_id:
                execute("UPDATE utility_accounts SET account_number = ? "
                        "WHERE id = ?", ("1234567890", acct_id))
            else:
                execute("INSERT INTO utility_accounts (customer_id, "
                        "service_address_id, utility_name, account_number) "
                        "VALUES (?, ?, ?, ?)",
                        (cid, addr_id, utility, "1234567890"))
                acct = query_one("SELECT id FROM utility_accounts "
                                 "WHERE customer_id = ? ORDER BY id DESC "
                                 "LIMIT 1", (cid,))
                execute("UPDATE enrollments SET utility_account_id = ? "
                        "WHERE id = ?", (acct["id"] if acct else None, eid))
        return eid

    def submit(state, **payload):
        """POST the attestation and return (status_code, body, sent_entry)."""
        eid = enrollment_for(state)
        _SENT.clear()
        payload.setdefault("occupancy", 3)
        payload.setdefault("county", COUNTY[state])
        with _stubbed_client():
            r = c.post(f"/api/perch/enrollments/{eid}{SA}", headers=rep,
                       json=payload)
        return r.status_code, (r.get_json() or {}), (_SENT[-1] if _SENT else None)

    # ── NJ assistance: accepted with NO income answer at all ───────────────
    code, body, sent = submit(
        "NJ", lmi_source_selection=[ASSIST],
        lmi_programs=["self_attestation_comfort_partners"])
    check("NJ assistance is ACCEPTED with no income answer - THE DEFECT",
          code == 200)
    check(f"  ...rather than refused ({body.get('error')!r})",
          "error" not in body)
    check("  ...and the route reached Perch with the chosen source",
          sent is not None and sent.get("lmi_source_selection") == [ASSIST])
    check("  ...and the chosen program",
          sent is not None
          and sent.get("lmi_programs") == ["self_attestation_comfort_partners"])
    check("  ...and NO status key - NJ publishes no status field",
          sent is not None and "status" not in sent)
    check("  ...and no income verdict is invented anywhere in the payload",
          sent is not None and "qualifies" not in sent)

    # A supplied income answer on that route is simply not needed; the route
    # must not start requiring one because the browser happened to send it.
    code, body, sent = submit(
        "NJ", lmi_source_selection=[ASSIST],
        lmi_programs=["self_attestation_snap"], qualifies=True)
    check("  ...and an income answer sent anyway is harmless", code == 200)
    check("    ...still never forwarded as status",
          sent is not None and "status" not in sent)

    # ── NJ assistance still requires a PROGRAM ─────────────────────────────
    code, body, _ = submit("NJ", lmi_source_selection=[ASSIST])
    check("NJ assistance without a program is still refused", code == 400)
    check("  ...and the message is about the PROGRAM, not about income",
          "assistance program" in (body.get("error") or "").lower()
          and "income" not in (body.get("error") or "").lower())

    # ── NJ income: the income question is still enforced ───────────────────
    code, body, _ = submit("NJ", lmi_source_selection=[INCOME])
    check("NJ income WITHOUT an income answer is refused", code == 400)
    check("  ...with the income message",
          "income" in (body.get("error") or "").lower())

    code, body, sent = submit("NJ", lmi_source_selection=[INCOME],
                              qualifies=True)
    check("NJ income WITH the answer is accepted", code == 200)
    check("  ...the income route reaches Perch",
          sent is not None and sent.get("lmi_source_selection") == [INCOME])
    check("  ...with NO lmi_programs on an income attestation",
          sent is not None and "lmi_programs" not in sent)
    check("  ...and no status", sent is not None and "status" not in sent)

    code, body, sent = submit("NJ", lmi_source_selection=[INCOME],
                              qualifies=False)
    check("NJ income with a NEGATIVE answer still hard-stops",
          code == 200 and body.get("not_qualified") is True)
    check("  ...and no Perch call is made for it", sent is None)

    # ── A bad route is refused BEFORE the income question ──────────────────
    # This is the ordering the fix depends on: the route is resolved first,
    # because it decides whether there is an income answer to require.
    code, body, _ = submit("NJ", lmi_source_selection=[])
    check("NJ with no route chosen is refused for the ROUTE", code == 400)
    check("  ...and told to choose one, not to confirm an income level",
          "qualifies" in (body.get("error") or "").lower()
          or "how this household qualifies"
             in (body.get("error") or "").lower())
    # A client asking for BOTH routes in a single_source_type market is
    # NARROWED to one, not refused: resolve_sources() returns picked[:1] so
    # exactly one source reaches Perch, which is what the market requires.
    # Recorded as the behaviour it is, because it is not obvious: the browser
    # can only ever send one, so this is the tampered/buggy-client path, and
    # what matters is that two never reach the wire.
    code, body, sent = submit("NJ", lmi_source_selection=[INCOME, ASSIST],
                              qualifies=True)
    check("NJ with BOTH routes sends exactly ONE - single_source_type",
          code == 200 and sent is not None
          and len(sent.get("lmi_source_selection") or []) == 1)
    check("  ...and it is the first of the two, not a guess at both",
          sent is not None and sent.get("lmi_source_selection") == [INCOME])

    # ── MD assistance: no programs, no income, never status ────────────────
    code, body, sent = submit("MD", lmi_source_selection=[ASSIST])
    check("MD assistance is accepted with no program and no income answer",
          code == 200)
    check("  ...the route reaches Perch",
          sent is not None and sent.get("lmi_source_selection") == [ASSIST])
    check("  ...and NEVER lmi_programs",
          sent is not None and "lmi_programs" not in sent)
    check("  ...and NEVER status", sent is not None and "status" not in sent)
    code, body, sent = submit("MD", lmi_source_selection=[ASSIST],
                              lmi_programs=["self_attestation_snap"])
    check("MD refuses programs on either route", code == 400)
    code, body, sent = submit("MD", lmi_source_selection=[INCOME])
    check("MD income WITHOUT an income answer is refused", code == 400)
    code, body, sent = submit("MD", lmi_source_selection=[INCOME],
                              qualifies=True)
    check("  ...and accepted with it", code == 200)
    check("    ...still no lmi_programs and no status",
          sent is not None and "lmi_programs" not in sent
          and "status" not in sent)

    # ── NY, VA, MN: the income answer is STILL required ────────────────────
    code, body, _ = submit("NY")
    check("NY still refuses an attestation with no status", code == 400)
    code, body, sent = submit("NY", status="accepted")
    check("  ...and still sends status accepted",
          code == 200 and sent is not None and sent.get("status") == "accepted")

    code, body, _ = submit("VA")
    check("VA still refuses an attestation with no income answer", code == 400)
    code, body, sent = submit("VA", qualifies=True)
    check("  ...and still sends qualifying income, with no status",
          code == 200 and sent is not None
          and sent.get("lmi_source_selection") == [INCOME]
          and "status" not in sent)

    # MINNESOTA IS THE ONE THAT MATTERS MOST. It requires BOTH sources, so the
    # assistance source IS in force there - and must NOT be read as "an
    # assistance route, therefore no income question".
    code, body, _ = submit("MN")
    check("MN still refuses an attestation with no income answer", code == 400)
    check("  ...with the income message, not a route message",
          "income" in (body.get("error") or "").lower())
    code, body, sent = submit("MN", qualifies=True)
    check("  ...and accepted with it", code == 200)
    check("  ...still sending BOTH source types",
          sent is not None
          and sorted(sent.get("lmi_source_selection") or []) == sorted([ASSIST,
                                                                        INCOME]))
    check("  ...and no lmi_programs: MN derives them from the proof document",
          sent is not None and "lmi_programs" not in sent)
    check("  ...and no status", sent is not None and "status" not in sent)
    # Narrowing MN to one source is not the rep's to do, and must not turn the
    # income question off.
    code, body, sent = submit("MN", lmi_source_selection=[ASSIST],
                              qualifies=True)
    check("MN cannot be narrowed to the assistance source alone",
          code == 200 and sent is not None
          and sorted(sent.get("lmi_source_selection") or []) == sorted([ASSIST,
                                                                        INCOME]))
    code, body, _ = submit("MN", lmi_source_selection=[ASSIST])
    check("  ...and asking for it does NOT excuse the income answer",
          code == 400 and "income" in (body.get("error") or "").lower())

    # ── THE PREDICATE ITSELF ───────────────────────────────────────────────
    with app.app_context():
        opts = {st: perch_routes._self_attestation_options_or_error(st)[0]
                for st in ("NY", "VA", "MN", "NJ", "MD")}
    check("NY publishes no options, and the answer is required anyway",
          opts["NY"] is None
          and sa_rules.requires_income_answer(opts["NY"]) is True)
    check("VA requires it", sa_rules.requires_income_answer(opts["VA"]) is True)
    check("MN requires it, on either source or none",
          all(sa_rules.requires_income_answer(opts["MN"], ch) is True
              for ch in (None, [INCOME], [ASSIST], [INCOME, ASSIST])))
    for st in ("NJ", "MD"):
        check(f"{st} requires it on the income route",
              sa_rules.requires_income_answer(opts[st], [INCOME]) is True)
        check(f"  {st} does NOT on the assistance route",
              sa_rules.requires_income_answer(opts[st], [ASSIST]) is False)
    check("an options body naming no sources at all FAILS CLOSED",
          sa_rules.requires_income_answer({"source_types": [],
                                           "required": []}) is True)

    # ── THE PAYLOAD THE FORM BUILDS, AND THE GATE ──────────────────────────
    with app.app_context():
        q = {st: perch_routes._qualification_payload(st)
             for st in ("NY", "VA", "MN", "NJ", "MD")}
    check("NY's payload says the income answer is required",
          q["NY"]["income_required_default"] is True)
    check("VA's and MN's too",
          q["VA"]["income_required_default"] is True
          and q["MN"]["income_required_default"] is True)
    for st in ("NJ", "MD"):
        check(f"{st}'s is per-route, and the default asks for nothing",
              q[st]["income_required_default"] is False
              and q[st]["income_required_for"] == {INCOME: True, ASSIST: False})

    # ── AND THE ORDER, IN THE SOURCE ───────────────────────────────────────
    # The income block must come AFTER the route is resolved. Asserted on the
    # source because the behavioural checks above would also pass if the two
    # were independent, and they are not: the income block reads the route.
    route_src = _code_only_py(os.path.join(ROOT, "routes", "perch_routes.py"))
    i_route = route_src.find("sa_options, sa_err = "
                             "_self_attestation_options_or_error(state)")
    i_income = route_src.find("needs_income = sa_rules.requires_income_answer")
    check("the route is resolved before the income answer is required",
          i_route != -1 and i_income != -1 and i_route < i_income)
    check("  ...and it is resolved exactly once",
          route_src.count("sa_options, sa_err = "
                          "_self_attestation_options_or_error(state)") == 1)

    rules_src = _code_only_py(os.path.join(
        ROOT, "services", "perch", "self_attestation_rules.py"))
    check("requires_income_answer names no market",
          "def requires_income_answer" in rules_src
          and not any(t in rules_src for t in ("Maryland", "New Jersey",
                                               '"NJ"', "'NJ'", '"MD"', "'MD'")))

    # ════════════════════════════════════════════════════════════════════
    section("9. TWO COUNTY REQUIREMENTS, NOT ONE")
    # ════════════════════════════════════════════════════════════════════
    #
    # REPORTED (BGE / MD / 21201): the capacity there is unrestricted, so
    # Customer & Bill correctly never asks for a county - and the rep then
    # could not complete the self-attestation, which needs one regardless.
    #
    #   CAPACITY needs a county only where Perch restricts capacity by
    #   county, because then it decides which programs or rates exist.
    #   SELF-ATTESTATION needs one always: the attestation Perch stores
    #   carries a county and the income limit is read against it.
    #
    # Conflating the two is what hid this. The server already keeps them
    # apart and this pins that it does; the control that asks for it on
    # Eligibility is driven in test/sa_county_state_harness.js.

    ref_path = "/lmi/self-attestation/reference"

    def reference_for(eid):
        return c.get(f"/api/perch/enrollments/{eid}{ref_path}",
                     headers=rep).get_json() or {}

    # ── the reported enrollment ────────────────────────────────────────────
    md = enrollment_for("MD")
    prog = c.get(f"/api/perch/enrollments/{md}/programs",
                 headers=rep).get_json()
    check("MD 21201: capacity needs NO county - it is unrestricted",
          prog["county_required"] is False
          and prog["awaiting_county"] is False)
    check("  ...and the programs are offered without one",
          len(prog["available_programs"]) >= 1)
    ref = reference_for(md)
    check("  ...yet the ATTESTATION still offers the county list",
          len(ref.get("counties") or []) > 1)
    check("  ...the market's own list, not the capacity restrictions",
          ref.get("counties_source") == "perch")
    check("  ...with no county bound, so the rep may choose",
          ref.get("county") is None and ref.get("county_locked") is False)
    check("  ...and nothing submitted yet",
          (ref.get("submitted") or {}).get("county") is None)
    code, body, sent = submit("MD", lmi_source_selection=[ASSIST])
    check("  ...and an attestation with a county chosen HERE is accepted",
          code == 200 and sent is not None and sent.get("county"))

    # ── the two requirements are independent, in both directions ───────────
    for state in ("NY", "VA", "MN", "NJ", "MD"):
        eid = enrollment_for(state)
        p = c.get(f"/api/perch/enrollments/{eid}/programs",
                  headers=rep).get_json()
        r = reference_for(eid)
        check(f"{state}: the attestation offers a county list either way",
              len(r.get("counties") or []) >= 1)
        check(f"  {state}: and it is this state's list, nobody else's",
              _counties_belong_to(state, r.get("counties") or []))
        check(f"  {state}: capacity's county need is separate "
              f"(capacity={p['county_required']}, attestation=always)",
              isinstance(p["county_required"], bool))

    # ── NO COUNTY LEAKS BETWEEN ENROLLMENTS, UTILITIES OR STATES ───────────
    # Consecutive enrollments, each read back in turn: every reference must
    # describe its OWN enrollment, whatever was asked for in between.
    seq = ["NJ", "MD", "NY", "MD", "VA", "NJ", "MN", "MD"]
    ids = [(st, enrollment_for(st)) for st in seq]
    leaked = []
    for st, eid in ids:
        r = reference_for(eid)
        if r.get("state") != st:
            leaked.append(f"{st}: state={r.get('state')}")
        if not _counties_belong_to(st, r.get("counties") or []):
            leaked.append(f"{st}: foreign counties")
        if r.get("county") is not None or r.get("county_locked"):
            leaked.append(f"{st}: unexpectedly bound to {r.get('county')!r}")
    check(f"{len(ids)} consecutive enrollments each describe themselves",
          not leaked)
    if leaked:
        print("      " + "; ".join(leaked[:4]))

    # One county set on ONE enrollment must not reach its neighbours.
    nj_bound = enrollment_for("NJ")
    r = c.post(f"/api/perch/enrollments/{nj_bound}/county", headers=rep,
               json={"county": _RESTRICTED_COUNTIES[0]})
    check(f"a county is set on one NJ enrollment ({_RESTRICTED_COUNTIES[0]})",
          r.status_code == 200)
    bound_ref = reference_for(nj_bound)
    check("  ...that enrollment is now BOUND to it, and read-only",
          bound_ref.get("county_locked") is True
          and bound_ref.get("county") == _RESTRICTED_COUNTIES[0]
          and bound_ref.get("counties") == [_RESTRICTED_COUNTIES[0]])
    neighbours = []
    for st, eid in ids:
        r2 = reference_for(eid)
        if r2.get("county_locked") or r2.get("county") is not None:
            neighbours.append(f"{st}/{eid}")
        if _RESTRICTED_COUNTIES[0] in (r2.get("counties") or []) \
                and st != "NJ":
            neighbours.append(f"{st}/{eid} offered the NJ county")
    check("  ...and NONE of the other enrollments is affected",
          not neighbours)
    if neighbours:
        print("      " + "; ".join(neighbours[:4]))

    # ── A COUNTY THE MARKET DOES NOT OFFER IS REFUSED ──────────────────────
    code, body, _ = submit("MD", lmi_source_selection=[ASSIST],
                           county="Essex County")      # a New Jersey county
    check("another state's county is refused on an MD attestation",
          code == 400)
    check("  ...and the rep is told to pick from the list",
          "county" in (body.get("error") or "").lower())
    code, body, _ = submit("MD", lmi_source_selection=[ASSIST],
                           county="Nowhere County")
    check("an invented county is refused too", code == 400)
    code, body, sent = submit("MD", lmi_source_selection=[ASSIST],
                              county=COUNTY["MD"].lower())
    check("the market's own county matches case-insensitively",
          code == 200)
    check("  ...and is sent AS PERCH SPELLS IT",
          sent is not None and sent.get("county") == COUNTY["MD"])

    # ── THE BOUND COUNTY WINS, AND A CONFLICT IS REFUSED ───────────────────
    eid = enrollment_for("NJ")
    c.post(f"/api/perch/enrollments/{eid}/county", headers=rep,
           json={"county": _RESTRICTED_COUNTIES[0]})
    other = next(x for x in (markets.counties("NJ") or {}).get("counties", [])
                 if x != _RESTRICTED_COUNTIES[0])
    _SENT.clear()
    with _stubbed_client():
        r = c.post(f"/api/perch/enrollments/{eid}{SA}", headers=rep,
                   json={"occupancy": 3, "county": other,
                         "lmi_source_selection": [INCOME], "qualifies": True})
    check("an attestation for a DIFFERENT county than the enrolled one is "
          "refused", r.status_code == 409)
    check("  ...naming the enrolled county, and sending nothing to Perch",
          (r.get_json() or {}).get("enrolled_county")
          == _RESTRICTED_COUNTIES[0] and not _SENT)
    _SENT.clear()
    with _stubbed_client():
        r = c.post(f"/api/perch/enrollments/{eid}{SA}", headers=rep,
                   json={"occupancy": 3,
                         "county": _RESTRICTED_COUNTIES[0],
                         "lmi_source_selection": [INCOME], "qualifies": True})
    check("  ...while the enrolled county itself is accepted",
          r.status_code == 200 and bool(_SENT))
    # And is NOT repeated in the entry. Per the v2 spec the adapter cites, the
    # county stored at enroll takes precedence over one sent here, so sending
    # it again would have UBS assert a county that has no effect. The binding
    # is honoured by being left alone, not by being echoed.
    check("  ...without repeating it, because Perch already holds it",
          _SENT and "county" not in _SENT[-1])

    # ── RESUME: the submitted county comes back, and stays changeable ──────
    for state, route, extra in (
            ("MD", ASSIST, {}),
            ("NJ", ASSIST,
             {"lmi_programs": ["self_attestation_comfort_partners"]}),
            ("NJ", INCOME, {"qualifies": True}),
            ("MD", INCOME, {"qualifies": True}),
            ("VA", None, {"qualifies": True}),
            ("MN", None, {"qualifies": True}),
            ("NY", None, {"status": "accepted"})):
        eid = enrollment_for(state)
        payload = {"occupancy": 5, "county": COUNTY[state]}
        if route:
            payload["lmi_source_selection"] = [route]
        payload.update(extra)
        _SENT.clear()
        with _stubbed_client():
            r = c.post(f"/api/perch/enrollments/{eid}{SA}", headers=rep,
                       json=payload)
        label = f"{state}/{(route or 'market-decided').split('_')[-1]}"
        check(f"{label}: the attestation is accepted", r.status_code == 200)
        back = reference_for(eid)
        sub = back.get("submitted") or {}
        check(f"  {label}: a resume returns the submitted county",
              sub.get("county") == COUNTY[state])
        check(f"  {label}: and the household size",
              str(sub.get("occupancy")) == "5")
        check(f"  {label}: the enrollment is NOT bound by attesting, so the "
              f"county stays changeable",
              back.get("county_locked") is False)
        check(f"  {label}: and the full list is still offered",
              len(back.get("counties") or []) > 1)
        if route:
            check(f"  {label}: the route is returned for the chooser",
                  (sub.get("lmi_source_selection") or []) == [route])

    # ── THE REFERENCE NAMES NO MARKET IN CODE ──────────────────────────────
    route_src2 = _code_only_py(os.path.join(ROOT, "routes", "perch_routes.py"))
    i_auth = route_src2.find("def _authoritative_county")
    auth = route_src2[i_auth:i_auth + 1200] if i_auth != -1 else ""
    check("_authoritative_county exists", i_auth != -1)
    check("  ...and decides from the enrollment, not from a market name",
          not any(t in auth for t in ("New Jersey", "Maryland", '"NJ"',
                                      "'NJ'", '"MD"', "'MD'",
                                      "baltimore", "pse-g")))


def _counties_belong_to(state, names):
    """Is every name one this state's own controlled list publishes?

    The list is fetched fresh for the state under test, so a county that
    leaked from another enrollment's state fails this rather than passing on
    a plausible-looking name.
    """
    if not names:
        return False
    with app.app_context():
        if state == "NY":
            allowed = {r["name"].strip().lower() for r in
                       query("SELECT name FROM ny_counties WHERE is_active = 1")}
        else:
            allowed = {str(n).strip().lower() for n in
                       (markets.counties(state) or {}).get("counties") or []}
    return bool(allowed) and all(
        str(n).strip().lower() in allowed for n in names)


def _values(items):
    """The `value` of each dict in a list, for set comparison."""
    out = []
    for item in items or []:
        if isinstance(item, dict):
            value = item.get("value") or item.get("source_type")
            if value:
                out.append(value)
        elif item:
            out.append(str(item))
    return out


def _code_only(path):
    from _code_only import code_only
    return code_only(open(path, encoding="utf-8").read())


def _code_only_py(path):
    from _code_only import code_only_py
    return code_only_py(open(path, encoding="utf-8").read())


if __name__ == "__main__":
    main()
