"""
Review & Finish summary: the savings figure is the SELECTED PRODUCT's rate.

THE BUG. GET /api/enrollments/<id> -> program_savings, which drives the Review
& Finish summary, the completion summary and the agreement card, was read from
the legacy flat columns perch_capacity_checks.savings_percent_lmi /
savings_percent_res_commercial, picked only by "is this program
income-qualified". Those columns hold the LMI and the Residential PROGRAM's
rate, and only when that program has exactly one. So:

    LMI_IRA selected      -> the LMI program's rate        (NY 116: 20, not 25)
    Mass Market selected  -> the Residential program's rate (NJ 077: 10, not 31.11)
    a chosen rate         -> never read                    (selected_savings_percent)

while POST /enroll - and so the contract - used the selected product and the
chosen rate. This suite proves, across all five markets, that the summary now
shows the figure /enroll sends: different percentages for products within the
same program category, persisted across reopen/refresh, and NO figure at all
(never a generic or family default) when it cannot be determined.

Every ZIP is used only to resolve a state; every email is invented.

Run: python test/test_review_summary_savings.py
"""
import os
import sys
from contextlib import contextmanager

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ubs_test_db  # noqa: F401  - throwaway database; see test/_ubs_test_db.py
os.environ.setdefault("PERCH_API_MODE", "mock")

from app import app
from db import init_db, execute, query_one
import seed
from services.perch import adapter, markets
from routes.enrollment_routes import _program_savings

FAILS = []


def check(label, cond):
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    if not cond:
        FAILS.append(label)


def section(t):
    print("\n" + "=" * 72 + "\n" + t + "\n" + "=" * 72)


@contextmanager
def env(**values):
    """Process-wide variables, restored so later suites are unaffected."""
    saved = {k: os.environ.get(k) for k in values}
    try:
        for k, v in values.items():
            os.environ[k] = v
        markets.invalidate()
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        markets.invalidate()


_n = [0]


def main():
    with env(PERCH_API_VERSION="v2", UBS_MARKETS="NY,VA,MN,NJ,MD"):
        _run()
    if FAILS:
        raise AssertionError(f"{len(FAILS)} check(s) failed: {FAILS[0]}")
    print("\n== ALL CHECKS PASSED ==")


def _run():
    init_db(reset=True)
    seed.seed()
    c = app.test_client()
    tok = c.post("/api/auth/login", json={"email": "charlie@daltonsolar.com",
                                          "password": "RepPass1!"}).get_json()["token"]
    h = {"Authorization": "Bearer " + tok}

    def enroll(zipc, slug, ctype, rate=None, county=None):
        """Capacity -> (county) -> program -> (rate), exactly as the wizard does."""
        _n[0] += 1
        body = c.post("/api/perch/enrollments/capacity", headers=h,
                      json={"email": f"synthetic{_n[0]}@example.test",
                            "zip_code": zipc, "utility_name": slug}).get_json()
        eid = body["enrollment_id"]
        if county:
            r = c.post(f"/api/perch/enrollments/{eid}/county", headers=h,
                       json={"county": county})
            assert r.status_code == 200, (county, r.get_json())
        r = c.post(f"/api/perch/enrollments/{eid}/program", headers=h,
                   json={"customer_type": ctype})
        assert r.status_code == 200, (zipc, ctype, r.get_json())
        if rate is not None:
            r = c.post(f"/api/perch/enrollments/{eid}/savings-rate", headers=h,
                       json={"savings_percent": rate})
            assert r.status_code == 200, (zipc, ctype, rate, r.get_json())
        return eid

    def shown(eid):
        """What the summary is given, from the detail payload (live + resume)."""
        ps = c.get(f"/api/enrollments/{eid}", headers=h).get_json()["program_savings"]
        return None if ps is None else ps["percent"]

    def enroll_sends(eid):
        """The rate adapter.enroll() would put on the wire - the contract's."""
        with app.app_context():
            check_row = adapter.latest_capacity_check(eid)
            model = adapter.capacity_model_for(check_row)
            e = query_one("SELECT selected_customer_type t, selected_savings_percent r, "
                          "service_county k FROM enrollments WHERE id = ?", (eid,))
            try:
                return adapter.resolve_savings_percent(
                    model, e["t"], county=e["k"], selected=e["r"])[0]
            except adapter.PerchValidationError:
                return None

    def case(label, eid, expected):
        got = shown(eid)
        check(f"{label}: summary shows {expected} (got {got})", got == expected)
        check("  ...the same figure /enroll sends (the contract's)",
              got == enroll_sends(eid))
        return got

    # ─────────────────────────────────────────────────────────────────
    section("NEW YORK - National Grid")
    a = enroll("11601", "national-grid-ny", "LMI", None)
    b = enroll("11601", "national-grid-ny", "LMI_IRA", None)
    ga = case("NY 116 LMI", a, 20.0)
    gb = case("NY 116 LMI_IRA", b, 25.0)
    check("  ...LMI and LMI_IRA in the same location show DIFFERENT rates", ga != gb)
    check("  ...LMI_IRA is NOT the LMI program's 20% (the reported bug)", gb != 20.0)

    r = enroll("11601", "national-grid-ny", "Residential")
    m = enroll("11601", "national-grid-ny", "MassMarket")
    case("NY 116 Residential", r, 10.0)
    gm = case("NY 116 Mass Market", m, 7.0)
    check("  ...Mass Market is NOT the Residential program's 10%", gm != 10.0)

    x = enroll("11501", "national-grid-ny", "LMI", 10.0)
    y = enroll("11501", "national-grid-ny", "LMI", 15.0)
    case("NY 115 LMI @10 (two rates, rep chose 10)", x, 10.0)
    case("NY 115 LMI @15 (same program, rep chose 15)", y, 15.0)
    case("NY 115 LMI_IRA beside a two-rate LMI", enroll("11501", "national-grid-ny", "LMI_IRA"), 20.0)

    case("NY 110 LMI @20 of [10, 20]", enroll("11001", "national-grid-ny", "LMI", 20.0), 20.0)
    case("NY 110 Residential @10 of [5, 10]",
         enroll("11001", "national-grid-ny", "Residential", 10.0), 10.0)

    # Several rates, none chosen: undetermined -> NO figure, never the lowest,
    # the first or the family default.
    u = enroll("11001", "national-grid-ny", "LMI")
    check("NY 110 LMI with no rate chosen -> summary shows NOTHING", shown(u) is None)
    check("  ...and /enroll would refuse too (rate required)", enroll_sends(u) is None)

    section("NEW YORK - Con Edison / O&R / NYSEG (single-rate programs)")
    case("NY 100 Con Ed LMI", enroll("10001", "consolidated-edison-ny", "LMI"), 25.0)
    case("NY 109 O&R LMI_IRA", enroll("10901", "orange-and-rockland", "LMI_IRA"), 20.0)
    case("NY 117 NYSEG Mass Market", enroll("11701", "nyseg", "MassMarket"), 5.0)

    # ─────────────────────────────────────────────────────────────────
    section("NEW JERSEY - JCP&L and PSE&G")
    j1 = enroll("07701", "jersey-central-power-light", "MassMarket", 21.0)
    j2 = enroll("07701", "jersey-central-power-light", "MassMarket", 31.11)
    case("NJ 077 Mass Market @21", j1, 21.0)
    g2 = case("NJ 077 Mass Market @31.11", j2, 31.11)
    check("  ...NOT the Residential program's 10% (the old fallback)", g2 != 10.0)
    case("NJ 077 Residential", enroll("07701", "jersey-central-power-light", "Residential"), 10.0)
    case("NJ 077 LMI", enroll("07701", "jersey-central-power-light", "LMI"), 20.0)

    # PSE&G: the county decides the LMI rates (20.01 is county-restricted).
    p_out = enroll("07102", "pse-g-nj", "LMI", county="Essex County")
    case("NJ 071 PSE&G LMI, unrestricted county", p_out, 25.0)
    p_in_a = enroll("07102", "pse-g-nj", "LMI", 20.01, county="Camden County")
    p_in_b = enroll("07102", "pse-g-nj", "LMI", 25.0, county="Camden County")
    case("NJ 071 PSE&G LMI @20.01 in a restricted county", p_in_a, 20.01)
    case("NJ 071 PSE&G LMI @25 in the same county", p_in_b, 25.0)
    case("NJ 084 ACE Mass Market", enroll("08401", "atlantic-city-electric", "MassMarket"), 20.0)
    case("NJ 084 ACE LMI", enroll("08401", "atlantic-city-electric", "LMI"), 25.0)

    # ─────────────────────────────────────────────────────────────────
    section("MARYLAND - BGE")
    case("MD 212 Residential", enroll("21201", "baltimore-gas-electric", "Residential"), 10.0)
    case("MD 212 LMI", enroll("21201", "baltimore-gas-electric", "LMI"), 20.0)

    # ─────────────────────────────────────────────────────────────────
    section("VIRGINIA - Dominion")
    case("VA 241 LMI", enroll("24101", "dominion-energy-va", "LMI"), 10.0)

    # ─────────────────────────────────────────────────────────────────
    section("MINNESOTA - Xcel")
    # 554: unrestricted [5, 8]; Hennepin adds 12, Ramsey adds 10.
    m1 = enroll("55401", "xcel-energy-mn", "Residential", 8.0, county="Hennepin County")
    m2 = enroll("55401", "xcel-energy-mn", "Residential", 12.0, county="Hennepin County")
    case("MN 554 Residential @8 of [5, 8, 12] (Hennepin)", m1, 8.0)
    case("MN 554 Residential @12, same program and county", m2, 12.0)
    case("MN 554 Residential @10 of [5, 8, 10] (Ramsey)",
         enroll("55401", "xcel-energy-mn", "Residential", 10.0, county="Ramsey County"), 10.0)
    check("MN 554 Residential with no rate chosen -> NOTHING",
          shown(enroll("55401", "xcel-energy-mn", "Residential",
                       county="Anoka County")) is None)
    case("MN 551 LMI", enroll("55101", "xcel-energy-mn", "LMI"), 20.0)
    case("MN 551 Residential", enroll("55101", "xcel-energy-mn", "Residential"), 5.0)

    # ─────────────────────────────────────────────────────────────────
    section("PERSISTENCE - saved, reopened, refreshed, resumed")
    first = shown(j2)
    check("refresh (second GET) -> identical", shown(j2) == first == 31.11)
    row = [e for e in c.get("/api/enrollments", headers=h).get_json() if e["id"] == j2][0]
    check("dashboard/list row carries the same figure",
          (row.get("program_savings") or {}).get("percent") == 31.11)
    detail = c.get(f"/api/enrollments/{j2}", headers=h).get_json()
    check("payload names the exact program it belongs to",
          detail["program_savings"].get("customer_type") == "MassMarket")
    check("  ...and keeps the existing basis field",
          detail["program_savings"].get("basis") == "residential_commercial")
    check("  ...selected_customer_type matches", detail["selected_customer_type"] == "MassMarket")

    # Changing the rate moves the figure; changing the program clears a rate
    # that no longer applies, and the summary follows rather than keeping 31.11.
    c.post(f"/api/perch/enrollments/{j2}/savings-rate", headers=h, json={"savings_percent": 21.0})
    check("rate changed 31.11 -> 21 -> summary follows", shown(j2) == 21.0)
    c.post(f"/api/perch/enrollments/{j2}/program", headers=h, json={"customer_type": "LMI"})
    check("program changed to LMI -> LMI's 20, not the old Mass Market rate", shown(j2) == 20.0)

    # A stored choice that the capacity no longer offers: enroll would refuse,
    # so the summary shows nothing rather than the stale number.
    with app.app_context():
        execute("UPDATE enrollments SET selected_customer_type='LMI', "
                "selected_savings_percent=99.0 WHERE id = ?", (y,))
    check("stale stored rate (not offered) -> NOTHING, never substituted", shown(y) is None)

    # ─────────────────────────────────────────────────────────────────
    section("SUBMITTED - the contracted rate is frozen")
    import io
    import json as _json
    from PIL import Image
    from services.perch.mock_client import PerchMockClient
    from routes.enrollment_routes import _selected_product_savings

    def submit(eid, zipc):
        """A real POST /enroll through the mock's v2 contract (synthetic data)."""
        email = query_one("SELECT perch_token_email e FROM enrollments WHERE id=?", (eid,))["e"]
        c.patch(f"/api/enrollments/{eid}", headers=h, json={
            "customer": {"first_name": "Sam", "last_name": "Sample",
                         "email": email, "phone": "5185550142"},
            "service_address": {"street": "9 Example Rd", "city": "Anytown",
                                "state": "NY", "zip": zipc},
            "billing_address": {"same_as_service": True},
            "utility_account": {"utility_name": "national-grid-ny",
                                "account_number": "9000000001"}})
        buf = io.BytesIO()
        Image.new("RGB", (600, 800), (244, 246, 250)).save(buf, "PNG")
        buf.seek(0)
        doc = c.post(f"/api/enrollments/{eid}/document-sets", headers=h,
                     data={"category": "utility_bill", "files": (buf, "b.png")},
                     content_type="multipart/form-data").get_json()["files"][0]["document_id"]
        return c.post(f"/api/perch/enrollments/{eid}/enroll", headers=h,
                      json={"document_id": doc})

    PerchMockClient.enforce_enroll_contract = True
    try:
        s1 = enroll("11601", "national-grid-ny", "LMI_IRA")          # only rate 25
        s2 = enroll("11501", "national-grid-ny", "LMI", 15.0)        # chose 15 of [10, 15]
        r1, r2 = submit(s1, "11601"), submit(s2, "11501")
    finally:
        PerchMockClient.enforce_enroll_contract = False
    check(f"LMI_IRA enrollment submitted ({r1.status_code})", r1.status_code == 200)
    check(f"LMI @15 enrollment submitted ({r2.status_code})", r2.status_code == 200)

    def sent(eid):
        with app.app_context():
            row = query_one("SELECT request_json FROM perch_api_calls WHERE enrollment_id=? "
                            "AND operation='create_enrollment' AND status_code=200", (eid,))
        return _json.loads(row["request_json"])["savings_percent"]

    check(f"submitted LMI_IRA shows the rate /enroll sent ({shown(s1)} == {sent(s1)})",
          shown(s1) == sent(s1) == 25.0)
    check(f"submitted LMI @15 shows the rate /enroll sent ({shown(s2)} == {sent(s2)})",
          shown(s2) == sent(s2) == 15.0)

    # EVERYTHING the live resolution reads now moves underneath them: a newer
    # capacity check with different products and rates, and the stored choice
    # tampered with. The contracted figure must not move.
    with app.app_context():
        donor = query_one("SELECT * FROM perch_capacity_checks WHERE enrollment_id=? "
                          "ORDER BY id DESC LIMIT 1", (a,))          # NY 116 rates
        cols = [k for k in donor.keys() if k not in ("id", "enrollment_id", "created_at")]
        for eid in (s1, s2):
            execute(f"INSERT INTO perch_capacity_checks (enrollment_id, {', '.join(cols)}) "
                    f"VALUES (?, {', '.join('?' * len(cols))})",
                    [eid] + [donor[k] for k in cols])
            execute("UPDATE enrollments SET selected_customer_type='LMI', "
                    "selected_savings_percent=NULL WHERE id=?", (eid,))
        live1 = _selected_product_savings(s1, "LMI", "LMI")[0]
        live2 = _selected_product_savings(s2, "LMI", "LMI")[0]
    check(f"  (the live resolution WOULD now say {live1} / {live2} - the change is real)",
          live1 == 20.0 and live2 == 20.0)
    check(f"after capacity + product changes, LMI_IRA still shows 25 (got {shown(s1)})",
          shown(s1) == 25.0)
    check(f"  ...and LMI still shows 15 (got {shown(s2)})", shown(s2) == 15.0)
    d1 = c.get(f"/api/enrollments/{s1}", headers=h).get_json()
    check("  ...frozen figure names the contracted program",
          d1["program_savings"].get("customer_type") == "LMI_IRA")
    lst = {e["id"]: e for e in c.get("/api/enrollments", headers=h).get_json()}
    check("dashboard/list row carries the same frozen figures",
          (lst[s1].get("program_savings") or {}).get("percent") == 25.0
          and (lst[s2].get("program_savings") or {}).get("percent") == 15.0)

    # A FAILED /enroll never freezes anything.
    f = enroll("11501", "national-grid-ny", "LMI", 10.0)
    with app.app_context():
        adapter.record_api_call(
            enrollment_id=f, operation="create_enrollment", endpoint="/enroll",
            http_method="POST", request_json={"customer_type": "LMI", "savings_percent": 15.0},
            response_json=None, status_code=422, duration_ms=0,
            error_message="synthetic 422", initiated_by_user_id=None)
    check("a failed /enroll is ignored: still the live chosen 10, not the 15 it tried",
          shown(f) == 10.0)

    # ─────────────────────────────────────────────────────────────────
    section("LEGACY ROW (pre-migration 013) - unchanged behaviour")
    with app.app_context():
        legacy = execute("INSERT INTO enrollments (enrollment_code, status, created_by_user_id, "
                         "updated_by_user_id, selected_customer_type) "
                         "VALUES ('ENR-SYNTH-LEGACY','Draft',1,1,'LMI')").lastrowid
        execute("""INSERT INTO perch_capacity_checks
                   (enrollment_id, zip_code, utility_slug, capacity_available,
                    savings_percent_res_commercial, savings_percent_lmi,
                    raw_response_json, api_mode)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (legacy, "12207", "national-grid-ny", 1, 10.0, 20.0, "{}", "mock"))
        ps = _program_savings(legacy)
    check("flat-columns-only row still reads its v1 LMI column", ps == {"percent": 20.0, "basis": "lmi"})

    # ─────────────────────────────────────────────────────────────────
    section("SOURCE - no generic or hardcoded figure")
    src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "routes", "enrollment_routes.py"), encoding="utf-8").read()
    body = src.split("def _selected_product_savings")[1].split("@bp.route")[0]
    check("the summary resolves through adapter.resolve_savings_percent",
          "adapter.resolve_savings_percent(" in body)
    check("  ...with the persisted rate choice", "selected_savings_percent" in body)
    auth_src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                 "routes", "auth_routes.py"), encoding="utf-8").read()
    check("customer portal payload delegates to the same _program_savings",
          "from routes.enrollment_routes import _program_savings" in auth_src)
    check("no literal percentage in the resolver",
          not any(f"= {n}" in body for n in ("5.0", "10.0", "20.0", "25.0")))


if __name__ == "__main__":
    main()
