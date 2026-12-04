"""
New Jersey and Maryland: the markets where the REP chooses the route.

WHAT MAKES THESE TWO DIFFERENT FROM EVERY EARLIER MARKET

    NY  publishes no self-attestation options at all; UBS sends the documented
        single source and a `status`.
    VA  publishes ONE source type with single_source_type true - exactly one
        may be sent and there is only one it could be, so nothing is asked.
    MN  publishes BOTH as REQUIRED with single_source_type false, so both are
        sent and there is still nothing to ask.
    NJ  publishes BOTH with an EMPTY required list and single_source_type
        true: one of two may be sent and the market does not say which. The
        rep chooses - and that choice decides whether assistance programs are
        required.
    MD  publishes the same source shape as NJ and the OPPOSITE program rule:
        `lmi_programs: none`, so no program may be sent on EITHER route.

    Five markets, five combinations, no two alike. The NJ-vs-MD difference is
    the one most likely to be flattened into "handle NJ and MD the same way",
    so it is asserted as PAIRS throughout this file rather than in separate
    sections - a change that breaks the asymmetry fails on adjacent lines.

NY, VA AND MN ARE ASSERTED IN THE SAME RUN, for the usual reason: every change
this needed was to a decision all five markets share.

Perch is stubbed at the CLIENT boundary where a payload is asserted, so the
adapter builds its dict for real and a key's ABSENCE can be proven - which is
the whole point for `lmi_programs` and `status`.

EVERY NJ/MD VALUE HERE WAS READ FROM LIVE STAGING on 2026-11-23, the program
and proof-document values included.

AND THEY ARE PINNED AS LITERALS BELOW, which they were not at first. An
earlier pass derived them from the labels, and two of the thirteen NJ programs
were wrong - `self_attestation_ssi_ssdi` for a value that is actually
`self_attestation_ssi`, whose LABEL is "SSI / SSDI". Nothing in this suite
noticed, because every assertion read the fixture and asked whether the code
round-tripped it: a self-consistent fixture passes whatever it contains. So
section 5b now states the live values outright, and a fixture that drifts back
toward a convention fails there.

Run: python test/test_nj_md_enrollment.py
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
from services.perch import adapter, markets, utilities
from services.perch import self_attestation_rules as sa_rules
from services.perch.mock_client import PerchMockClient

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JS = open(os.path.join(ROOT, "static", "js", "app.js"), encoding="utf-8").read()
HTML = open(os.path.join(ROOT, "templates", "index.html"), encoding="utf-8").read()
SA_RULES_SRC = open(os.path.join(ROOT, "services", "perch",
                                 "self_attestation_rules.py"),
                    encoding="utf-8").read()

INCOME = "self_attestation_qualifying_income"
ASSIST = "self_attestation_assistance_programs"

NJ_UTILITIES = ["atlantic-city-electric", "jersey-central-power-light", "pse-g-nj"]
MD_UTILITIES = ["baltimore-gas-electric", "delmarva-power-md", "pepco-md",
                "potomac-edison-md"]

# ZIPs: real, and used only to resolve a state. Account and identifier values
# below are invented and belong to nobody.
NJ_ZIP, MD_ZIP = "07102", "21201"

SENT = []
_real_call_with_refresh = adapter._call_with_refresh
BASE = "https://staging.api.perchenergy.com/affiliate_partners/v2/enrollments"


def section(t):
    print(f"\n{'='*72}\n{t}\n{'='*72}")


def check(label, cond):
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    if not cond:
        raise AssertionError(label)


class CapturingClient:
    def submit_self_attestation(self, token, entry):
        SENT.append(dict(entry))
        return {"next_step_url": BASE + "/lmi/self_attestation/accept",
                "document_available": True,
                "raw": {"self_attestation": {"url": "https://s3/presigned"}}}

    def accept_self_attestation(self, token, metadata):
        return {"next_step_url": BASE + "/contracts", "message": "ok"}


@contextmanager
def stubbed_client():
    """Perch stubbed at the client boundary; the adapter runs for real."""
    def fake(eid, uid, op, path, method, meta, fn, files=None):
        return fn(CapturingClient(), "stub-token"), False, 1
    adapter._call_with_refresh = fake
    try:
        yield
    finally:
        adapter._call_with_refresh = _real_call_with_refresh


@contextmanager
def env(**values):
    """Set environment variables and restore them. UBS_MARKETS and
    PERCH_API_VERSION are process-wide, and a suite that leaves either set
    changes every suite that runs after it in the same pytest session."""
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
    section("1. THE ZIP RESOLVES ITS OWN STATE, AND NEVER NEW YORK")
    # ═══════════════════════════════════════════════════════════════════
    with app.app_context():
        for z, want in ((NJ_ZIP, "NJ"), ("07030", "NJ"), ("08608", "NJ"),
                        (MD_ZIP, "MD"), ("20850", "MD"), ("21701", "MD")):
            got = zip_state.state_for_zip(z)
            check(f"{z} -> {want} (got {got})", got == want)
        check("  ...and none of them resolves to NY",
              all(zip_state.state_for_zip(z) != "NY"
                  for z in (NJ_ZIP, "07030", "08608", MD_ZIP, "20850", "21701")))
        # The markets already live are untouched by a national ZIP table.
        check("NY, VA and MN ZIPs still resolve as before",
              (zip_state.state_for_zip("13348"), zip_state.state_for_zip("24588"),
               zip_state.state_for_zip("55412")) == ("NY", "VA", "MN"))

    # ═══════════════════════════════════════════════════════════════════
    section("2. UTILITIES POPULATE DYNAMICALLY, SCOPED TO THEIR MARKET")
    # ═══════════════════════════════════════════════════════════════════
    with app.app_context():
        nj = [o["value"] for o in utilities.select_options(state="NJ")]
        md = [o["value"] for o in utilities.select_options(state="MD")]
    check(f"NJ offers its three utilities (got {len(nj)})", nj == NJ_UTILITIES)
    check(f"MD offers its four utilities (got {len(md)})", md == MD_UTILITIES)
    with app.app_context():
        ny = [o["value"] for o in utilities.select_options(state="NY")]
        check(f"NY still offers exactly seven (got {len(ny)})", len(ny) == 7)
        check("  ...and no NJ or MD utility leaked into it",
              not (set(ny) & set(NJ_UTILITIES + MD_UTILITIES)))
        check("MN still offers only Xcel",
              [o["value"] for o in utilities.select_options(state="MN")]
              == ["xcel-energy-mn"])

    # THE SCREEN, through the one endpoint it calls when a ZIP is typed.
    def utility_options(zip_code):
        with env(PERCH_API_VERSION="v2"):
            markets.invalidate()
            return c.get("/api/markets/utility-options?zip=" + zip_code,
                         headers=rep).get_json()

    with env(UBS_MARKETS="NY,VA,MN,NJ,MD"):
        for z, st, want in ((NJ_ZIP, "NJ", NJ_UTILITIES),
                            (MD_ZIP, "MD", MD_UTILITIES)):
            body = utility_options(z)
            check(f"{z} resolves {st} on the enrollment screen",
                  body["state"] == st)
            check(f"  ...offering {len(want)} utilities from the market",
                  [o["value"] for o in body["options"]] == want)
            check("  ...with no gate message",
                  not body.get("message") and body["source"] != "not_enabled")
            # More than one utility, so nothing may be auto-selected for the rep.
            check("  ...and none preselected, since the market has several",
                  not body.get("auto_select"))
        check("every label is readable, with no state token in it",
              all(" NJ" not in o["label"] and " MD" not in o["label"]
                  for z in (NJ_ZIP, MD_ZIP)
                  for o in utility_options(z)["options"]))

    # Gated until named, which is what keeps production unaffected.
    with env(UBS_MARKETS="NY,VA,MN"):
        for z, st in ((NJ_ZIP, "NJ"), (MD_ZIP, "MD")):
            body = utility_options(z)
            check(f"{st} is gated when UBS_MARKETS omits it",
                  body["options"] == [] and body["source"] == "not_enabled")

    # ═══════════════════════════════════════════════════════════════════
    section("3. ACCOUNT FIELDS FOLLOW THE LIVE PUBLISHED PATTERNS")
    # ═══════════════════════════════════════════════════════════════════
    # Each utility's own formats, and the formatted alternatives above all:
    # four of the seven publish a grouped form with separators, which no
    # integer length can express. Migration 019 therefore stores NO
    # account_number_length for any of them.
    with app.app_context():
        for slug in NJ_UTILITIES + MD_UTILITIES:
            check(f"{slug}: no local length rule, so the pattern governs",
                  utilities.account_number_lengths(slug) == ())

        def acct(slug, value):
            return markets.validate_account_value(slug, "account_number", value)

        def secondary(slug, value):
            return markets.validate_account_value(
                slug, "secondary_account_identifier", value)

        # ── NJ ──
        check("ACE takes 11 digits", acct("atlantic-city-electric", "1"*11) is None)
        check("  ...and 10", acct("atlantic-city-electric", "1"*10) is None)
        check("  ...but not 9", acct("atlantic-city-electric", "1"*9) is not None)
        check("ACE Service Number is 22 digits",
              secondary("atlantic-city-electric", "1"*22) is None
              and secondary("atlantic-city-electric", "1"*21) is not None)

        check("JCP&L takes 12 digits",
              acct("jersey-central-power-light", "1"*12) is None)
        check("  ...and the grouped form with hyphens",
              acct("jersey-central-power-light", "123-456-789-012") is None)
        check("  ...and with spaces",
              acct("jersey-central-power-light", "123 456 789 012") is None)
        check("  ...but not a wrong grouping",
              acct("jersey-central-power-light", "1234-456-789-01") is not None)
        check("JCP&L Customer Number is 20 digits",
              secondary("jersey-central-power-light", "1"*20) is None)

        check("PSE&G NJ takes 11 or 10 digits",
              acct("pse-g-nj", "1"*11) is None and acct("pse-g-nj", "1"*10) is None)
        check("PSE&G NJ POD ID is PE + 18 digits",
              secondary("pse-g-nj", "PE" + "0"*18) is None)
        check("  ...the prefix is required",
              secondary("pse-g-nj", "0"*20) is not None)
        check("  ...and is case-sensitive, unlike the account number",
              secondary("pse-g-nj", "pe" + "0"*18) is not None)

        # ── MD ──
        check("BGE takes exactly 10 digits",
              acct("baltimore-gas-electric", "1"*10) is None
              and acct("baltimore-gas-electric", "1"*11) is not None)
        check("BGE Electric Choice ID is 10 digits",
              secondary("baltimore-gas-electric", "1"*10) is None)

        check("Delmarva takes 11 digits or 4-4-3",
              acct("delmarva-power-md", "1"*11) is None
              and acct("delmarva-power-md", "1234-5678-901") is None
              and acct("delmarva-power-md", "1234 5678 901") is None)
        check("Pepco takes 11 digits or 4-4-3 with spaces",
              acct("pepco-md", "1"*11) is None
              and acct("pepco-md", "1234 5678 901") is None)
        check("Potomac Edison takes 12 digits or 3-3-3-3",
              acct("potomac-edison-md", "1"*12) is None
              and acct("potomac-edison-md", "123-456-789-012") is None)

        # ── THE THIRD FIELD. Delmarva is the only one of the seven with a
        #    meter number, and the first anywhere in UBS whose meter is not
        #    numeric. ──
        def meter(slug, value):
            return markets.validate_account_value(slug, "meter_number", value)

        check("Delmarva requires a meter number",
              markets.field_is_required("delmarva-power-md", "meter_number"))
        check("  ...12 uppercase alphanumerics", meter("delmarva-power-md",
                                                       "AB12CD34EF56") is None)
        check("  ...or 3 letters then 9 digits",
              meter("delmarva-power-md", "ABC123456789") is None)
        check("  ...11 characters is refused",
              meter("delmarva-power-md", "AB12CD34EF5") is not None)
        check("  ...and lowercase is refused, as the pattern is case-sensitive",
              meter("delmarva-power-md", "ab12cd34ef56") is not None)
        check("no OTHER NJ/MD utility asks for a meter number",
              not any(markets.field_is_required(s, "meter_number")
                      for s in NJ_UTILITIES + ["baltimore-gas-electric",
                                               "pepco-md", "potomac-edison-md"]))

        # The live markets' formats, in the same run.
        check("National Grid still requires exactly 10 digits",
              utilities.account_number_lengths("national-grid-ny") == (10,))
        check("Xcel MN still has no local length rule",
              utilities.account_number_lengths("xcel-energy-mn") == ())
        check("Dominion still requires a meter number",
              markets.field_is_required("dominion-energy-va", "meter_number"))

    # ═══════════════════════════════════════════════════════════════════
    section("4. THE QUALIFICATION ROUTE — NJ AND MD ASK, THE OTHERS DO NOT")
    # ═══════════════════════════════════════════════════════════════════
    opts = {}
    with app.app_context():
        for st in ("VA", "MN", "NJ", "MD"):
            opts[st] = markets.self_attestation_options(st)

    check("NJ publishes both sources with an EMPTY required list",
          sorted(opts["NJ"]["source_types"]) == sorted([INCOME, ASSIST])
          and opts["NJ"]["required_source_types"] == [])
    check("  ...and single_source_type true", opts["NJ"]["single_source_type"])
    check("MD publishes the SAME source shape",
          sorted(opts["MD"]["source_types"]) == sorted([INCOME, ASSIST])
          and opts["MD"]["required_source_types"] == []
          and opts["MD"]["single_source_type"])

    check("so NJ requires the rep to choose",
          sa_rules.requires_source_choice(opts["NJ"]))
    check("and MD requires the rep to choose",
          sa_rules.requires_source_choice(opts["MD"]))
    check("VA does NOT - one source type, so nothing to ask",
          not sa_rules.requires_source_choice(opts["VA"]))
    check("MN does NOT - both are required, so nothing to ask",
          not sa_rules.requires_source_choice(opts["MN"]))

    # NOTHING IS AUTO-SELECTED. This is the defect the live rules exposed:
    # the old code returned source_types[0], silently attesting under
    # qualifying income because it happened to be listed first.
    check("NJ defaults to NOTHING, so no route is chosen for the rep",
          sa_rules.default_sources(opts["NJ"]) == [])
    check("MD defaults to NOTHING either",
          sa_rules.default_sources(opts["MD"]) == [])
    with app.app_context():
        check("  ...and the adapter returns nothing for NJ until asked",
              adapter.self_attestation_sources("NJ") == [])
        check("  ...and nothing for MD",
              adapter.self_attestation_sources("MD") == [])
        # The three live markets resolve exactly as they did.
        check("NY still resolves to the single documented value",
              adapter.self_attestation_sources("NY") == [INCOME])
        check("VA still resolves to its single source",
              adapter.self_attestation_sources("VA") == [INCOME])
        check("MN still resolves to BOTH",
              adapter.self_attestation_sources("MN") == [INCOME, ASSIST])
        check("  ...and a caller passing one cannot narrow MN to one",
              adapter.self_attestation_sources("MN", chosen=[INCOME])
              == [INCOME, ASSIST])

        for st in ("NJ", "MD"):
            check(f"{st} honours a chosen income route",
                  adapter.self_attestation_sources(st, chosen=[INCOME]) == [INCOME])
            check(f"  ...and a chosen assistance route",
                  adapter.self_attestation_sources(st, chosen=[ASSIST]) == [ASSIST])
            check("  ...exactly one, never both",
                  len(adapter.self_attestation_sources(
                      st, chosen=[INCOME, ASSIST])) == 1)

    # ═══════════════════════════════════════════════════════════════════
    section("5. PROGRAMS — NJ REQUIRES THEM ON ONE ROUTE, MD ON NEITHER")
    # ═══════════════════════════════════════════════════════════════════
    check("NJ publishes required_with_assistance_programs",
          opts["NJ"]["lmi_programs"]
          == "required_with_self_attestation_assistance_programs")
    check("  ...with a non-empty program list",
          len(sa_rules.published_programs(opts["NJ"])) > 0)
    check("MD publishes `none`", opts["MD"]["lmi_programs"] == "none")
    check("  ...with an EMPTY program list",
          sa_rules.published_programs(opts["MD"]) == [])

    # THE ASYMMETRY, AS PAIRS.
    check("NJ assistance route REQUIRES a program",
          sa_rules.programs_required_for(opts["NJ"], ASSIST))
    check("MD assistance route requires NONE",
          not sa_rules.programs_required_for(opts["MD"], ASSIST))
    check("NJ income route FORBIDS programs",
          not sa_rules.programs_allowed_for(opts["NJ"], INCOME))
    check("MD income route forbids them too",
          not sa_rules.programs_allowed_for(opts["MD"], INCOME))
    check("MD assistance route ALSO forbids them - the MD/NJ difference",
          not sa_rules.programs_allowed_for(opts["MD"], ASSIST))
    check("MN forbids them - Perch derives the program from the proof doc",
          not sa_rules.programs_allowed_for(opts["MN"], ASSIST))
    # VA publishes `optional` with a program list and has never sent one.
    # Permitted is not the same as wanted, and nothing offers a picker there.
    check("VA permits but does not REQUIRE them, so no picker is offered",
          sa_rules.programs_allowed_for(opts["VA"], INCOME)
          and not sa_rules.programs_required_for(opts["VA"], INCOME))

    # ═══════════════════════════════════════════════════════════════════
    section("5b. THE PUBLISHED VALUES, PINNED AS LIVE STAGING RETURNED THEM")
    # ═══════════════════════════════════════════════════════════════════
    # WHY THESE ARE LITERALS. Every other assertion in this file reads the
    # fixture and checks that the code round-trips it faithfully - which is
    # the right test for the code and no test at all of the fixture. A
    # fixture whose values were derived from their labels passed all of them
    # while two of the thirteen were wrong.
    #
    # The instructive one is SSI: the label is "SSI / SSDI" and the value is
    # `self_attestation_ssi`, not `self_attestation_ssi_ssdi`. No convention
    # produces that. An assistance attestation carrying the guessed spelling
    # would have been refused by Perch at the one moment it mattered.
    #
    # So the live values are stated here, in the order staging returned them.
    # This is the record of what Perch publishes; if Perch changes it, this is
    # the line that should fail and the probe is how it gets updated.
    LIVE_NJ_PROGRAMS = [
        "self_attestation_liheap",
        "self_attestation_universal_service_fund",
        "self_attestation_comfort_partners",
        "self_attestation_lifeline_utility_assistance_program",
        "self_attestation_page",
        "self_attestation_section_8",
        "self_attestation_snap",
        "self_attestation_lifeline_usac",
        "self_attestation_medicaid",
        # CONFIRMED: `ssi`, though the label reads SSI / SSDI.
        "self_attestation_ssi",
        "self_attestation_wic",
        "self_attestation_tanf",
        "self_attestation_lihwap",
    ]
    LIVE_NJ_PROOF_DOCS = [
        "proof_doc_tanf", "proof_doc_lifeline_usac", "proof_doc_liheap",
        "proof_doc_medicaid", "proof_doc_section_8", "proof_doc_snap",
        "proof_doc_ssi",
    ]
    LIVE_MD_PROOF_DOCS = ["proof_doc_liheap", "proof_doc_medicaid",
                          "proof_doc_snap"]

    published = [p["value"] for p in sa_rules.published_programs(opts["NJ"])]
    check(f"NJ publishes exactly 13 programs (got {len(published)})",
          len(published) == len(LIVE_NJ_PROGRAMS))
    check("  ...matching the live values, in the live order",
          published == LIVE_NJ_PROGRAMS)
    check("  ...and carrying none of the earlier guessed spellings",
          "self_attestation_ssi_ssdi" not in published
          and "self_attestation_lifeline_utility_assistance" not in published)
    check("  ...each with a label a rep can read",
          all(p["label"] and p["label"] != p["value"]
              for p in sa_rules.published_programs(opts["NJ"])))

    for slug in NJ_UTILITIES:
        got = [t["value"] for t in c.get(
            "/api/markets/proof-doc-source-types?utility_slug=" + slug,
            headers=rep).get_json()["source_types"]]
        check(f"{slug}: the live proof-document values, in order",
              got == LIVE_NJ_PROOF_DOCS)
    for slug in MD_UTILITIES:
        got = [t["value"] for t in c.get(
            "/api/markets/proof-doc-source-types?utility_slug=" + slug,
            headers=rep).get_json()["source_types"]]
        check(f"{slug}: the live proof-document values, in order",
              got == LIVE_MD_PROOF_DOCS)

    # MD's are a SUBSET of NJ's, which is worth stating: a single shared list
    # would have been wrong, and the three NJ-only documents are the evidence.
    check("MD's three are a strict subset of NJ's seven",
          set(LIVE_MD_PROOF_DOCS) < set(LIVE_NJ_PROOF_DOCS))
    check("  ...so NJ accepts four documents MD does not",
          len(set(LIVE_NJ_PROOF_DOCS) - set(LIVE_MD_PROOF_DOCS)) == 4)
    # And neither list is Minnesota's, which is why none of them is shared.
    with app.app_context():
        mn_docs = {t["value"] for t in
                   markets.proof_doc_source_types("xcel-energy-mn")["source_types"]}
    check("MN publishes documents neither NJ nor MD does",
          bool(mn_docs - set(LIVE_NJ_PROOF_DOCS) - set(LIVE_MD_PROOF_DOCS)))

    # ═══════════════════════════════════════════════════════════════════
    section("5c. VALIDATION, BEFORE ANY PERCH CALL")
    # ═══════════════════════════════════════════════════════════════════
    nj_ok = LIVE_NJ_PROGRAMS[0]
    # The two spellings that were wrong must now be REFUSED, since they are
    # not values this market publishes.
    for stale in ("self_attestation_ssi_ssdi",
                  "self_attestation_lifeline_utility_assistance"):
        check(f"the guessed spelling {stale!r} is refused",
              sa_rules.validate(opts["NJ"], [ASSIST], [stale]) != [])
    check("  ...while the live SSI value is accepted",
          sa_rules.validate(opts["NJ"], [ASSIST],
                            ["self_attestation_ssi"]) == [])
    check("  ...and the live Lifeline utility assistance value is accepted",
          sa_rules.validate(
              opts["NJ"], [ASSIST],
              ["self_attestation_lifeline_utility_assistance_program"]) == [])
    check("NJ assistance with no program is refused",
          sa_rules.validate(opts["NJ"], [ASSIST]) != [])
    check("  ...with a valid program it passes",
          sa_rules.validate(opts["NJ"], [ASSIST], [nj_ok]) == [])
    check("  ...an unpublished program is refused",
          sa_rules.validate(opts["NJ"], [ASSIST], ["self_attestation_nope"]) != [])
    check("NJ income with no program passes",
          sa_rules.validate(opts["NJ"], [INCOME]) == [])
    check("  ...and income WITH a program is refused",
          sa_rules.validate(opts["NJ"], [INCOME], [nj_ok]) != [])
    check("MD income passes", sa_rules.validate(opts["MD"], [INCOME]) == [])
    check("MD assistance passes with no program",
          sa_rules.validate(opts["MD"], [ASSIST]) == [])
    check("  ...and is refused WITH one, on either route",
          sa_rules.validate(opts["MD"], [ASSIST], [nj_ok]) != []
          and sa_rules.validate(opts["MD"], [INCOME], [nj_ok]) != [])
    check("no route chosen at all is refused for NJ and MD",
          sa_rules.validate(opts["NJ"], []) != []
          and sa_rules.validate(opts["MD"], []) != [])

    # ═══════════════════════════════════════════════════════════════════
    section("6. THE PAYLOAD — what is sent, and what is ABSENT")
    # ═══════════════════════════════════════════════════════════════════
    # A REAL ENROLLMENT PER MARKET, so the adapter's own audit writes land on a
    # row that exists. NJ and MD need a capacity fixture to get this far at
    # all - staging returned none - which is recorded in mock_client.py.
    ENROLL_ZIP = {"NY": "13348", "VA": "24588", "MN": "55412",
                  "NJ": NJ_ZIP, "MD": MD_ZIP}
    ENROLL_UTILITY = {"NY": "national-grid-ny", "VA": "dominion-energy-va",
                      "MN": "xcel-energy-mn", "NJ": "pse-g-nj",
                      "MD": "baltimore-gas-electric"}
    enrollment_for = {}

    def enrollment_id_for(state):
        if state in enrollment_for:
            return enrollment_for[state]
        with env(PERCH_API_VERSION="v2", UBS_MARKETS="NY,VA,MN,NJ,MD"):
            markets.invalidate()
            body = c.post("/api/perch/enrollments/capacity", headers=rep,
                          json={"email": f"attest{state}@example.com",
                                "zip_code": ENROLL_ZIP[state],
                                "utility_name": ENROLL_UTILITY[state]}).get_json()
        eid = (body or {}).get("enrollment_id")
        check(f"an enrollment can be created for {state}", eid is not None)
        enrollment_for[state] = eid
        return eid

    def attest(state, chosen=None, programs=None):
        """The exact dict the adapter would hand the client."""
        SENT.clear()
        eid = enrollment_id_for(state)
        with app.app_context():
            o = None if state == "NY" else opts[state]
            sources = adapter.self_attestation_sources(
                state, options=o, chosen=chosen)
            with stubbed_client():
                adapter.submit_self_attestation(
                    eid, "1234567890", 3, "Essex County", None,
                    lmi_source_selection=sources, lmi_programs=programs,
                    options=o)
        return SENT[0]

    nj_income = attest("NJ", chosen=[INCOME])
    check("NJ income sends exactly one source",
          nj_income["lmi_source_selection"] == [INCOME])
    check("  ...and NO lmi_programs key at all",
          "lmi_programs" not in nj_income)
    check("  ...and NO status key", "status" not in nj_income)

    nj_assist = attest("NJ", chosen=[ASSIST], programs=[nj_ok])
    check("NJ assistance sends exactly one source",
          nj_assist["lmi_source_selection"] == [ASSIST])
    check("  ...and carries the programs", nj_assist["lmi_programs"] == [nj_ok])
    check("  ...and still NO status", "status" not in nj_assist)

    for route in (INCOME, ASSIST):
        md = attest("MD", chosen=[route])
        check(f"MD {route.split('_')[-1]} sends exactly one source",
              md["lmi_source_selection"] == [route])
        check("  ...and NEVER an lmi_programs key", "lmi_programs" not in md)
        check("  ...and NEVER a status key", "status" not in md)

    # THE THREE LIVE MARKETS, byte for byte.
    mn = attest("MN")
    check("MN still sends BOTH source types",
          mn["lmi_source_selection"] == [INCOME, ASSIST])
    check("  ...with no programs - derived from the proof document",
          "lmi_programs" not in mn)
    va = attest("VA")
    check("VA still sends its single source",
          va["lmi_source_selection"] == [INCOME])
    check("  ...and no programs", "lmi_programs" not in va)
    ny = attest("NY")
    check("NY still sends the single documented value",
          ny["lmi_source_selection"] == [INCOME])
    check("  ...and no programs", "lmi_programs" not in ny)
    check("every payload carries occupancy and county",
          all("occupancy" in p and "county" in p
              for p in (nj_income, nj_assist, mn, va, ny)))

    # The adapter refuses a bad selection BEFORE the client is reached.
    from services.perch.errors import PerchValidationError
    for label, chosen, programs in (
            ("NJ assistance with no program", [ASSIST], None),
            ("NJ assistance with a bogus program", [ASSIST], ["self_attestation_nope"]),
            ("NJ income with a program", [INCOME], [nj_ok]),
            ("MD assistance with a program", [ASSIST], [nj_ok])):
        st = "MD" if label.startswith("MD") else "NJ"
        raised = None
        try:
            attest(st, chosen=chosen, programs=programs)
        except PerchValidationError as e:
            raised = str(e)
        check(f"{label} is refused before any Perch call", raised is not None)

    # ═══════════════════════════════════════════════════════════════════
    section("7. PROOF DOCUMENTS EXIST, BUT next_step DECIDES")
    # ═══════════════════════════════════════════════════════════════════
    for slug, want in [(s, 7) for s in NJ_UTILITIES] + [(s, 3) for s in MD_UTILITIES]:
        body = c.get("/api/markets/proof-doc-source-types?utility_slug=" + slug,
                     headers=rep).get_json()
        check(f"{slug} publishes {want} proof-document type(s)",
              len(body["source_types"]) == want)

    # THE RULE THAT MATTERS. Publishing an accepted-document list is Perch
    # saying what it would take IF it asks - not that it will. The step order
    # comes from next_step, and no market name appears in that mapping.
    STEP_MAP = _code_only.code_only(JS)
    check("the step for an enrollment is read from next_step, not a market",
          "next_step = /lmi/self_attestation -> self-attestation only" in JS
          or "perchContext.nextStepKey" in STEP_MAP)
    check("  ...and no NJ or MD literal appears in the frontend's step logic",
          "'NJ'" not in STEP_MAP and "'MD'" not in STEP_MAP
          and '"NJ"' not in STEP_MAP and '"MD"' not in STEP_MAP)
    check("nothing inserts a proof-doc step because the endpoint exists",
          "proof_docs" not in _code_only.code_only_py(SA_RULES_SRC))

    # ═══════════════════════════════════════════════════════════════════
    section("8. COUNTIES AND OCCUPANCY")
    # ═══════════════════════════════════════════════════════════════════
    for st, expect_city in (("NJ", False), ("MD", True)):
        body = c.get(f"/api/markets/counties?state={st}", headers=rep).get_json()
        names = body["counties"]
        check(f"{st} publishes counties ({len(names)})", len(names) > 0)
        check("  ...served from the market, not a local table",
              body.get("source") != "ny_counties")
        if expect_city:
            # Like Virginia's independent cities, Baltimore is not a "County" -
            # a caller that assumes the suffix breaks on it.
            #
            # ASSERTED ON THE SUFFIX BEING ABSENT, not on its casing. This
            # read `endswith(" city")` while the fixture was a guess; the live
            # list published 2026-11-24 spells it "Baltimore City" with a
            # capital C and, in the same list, "Prince George's county" with a
            # lowercase one. Perch's casing is simply not consistent, which is
            # the stronger reason never to assume the suffix - so the check
            # now matches either.
            city_names = [n for n in names
                          if not n.lower().endswith(" county")]
            check(f"  ...including a name that is not a County ({city_names})",
                  len(city_names) == 1
                  and city_names[0].lower().startswith("baltimore"))
            MD_CITY = city_names[0]
        check(f"  {st}: every name is non-empty and distinct",
              all(n.strip() for n in names) and len(set(names)) == len(names))

    with app.app_context():
        limits = markets.county_income_limits("NJ", "Essex County")["income_limits"]
        check(f"NJ county income limits come back per household size "
              f"({len(limits)} rows)", len(limits) > 1)
        check("  ...keyed by occupancy, which is the field the form sends",
              all("house_occupancy" in l and "household_income" in l
                  for l in limits))
        # Looked up by the spelling the market PUBLISHED, read from the list
        # above rather than retyped, because that is what UBS stores and sends
        # back and it is the only spelling guaranteed to resolve.
        md_limits = markets.county_income_limits(
            "MD", MD_CITY)["income_limits"]
        check(f"  ...and MD's resolve for {MD_CITY}, an independent city",
              len(md_limits) > 1)
    check("NY still reads its own statewide table",
          query_one("SELECT COUNT(*) n FROM ny_counties")["n"] > 0)

    # ═══════════════════════════════════════════════════════════════════
    section("9. NO MARKET NAME IN THE SHARED CODE THAT DECIDES ANY OF THIS")
    # ═══════════════════════════════════════════════════════════════════
    rules_code = _code_only.code_only_py(SA_RULES_SRC)
    for term in ("nj", "md", "new jersey", "maryland", "minnesota", "xcel"):
        check(f"self_attestation_rules.py mentions no '{term}' in code",
              term not in rules_code.lower())
    check("  ...and reads the market's own published value instead",
          "required_with_self_attestation_assistance_programs" in rules_code)
    js_code = _code_only.code_only(JS)
    check("the frontend chooser names no market either",
          "'NJ'" not in js_code and "'MD'" not in js_code)
    check("  ...and renders from the market's derived answer",
          "qualificationRules()" in js_code
          and "source_choice_required" in js_code)
    check("  ...never preselecting a route",
          "if(q.source_choice_required) return '';" in js_code)
    # Scoped to the two blocks this work added. The whole file legitimately
    # contains program names: #lmi-doctype has carried New York's proof-document
    # options in the markup since migration 004, and that control is not this
    # one. What must be empty is the chooser and the program picker, because
    # both are built from the market at runtime.
    import re as _re

    markup = _code_only.markup_only(HTML)
    route_block = _re.search(r'id="sa-route-wrap"[\s\S]*?</div>\s*</div>', markup)
    prog_block = _re.search(r'id="sa-programs-wrap"[\s\S]*?</div>\s*</div>', markup)
    check("the markup holds an EMPTY route chooser",
          route_block is not None and 'id="sa-routes"' in route_block.group(0))
    check("  ...with no route written into it",
          route_block is not None
          and "qualifying_income" not in route_block.group(0)
          and "Assistance" not in route_block.group(0))
    check("the markup holds an EMPTY program picker",
          prog_block is not None and 'id="sa-programs"' in prog_block.group(0))
    check("  ...with no program written into it",
          prog_block is not None
          and not any(t in prog_block.group(0)
                      for t in ("LIHEAP", "SNAP", "TANF", "Medicaid",
                                "Section 8", "WIC")))

    print(f"\n{'='*72}\nNJ + MD ENROLLMENT - ALL CHECKS PASSED\n{'='*72}")


if __name__ == "__main__":
    main()
