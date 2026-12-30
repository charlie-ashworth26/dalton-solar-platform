r"""
One Capacity Report refresh against Perch STAGING, into a throwaway database.

PURPOSE
    End-to-end check of the Step 1 refresh with real Perch answers: the live
    client, signing, classification, storage and the lock - without touching
    your local development database or anything in production.

SAFETY
    * Refuses to run unless PERCH_API_MODE is live AND every Perch base URL the
      app resolves points at https://staging.api.perchenergy.com.
    * Writes ONLY to a new SQLite file in your temp folder (printed at the
      end). DALTON_DB_PATH is forced to that file before the app's database
      module loads, so your real database is never opened.
    * Every request passes a guard at the HTTP layer: GET only, staging host
      only, market utilities/capacity paths only. Anything else is refused
      before it leaves the machine. Read-only: no token, no enrollment.
    * About 21 requests, ~15 seconds. No retries beyond the refresh's own
      single retry on a transport error or non-503 5xx.

RUN (PowerShell, repo root; uses your staging values from .env):
    .\.venv\Scripts\python.exe .\scripts\capacity_report_staging_refresh.py
"""
import os
import sys
import tempfile
from urllib.parse import urlsplit

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

STAGING = "https://staging.api.perchenergy.com"
ALLOWED_SUFFIXES = ("/markets/utilities", "/markets/capacity")


def main():
    # 1. Throwaway database, fixed BEFORE the database module is imported.
    workdir = tempfile.mkdtemp(prefix="ubs_capacity_staging_")
    db_path = os.path.join(workdir, "capacity_report_staging.db")
    os.environ["DALTON_DB_PATH"] = db_path

    # 2. Staging settings from .env (real OS variables still win).
    from config_bootstrap import load_env_file
    load_env_file()
    from services.perch import config as pc
    hosts = {pc.get_markets_base_url(), pc.get_markets_capacity_base_url()}
    print("Capacity Report staging refresh - READ ONLY")
    print(f"  Perch mode : {pc.get_api_mode()}")
    for h in sorted(hosts):
        print(f"  Perch base : {h}")
    print(f"  API key    : {'SET' if os.environ.get('PERCH_API_KEY') else 'NOT SET'}, "
          f"secret {'SET' if os.environ.get('PERCH_SECRET_KEY') else 'NOT SET'}")
    if pc.get_api_mode() != pc.MODE_LIVE:
        sys.exit("Refusing: PERCH_API_MODE is not 'live' (nothing to test against).")
    if not all(h.startswith(STAGING + "/") for h in hosts):
        sys.exit("Refusing: a Perch base URL is not the staging host.")
    if not (os.environ.get("PERCH_API_KEY") and os.environ.get("PERCH_SECRET_KEY")):
        sys.exit("Refusing: staging credentials are NOT SET.")

    # 3. HTTP-layer guard: GET, staging host, market read paths only.
    from requests.adapters import HTTPAdapter
    real_send = HTTPAdapter.send
    wire = []

    def guarded_send(adapter, request, *a, **k):
        parts = urlsplit(request.url)
        ok = (request.method == "GET"
              and f"{parts.scheme}://{parts.netloc}" == STAGING
              and parts.path.endswith(ALLOWED_SUFFIXES))
        if not ok:
            raise PermissionError(f"BLOCKED: {request.method} {parts.netloc}{parts.path}")
        wire.append(parts.path)
        return real_send(adapter, request, *a, **k)

    HTTPAdapter.send = guarded_send

    # 4. One refresh, synchronously.
    os.environ["CAPACITY_REPORT_ENABLED"] = "1"
    os.environ["CAPACITY_REPORT_COOLDOWN_SECONDS"] = "0"
    from db import init_db
    init_db()
    from services.capacity_report import sweep, store
    from services.perch import markets
    print(f"  Markets    : {', '.join(markets.enabled_markets())}")
    print("\nRefreshing ...")
    sid = sweep.start_refresh(user_id=None, run_async=False)
    w = store.get_sweep(sid)

    print(f"\nRefresh {sid}: {w['status']}"
          + (f" ({w['error_code']}: {w['error_summary']})" if w['error_code'] else ""))
    print(f"  origin {w['data_origin']} | attempted {w['requests_attempted']} | "
          f"sent {w['requests_sent']} | retried {w['requests_retried']}")
    print(f"  utilities {w['utilities_total']}: ok {w['utilities_ok']}, "
          f"no capacity {w['utilities_no_capacity']}, failed {w['utilities_failed']}")
    print("\n  state  utility                        outcome            open buckets")
    for s in store.snapshots_for_sweep(sid):
        buckets = store.buckets_for_snapshot(s["id"])
        opened = sum(1 for b in buckets if b["capacity_available"])
        print(f"  {s['state']:<6} {s['utility_slug']:<30} {s['outcome']:<18} "
              f"{opened if s['outcome'] == 'ok' else '-'}")
    print(f"\n  HTTP requests that reached the network: {len(wire)} "
          f"(utilities {sum(p.endswith('/utilities') for p in wire)}, "
          f"capacity {sum(p.endswith('/capacity') for p in wire)})")
    print(f"  Throwaway database: {db_path}")
    print("  Nothing was written anywhere else. Delete the folder when done.")
    return 0 if w["status"] in ("complete", "partial") else 1


if __name__ == "__main__":
    sys.exit(main())
