"""
Database access for the Capacity Report, including the refresh lock.

THE LOCK IS A ROW, NEVER MEMORY
    The refresh lock is the capacity_report_sweeps row whose status is
    'running'. A partial unique index allows at most one such row, so the
    database itself refuses a second concurrent refresh even if two threads or
    processes race. Every way out of a refresh releases it:

      normal end        finish() moves the row to complete / partial / failed /
                        unavailable
      exception         sweep.py's finally block calls finish(..., 'failed')
      graceful exit     an atexit hook marks this process's running refresh
                        'interrupted' (gunicorn's normal worker shutdown)
      crash / kill /    any worker's next lock attempt or status read finds a
      restart / deploy  running row whose heartbeat is stale (a ticker keeps a
                        live one fresh), or whose process on this machine no
                        longer exists, and marks it 'interrupted'

    So a lock outlives a dead refresh by at most the heartbeat window (90 s),
    and a live refresh in another worker is never interrupted.

THE REFRESH CANNOT CORRUPT EARLIER DATA
    A refresh only ever INSERTS. Results, snapshots and buckets from earlier
    refreshes are never updated or deleted, so a failed or interrupted refresh
    leaves every previous successful figure in place.
"""
import hashlib
import json

from db import execute, get_db, query, query_one
from services.capacity_report import classify, settings

RUNNING = "running"
FINISHED_STATUSES = ("complete", "partial", "failed", "interrupted", "unavailable")


class RefreshBusy(Exception):
    """Another refresh is running."""

    def __init__(self, sweep_id):
        super().__init__(f"Refresh {sweep_id} is already running.")
        self.sweep_id = sweep_id


class RefreshCooldown(Exception):
    """A refresh finished too recently."""

    def __init__(self, seconds_left):
        super().__init__(f"Please wait {seconds_left} seconds before refreshing again.")
        self.seconds_left = seconds_left


class LockLost(Exception):
    """This refresh no longer holds the lock (it was taken over as stale)."""


# ─────────────────────────────── the lock ─────────────────────────────────
def process_alive_on_this_host(boot_id):
    """True / False when the boot ID belongs to a process on THIS machine and
    its liveness can be checked; None when it cannot be known here (another
    machine, an old-format ID). Never guesses 'dead' about another machine."""
    import os
    import socket
    parts = str(boot_id or "").split(":")
    if len(parts) != 3 or parts[0] != socket.gethostname():
        return None
    try:
        pid = int(parts[1])
    except ValueError:
        return None
    if pid == os.getpid():
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True          # exists, owned by someone else
    except OSError:
        return None          # cannot tell (e.g. platform limits)
    return True


def recover_stale(boot_id, conn=None):
    """Mark abandoned running refreshes 'interrupted'. Returns how many.

    SAFE ACROSS WORKERS AND PROCESSES. A running refresh is abandoned only if
      * its heartbeat is older than the stale window (a live refresh's ticker
        updates it every few seconds, so only a dead process goes silent), or
      * it was started on THIS machine by a process that no longer exists.
    A refresh owned by another live worker is never touched, whatever its boot
    ID. (Step 1 also treated "a different boot ID" as dead; with several
    gunicorn workers that would have interrupted a sibling's live refresh.)"""
    conn = conn or get_db()
    stale = settings.heartbeat_stale_seconds()
    rows = conn.execute(
        """SELECT id, boot_id,
                  heartbeat_at < datetime('now', ?) AS is_stale
             FROM capacity_report_sweeps WHERE status = 'running'""",
        (f"-{stale} seconds",)).fetchall()
    n = 0
    for sweep_id, owner, is_stale in rows:
        if is_stale:
            reason = "This refresh stopped responding."
        elif process_alive_on_this_host(owner) is False:
            reason = "The app restarted before this refresh finished."
        else:
            continue
        cur = conn.execute(
            """UPDATE capacity_report_sweeps
                  SET status = 'interrupted', finished_at = datetime('now'),
                      error_code = 'interrupted', error_summary = ?
                WHERE id = ? AND status = 'running'""", (reason, sweep_id))
        n += cur.rowcount
    return n


def recover_stale_committed(boot_id):
    conn = get_db()
    n = recover_stale(boot_id, conn)
    conn.commit()
    return n


def set_origin(sweep_id, origin):
    execute("UPDATE capacity_report_sweeps SET data_origin = ? WHERE id = ?",
            (str(origin)[:200], sweep_id))


def try_acquire(boot_id, user_id=None):
    """Take the refresh lock, or raise RefreshBusy / RefreshCooldown.

    One BEGIN IMMEDIATE transaction: recover abandoned refreshes, check for a
    live one, check the cooldown, insert the running row. The partial unique
    index backs this up against any race the transaction does not cover."""
    conn = get_db()
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        recover_stale(boot_id, conn)
        live = conn.execute(
            "SELECT id FROM capacity_report_sweeps WHERE status = 'running'").fetchone()
        if live:
            raise RefreshBusy(live[0])
        cooldown = settings.cooldown_seconds()
        if cooldown > 0:
            row = conn.execute(
                """SELECT CAST(strftime('%s', finished_at) AS INTEGER) + ?
                          - CAST(strftime('%s', 'now') AS INTEGER)
                     FROM capacity_report_sweeps
                    WHERE status IN ('complete', 'partial', 'failed', 'unavailable')
                      AND finished_at IS NOT NULL
                 ORDER BY finished_at DESC, id DESC LIMIT 1""",
                (cooldown,)).fetchone()
            if row and row[0] is not None and row[0] > 0:
                raise RefreshCooldown(int(row[0]))
        cur = conn.execute(
            """INSERT INTO capacity_report_sweeps (status, triggered_by_user_id, boot_id)
               VALUES ('running', ?, ?)""", (user_id, boot_id))
        conn.commit()
        return cur.lastrowid
    except Exception:
        conn.rollback()
        raise


def heartbeat(sweep_id, boot_id, counters):
    """Refresh the heartbeat and counters. Raises LockLost if this refresh no
    longer holds the lock, so it stops instead of writing as a ghost."""
    conn = get_db()
    cur = conn.execute(
        """UPDATE capacity_report_sweeps
              SET heartbeat_at = datetime('now'), requests_attempted = ?,
                  requests_sent = ?, requests_retried = ?
            WHERE id = ? AND status = 'running' AND boot_id = ?""",
        (counters.get("attempts", 0), counters.get("sent", 0), counters.get("retried", 0),
         sweep_id, boot_id))
    conn.commit()
    if cur.rowcount != 1:
        raise LockLost(f"Refresh {sweep_id} lost its lock.")


def tick(sweep_id, boot_id):
    """Ticker heartbeat: keep a live refresh fresh between requests. Returns
    False once the refresh no longer holds the lock."""
    conn = get_db()
    cur = conn.execute(
        """UPDATE capacity_report_sweeps SET heartbeat_at = datetime('now')
            WHERE id = ? AND status = 'running' AND boot_id = ?""", (sweep_id, boot_id))
    conn.commit()
    return cur.rowcount == 1


def finish(sweep_id, boot_id, status, counters, error_code=None, error_summary=None):
    """Release the lock with a final status. Only this process's running row
    is changed, so a refresh that was taken over cannot overwrite the result."""
    assert status in FINISHED_STATUSES
    conn = get_db()
    cur = conn.execute(
        """UPDATE capacity_report_sweeps
              SET status = ?, finished_at = datetime('now'), heartbeat_at = datetime('now'),
                  requests_attempted = ?, requests_sent = ?, requests_retried = ?,
                  utilities_total = ?, utilities_ok = ?, utilities_no_capacity = ?,
                  utilities_failed = ?, error_code = ?, error_summary = ?
            WHERE id = ? AND status = 'running' AND boot_id = ?""",
        (status, counters.get("attempts", 0), counters.get("sent", 0),
         counters.get("retried", 0), counters.get("utilities_total", 0), counters.get("utilities_ok", 0),
         counters.get("utilities_no_capacity", 0), counters.get("utilities_failed", 0),
         error_code, (error_summary or None) and str(error_summary)[:500],
         sweep_id, boot_id))
    conn.commit()
    return cur.rowcount == 1


def interrupt_running_for_boot(boot_id, reason):
    """atexit: this process is shutting down with a refresh still running."""
    conn = get_db()
    cur = conn.execute(
        """UPDATE capacity_report_sweeps
              SET status = 'interrupted', finished_at = datetime('now'),
                  error_code = 'interrupted', error_summary = ?
            WHERE status = 'running' AND boot_id = ?""", (reason[:500], boot_id))
    conn.commit()
    return cur.rowcount


def get_sweep(sweep_id):
    row = query_one("SELECT * FROM capacity_report_sweeps WHERE id = ?", (sweep_id,))
    return dict(row) if row else None


def recent_sweeps(limit=20):
    return [dict(r) for r in query(
        "SELECT * FROM capacity_report_sweeps ORDER BY id DESC LIMIT ?", (int(limit),))]


# ───────────────────────────── results ────────────────────────────────────
def _stored_body(body):
    if body is None:
        return None
    if len(body) > settings.MAX_STORED_BODY_CHARS:
        return body[:settings.MAX_STORED_BODY_CHARS] + "\n[truncated]"
    return body


def record_result(sweep_id, endpoint, state, utility_slug, zip_code, attempt, answer, outcome):
    cur = execute(
        """INSERT INTO capacity_report_results
             (sweep_id, endpoint, state, utility_slug, zip_code, attempt, http_status,
              outcome, content_type, body, error, duration_ms)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (sweep_id, endpoint, state, utility_slug, zip_code, attempt, answer.status,
         outcome, answer.content_type, _stored_body(answer.body),
         answer.transport_error, answer.duration_ms))
    return cur.lastrowid


def bucket_keys(utility_slug, project_details):
    """Stable identity for each bucket: utility + Perch type + sorted counties.

    Perch publishes no bucket IDs. Two entries that would share a key in one
    response (never seen in production) get '#2', '#3' ... in response order,
    so no bucket is ever merged into another."""
    keys, seen = [], {}
    for entry in project_details:
        counties = sorted(entry.get("county_restriction") or [])
        area = "all" if not counties else hashlib.sha1(
            "|".join(counties).encode("utf-8")).hexdigest()[:12]
        base = f"{utility_slug}:{entry.get('customer_type')}:{area}"
        seen[base] = seen.get(base, 0) + 1
        keys.append(base if seen[base] == 1 else f"{base}#{seen[base]}")
    return keys


def record_snapshot(sweep_id, state, utility_slug, outcome, result_id=None,
                    zip_code=None, project_details=None):
    """The decisive outcome for one utility in one refresh, plus its buckets
    when the outcome is 'ok'. One transaction: a snapshot never exists
    without its buckets."""
    conn = get_db()
    conn.commit()
    try:
        cur = conn.execute(
            """INSERT INTO capacity_report_utility_snapshots
                 (sweep_id, state, utility_slug, outcome, result_id, zip_code)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (sweep_id, state, utility_slug, outcome, result_id, zip_code))
        snapshot_id = cur.lastrowid
        if outcome == classify.OK:
            entries = [e for e in (project_details or []) if isinstance(e, dict)]
            for position, (entry, key) in enumerate(
                    zip(entries, bucket_keys(utility_slug, entries))):
                counties = entry.get("county_restriction")
                conn.execute(
                    """INSERT INTO capacity_report_buckets
                         (snapshot_id, sweep_id, state, utility_slug, position, bucket_key,
                          perch_customer_type, capacity_available, available_kw,
                          savings_percents_json, county_restriction_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (snapshot_id, sweep_id, state, utility_slug, position, key,
                     str(entry.get("customer_type") or "unknown"),
                     1 if entry.get("capacity_available") else 0,
                     _number(entry.get("capacity_available_kw")),
                     json.dumps(list(entry.get("savings_percents") or [])),
                     None if not counties else json.dumps(list(counties))))
        conn.commit()
        return snapshot_id
    except Exception:
        conn.rollback()
        raise


def _number(value):
    if isinstance(value, bool) or value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def reclassify_snapshots(sweep_id, from_outcome, to_outcome):
    """Used for the every-utility-503 rule. Only this refresh's rows change."""
    cur = execute(
        """UPDATE capacity_report_utility_snapshots SET outcome = ?
            WHERE sweep_id = ? AND outcome = ?""", (to_outcome, sweep_id, from_outcome))
    return cur.rowcount


def snapshots_for_sweep(sweep_id):
    return [dict(r) for r in query(
        """SELECT * FROM capacity_report_utility_snapshots WHERE sweep_id = ?
         ORDER BY id""", (sweep_id,))]


def latest_answer_per_utility():
    """For every utility ever seen: its most recent CAPACITY ANSWER (ok or
    no_capacity) from a finished refresh, and its most recent attempt of any
    kind. Where the latest attempt failed, the answer is the previous good one
    and the report marks it stale."""
    placeholders = ",".join("?" for _ in classify.CAPACITY_ANSWERS)
    answers = query(
        f"""SELECT s.* FROM capacity_report_utility_snapshots s
              JOIN capacity_report_sweeps w ON w.id = s.sweep_id AND w.status != 'running'
             WHERE s.outcome IN ({placeholders})
               AND s.id = (SELECT MAX(s2.id) FROM capacity_report_utility_snapshots s2
                             JOIN capacity_report_sweeps w2 ON w2.id = s2.sweep_id
                                                           AND w2.status != 'running'
                            WHERE s2.utility_slug = s.utility_slug
                              AND s2.outcome IN ({placeholders}))""",
        tuple(classify.CAPACITY_ANSWERS) * 2)
    attempts = query(
        """SELECT s.* FROM capacity_report_utility_snapshots s
             JOIN capacity_report_sweeps w ON w.id = s.sweep_id AND w.status != 'running'
            WHERE s.id = (SELECT MAX(s2.id) FROM capacity_report_utility_snapshots s2
                            JOIN capacity_report_sweeps w2 ON w2.id = s2.sweep_id
                                                          AND w2.status != 'running'
                           WHERE s2.utility_slug = s.utility_slug)""")
    out = {}
    for row in attempts:
        out[row["utility_slug"]] = {"latest_attempt": dict(row), "answer": None}
    for row in answers:
        out.setdefault(row["utility_slug"], {"latest_attempt": None, "answer": None})
        out[row["utility_slug"]]["answer"] = dict(row)
    for slug, item in out.items():
        a, t = item["answer"], item["latest_attempt"]
        item["stale"] = bool(a and t and t["id"] != a["id"])
    return out


def buckets_for_snapshot(snapshot_id):
    rows = query(
        "SELECT * FROM capacity_report_buckets WHERE snapshot_id = ? ORDER BY position",
        (snapshot_id,))
    out = []
    for r in rows:
        d = dict(r)
        d["savings_percents"] = json.loads(d.pop("savings_percents_json") or "[]")
        raw = d.pop("county_restriction_json")
        d["county_restriction"] = json.loads(raw) if raw else None
        out.append(d)
    return out


# ─────────────────────────── sample ZIPs ──────────────────────────────────
def sample_zips():
    return {r["utility_slug"]: dict(r) for r in query(
        "SELECT * FROM capacity_report_sample_zips")}


def note_sample_zip_outcome(utility_slug, outcome):
    execute(
        """UPDATE capacity_report_sample_zips
              SET last_outcome = ?, last_checked_at = datetime('now')
            WHERE utility_slug = ?""", (outcome, utility_slug))


# ─────────────────────────── assumptions ──────────────────────────────────
ASSUMPTION_SCOPES = ("global", "state", "utility", "bucket")
ASSUMPTION_STATUSES = ("unverified", "perch_confirmed")


def get_assumptions():
    return [dict(r) for r in query(
        "SELECT * FROM capacity_report_assumptions ORDER BY "
        "CASE scope WHEN 'global' THEN 0 WHEN 'state' THEN 1 WHEN 'utility' THEN 2 ELSE 3 END, "
        "scope_key")]


def _positive_or_none(name, value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError(f"{name} must be a number.")
    try:
        number = float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{name} must be a number.")
    if not number > 0 or number != number or number in (float("inf"),):
        raise ValueError(f"{name} must be greater than zero.")
    return number


def set_assumption(scope, scope_key, household_kwh=None, kwh_per_kw=None,
                   status="unverified", source_note=None, user_id=None):
    """Create or replace one assumption row. Validates everything it stores."""
    if scope not in ASSUMPTION_SCOPES:
        raise ValueError("Unknown assumption scope.")
    if status not in ASSUMPTION_STATUSES:
        raise ValueError("Unknown assumption status.")
    key = (scope_key or "").strip()
    if scope == "global":
        key = "*"
    if not key:
        raise ValueError("An assumption needs a scope key.")
    household = _positive_or_none("Household consumption", household_kwh)
    factor = _positive_or_none("kWh per kW", kwh_per_kw)
    if status == "perch_confirmed" and factor is None:
        raise ValueError("Only a kWh-per-kW factor can be marked Perch-confirmed.")
    execute(
        """INSERT INTO capacity_report_assumptions
             (scope, scope_key, household_kwh, kwh_per_kw, status, source_note,
              updated_by_user_id, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'))
           ON CONFLICT(scope, scope_key) DO UPDATE SET
             household_kwh = excluded.household_kwh, kwh_per_kw = excluded.kwh_per_kw,
             status = excluded.status, source_note = excluded.source_note,
             updated_by_user_id = excluded.updated_by_user_id,
             updated_at = excluded.updated_at""",
        (scope, key, household, factor, status, (source_note or None), user_id))
    return query_one(
        "SELECT * FROM capacity_report_assumptions WHERE scope = ? AND scope_key = ?",
        (scope, key))


def delete_assumption(scope, scope_key):
    """Remove a scoped override. The global row is the default and stays."""
    if scope == "global":
        raise ValueError("The global assumption cannot be removed; change it instead.")
    if scope not in ASSUMPTION_SCOPES:
        raise ValueError("Unknown assumption scope.")
    cur = execute("DELETE FROM capacity_report_assumptions WHERE scope = ? AND scope_key = ?",
                  (scope, (scope_key or "").strip()))
    return cur.rowcount


# ───────────────────────────── reads for the report ───────────────────────
def latest_finished_sweep():
    row = query_one("SELECT * FROM capacity_report_sweeps WHERE status != 'running' "
                    "ORDER BY id DESC LIMIT 1")
    return dict(row) if row else None


def running_sweep():
    row = query_one("SELECT * FROM capacity_report_sweeps WHERE status = 'running' "
                    "ORDER BY id DESC LIMIT 1")
    return dict(row) if row else None


def answers_for_utility(utility_slug, limit=2):
    """The utility's most recent capacity answers (ok / no_capacity) from
    finished refreshes, newest first."""
    placeholders = ",".join("?" for _ in classify.CAPACITY_ANSWERS)
    return [dict(r) for r in query(
        f"""SELECT s.* FROM capacity_report_utility_snapshots s
              JOIN capacity_report_sweeps w ON w.id = s.sweep_id AND w.status != 'running'
             WHERE s.utility_slug = ? AND s.outcome IN ({placeholders})
          ORDER BY s.id DESC LIMIT ?""",
        (utility_slug, *classify.CAPACITY_ANSWERS, int(limit)))]


def get_result(result_id):
    row = query_one("SELECT * FROM capacity_report_results WHERE id = ?", (result_id,))
    return dict(row) if row else None


def history(utility_slug=None, perch_type=None, limit=60):
    """Open kW in UTILITY-WIDE buckets per refresh, utility and Perch type,
    from each refresh's capacity answers (ok and no_capacity; no_capacity
    counts as zero because Perch confirmed it). County-restricted buckets are
    counted, not added. Oldest first."""
    where, params = ["w.status != 'running'"], []
    placeholders = ",".join("?" for _ in classify.CAPACITY_ANSWERS)
    where.append(f"s.outcome IN ({placeholders})")
    params.extend(classify.CAPACITY_ANSWERS)
    if utility_slug:
        where.append("s.utility_slug = ?")
        params.append(utility_slug)
    rows = query(
        f"""SELECT w.id AS sweep_id, w.finished_at, s.state, s.utility_slug, s.outcome,
                   b.perch_customer_type, b.capacity_available, b.available_kw,
                   b.county_restriction_json
              FROM capacity_report_utility_snapshots s
              JOIN capacity_report_sweeps w ON w.id = s.sweep_id
              LEFT JOIN capacity_report_buckets b ON b.snapshot_id = s.id
             WHERE {' AND '.join(where)}
          ORDER BY w.id""", tuple(params))
    series = {}
    for r in rows:
        key = (r["sweep_id"], r["utility_slug"])
        point = series.setdefault(key, {
            "sweep_id": r["sweep_id"], "finished_at": r["finished_at"],
            "state": r["state"], "utility_slug": r["utility_slug"],
            "outcome": r["outcome"], "utility_wide_kw": {}, "county_buckets_open": 0})
        t = r["perch_customer_type"]
        if t is None or (perch_type and t != perch_type):
            continue
        if not r["capacity_available"]:
            continue
        if r["county_restriction_json"]:
            point["county_buckets_open"] += 1
        else:
            point["utility_wide_kw"][t] = round(
                point["utility_wide_kw"].get(t, 0.0) + (r["available_kw"] or 0.0), 2)
    points = list(series.values())
    sweeps = sorted({p["sweep_id"] for p in points})[-int(limit):]
    return [p for p in points if p["sweep_id"] in set(sweeps)]
