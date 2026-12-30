"""
The Capacity Report refresh: one read of every utility in every UBS market.

REQUESTS (a healthy refresh across NY, VA, MN, MD, NJ is 21)
    per state     GET /markets/utilities              1
    per utility   GET /v2/markets/capacity            1 at its sample ZIP
                  + its backup ZIP, only after "not valid for the given utility"
    any request   + one retry, only for no HTTP answer or a 5xx other than 503
    hard cap      settings.request_cap() attempts (45). Reaching it stops the
                  refresh cleanly; utilities not yet read are 'not_attempted'
                  and keep their previous figures.

STOPS EARLY ON
    401 / 403     credentials rejected: stop at once, keep everything
    lock lost     another process took over a stale lock: stop writing

NEVER
    invents a ZIP for a utility it has none for ('needs_sample_zip', no request)
    replaces good figures with a failure (failures keep the previous answer)
    treats a gateway page as "no capacity"
    touches any enrollment, capacity-check, contract or submission record
"""
import atexit
import os
import socket
import threading
import time
import uuid

from db import close_db
from services import audit
from services.capacity_report import classify, settings, store
from services.capacity_report.client import build_client

# One per process: machine, process ID and a random part. It identifies who
# OWNS a running refresh (only the owner may heartbeat or finish it). It is NOT
# treated as "dead" just for being different - several workers run at once.
BOOT_ID = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:12]}"

_active = set()
_active_lock = threading.Lock()


class FeatureDisabled(Exception):
    pass


class _Stop(Exception):
    def __init__(self, code, summary):
        super().__init__(summary)
        self.code, self.summary = code, summary


class _CapReached(Exception):
    pass


# ───────────────────────────── entry points ───────────────────────────────
def start_refresh(user_id=None, client_factory=build_client, run_async=True):
    """Take the lock and run a refresh. Returns the refresh id.

    Raises FeatureDisabled, store.RefreshBusy or store.RefreshCooldown. With
    run_async the refresh runs in a daemon thread and this returns at once."""
    if not settings.is_enabled():
        raise FeatureDisabled("The Capacity Report is not enabled.")
    sweep_id = store.try_acquire(BOOT_ID, user_id)
    try:
        audit.log("capacity_report_refresh_started", user_id=user_id,
                  details={"sweep_id": sweep_id})
    except Exception:  # noqa: BLE001 - an audit hiccup must not strand the lock
        pass
    with _active_lock:
        _active.add(sweep_id)
    if run_async:
        threading.Thread(target=_run_in_thread, args=(sweep_id, client_factory),
                         name=f"capacity-refresh-{sweep_id}", daemon=True).start()
    else:
        _run_in_thread(sweep_id, client_factory, close=False)
    return sweep_id


def refresh_status(sweep_id):
    """The refresh row, after clearing any refresh abandoned by a dead process."""
    store.recover_stale_committed(BOOT_ID)
    return store.get_sweep(sweep_id)


class _Ticker:
    """Keeps the heartbeat fresh while a refresh runs, including during a slow
    request, so no worker can mistake a live refresh for a dead one."""

    def __init__(self, sweep_id):
        self.sweep_id = sweep_id
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True,
                                       name=f"capacity-heartbeat-{sweep_id}")

    def _run(self):
        interval = settings.heartbeat_interval_seconds()
        try:
            while not self.stop.wait(interval):
                if not store.tick(self.sweep_id, BOOT_ID):
                    return
        except Exception:  # noqa: BLE001 - a missed tick only risks staleness
            pass
        finally:
            close_db()

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()
        self.thread.join(timeout=5)
        return False


def _run_in_thread(sweep_id, client_factory, close=True):
    counters = _new_counters()
    try:
        with _Ticker(sweep_id):
            run_sweep(sweep_id, client_factory(), counters)
    except store.LockLost:
        pass   # another process owns the row now; it is not ours to write
    except Exception as e:  # noqa: BLE001 - the lock must always be released
        store.finish(sweep_id, BOOT_ID, "failed", counters, error_code="internal_error",
                     error_summary=f"The refresh stopped unexpectedly ({type(e).__name__}).")
    finally:
        with _active_lock:
            _active.discard(sweep_id)
        if close:
            close_db()   # each thread has its own connection


def _on_exit():
    """Graceful shutdown (e.g. gunicorn stopping a worker for a deploy)."""
    with _active_lock:
        running = bool(_active)
    if not running:
        return
    try:
        store.interrupt_running_for_boot(
            BOOT_ID, "The app shut down before this refresh finished.")
    except Exception:  # noqa: BLE001 - never block shutdown
        pass


atexit.register(_on_exit)


# ─────────────────────────────── the refresh ──────────────────────────────
def _new_counters():
    return {"attempts": 0, "sent": 0, "retried": 0, "utilities_total": 0,
            "utilities_ok": 0, "utilities_no_capacity": 0, "utilities_failed": 0}


def _enabled_states():
    from services.perch import markets
    return list(markets.enabled_markets())


class _Requester:
    """Every request goes through here: cap, pacing, recording, heartbeat,
    and the single retry."""

    def __init__(self, sweep_id, client, counters):
        self.sweep_id, self.client, self.counters = sweep_id, client, counters
        self.cap = settings.request_cap()
        self.pace = settings.pace_seconds()

    def _one(self, endpoint, state, slug, zip_code, attempt):
        if self.counters["attempts"] >= self.cap:
            raise _CapReached()
        if self.counters["attempts"] and self.pace:
            time.sleep(self.pace)
        self.counters["attempts"] += 1
        if endpoint == "utilities":
            answer = self.client.raw_utilities(state)
            outcome = classify.classify_utilities(answer)
        else:
            answer = self.client.raw_capacity(zip_code, slug)
            outcome = classify.classify_capacity(answer)
        if answer.sent:
            self.counters["sent"] += 1
        result_id = store.record_result(self.sweep_id, endpoint, state, slug, zip_code,
                                        attempt, answer, outcome)
        store.heartbeat(self.sweep_id, BOOT_ID, self.counters)
        return answer, outcome, result_id

    def request(self, endpoint, state, slug=None, zip_code=None):
        answer, outcome, result_id = self._one(endpoint, state, slug, zip_code, 1)
        if classify.is_retryable(answer):
            self.counters["retried"] += 1
            answer, outcome, result_id = self._one(endpoint, state, slug, zip_code, 2)
        if outcome == classify.AUTH_FAILED:
            raise _Stop("auth_failed",
                        "Perch rejected the credentials. No figures were changed.")
        return answer, outcome, result_id


def run_sweep(sweep_id, client, counters=None):
    counters = counters if counters is not None else _new_counters()
    requester = _Requester(sweep_id, client, counters)
    store.set_origin(sweep_id, getattr(client, "origin", "perch"))
    samples = store.sample_zips()
    notes = []
    stop = None
    cap_reached = False
    planned = []   # (state, slug) in order, for not_attempted bookkeeping

    try:
        for state in _enabled_states():
            answer, outcome, _ = requester.request("utilities", state)
            if outcome == classify.OK:
                slugs = classify.utility_slugs(answer.data)
            else:
                # Perch could not list this state's utilities. Read the ones we
                # already know rather than skip the state; say so.
                slugs = [s for s, z in samples.items() if z["state"] == state]
                notes.append(f"{state}: utility list unavailable ({outcome}); "
                             f"read the {len(slugs)} known utilities.")
            planned.extend((state, s) for s in slugs if (state, s) not in planned)
            for slug in slugs:
                _read_utility(requester, sweep_id, state, slug, samples.get(slug))
    except _Stop as s:
        stop = s
    except _CapReached:
        cap_reached = True

    # Anything planned but not read keeps its previous figures.
    recorded = {sn["utility_slug"] for sn in store.snapshots_for_sweep(sweep_id)}
    for state, slug in planned:
        if slug not in recorded:
            store.record_snapshot(sweep_id, state, slug, classify.NOT_ATTEMPTED)

    # Every utility 503 at once is not believable as "no capacity anywhere".
    snaps = store.snapshots_for_sweep(sweep_id)
    no_cap = (classify.NO_CAPACITY, classify.NO_CAPACITY_UNCONFIRMED)
    answered_503 = [sn for sn in snaps if sn["outcome"] in no_cap + (classify.OK,)]
    if (len(answered_503) >= classify.ALL_503_MIN_UTILITIES
            and all(sn["outcome"] in no_cap for sn in answered_503)):
        n = sum(store.reclassify_snapshots(sweep_id, o, classify.PERCH_UNAVAILABLE)
                for o in no_cap)
        notes.append(f"Every utility answered 503 ({n}); treated as Perch unavailable.")
        snaps = store.snapshots_for_sweep(sweep_id)

    # Counted from what was stored, so an early stop can never double-count.
    # An unconfirmed no-capacity answer is a failure for the figures (they are
    # kept) but not a fault in the refresh, so it does not make it partial.
    unconfirmed = sum(1 for sn in snaps if sn["outcome"] == classify.NO_CAPACITY_UNCONFIRMED)
    counters["utilities_total"] = len(snaps)
    counters["utilities_ok"] = sum(1 for sn in snaps if sn["outcome"] == classify.OK)
    counters["utilities_no_capacity"] = sum(
        1 for sn in snaps if sn["outcome"] == classify.NO_CAPACITY)
    counters["utilities_failed"] = (counters["utilities_total"] - counters["utilities_ok"]
                                    - counters["utilities_no_capacity"])
    if unconfirmed:
        notes.append(f"{unconfirmed} utilities answered 503 without Perch's JSON body; "
                     "recorded as unconfirmed no capacity and their previous figures kept.")
    faults = counters["utilities_failed"] - unconfirmed

    if stop is not None:
        status, code, summary = "failed", stop.code, stop.summary
    elif cap_reached:
        status, code = "partial", "request_cap"
        summary = f"Stopped at the {requester.cap}-request limit."
    else:
        answered = counters["utilities_ok"] + counters["utilities_no_capacity"] + unconfirmed
        if counters["utilities_total"] and faults == 0:
            status, code, summary = "complete", None, None
        elif answered == 0:
            status, code = "unavailable", "perch_unavailable"
            summary = "Perch did not answer for any utility. Previous figures are kept."
        else:
            status, code = "partial", "some_utilities_failed"
            summary = (f"{faults} of {counters['utilities_total']} "
                       "utilities could not be read; their previous figures are kept.")
    if notes:
        summary = " ".join(filter(None, [summary] + notes))
    store.finish(sweep_id, BOOT_ID, status, counters, error_code=code, error_summary=summary)
    return store.get_sweep(sweep_id)


def _read_utility(requester, sweep_id, state, slug, sample):
    if not sample:
        store.record_snapshot(sweep_id, state, slug, classify.NEEDS_SAMPLE_ZIP)
        return
    zips = [sample["zip_code"]] + ([sample["backup_zip_code"]]
                                   if sample.get("backup_zip_code") else [])
    answer = outcome = result_id = used_zip = None
    for zip_code in zips:
        used_zip = zip_code
        answer, outcome, result_id = requester.request("capacity", state, slug, zip_code)
        if outcome != classify.NOT_IN_TERRITORY:
            break
    store.record_snapshot(sweep_id, state, slug, outcome, result_id, used_zip,
                          (answer.data or {}).get("project_details")
                          if outcome == classify.OK else None)
    store.note_sample_zip_outcome(slug, outcome)
