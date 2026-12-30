"""
Feature flag and operating limits for the Capacity Report.

OFF BY DEFAULT. The report exists only where CAPACITY_REPORT_ENABLED is set to
a true value, so the code can be deployed dark and switched on for admins when
ready. Anything else - unset, blank, "0", "false", a typo - is off.
"""
import os

_TRUE = {"1", "true", "yes", "on"}


def is_enabled() -> bool:
    return (os.environ.get("CAPACITY_REPORT_ENABLED") or "").strip().lower() in _TRUE


def _int(name, default, low, high):
    try:
        value = int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, value))


def _float(name, default, low, high):
    try:
        value = float(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default
    return max(low, min(high, value))


# Hard ceiling on requests that leave the machine in one refresh. A healthy
# refresh across the five markets is 21 (5 utility lists + 16 capacity reads);
# the ceiling leaves room for backup ZIPs and one retry per failure, and stops
# a runaway loop from ever flooding Perch.
def request_cap() -> int:
    return _int("CAPACITY_REPORT_REQUEST_CAP", 45, 1, 100)


# Gap between consecutive requests, in seconds.
def pace_seconds() -> float:
    return _float("CAPACITY_REPORT_PACE_SECONDS", 0.25, 0.0, 5.0)


# A finished refresh blocks the next one for this long (manual refreshes only).
def cooldown_seconds() -> int:
    return _int("CAPACITY_REPORT_COOLDOWN_SECONDS", 300, 0, 86400)


# A running refresh that has not updated its heartbeat for this long is
# treated as dead and its lock can be taken over. A background ticker updates
# the heartbeat every heartbeat_interval_seconds() while a refresh runs -
# between requests too - so a live refresh can never look stale, and a dead
# one is detected within this window by ANY worker or process.
def heartbeat_stale_seconds() -> int:
    return _int("CAPACITY_REPORT_HEARTBEAT_STALE_SECONDS", 90, 20, 3600)


def heartbeat_interval_seconds() -> float:
    return _float("CAPACITY_REPORT_HEARTBEAT_INTERVAL_SECONDS", 15.0, 0.05, 60.0)


# Per-request timeout.
def timeout_seconds() -> int:
    return _int("CAPACITY_REPORT_TIMEOUT_SECONDS", 20, 1, 120)


# Raw bodies are stored for audit; anything larger is truncated (and marked).
MAX_STORED_BODY_CHARS = 65536
