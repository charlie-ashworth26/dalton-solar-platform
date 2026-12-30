"""
Capacity Report, Step 2: multi-worker locking, conservative 503s, the
calculations, the report model and the admin routes.

Data: the read-only PRODUCTION answers captured on 2026-12-29 (market data
only). Changes between refreshes are scripted over the same data. Several
tests start real separate OS processes against the same SQLite file, the way
gunicorn workers share it. Nothing here reaches Perch.

Run: python test/test_capacity_report_step2.py
"""
import json
import os
import socket
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _ubs_test_db  # noqa: F401  - throwaway database
os.environ.setdefault("PERCH_API_MODE", "mock")

from test_capacity_report_step1 import (BASE_ENV, Scripted, env, raw,  # noqa: E402
                                        reset_report_tables, run)

FAILS = []
KNOWN_TOTALS = {"mass_market": 14545.78, "lmi": 12289.88, "residential": 6971.5,
                "lmi_ira": 5452.75}


def check(label, cond):
    print(f"  [{'PASS' if cond else 'FAIL'}] {label}")
    if not cond:
        FAILS.append(label)


def section(t):
    print("\n" + "=" * 72 + "\n" + t + "\n" + "=" * 72)


def close(a, b, tol=0.005):
    return a is not None and b is not None and abs(a - b) <= tol


# ───────────────────────── worker processes ───────────────────────────────
WORKER = r"""
import os, sys, time, json
sys.path.insert(0, sys.argv[1])
os.environ["DALTON_DB_PATH"] = sys.argv[2]
os.environ["PERCH_API_MODE"] = "mock"
os.environ["CAPACITY_REPORT_COOLDOWN_SECONDS"] = "0"
os.environ["CAPACITY_REPORT_HEARTBEAT_INTERVAL_SECONDS"] = "0.2"
mode = sys.argv[3]
from services.capacity_report import store, sweep
if mode == "race":
    start_at = float(sys.argv[4])
    while time.time() < start_at:
        time.sleep(0.001)
    try:
        sid = store.try_acquire(sweep.BOOT_ID, None)
        print(json.dumps({"won": sid}), flush=True)
    except store.RefreshBusy:
        print(json.dumps({"busy": True}), flush=True)
    except Exception as e:
        print(json.dumps({"error": repr(e)}), flush=True)
elif mode == "hold":
    sid = store.try_acquire(sweep.BOOT_ID, None)
    print(json.dumps({"sweep_id": sid, "boot_id": sweep.BOOT_ID}), flush=True)
    with sweep._Ticker(sid):
        sys.stdin.readline()          # hold until the parent says go
    print(json.dumps({"finished": store.finish(sid, sweep.BOOT_ID, "complete", {})}), flush=True)
"""


def worker(mode, *args):
    import db
    return subprocess.Popen([sys.executable, "-c", WORKER, ROOT, db.DB_PATH, mode, *map(str, args)],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True)


def t_multiworker():
    section("MULTI-WORKER LOCKING - safe across processes, not just threads")
    from db import get_db
    from services.capacity_report import store, sweep
    conn = get_db()
    reset_report_tables()

    check("boot ID names host and process", sweep.BOOT_ID.startswith(
        f"{socket.gethostname()}:{os.getpid()}:"))

    # 1. Six processes race for the lock at the same instant: exactly one wins.
    start_at = time.time() + 1.5
    procs = [worker("race", start_at) for _ in range(6)]
    outs = [json.loads(p.communicate(timeout=60)[0].strip().splitlines()[-1]) for p in procs]
    winners = [o for o in outs if "won" in o]
    check(f"6 processes race: exactly one takes the lock ({outs})",
          len(winners) == 1 and sum(1 for o in outs if o.get("busy")) == 5)
    running = conn.execute("SELECT COUNT(*) FROM capacity_report_sweeps "
                           "WHERE status='running'").fetchone()[0]
    check("exactly one running row in the database", running == 1)
    # That winner's process has exited, so its refresh is dead: recovered.
    n = store.recover_stale_committed(sweep.BOOT_ID)
    check("the exited winner's refresh is recovered (dead pid on this host)", n == 1)

    # 2. Another LIVE worker holds a refresh: this worker must not interrupt it.
    holder = worker("hold")
    info = json.loads(holder.stdout.readline())
    sid = info["sweep_id"]
    check("holder worker has a different boot ID", info["boot_id"] != sweep.BOOT_ID)
    store.recover_stale_committed(sweep.BOOT_ID)
    check("a live sibling's refresh is NOT interrupted by recovery",
          store.get_sweep(sid)["status"] == "running")
    try:
        store.try_acquire(sweep.BOOT_ID, None)
        check("acquire while a sibling refreshes -> RefreshBusy", False)
    except store.RefreshBusy as e:
        check("acquire while a sibling refreshes -> RefreshBusy", e.sweep_id == sid)
    check("refresh_status from this worker leaves it running",
          sweep.refresh_status(sid)["status"] == "running")

    # 3. The sibling's ticker keeps it fresh between requests.
    conn.execute("UPDATE capacity_report_sweeps SET heartbeat_at = datetime('now','-10 minutes') "
                 "WHERE id=?", (sid,))
    conn.commit()
    time.sleep(1.5)
    fresh = conn.execute("SELECT heartbeat_at > datetime('now','-30 seconds') FROM "
                         "capacity_report_sweeps WHERE id=?", (sid,)).fetchone()[0]
    check("the heartbeat ticker refreshed the sibling's heartbeat on its own", fresh == 1)
    check("...so it is still not recoverable",
          store.recover_stale_committed(sweep.BOOT_ID) == 0
          and store.get_sweep(sid)["status"] == "running")
    holder.stdin.write("go\n")
    holder.stdin.flush()
    done = json.loads(holder.communicate(timeout=30)[0].strip().splitlines()[-1])
    check("the sibling finishes its own refresh normally",
          done["finished"] is True and store.get_sweep(sid)["status"] == "complete")

    # 4. Another MACHINE: never judged dead by pid, only by a stale heartbeat.
    conn.execute("INSERT INTO capacity_report_sweeps (status, boot_id) VALUES "
                 "('running', 'some-other-host:12345:abc')")
    conn.commit()
    other = conn.execute("SELECT MAX(id) FROM capacity_report_sweeps").fetchone()[0]
    check("a fresh refresh on another machine is left alone",
          store.recover_stale_committed(sweep.BOOT_ID) == 0
          and store.get_sweep(other)["status"] == "running")
    conn.execute("UPDATE capacity_report_sweeps SET heartbeat_at = datetime('now','-5 minutes') "
                 "WHERE id=?", (other,))
    conn.commit()
    check("...and recovered once its heartbeat is stale (90 s window)",
          store.recover_stale_committed(sweep.BOOT_ID) == 1
          and "stopped responding" in store.get_sweep(other)["error_summary"])
    with env(CAPACITY_REPORT_HEARTBEAT_STALE_SECONDS=None):
        from services.capacity_report import settings
        check("default stale window is 90 s", settings.heartbeat_stale_seconds() == 90)

    # 5. An old-format boot ID (pre-Step-2 row) with a fresh heartbeat is kept.
    conn.execute("INSERT INTO capacity_report_sweeps (status, boot_id) VALUES "
                 "('running', 'deadbeef')")
    conn.commit()
    legacy = conn.execute("SELECT MAX(id) FROM capacity_report_sweeps").fetchone()[0]
    check("an unrecognised boot ID is not assumed dead",
          store.recover_stale_committed(sweep.BOOT_ID) == 0)
    conn.execute("UPDATE capacity_report_sweeps SET status='interrupted' WHERE id=?", (legacy,))
    conn.commit()


# ───────────────────────── conservative 503s ──────────────────────────────
def t_503():
    section("503s - only Perch's own answer replaces figures")
    from services.capacity_report import classify as C, store, view
    from services.capacity_report.client import FixtureClient
    reset_report_tables()
    run(FixtureClient())
    good = Scripted({("capacity", "pse-g-ny", None): [raw(200, {"project_details": [
        {"customer_type": "lmi", "capacity_available": True, "capacity_available_kw": 300.0,
         "savings_percents": [10], "county_restriction": None}]})]})
    run(good)
    latest = store.latest_answer_per_utility()["pse-g-ny"]
    check("PSEG LI now has a good answer (300 kW, scripted)",
          latest["answer"]["outcome"] == C.OK and not latest["stale"])

    # Empty-bodied 503 afterwards: figures kept, marked unconfirmed, not zero.
    run(Scripted({("capacity", "pse-g-ny", None): [raw(503, None, None)]}))
    latest = store.latest_answer_per_utility()["pse-g-ny"]
    check("empty 503 -> no_capacity_unconfirmed, previous figures kept",
          latest["latest_attempt"]["outcome"] == C.NO_CAPACITY_UNCONFIRMED
          and latest["answer"]["outcome"] == C.OK and latest["stale"])
    r = view.build_report()
    u = next(x for x in r["utilities"] if x["utility_slug"] == "pse-g-ny")
    check("report: status 'unconfirmed', still shows 300 kW (never zeroed)",
          u["status"] == view.STATUS_UNCONFIRMED and close(u["utility_wide"]["available_kw"], 300.0))
    check("report explains the unconfirmed answer",
          "not confirmed" in (u["latest_outcome_text"] or ""))

    # Gateway page: also kept.
    run(Scripted({("capacity", "pse-g-ny", None): [raw(503, "<html>x</html>", "text/html")]}))
    u = next(x for x in view.build_report()["utilities"] if x["utility_slug"] == "pse-g-ny")
    check("gateway 503 -> stale, 300 kW kept",
          u["status"] == view.STATUS_STALE and close(u["utility_wide"]["available_kw"], 300.0))

    # Perch's JSON 503: confirmed, replaces figures with no capacity.
    run(Scripted({("capacity", "pse-g-ny", None): [raw(503, {"error": "no capacity"})]}))
    u = next(x for x in view.build_report()["utilities"] if x["utility_slug"] == "pse-g-ny")
    check("JSON 503 -> confirmed no capacity replaces the figures",
          u["status"] == view.STATUS_NO_CAPACITY and u["utility_wide"]["available_kw"] == 0)

    # Transport error never becomes zero either.
    run(Scripted({("capacity", "consolidated-edison-ny", None):
                  [raw(0, None, None, transport="timeout"), raw(0, None, None, transport="timeout")]}))
    u = next(x for x in view.build_report()["utilities"]
             if x["utility_slug"] == "consolidated-edison-ny")
    check("timeouts -> stale, Con Edison keeps 546.33 kW",
          u["status"] == view.STATUS_STALE and close(u["utility_wide"]["available_kw"], 546.33))

    # A refresh whose only non-answers are unconfirmed is still complete.
    reset_report_tables()
    w = run(FixtureClient())
    check("fixture refresh (5 unconfirmed) is 'complete' with a note",
          w["status"] == "complete" and "unconfirmed" in (w["error_summary"] or ""))
    r = view.build_report()
    unconf = sorted(u["utility_slug"] for u in r["utilities"]
                    if u["status"] == view.STATUS_UNCONFIRMED)
    check(f"first-ever unconfirmed answers read 'unconfirmed', not 'unavailable' ({unconf})",
          unconf == sorted(["pse-g-ny", "delmarva-power-md", "pepco-md", "potomac-edison-md",
                            "atlantic-city-electric"]))


# ───────────────────────────── calculations ───────────────────────────────
def t_calc():
    section("CALCULATIONS - kW -> kWh -> enrollments, labelled by basis")
    from services.capacity_report import calc
    g = {"scope": "global", "scope_key": "*", "household_kwh": 7000, "kwh_per_kw": None,
         "status": "unverified"}
    b = {"bucket_key": "u:lmi:all", "utility_slug": "u", "state": "NY",
         "capacity_available": True, "available_kw": 100.0}

    e = calc.estimate_bucket(b, calc.Assumptions([g]))
    check("no factor -> kWh and enrollments are None (not zero), basis unavailable",
          e["annual_kwh"] is None and e["enrollments"] is None and e["basis"] == "unavailable")
    check("household default 7,000 kWh (Dalton assumption)", e["household_kwh"] == 7000)

    g2 = dict(g, kwh_per_kw=1200)
    e = calc.estimate_bucket(b, calc.Assumptions([g2]))
    check("100 kW x 1,200 = 120,000 kWh; /7,000 = 17 enrollments (rounded down)",
          e["annual_kwh"] == 120000 and e["enrollments"] == 17)
    check("unverified factor -> illustrative", e["basis"] == "illustrative")
    e = calc.estimate_bucket(b, calc.Assumptions([dict(g2, status="perch_confirmed")]))
    check("Perch-confirmed factor -> confirmed", e["basis"] == "confirmed")

    rows = [g2,
            {"scope": "state", "scope_key": "NY", "household_kwh": None, "kwh_per_kw": 1100,
             "status": "unverified"},
            {"scope": "utility", "scope_key": "u", "household_kwh": 6000, "kwh_per_kw": None,
             "status": "unverified"},
            {"scope": "bucket", "scope_key": "u:lmi:all", "household_kwh": None,
             "kwh_per_kw": 1300, "status": "perch_confirmed"}]
    a = calc.Assumptions(rows)
    e = calc.estimate_bucket(b, a)
    check("most specific wins: bucket factor 1,300, utility household 6,000",
          e["kwh_per_kw"] == 1300 and e["factor_scope"] == "bucket"
          and e["household_kwh"] == 6000 and e["household_scope"] == "utility")
    e2 = calc.estimate_bucket(dict(b, bucket_key="u:lmi_ira:all"), a)
    check("another bucket of the same utility falls through to the state factor",
          e2["kwh_per_kw"] == 1100 and e2["factor_scope"] == "state")
    check("mixed statuses -> overall mode illustrative", a.mode() == "illustrative")

    closed = calc.estimate_bucket(dict(b, capacity_available=False, available_kw=0),
                                  calc.Assumptions([g2]))
    check("a closed bucket is 0 kWh / 0 enrollments (a fact, not a gap)",
          closed["annual_kwh"] == 0 and closed["enrollments"] == 0)

    # Totals add per-bucket floors; a bucket with no factor marks it incomplete.
    a2 = calc.Assumptions([g, {"scope": "utility", "scope_key": "u", "household_kwh": None,
                               "kwh_per_kw": 1000, "status": "unverified"}])
    parts = [calc.estimate_bucket(dict(b, available_kw=10.5), a2),
             calc.estimate_bucket(dict(b, available_kw=10.5), a2),
             calc.estimate_bucket(dict(b, utility_slug="v", available_kw=50), a2)]
    t = calc.total(parts)
    check("total kW counts every bucket once (71)", t["available_kw"] == 71.0)
    check("total enrollments = sum of per-bucket floors (1 + 1), not floor of the sum",
          t["enrollments"] == 2 and t["annual_kwh"] == 21000)
    check("a bucket without a factor -> total marked incomplete",
          t["complete"] is False and t["buckets_without_factor"] == 1)
    t0 = calc.total([calc.estimate_bucket(b, calc.Assumptions([dict(g2, household_kwh=None)]))])
    check("no household figure -> enrollments None, kWh still given",
          t0["enrollments"] is None and t0["annual_kwh"] == 120000)


# ───────────────────────────── report model ───────────────────────────────
def t_report():
    section("REPORT MODEL - production fixture")
    from services.capacity_report import store, view
    from services.capacity_report.client import FixtureClient
    reset_report_tables()
    r0 = view.build_report()
    check("empty database -> has_data false, nothing invented",
          r0["has_data"] is False and r0["totals"] == [] and r0["priority"] == [])
    run(FixtureClient())
    r = view.build_report()
    totals = {t["perch_type"]: t for t in r["totals"]}
    check(f"totals by Perch type equal production ({ {k: v['available_kw'] for k, v in totals.items()} })",
          set(totals) == set(KNOWN_TOTALS)
          and all(close(totals[k]["available_kw"], v) for k, v in KNOWN_TOTALS.items()))
    check("type labels are distinct (Mass Market is not shown as 'Residential')",
          len({t["type_label"] for t in r["totals"]}) == len(r["totals"])
          and totals["mass_market"]["type_label"] == "Mass Market")

    # Each bucket counted once, whatever programs it serves.
    wide = [b for u in r["utilities"] for b in u["buckets"]
            if b["area"] == "utility_wide" and b["open"]]
    check("combined total = each open utility-wide bucket counted once",
          close(r["combined_total"]["available_kw"], sum(b["available_kw"] for b in wide)))
    check("combined total carries the 'separate pools unconfirmed' note",
          "not confirmed" in r["combined_total"]["note"])
    mm = [b for b in wide if b["perch_type"] == "mass_market"]
    check("Mass Market total = its buckets once, not once per program",
          close(totals["mass_market"]["available_kw"], sum(b["available_kw"] for b in mm)))

    # County buckets excluded from every total, each listed separately.
    co = r["county_opportunities"]
    check(f"14 county opportunities, 1,894.01 kW, listed separately ({len(co)})",
          len(co) == 14 and close(sum(c["available_kw"] for c in co), 1894.01))
    xcel = next(u for u in r["utilities"] if u["utility_slug"] == "xcel-energy-mn")
    xcel_wide = sum(b["available_kw"] for b in xcel["buckets"]
                    if b["area"] == "utility_wide" and b["open"])
    check("Xcel: 17 buckets kept separate; utility total excludes its county buckets",
          len(xcel["buckets"]) == 17 and close(xcel["utility_wide"]["available_kw"], xcel_wide)
          and xcel["county_buckets_open"] == 13)
    ng = next(u for u in r["utilities"] if u["utility_slug"] == "national-grid-ny")
    ng_mm = [b for b in ng["buckets"] if b["perch_type"] == "mass_market"]
    check("National Grid: two Mass Market buckets kept apart (6,535.14 wide, 50.04 in counties)",
          sorted(round(b["available_kw"], 2) for b in ng_mm) == [50.04, 6535.14]
          and sum(1 for b in ng_mm if b["area"] == "counties") == 1)
    check("totals note says county buckets are excluded",
          "utility-wide buckets only" in r["totals_note"])
    check("disclaimer: market capacity, not a Dalton allocation, no guarantee",
          "not an allocation to Dalton" in r["disclaimer"] and "guarantee" in r["disclaimer"])
    check("no bucket carries a name, ID or project label",
          all(set(b) == {"bucket_key", "perch_type", "type_label", "open", "available_kw",
                         "savings_percents", "area", "counties", "eligible_programs", "estimate"}
              for u in r["utilities"] for b in u["buckets"]))

    dom = next(u for u in r["utilities"] if u["utility_slug"] == "dominion-energy-va")
    check(f"Virginia: eligible programs are income-qualified only ({dom['eligible_programs']})",
          dom["eligible_programs"]
          and all("LMI" in p for p in dom["eligible_programs"]))
    check("no capacity estimates without a factor (basis unavailable everywhere)",
          all(t["basis"] == "unavailable" and t["enrollments"] is None for t in r["totals"]))
    check("priority ranked by kW while no factor is set",
          r["priority_basis"] == "available_kw"
          and r["priority"][0]["utility_slug"] == "national-grid-ny")
    check("no previous refresh -> no changes reported",
          r["changes_summary"]["has_previous"] is False)
    check("assumptions mode 'none', household 7,000",
          r["assumptions"]["mode"] == "none" and r["assumptions"]["household_kwh"] == 7000)

    # Second refresh with scripted changes.
    con_ed = json.loads(json.dumps(next(
        c["body"] for c in __import__("test_capacity_report_step1").fixture()["calls"]
        if c.get("params", {}).get("utility_name") == "consolidated-edison-ny")))
    details = con_ed["project_details"]
    i = next(n for n, d in enumerate(details) if d["capacity_available"]
             and d["capacity_available_kw"] > 100)
    details[i] = dict(details[i], capacity_available_kw=details[i]["capacity_available_kw"] - 100)
    run(Scripted({("capacity", "consolidated-edison-ny", None): [raw(200, con_ed)]}))
    r2 = view.build_report()
    ce = next(u for u in r2["utilities"] if u["utility_slug"] == "consolidated-edison-ny")
    ch = ce["changes"]["buckets"]
    check(f"change since previous refresh: Con Edison -100 kW on one bucket ({ch})",
          len(ch) == 1 and ch[0]["kind"] == "changed" and close(ch[0]["delta_kw"], -100.0))
    check("summary: 1 utility changed, -100 kW utility-wide",
          r2["changes_summary"]["utilities_changed"] == 1
          and close(r2["changes_summary"]["utility_wide_kw_delta"], -100.0))

    # Illustrative factor -> kWh and enrollments appear, labelled illustrative.
    store.set_assumption("global", "*", household_kwh=7000, kwh_per_kw=1200,
                         status="unverified", user_id=1)
    r3 = view.build_report()
    t3 = {t["perch_type"]: t for t in r3["totals"]}
    check("illustrative mode once an unverified factor is set",
          r3["assumptions"]["mode"] == "illustrative"
          and all(t["basis"] == "illustrative" for t in r3["totals"]))
    lmi_floor = sum(int(b["available_kw"] * 1200 // 7000) for u in r3["utilities"]
                    for b in u["buckets"]
                    if b["area"] == "utility_wide" and b["open"] and b["perch_type"] == "lmi")
    check(f"LMI enrollments = sum of per-bucket floors ({t3['lmi']['enrollments']})",
          t3["lmi"]["enrollments"] == lmi_floor and t3["lmi"]["enrollments"] > 0)
    check("priority now ranked by estimated enrollments", r3["priority_basis"] == "enrollments")
    store.set_assumption("global", "*", household_kwh=7000, kwh_per_kw=1200,
                         status="perch_confirmed", user_id=1)
    check("Perch-confirmed factor -> confirmed basis",
          all(t["basis"] == "confirmed" for t in view.build_report()["totals"]))
    store.set_assumption("global", "*", household_kwh=7000, kwh_per_kw=None,
                         status="unverified", user_id=1)

    hist = store.history("consolidated-edison-ny")
    check("history: one point per refresh for Con Edison", len(hist) == 2)


# ───────────────────────────── routes ─────────────────────────────────────
def t_routes():
    section("ROUTES - admin only, 404 when off, isolated")
    from app import app
    from db import get_db
    from services.capacity_report import store
    reset_report_tables()
    c = app.test_client()

    def login(email, pw):
        r = c.post("/api/auth/login", json={"email": email, "password": pw})
        return {"Authorization": f"Bearer {r.get_json()['token']}"}

    admin = login("admin@daltonsolar.com", "AdminPass1!")
    rep = login("charlie@daltonsolar.com", "RepPass1!")
    qa = login("qa@daltonsolar.com", "QaPass1!")
    dev = login("developer@perchenergy.com", "DevPass1!")
    base = "/api/admin/capacity-report"

    with env(CAPACITY_REPORT_ENABLED="0"):
        codes = [c.get(base).status_code, c.get(base, headers=admin).status_code,
                 c.post(base + "/refresh", headers=admin).status_code,
                 c.get(base + "/assumptions", headers=admin).status_code]
        check(f"flag off -> 404 for everyone, even admin ({codes})", codes == [404] * 4)
    with env(CAPACITY_REPORT_ENABLED=None):
        check("flag unset -> 404", c.get(base, headers=admin).status_code == 404)

    check("no token -> 401", c.get(base).status_code == 401)
    for name, h in (("sales rep", rep), ("QA", qa), ("developer", dev)):
        codes = [c.get(base, headers=h).status_code,
                 c.post(base + "/refresh", headers=h).status_code,
                 c.put(base + "/assumptions", headers=h, json={"household_kwh": 1}).status_code]
        check(f"{name} -> 403 on read, refresh and assumptions ({codes})", codes == [403] * 3)
    r = c.get(base, headers=admin)
    check("admin -> 200 with the report", r.status_code == 200 and "totals" in r.get_json())
    check("status probe: admin 200, rep 403",
          c.get(base + "/status", headers=admin).status_code == 200
          and c.get(base + "/status", headers=rep).status_code == 403)
    with env(CAPACITY_REPORT_ENABLED="0"):
        check("status probe 404 when off (nav stays hidden)",
              c.get(base + "/status", headers=admin).status_code == 404)
    check("/capacity-report deep link serves the app shell",
          c.get("/capacity-report").status_code == 200)

    # Refresh: 409 while another worker holds the lock.
    holder = worker("hold")
    sib = json.loads(holder.stdout.readline())["sweep_id"]
    r = c.post(base + "/refresh", headers=admin)
    check("refresh while another worker refreshes -> 409 with its id",
          r.status_code == 409 and r.get_json()["sweep_id"] == sib)
    holder.stdin.write("go\n")
    holder.stdin.flush()
    holder.communicate(timeout=30)
    conn = get_db()       # Flask's teardown closed the earlier connection
    conn.execute("DELETE FROM capacity_report_sweeps")
    conn.commit()

    from services.capacity_report import client as rc
    real_build = rc.build_client
    import services.capacity_report.sweep as sw
    sw_default = sw.start_refresh.__defaults__
    sw.start_refresh.__defaults__ = (None, rc.FixtureClient, True)
    try:
        r = c.post(base + "/refresh", headers=admin)
        check("refresh -> 202 with a sweep id", r.status_code == 202 and r.get_json()["sweep_id"])
        sid = r.get_json()["sweep_id"]
        for _ in range(100):
            st = c.get(f"{base}/refresh/{sid}", headers=admin).get_json()
            if st["status"] != "running":
                break
            time.sleep(0.1)
        check(f"refresh completes in the background ({st['status']})", st["status"] == "complete")
        with env(CAPACITY_REPORT_COOLDOWN_SECONDS="300"):
            r = c.post(base + "/refresh", headers=admin)
            check("refresh within cooldown -> 429 with seconds left",
                  r.status_code == 429 and r.get_json()["seconds_left"] > 0)
    finally:
        sw.start_refresh.__defaults__ = sw_default
        rc.build_client = real_build
    check("unknown refresh id -> 404", c.get(f"{base}/refresh/99999", headers=admin).status_code == 404)

    rep_data = c.get(base, headers=admin).get_json()
    check("report after refresh: 4 type totals", len(rep_data["totals"]) == 4)
    rid = get_db().execute("SELECT MIN(id) FROM capacity_report_results").fetchone()[0]
    r = c.get(f"{base}/raw/{rid}", headers=admin)
    check("raw Perch answer is available to admins", r.status_code == 200 and r.get_json()["body"])
    check("...and not to reps", c.get(f"{base}/raw/{rid}", headers=rep).status_code == 403)
    check("history -> 200", c.get(base + "/history?utility=nyseg", headers=admin).status_code == 200)
    check("refresh list -> 200", c.get(base + "/refreshes", headers=admin).status_code == 200)

    # Assumptions.
    audits = get_db().execute("SELECT COUNT(*) FROM audit_logs").fetchone()[0]
    bad = [c.put(base + "/assumptions", headers=admin, json=j).status_code for j in (
        {"household_kwh": 0}, {"household_kwh": -5}, {"household_kwh": "lots"},
        {"household_kwh": 7000, "kwh_per_kw": 0},
        {"household_kwh": None}, {"household_kwh": 7000, "status": "perch_confirmed"},
        {"scope": "planet", "scope_key": "x", "kwh_per_kw": 1})]
    check(f"invalid assumptions -> 400 ({bad})", bad == [400] * 7)
    r = c.put(base + "/assumptions", headers=admin,
              json={"household_kwh": 7000, "kwh_per_kw": 1150, "status": "unverified",
                    "source_note": "planning figure"})
    check("valid global assumption saved, mode illustrative",
          r.status_code == 200 and r.get_json()["assumptions"]["mode"] == "illustrative")
    r = c.put(base + "/assumptions", headers=admin,
              json={"scope": "utility", "scope_key": "nyseg", "kwh_per_kw": 1250,
                    "status": "perch_confirmed"})
    check("utility override saved", r.status_code == 200)
    check("each change audit-logged", get_db().execute(
        "SELECT COUNT(*) FROM audit_logs WHERE action='capacity_report_assumption_set'"
    ).fetchone()[0] == 2 and get_db().execute(
        "SELECT COUNT(*) FROM audit_logs").fetchone()[0] == audits + 2)
    rep_data = c.get(base, headers=admin).get_json()
    ny = next(u for u in rep_data["utilities"] if u["utility_slug"] == "nyseg")
    check("NYSEG uses its own confirmed factor; report stays illustrative overall",
          all(b["estimate"]["kwh_per_kw"] == 1250 for b in ny["buckets"])
          and rep_data["assumptions"]["mode"] == "illustrative")
    check("removing the global row -> 400",
          c.post(base + "/assumptions/remove", headers=admin,
                 json={"scope": "global", "scope_key": "*"}).status_code == 400)
    check("removing the utility override -> 200",
          c.post(base + "/assumptions/remove", headers=admin,
                 json={"scope": "utility", "scope_key": "nyseg"}).status_code == 200)
    check("removing it again -> 404",
          c.post(base + "/assumptions/remove", headers=admin,
                 json={"scope": "utility", "scope_key": "nyseg"}).status_code == 404)
    check("no DELETE method on any report route", not any(
        "DELETE" in (r.methods or ()) for r in app.url_map.iter_rules()
        if str(r).startswith(base)))
    store.set_assumption("global", "*", household_kwh=7000, kwh_per_kw=None, user_id=1)


def main():
    with env(**BASE_ENV):
        from db import init_db
        import seed
        init_db(reset=True)
        seed.seed()
        t_multiworker()
        t_503()
        t_calc()
        t_report()
        t_routes()
    if FAILS:
        raise AssertionError(f"{len(FAILS)} check(s) failed: {FAILS[0]}")
    print("\n== ALL CHECKS PASSED ==")


if __name__ == "__main__":
    main()
