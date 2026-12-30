"""
Capacity Report admin API: /api/admin/capacity-report

  * Admin only (@require_auth + @require_role("admin")).
  * Off unless CAPACITY_REPORT_ENABLED is on: every route then answers 404, so
    the feature is invisible, not merely refused.
  * Isolated: reads and writes only capacity_report_* tables. No route here
    touches enrollments, customers, submissions or contracts, and building the
    report sends no request to Perch. Only POST /refresh calls Perch, through
    the read-only market endpoints, under the refresh lock and request cap.
  * Raw Perch answers are visible to admins only, here, never to reps.
"""
from functools import wraps

from flask import Blueprint, g, jsonify, request

from auth import require_auth, require_role
from services import audit
from services.capacity_report import settings, store, sweep, view

bp = Blueprint("capacity_report_routes", __name__, url_prefix="/api/admin/capacity-report")


def _enabled(fn):
    @wraps(fn)
    def wrapper(*args, **kwargs):
        if not settings.is_enabled():
            return jsonify({"error": "Not found"}), 404
        return fn(*args, **kwargs)
    return wrapper


def _admin(fn):
    # Flag first, so a disabled feature is a 404 for everyone, signed in or not.
    return _enabled(require_auth(require_role("admin")(fn)))


@bp.route("/status", methods=["GET"])
@_admin
def status():
    """Lets the admin UI show the nav entry only when the feature is on: 200
    here, 404 when the flag is off (like every route)."""
    return jsonify({"enabled": True})


@bp.route("", methods=["GET"])
@_admin
def report():
    store.recover_stale_committed(sweep.BOOT_ID)
    return jsonify(view.build_report())


@bp.route("/refresh", methods=["POST"])
@_admin
def start_refresh():
    try:
        sweep_id = sweep.start_refresh(user_id=g.current_user["id"])
    except store.RefreshBusy as e:
        return jsonify({"error": "A refresh is already running.",
                        "sweep_id": e.sweep_id}), 409
    except store.RefreshCooldown as e:
        return jsonify({"error": f"Please wait {e.seconds_left} seconds before refreshing again.",
                        "seconds_left": e.seconds_left}), 429
    except sweep.FeatureDisabled:
        return jsonify({"error": "Not found"}), 404
    return jsonify({"sweep_id": sweep_id}), 202


@bp.route("/refresh/<int:sweep_id>", methods=["GET"])
@_admin
def refresh_status(sweep_id):
    row = sweep.refresh_status(sweep_id)
    if not row:
        return jsonify({"error": "Refresh not found"}), 404
    return jsonify(view._sweep_brief(row))


@bp.route("/refreshes", methods=["GET"])
@_admin
def refreshes():
    return jsonify({"refreshes": [view._sweep_brief(r) for r in store.recent_sweeps(20)]})


@bp.route("/history", methods=["GET"])
@_admin
def history():
    utility = (request.args.get("utility") or "").strip() or None
    perch_type = (request.args.get("type") or "").strip() or None
    return jsonify({"points": store.history(utility, perch_type),
                    "note": view.TOTALS_NOTE})


@bp.route("/raw/<int:result_id>", methods=["GET"])
@_admin
def raw(result_id):
    row = store.get_result(result_id)
    if not row:
        return jsonify({"error": "Result not found"}), 404
    return jsonify({k: row.get(k) for k in (
        "id", "sweep_id", "endpoint", "state", "utility_slug", "zip_code", "attempt",
        "http_status", "outcome", "content_type", "body", "error", "duration_ms",
        "created_at")})


@bp.route("/assumptions", methods=["GET"])
@_admin
def get_assumptions():
    return jsonify(view.assumptions_view())


@bp.route("/assumptions", methods=["PUT"])
@_admin
def put_assumption():
    data = request.get_json(silent=True) or {}
    scope = data.get("scope") or "global"
    household = data.get("household_kwh")
    if scope == "global" and household in (None, ""):
        return jsonify({"error": "The global household consumption is required."}), 400
    try:
        row = store.set_assumption(
            scope, data.get("scope_key"),
            household_kwh=None if household == "" else household,
            kwh_per_kw=None if data.get("kwh_per_kw") == "" else data.get("kwh_per_kw"),
            status=data.get("status") or "unverified",
            source_note=(data.get("source_note") or "").strip()[:500] or None,
            user_id=g.current_user["id"])
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    row = dict(row)
    audit.log("capacity_report_assumption_set", user_id=g.current_user["id"],
              details={k: row.get(k) for k in ("scope", "scope_key", "household_kwh",
                                               "kwh_per_kw", "status")},
              ip_address=request.remote_addr)
    return jsonify({"assumption": row, "assumptions": view.assumptions_view()})


# POST, not DELETE: the admin API deliberately has no DELETE method anywhere
# (guarded by test_admin_rep_management). This removes only a scoped override
# row of the report's own assumptions table; the global default stays.
@bp.route("/assumptions/remove", methods=["POST"])
@_admin
def remove_assumption():
    data = request.get_json(silent=True) or {}
    scope = data.get("scope") or ""
    key = data.get("scope_key") or ""
    try:
        n = store.delete_assumption(scope, key)
    except ValueError as e:
        return jsonify({"error": str(e)}), 400
    if not n:
        return jsonify({"error": "Assumption not found"}), 404
    audit.log("capacity_report_assumption_removed", user_id=g.current_user["id"],
              details={"scope": scope, "scope_key": key}, ip_address=request.remote_addr)
    return jsonify({"assumptions": view.assumptions_view()})
