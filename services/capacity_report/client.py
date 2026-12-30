"""
Raw market reads for the Capacity Report.

WHY A SEPARATE CLIENT
    The shared Perch client turns a 503 into PerchNoCapacityError and drops the
    response body, which is right for the enrollment flow but leaves no way to
    tell Perch's "no open capacity" from a gateway outage. The report must keep
    the status, content type and body of every answer.

    CapacityReportClient SUBCLASSES the shared client and ADDS two methods. It
    overrides nothing, so the shared client and everything that uses it are
    unchanged. It signs with the same hmac_auth module and targets the same
    base URLs the live integration resolves from services/perch/config.py, so a
    report read is the same request the integration itself would send.

LOCAL DEVELOPMENT AND TESTS
    The mock Perch client has no market capacity read. Outside live mode the
    report reads FixtureClient instead: the real read-only production answers
    captured on 2026-12-29 (test/fixtures/capacity_report_production_20261229.json).
    Every answer it returns is labelled with that origin, so a local report can
    never be mistaken for a live one.
"""
import json
import os
import time
from dataclasses import dataclass, field
from typing import Any, Optional

from services.perch import config as perch_config
from services.perch import hmac_auth
from services.perch.client import (
    PATH_MARKETS_CAPACITY, PATH_MARKETS_UTILITIES, PerchHTTPClient,
)
from services.capacity_report import settings

FIXTURE_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "test", "fixtures", "capacity_report_production_20261229.json")


@dataclass
class RawAnswer:
    """One Perch answer, exactly as received (or the transport failure)."""
    status: Optional[int]
    content_type: Optional[str] = None
    body: Optional[str] = None
    data: Any = None                       # parsed JSON, when the body was JSON
    duration_ms: Optional[int] = None
    transport_error: Optional[str] = None
    sent: bool = True                      # False: no request left the machine
    origin: str = "perch"                  # "perch" | fixture description
    extra: dict = field(default_factory=dict)


def _parse_json(text):
    if not text:
        return None
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return None


class CapacityReportClient(PerchHTTPClient):
    """The shared Perch client plus raw, never-raising market reads."""

    mode = "live"
    origin = "perch"

    def raw_utilities(self, state: str) -> RawAnswer:
        return self._raw_get(self.markets_base_url, PATH_MARKETS_UTILITIES,
                             {"state": state})

    def raw_capacity(self, zip_code: str, utility_slug: str) -> RawAnswer:
        return self._raw_get(self.markets_capacity_base_url, PATH_MARKETS_CAPACITY,
                             {"zip_code": zip_code, "utility_name": utility_slug})

    def _raw_get(self, base_url, path, params) -> RawAnswer:
        requests = self._requests()
        headers, query = hmac_auth.sign_query_request(self.api_key, self.secret_key, params)
        url = f"{base_url}{path}?{query}"
        started = time.monotonic()
        try:
            resp = requests.get(url, headers=headers, timeout=self.timeout)
        except Exception as e:  # noqa: BLE001 - every failure is recorded
            return RawAnswer(status=None, duration_ms=_ms(started),
                             transport_error=f"{type(e).__name__}: {str(e)[:200]}")
        text = resp.text if resp.text is not None else ""
        return RawAnswer(status=resp.status_code,
                         content_type=resp.headers.get("Content-Type"),
                         body=text, data=_parse_json(text),
                         duration_ms=_ms(started))


def _ms(started):
    return int(round((time.monotonic() - started) * 1000))


class FixtureClient:
    """Serves the captured production answers. Never touches the network.

    An answer the fixture does not hold comes back as a 'not in fixture'
    rejection rather than an invented one."""

    mode = "fixture"

    def __init__(self, path=FIXTURE_PATH):
        with open(path, "r", encoding="utf-8") as f:
            doc = json.load(f)
        self.origin = f"fixture: production answers captured {doc.get('captured_at', '?')}"
        self._answers = {}
        for call in doc.get("calls") or []:
            key = (call["endpoint"], tuple(sorted(call["params"].items())))
            self._answers[key] = call

    def _answer(self, endpoint, params) -> RawAnswer:
        call = self._answers.get((endpoint, tuple(sorted(params.items()))))
        if call is None:
            body = json.dumps({"error": "not_in_fixture",
                               "message": "The captured production answers do not "
                                          "include this request."})
            return RawAnswer(status=422, content_type="application/json", body=body,
                             data=json.loads(body), duration_ms=0, sent=False,
                             origin=self.origin)
        body = None if call.get("body") is None else json.dumps(call["body"])
        return RawAnswer(status=call["http_status"], content_type=call.get("content_type"),
                         body=body, data=call.get("body"),
                         duration_ms=call.get("duration_ms"), sent=False,
                         origin=self.origin)

    def raw_utilities(self, state):
        return self._answer("utilities", {"state": state})

    def raw_capacity(self, zip_code, utility_slug):
        return self._answer("capacity", {"utility_name": utility_slug, "zip_code": zip_code})


def build_client():
    """The live client in live mode - built from exactly the settings and keys
    the live integration uses - otherwise the production fixture."""
    if perch_config.get_api_mode() != perch_config.MODE_LIVE:
        return FixtureClient()
    return CapacityReportClient(
        enrollment_base_url=perch_config.get_enrollment_base_url(),
        markets_base_url=perch_config.get_markets_base_url(),
        markets_capacity_base_url=perch_config.get_markets_capacity_base_url(),
        api_version=perch_config.get_api_version(),
        api_key=os.environ.get("PERCH_API_KEY", ""),
        secret_key=os.environ.get("PERCH_SECRET_KEY", ""),
        timeout=settings.timeout_seconds(),
    )
