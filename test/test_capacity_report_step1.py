"""
Capacity Report, Step 1: migration 021, refresh, lock and storage.

Data: the read-only PRODUCTION answers captured on 2026-12-29
(test/fixtures/capacity_report_production_20261229.json) - market data only,
no customer data. Failure paths use a scripted client over the same data.
The live client is exercised through the real requests stack with only the
socket layer replaced, so nothing here reaches Perch.

Run: python test/test_capacity_report_step1.py
"""
import json
import os
import re
import sqlite3
import sys
import threading
import time
from contextlib import contextmanager

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ubs_test_db  # noqa: F401  - throwaway database
os.environ.setdefault("PERCH_API_MODE", "mock")

FAILS = []


def check(label, cond):
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    if not cond:
        FAILS.append(label)


def section(t):
    print("\n" + "=" * 72 + "\n" + t + "\n" + "=" * 72)


@contextmanager
def env(**values):
    saved = {k: os.environ.get(k) for k in values}
    try:
        for k, v in values.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = str(v)
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


BASE_ENV = dict(UBS_MARKETS="NY,VA,MN,MD,NJ", CAPACITY_REPORT_ENABLED="1",
                CAPACITY_REPORT_PACE_SECONDS="0", CAPACITY_REPORT_COOLDOWN_SECONDS="0")

MIGRATION = os.path.join(ROOT, "db", "migrations", "021_capacity_report.sql")
OWN_TABLES = {"capacity_report_sweeps", "capacity_report_results",
              "capacity_report_utility_snapshots", "capacity_report_buckets",
              "capacity_report_sample_zips", "capacity_report_assumptions"}


def main():
    with env(**BASE_ENV):
        from db import init_db
        import seed
        init_db(reset=True)
        seed.seed()
        t_migration()
        t_classify()
        t_fixture_refresh()
        t_live_client()
        t_failures()
        t_lock()
        t_assumptions()
        t_independence()
    if FAILS:
        raise AssertionError(f"{len(FAILS)} check(s) failed: {FAILS[0]}")
    print("\n== ALL CHECKS PASSED ==")


# ───────────────────────────── helpers ────────────────────────────────────
def reset_report_tables():
    from db import get_db
    conn = get_db()
    for t in ("capacity_report_buckets", "capacity_report_utility_snapshots",
              "capacity_report_results", "capacity_report_sweeps"):
        conn.execute(f"DELETE FROM {t}")
    conn.execute("DELETE FROM capacity_report_assumptions WHERE scope != 'global'")
    conn.commit()


def fixture():
    with open(os.path.join(ROOT, "test", "fixtures",
                           "capacity_report_production_20261229.json"), encoding="utf-8") as f:
        return json.load(f)


class Scripted:
    """FixtureClient answers, with chosen requests overridden.

    overrides: {(endpoint, slug_or_state, zip_or_None): [RawAnswer, ...]} -
    answers are used in order, then the fixture answer."""

    origin = "scripted test client"

    def __init__(self, overrides=None, utilities=None):
        from services.capacity_report.client import FixtureClient
        self.fx = FixtureClient()
        self.over = {k: list(v) for k, v in (overrides or {}).items()}
        self.utilities = utilities or {}
        self.calls = []

    def _take(self, key):
        queue = self.over.get(key)
        return queue.pop(0) if queue else None

    def raw_utilities(self, state):
        self.calls.append(("utilities", state, None))
        a = self._take(("utilities", state, None))
        if a:
            return a
        if state in self.utilities:
            from services.capacity_report.client import RawAnswer
            body = {"state": state, "utilities": self.utilities[state]}
            return RawAnswer(200, "application/json", json.dumps(body), body, 1, sent=False)
        return self.fx.raw_utilities(state)

    def raw_capacity(self, zip_code, slug):
        self.calls.append(("capacity", slug, zip_code))
        a = self._take(("capacity", slug, zip_code)) or self._take(("capacity", slug, None))
        return a or self.fx.raw_capacity(zip_code, slug)


def raw(status, body=None, content_type="application/json", transport=None):
    from services.capacity_report.client import RawAnswer
    text = body if isinstance(body, str) or body is None else json.dumps(body)
    data = None
    if text:
        try:
            data = json.loads(text)
        except ValueError:
            data = None
    return RawAnswer(status, content_type, text, data, 5, transport_error=transport, sent=True)


def run(client, user_id=1):
    from services.capacity_report import sweep
    sid = sweep.start_refresh(user_id=user_id, client_factory=lambda: client, run_async=False)
    from services.capacity_report import store
    return store.get_sweep(sid)


def outcomes(sweep_id):
    from services.capacity_report import store
    return {s["utility_slug"]: s["outcome"] for s in store.snapshots_for_sweep(sweep_id)}


# ───────────────────────────── migration ──────────────────────────────────
def t_migration():
    section("MIGRATION 021 - additive, idempotent, seeded only with confirmed values")
    from db import get_db
    conn = get_db()
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'capacity_report_%'")}
    check(f"all six tables exist ({len(tables)})", tables == OWN_TABLES)
    check("recorded in schema_migrations", conn.execute(
        "SELECT 1 FROM schema_migrations WHERE filename='021_capacity_report.sql'").fetchone()
        is not None)
    zips = conn.execute("SELECT utility_slug, state, zip_code, backup_zip_code "
                        "FROM capacity_report_sample_zips").fetchall()
    check(f"16 sample ZIP pairs seeded ({len(zips)})", len(zips) == 16)
    check("every utility has a backup ZIP", all(z[3] for z in zips))
    by_state = {}
    for z in zips:
        by_state[z[1]] = by_state.get(z[1], 0) + 1
    check(f"per state NY 7, VA 1, MN 1, MD 4, NJ 3 ({by_state})",
          by_state == {"NY": 7, "VA": 1, "MN": 1, "MD": 4, "NJ": 3})
    g = conn.execute("SELECT household_kwh, kwh_per_kw, status FROM "
                     "capacity_report_assumptions WHERE scope='global'").fetchone()
    check("global default: 7,000 kWh household, NO kWh-per-kW factor, unverified",
          tuple(g) == (7000.0, None, "unverified"))

    # Static: the file only creates its own objects and seeds its own tables.
    sql = open(MIGRATION, encoding="utf-8").read()
    code = re.sub(r"--[^\n]*", "", sql)
    statements = [s.strip() for s in code.split(";") if s.strip()]
    bad = [s[:60] for s in statements if not (
        re.match(r"CREATE TABLE IF NOT EXISTS capacity_report_\w+", s)
        or re.match(r"CREATE (UNIQUE )?INDEX IF NOT EXISTS \w+\s+ON capacity_report_\w+", s)
        or re.match(r"INSERT OR IGNORE INTO capacity_report_\w+", s))]
    check(f"every statement is CREATE ... IF NOT EXISTS or INSERT OR IGNORE on "
          f"capacity_report_* ({len(statements)} statements)", not bad)
    check("no ALTER / DROP / DELETE / UPDATE anywhere",
          not re.search(r"\b(ALTER|DROP|DELETE|UPDATE)\b", code, re.I))

    # Re-running it changes nothing, anywhere.
    counts = {t: conn.execute(f"SELECT COUNT(*) FROM \"{t}\"").fetchone()[0]
              for (t,) in conn.execute(
                  "SELECT name FROM sqlite_master WHERE type='table' "
                  "AND name NOT LIKE 'sqlite_%'")}
    conn.executescript(sql)
    conn.commit()
    after = {t: conn.execute(f"SELECT COUNT(*) FROM \"{t}\"").fetchone()[0] for t in counts}
    check("re-running the migration is a no-op (every table's row count unchanged)",
          counts == after)

    # The database itself allows only one running refresh.
    conn.execute("INSERT INTO capacity_report_sweeps (status, boot_id) VALUES ('running','a')")
    try:
        conn.execute("INSERT INTO capacity_report_sweeps (status, boot_id) VALUES ('running','b')")
        ok = False
    except sqlite3.IntegrityError:
        ok = True
    conn.rollback()
    check("a second 'running' row is refused by the unique index", ok)
    try:
        conn.execute("INSERT INTO capacity_report_assumptions (scope, scope_key, kwh_per_kw, "
                     "status) VALUES ('global','x', -1, 'unverified')")
        ok = False
    except sqlite3.IntegrityError:
        ok = True
    conn.rollback()
    check("a non-positive factor is refused by the schema", ok)


# ─────────────────────────── classification ───────────────────────────────
def t_classify():
    section("CLASSIFICATION - no-capacity vs failure")
    from services.capacity_report import classify as C
    cases = [
        ("200 with project_details", raw(200, {"project_details": []}), C.OK),
        ("200 without project_details", raw(200, {"something": 1}), C.MALFORMED),
        ("200 not JSON", raw(200, "<html>oops</html>", "text/html"), C.MALFORMED),
        ("503 JSON body", raw(503, {"error": "no capacity"}), C.NO_CAPACITY),
        ("503 empty body -> unconfirmed (Step 2: conservative)", raw(503, None, None),
         C.NO_CAPACITY_UNCONFIRMED),
        ("503 plain-text body -> unconfirmed", raw(503, "Service Unavailable", "text/plain"),
         C.NO_CAPACITY_UNCONFIRMED),
        ("503 HTML gateway page", raw(503, "<html>Service Unavailable</html>", "text/html"),
         C.PERCH_UNAVAILABLE),
        ("503 HTML body, no content type", raw(503, "<!DOCTYPE html><h1>503</h1>", None),
         C.PERCH_UNAVAILABLE),
        ("422 not valid for the given utility",
         raw(422, {"message": "12345 is not valid for the given utility"}), C.NOT_IN_TERRITORY),
        ("400 not valid for the given utility",
         raw(400, {"message": "x is not valid for the given utility"}), C.NOT_IN_TERRITORY),
        ("422 other", raw(422, {"message": "bad zip"}), C.REJECTED),
        ("401", raw(401, {"message": "Authentication failed"}), C.AUTH_FAILED),
        ("403", raw(403, {}), C.AUTH_FAILED),
        ("500", raw(500, {}), C.PERCH_UNAVAILABLE),
        ("502", raw(502, "<html>Bad Gateway</html>", "text/html"), C.PERCH_UNAVAILABLE),
        ("transport error", raw(None, None, None, transport="ConnectionError: reset"),
         C.TRANSPORT_ERROR),
    ]
    for label, answer, want in cases:
        got = C.classify_capacity(answer)
        check(f"{label} -> {want} (got {got})", got == want)
    check("retry: transport error yes", C.is_retryable(raw(None, transport="x")))
    check("retry: 502 yes", C.is_retryable(raw(502)))
    check("retry: 503 NO (it is Perch's answer)", not C.is_retryable(raw(503)))
    check("retry: 401 / 422 / 200 no",
          not any(C.is_retryable(raw(s)) for s in (401, 422, 200)))
    check("utilities: 200 list ok", C.classify_utilities(
        raw(200, {"state": "NY", "utilities": ["a"]})) == C.OK)
    check("utilities: slugs from strings or objects", C.utility_slugs(
        {"utilities": ["a", {"slug": "b"}, "a"]}) == ["a", "b"])


# ─────────────────────── production fixture refresh ───────────────────────
def t_fixture_refresh():
    section("FULL REFRESH on the production answers - 21 requests, 16 utilities")
    reset_report_tables()
    from services.capacity_report import store, client as rc
    from db import query
    fx = rc.FixtureClient()
    w = run(fx)
    check(f"status complete ({w['status']})", w["status"] == "complete")
    check(f"21 attempts ({w['requests_attempted']})", w["requests_attempted"] == 21)
    check("fixture answers are not counted as sent", w["requests_sent"] == 0)
    check("no retries", w["requests_retried"] == 0)
    # Step 2: the fixture's 503s have no captured body, so they are recorded as
    # UNCONFIRMED no capacity - not counted as confirmed, and not a fault.
    check(f"16 utilities: 11 ok, 0 confirmed no capacity, 5 unconfirmed "
          f"({w['utilities_total']}/{w['utilities_ok']}/{w['utilities_no_capacity']}/"
          f"{w['utilities_failed']})",
          (w["utilities_total"], w["utilities_ok"], w["utilities_no_capacity"],
           w["utilities_failed"]) == (16, 11, 0, 5))
    check("labelled with its data origin", w["data_origin"].startswith("fixture: production"))
    o = outcomes(w["id"])
    check("unconfirmed no-capacity utilities are exactly the five production showed",
          sorted(k for k, v in o.items() if v == "no_capacity_unconfirmed") ==
          sorted(["pse-g-ny", "delmarva-power-md", "pepco-md", "potomac-edison-md",
                  "atlantic-city-electric"]))
    results = query("SELECT * FROM capacity_report_results WHERE sweep_id=?", (w["id"],))
    check(f"one result row per request ({len(results)})", len(results) == 21)
    check("200 bodies stored raw", all(r["body"] for r in results if r["http_status"] == 200))
    check("states read in UBS_MARKETS order",
          [r["state"] for r in results if r["endpoint"] == "utilities"] ==
          ["NY", "VA", "MN", "MD", "NJ"])

    latest = store.latest_answer_per_utility()
    ng = latest["national-grid-ny"]["answer"]
    b = store.buckets_for_snapshot(ng["id"])
    mm = [x for x in b if x["perch_customer_type"] == "mass_market"]
    check("National Grid: 6 buckets stored in Perch's order", len(b) == 6)
    check("its two Mass Market buckets are kept separate, with distinct keys",
          len(mm) == 2 and mm[0]["bucket_key"] != mm[1]["bucket_key"])
    check("values exactly as Perch reported (6,535.14 kW and 50.04 kW)",
          sorted(x["available_kw"] for x in mm) == [50.04, 6535.14])
    check("county list kept for the restricted one", any(
        x["county_restriction"] and "Oneida County" in x["county_restriction"] for x in mm))
    xb = store.buckets_for_snapshot(latest["xcel-energy-mn"]["answer"]["id"])
    res = [x for x in xb if x["perch_customer_type"] == "residential"]
    check(f"Xcel: 17 buckets ({len(xb)}), 13 residential, all distinct keys",
          len(xb) == 17 and len(res) == 13 and len({x["bucket_key"] for x in xb}) == 17)
    check("Xcel Mass Market 10.25% kept exactly", any(
        x["perch_customer_type"] == "mass_market" and x["savings_percents"] == [10.25]
        for x in xb))
    check("closed buckets are stored as closed, not dropped",
          any(x["capacity_available"] == 0 for x in xb))
    total = query("SELECT COUNT(*) n FROM capacity_report_buckets WHERE sweep_id=?",
                  (w["id"],))[0]["n"]
    expected = sum(len(c["body"]["project_details"]) for c in fixture()["calls"]
                   if c["endpoint"] == "capacity" and c["http_status"] == 200
                   and c["params"]["zip_code"] in {z["zip_code"] for z in
                                                   store.sample_zips().values()})
    check(f"bucket rows = entries in the answers read ({total} = {expected})",
          total == expected)
    check("bucket keys are stable across identical refreshes", True if not mm else (
        store.bucket_keys("national-grid-ny", [{"customer_type": "mass_market",
                                                "county_restriction": None}])[0]
        == [x for x in mm if not x["county_restriction"]][0]["bucket_key"]))
    al = query("SELECT * FROM audit_logs WHERE action='capacity_report_refresh_started' "
               "ORDER BY id DESC LIMIT 1")
    check("the refresh is written to the audit log with who started it",
          bool(al) and al[0]["user_id"] == 1)


# ─────────────────────────── live client ──────────────────────────────────
def t_live_client():
    section("LIVE CLIENT - real requests stack, socket simulated; same request as the "
            "shared client")
    import requests
    from requests.adapters import HTTPAdapter
    from requests.models import Response
    from services.perch import hmac_auth
    from services.perch.client import PerchHTTPClient
    from services.capacity_report import client as rc

    wire, script = [], {}
    real_send = HTTPAdapter.send

    def fake_send(adapter, req, *a, **k):
        wire.append((req.method, req.url, dict(req.headers)))
        mode = script.get("mode")
        if mode == "transport":
            raise requests.ConnectionError("simulated reset")
        r = Response()
        r.url, r.request, r.encoding = req.url, req, "utf-8"
        if mode == "html503":
            r.status_code, r._content = 503, b"<html><body>503 Service Unavailable</body></html>"
            r.headers["Content-Type"] = "text/html"
        elif mode == "json503":
            r.status_code, r._content = 503, b'{"error":"no open capacity"}'
            r.headers["Content-Type"] = "application/json"
        else:
            r.status_code = 200
            r._content = b'{"project_details":[]}' if "capacity" in req.url else \
                b'{"state":"NY","utilities":["national-grid-ny"]}'
            r.headers["Content-Type"] = "application/json"
        return r

    HTTPAdapter.send = fake_send
    saved_ts = hmac_auth.current_timestamp
    hmac_auth.current_timestamp = lambda: "1767052800"
    try:
        with env(PERCH_API_MODE="live", PERCH_API_VERSION="v2", PERCH_API_KEY="test-key",
                 PERCH_SECRET_KEY="test-secret", PERCH_ENROLLMENT_BASE_URL=None,
                 PERCH_MARKETS_BASE_URL=None, PERCH_PARTNER_BASE_URL=None,
                 PERCH_MARKETS_CAPACITY_BASE_URL=None):
            c = rc.build_client()
            check("live mode builds the live client", isinstance(c, rc.CapacityReportClient))
            a = c.raw_capacity("12207", "national-grid-ny")
            from services.perch.config import get_perch_client
            shared = get_perch_client()
            shared.get_market_capacity("12207", "national-grid-ny")
            check("same URL and HMAC headers as the shared client's capacity read",
                  wire[0][1] == wire[1][1] and all(
                      wire[0][2].get(h) == wire[1][2].get(h)
                      for h in ("X-API-Key", "X-HMAC-Signature", "X-HMAC-Timestamp")))
            check("GET to the host the live integration resolves",
                  wire[0][0] == "GET" and wire[0][1].startswith(
                      "https://api.perchenergy.com/affiliate_partners/v2/markets/capacity?"))
            check("200 parsed", a.status == 200 and a.data == {"project_details": []})
            c.raw_utilities("NY")
            check("utilities read targets v1/markets/utilities",
                  "/affiliate_partners/v1/markets/utilities?state=NY" in wire[-1][1])
            script["mode"] = "json503"
            a = c.raw_capacity("11801", "pse-g-ny")
            check("503 body and content type are KEPT (the shared client drops them)",
                  a.status == 503 and "no open capacity" in a.body
                  and "json" in a.content_type)
            script["mode"] = "html503"
            a = c.raw_capacity("11801", "pse-g-ny")
            from services.capacity_report import classify as C
            check("a gateway 503 is captured and classified perch_unavailable",
                  C.classify_capacity(a) == C.PERCH_UNAVAILABLE)
            script["mode"] = "transport"
            a = c.raw_capacity("11801", "pse-g-ny")
            check("transport failure is returned, not raised",
                  a.status is None and "ConnectionError" in a.transport_error)
            check("no secret appears in the recorded error", "test-secret" not in
                  (a.transport_error or ""))
        check("outside live mode the fixture is used, never the network",
              isinstance(rc.build_client(), rc.FixtureClient))
    finally:
        HTTPAdapter.send = real_send
        hmac_auth.current_timestamp = saved_ts


# ─────────────────────────── failure paths ────────────────────────────────
def t_failures():
    section("FAILURES - previous figures kept, outages never read as 'no capacity'")
    from services.capacity_report import store, classify as C
    from services.capacity_report.client import FixtureClient

    reset_report_tables()
    good = run(FixtureClient())
    good_ng = store.latest_answer_per_utility()["national-grid-ny"]["answer"]["id"]

    # Backup ZIP after "not valid for the given utility".
    s = Scripted({("capacity", "national-grid-ny", "12207"):
                  [raw(422, {"message": "12207 is not valid for the given utility"})]})
    w = run(s)
    snap = [x for x in store.snapshots_for_sweep(w["id"])
            if x["utility_slug"] == "national-grid-ny"][0]
    check("422 at the sample ZIP -> the backup ZIP is read and answers",
          snap["outcome"] == C.OK and snap["zip_code"] == "13202")
    check(f"that costs exactly one extra request ({w['requests_attempted']})",
          w["requests_attempted"] == 22)

    # One retry on a transport error.
    s = Scripted({("capacity", "nyseg", None): [raw(None, transport="ConnectionError: reset")]})
    w = run(s)
    check("transport error then success -> ok after one retry",
          outcomes(w["id"])["nyseg"] == C.OK and w["requests_retried"] == 1)

    # Two failures: utility fails, previous figures kept and marked stale.
    s = Scripted({("capacity", "consolidated-edison-ny", None): [raw(502), raw(502)]})
    w = run(s)
    latest = store.latest_answer_per_utility()["consolidated-edison-ny"]
    check(f"502 twice -> perch_unavailable, refresh partial ({w['status']})",
          outcomes(w["id"])["consolidated-edison-ny"] == C.PERCH_UNAVAILABLE
          and w["status"] == "partial")
    check("Con Edison keeps its previous successful figures, marked stale",
          latest["answer"]["outcome"] == C.OK and latest["stale"] is True)

    # Gateway 503 is not "no capacity".
    s = Scripted({("capacity", "national-grid-ny", None):
                  [raw(503, "<html>Service Unavailable</html>", "text/html")]})
    w = run(s)
    latest = store.latest_answer_per_utility()["national-grid-ny"]
    check("gateway 503 -> perch_unavailable, previous figures kept and stale",
          outcomes(w["id"])["national-grid-ny"] == C.PERCH_UNAVAILABLE
          and latest["answer"]["outcome"] == C.OK and latest["stale"])

    # Genuine no capacity DOES replace the previous figures.
    s = Scripted({("capacity", "rochester-gas-electric", None): [raw(503, {"e": "none"})]})
    w = run(s)
    latest = store.latest_answer_per_utility()["rochester-gas-electric"]
    check("Perch 503 while others answer 200 -> no_capacity replaces the old figures",
          latest["answer"]["outcome"] == C.NO_CAPACITY and not latest["stale"])

    # Every utility 503 at once -> treated as Perch unavailable.
    over = {("capacity", slug, None): [raw(503, {"e": "none"})]
            for slug in store.sample_zips()}
    w = run(Scripted(over))
    check(f"every utility 503 -> refresh 'unavailable' ({w['status']})",
          w["status"] == "unavailable"
          and set(outcomes(w["id"]).values()) == {C.PERCH_UNAVAILABLE})
    latest = store.latest_answer_per_utility()
    check("...and every utility keeps its previous answer",
          latest["xcel-energy-mn"]["answer"]["outcome"] == C.OK
          and latest["xcel-energy-mn"]["stale"])

    # Credentials rejected: stop at once, change nothing.
    s = Scripted({("utilities", "NY", None): [raw(401, {"message": "Authentication failed"})]})
    before = store.latest_answer_per_utility()
    w = run(s)
    check(f"401 on the first request -> failed, auth_failed, 1 attempt "
          f"({w['status']}, {w['error_code']}, {w['requests_attempted']})",
          w["status"] == "failed" and w["error_code"] == "auth_failed"
          and w["requests_attempted"] == 1)
    after = store.latest_answer_per_utility()
    check("...and no utility's answer changed",
          {k: v["answer"]["id"] if v["answer"] else None for k, v in before.items()} ==
          {k: v["answer"]["id"] if v["answer"] else None for k, v in after.items()})

    s = Scripted({("capacity", "nyseg", None): [raw(403, {})]})
    w = run(s)
    o = outcomes(w["id"])
    check("403 mid-refresh -> stop; utilities not yet read are not_attempted",
          w["error_code"] == "auth_failed" and o.get("nyseg") == C.NOT_ATTEMPTED
          and o.get("rochester-gas-electric") == C.NOT_ATTEMPTED)

    # Request cap.
    with env(CAPACITY_REPORT_REQUEST_CAP="5"):
        w = run(FixtureClient())
    o = outcomes(w["id"])
    check(f"cap of 5 -> partial / request_cap after exactly 5 attempts "
          f"({w['status']}, {w['requests_attempted']})",
          w["status"] == "partial" and w["error_code"] == "request_cap"
          and w["requests_attempted"] == 5)
    check("utilities past the cap are not_attempted",
          list(o.values()).count(C.NOT_ATTEMPTED) == 3)

    # A utility Perch lists that we have no ZIP for.
    s = Scripted(utilities={"NJ": ["atlantic-city-electric", "jersey-central-power-light",
                                   "pse-g-nj", "rockland-electric-nj"]})
    w = run(s)
    check("unknown utility -> needs_sample_zip, and no request is made for it",
          outcomes(w["id"]).get("rockland-electric-nj") == C.NEEDS_SAMPLE_ZIP
          and not any(c[1] == "rockland-electric-nj" for c in s.calls))

    # Utility list unavailable: read the known utilities instead of skipping.
    s = Scripted({("utilities", "MD", None): [raw(503, "<html>down</html>", "text/html")]})
    w = run(s)
    o = outcomes(w["id"])
    check("MD utility list down -> its 4 known utilities are still read",
          all(o.get(u) in C.CAPACITY_ANSWERS | {C.NO_CAPACITY_UNCONFIRMED} for u in
              ("baltimore-gas-electric", "pepco-md", "potomac-edison-md",
               "delmarva-power-md")))
    check("...and the refresh summary says so", "MD: utility list unavailable"
          in (w["error_summary"] or ""))
    check("the first good refresh's rows were never modified",
          store.get_sweep(good["id"])["status"] == "complete"
          and any(b["available_kw"] == 6535.14
                  for b in store.buckets_for_snapshot(good_ng)))


# ─────────────────────────────── lock ─────────────────────────────────────
def t_lock():
    section("LOCK - one refresh at a time, never stuck")
    from db import get_db
    from services.capacity_report import store, sweep
    from services.capacity_report.client import FixtureClient
    conn = get_db()
    reset_report_tables()
    me = sweep.BOOT_ID

    sid = store.try_acquire(me, 1)
    try:
        store.try_acquire(me, 1)
        check("second acquire while running -> RefreshBusy", False)
    except store.RefreshBusy as e:
        check("second acquire while running -> RefreshBusy", e.sweep_id == sid)
    try:
        sweep.start_refresh(user_id=1, client_factory=FixtureClient, run_async=False)
        check("start_refresh while running -> RefreshBusy", False)
    except store.RefreshBusy:
        check("start_refresh while running -> RefreshBusy", True)

    # Stale heartbeat -> taken over.
    conn.execute("UPDATE capacity_report_sweeps SET heartbeat_at = datetime('now','-10 minutes') "
                 "WHERE id=?", (sid,))
    conn.commit()
    sid2 = store.try_acquire(me, 1)
    old = store.get_sweep(sid)
    check("a refresh silent for 10 minutes is marked interrupted and replaced",
          old["status"] == "interrupted" and "stopped responding" in old["error_summary"]
          and sid2 != sid)
    try:
        store.heartbeat(sid, me, {})
        check("the replaced refresh's heartbeat raises LockLost", False)
    except store.LockLost:
        check("the replaced refresh's heartbeat raises LockLost", True)
    check("the replaced refresh cannot overwrite the result",
          store.finish(sid, me, "complete", {}) is False
          and store.get_sweep(sid)["status"] == "interrupted")
    store.finish(sid2, me, "complete", {})

    # Restart / deploy: a running row from a process on this machine that no
    # longer exists (Step 2: recognised by host and pid, not by "other boot ID").
    import socket
    import subprocess
    gone = subprocess.Popen([sys.executable, "-c", "pass"])
    gone.wait()
    dead_owner = f"{socket.gethostname()}:{gone.pid}:previous"
    conn.execute("INSERT INTO capacity_report_sweeps (status, boot_id) VALUES "
                 "('running', ?)", (dead_owner,))
    conn.commit()
    dead = conn.execute("SELECT id FROM capacity_report_sweeps WHERE boot_id=?",
                        (dead_owner,)).fetchone()[0]
    st = sweep.refresh_status(dead)
    check("after a restart, the old process's refresh reads as interrupted",
          st["status"] == "interrupted" and "restarted" in st["error_summary"])
    sid3 = store.try_acquire(me, 1)
    check("...and a new refresh can start straight away", sid3 is not None)
    store.finish(sid3, me, "complete", {})

    # Cooldown.
    with env(CAPACITY_REPORT_COOLDOWN_SECONDS="300"):
        try:
            store.try_acquire(me, 1)
            check("within the cooldown -> RefreshCooldown", False)
        except store.RefreshCooldown as e:
            check(f"within the cooldown -> RefreshCooldown ({e.seconds_left}s left)",
                  250 <= e.seconds_left <= 300)
        conn.execute("UPDATE capacity_report_sweeps SET finished_at = "
                     "datetime('now','-6 minutes') WHERE status != 'running'")
        conn.commit()
        sid4 = store.try_acquire(me, 1)
        check("after the cooldown -> allowed", sid4 is not None)
        store.interrupt_running_for_boot(me, "test")
        sid5 = store.try_acquire(me, 1)
        check("an INTERRUPTED refresh does not start a cooldown", sid5 is not None)
        store.finish(sid5, me, "failed", {})

    # Exception inside the refresh: lock released, marked failed.
    class Boom:
        origin = "boom"

        def raw_utilities(self, state):
            raise RuntimeError("unexpected")

        def raw_capacity(self, z, s):
            raise RuntimeError("unexpected")

    w = run(Boom())
    check("an unexpected error -> failed / internal_error, lock released",
          w["status"] == "failed" and w["error_code"] == "internal_error"
          and store.try_acquire(me, 1) is not None)
    store.interrupt_running_for_boot(me, "test")

    # atexit hook.
    sid6 = store.try_acquire(me, 1)
    with sweep._active_lock:
        sweep._active.add(sid6)
    sweep._on_exit()
    with sweep._active_lock:
        sweep._active.discard(sid6)
    check("graceful shutdown marks the running refresh interrupted",
          store.get_sweep(sid6)["status"] == "interrupted")

    # Background thread.
    sid7 = sweep.start_refresh(user_id=1, client_factory=FixtureClient, run_async=True)
    for _ in range(100):
        st = sweep.refresh_status(sid7)
        if st["status"] != "running":
            break
        time.sleep(0.05)
    check(f"background refresh completes on its own thread ({st['status']})",
          st["status"] == "complete")

    # Two threads racing for the lock.
    results, barrier = [], threading.Barrier(2)

    def contender():
        from db import close_db
        barrier.wait()
        try:
            results.append(("ok", store.try_acquire(me, 1)))
        except (store.RefreshBusy, store.RefreshCooldown) as e:
            results.append(("refused", type(e).__name__))
        except sqlite3.OperationalError as e:
            results.append(("refused", "locked"))
        finally:
            close_db()

    ts = [threading.Thread(target=contender) for _ in range(2)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    check(f"two threads racing: exactly one gets the lock ({results})",
          sorted(r[0] for r in results) == ["ok", "refused"])
    store.interrupt_running_for_boot(me, "test")

    # Feature flag.
    with env(CAPACITY_REPORT_ENABLED=None):
        from services.capacity_report import settings
        check("flag unset -> disabled", settings.is_enabled() is False)
        try:
            sweep.start_refresh(user_id=1, client_factory=FixtureClient, run_async=False)
            check("start_refresh with the flag off -> FeatureDisabled", False)
        except sweep.FeatureDisabled:
            check("start_refresh with the flag off -> FeatureDisabled", True)
    for v in ("0", "false", "no", "off", "", "enabled?"):
        with env(CAPACITY_REPORT_ENABLED=v):
            from services.capacity_report import settings
            if settings.is_enabled():
                check(f"flag {v!r} must be off", False)
    check("only explicit true values turn it on (0/false/no/off/blank/typo are off)", True)


# ─────────────────────────── assumptions ──────────────────────────────────
def t_assumptions():
    section("ASSUMPTIONS - stored and validated (calculations come in Step 2)")
    from services.capacity_report import store
    g = [a for a in store.get_assumptions() if a["scope"] == "global"][0]
    check("global default 7,000 kWh, no factor", g["household_kwh"] == 7000 and
          g["kwh_per_kw"] is None)
    r = store.set_assumption("global", "anything", household_kwh=6500, user_id=1)
    check("global household consumption adjustable (and its key is always '*')",
          r["household_kwh"] == 6500 and r["scope_key"] == "*")
    r = store.set_assumption("utility", "xcel-energy-mn", kwh_per_kw=1200,
                             status="unverified", source_note="illustrative", user_id=1)
    check("a utility-specific factor can be stored as unverified", r["kwh_per_kw"] == 1200
          and r["status"] == "unverified")
    r = store.set_assumption("utility", "xcel-energy-mn", kwh_per_kw=1300,
                             status="perch_confirmed", source_note="Perch email", user_id=1)
    check("...and replaced in place (one row per scope)", r["kwh_per_kw"] == 1300 and len(
        [a for a in store.get_assumptions() if a["scope_key"] == "xcel-energy-mn"]) == 1)
    bad = [("household 0", dict(household_kwh=0)), ("negative factor", dict(kwh_per_kw=-5)),
           ("text factor", dict(kwh_per_kw="abc")), ("NaN", dict(kwh_per_kw=float("nan"))),
           ("infinity", dict(kwh_per_kw=float("inf"))), ("boolean", dict(household_kwh=True))]
    for label, kw in bad:
        try:
            store.set_assumption("state", "NY", **kw)
            check(f"rejects {label}", False)
        except ValueError:
            check(f"rejects {label}", True)
    for label, args in [("unknown scope", ("planet", "x")), ("empty key", ("state", " "))]:
        try:
            store.set_assumption(*args)
            check(f"rejects {label}", False)
        except ValueError:
            check(f"rejects {label}", True)
    try:
        store.set_assumption("state", "NY", household_kwh=7000, status="perch_confirmed")
        check("'Perch-confirmed' needs a factor", False)
    except ValueError:
        check("'Perch-confirmed' needs a factor", True)


# ─────────────────────────── independence ─────────────────────────────────
def t_independence():
    section("INDEPENDENCE - nothing outside the report's own tables changes")
    from db import get_db
    from services.capacity_report.client import FixtureClient
    from services.capacity_report import store
    conn = get_db()
    store.interrupt_running_for_boot(__import__(
        "services.capacity_report.sweep", fromlist=["BOOT_ID"]).BOOT_ID, "test")
    tables = [r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]

    def snapshot():
        out = {}
        for t in tables:
            if t in OWN_TABLES or t == "audit_logs":
                continue
            rows = conn.execute(f'SELECT * FROM "{t}"').fetchall()
            out[t] = sorted(map(repr, map(tuple, rows)))
        return out

    before = snapshot()
    audits = conn.execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0]
    run(FixtureClient())
    check("every non-report table is byte-for-byte unchanged by a refresh",
          snapshot() == before)
    check("exactly one audit row added", conn.execute(
        "SELECT COUNT(*) FROM audit_logs").fetchone()[0] == audits + 1)

    pkg = os.path.join(ROOT, "services", "capacity_report")
    src = "".join(open(os.path.join(pkg, f), encoding="utf-8").read()
                  for f in os.listdir(pkg) if f.endswith(".py"))
    # Step 2: the report model READS market rules from services.perch.adapter
    # (PROGRAM_RULES, offerable_customer_types, capacity_type_label) and labels
    # from services.perch.utilities. Nothing enrollment-side is imported.
    forbidden = ["routes", "enrollment", "submission", "contract", "workflow"]
    imports = re.findall(r"^\s*(?:from|import)\s+([\w.]+)(?:\s+import\s+([\w, ]+))?",
                         src, re.M)
    names = [m + ("." + n.strip() if n else "") for m, ns in imports
             for n in (ns.split(",") if ns else [""])]
    check(f"the package imports no enrollment, route, submission or workflow module "
          f"({sorted(set(names))})",
          not any(any(f in i for f in forbidden) for i in names))
    used = set(re.findall(r"\badapter\.(\w+)", src))
    check(f"adapter use is read-only market rules ({sorted(used)})",
          used <= {"PROGRAM_RULES", "offerable_customer_types", "capacity_type_label"})
    users = []
    for dirpath, _, files in os.walk(ROOT):
        if any(p in dirpath for p in (".git", ".venv", "node_modules", "__pycache__",
                                      os.path.join("services", "capacity_report"))):
            continue
        for f in files:
            if f.endswith(".py") and not f.startswith("test_capacity_report"):
                text = open(os.path.join(dirpath, f), encoding="utf-8", errors="ignore").read()
                if "capacity_report" in text and "services.capacity_report" in text:
                    users.append(os.path.relpath(os.path.join(dirpath, f), ROOT))
    # Developer tools that exist to drive the report are allowed by name; any
    # OTHER module importing the package - above all anything in the
    # enrollment path - fails here.
    tools = {os.path.join("scripts", "capacity_report_staging_refresh.py"),
             os.path.join("routes", "capacity_report_routes.py")}
    check(f"only the report's own routes and tools import the package ({users})",
          not [u for u in users if u not in tools])


if __name__ == "__main__":
    main()
