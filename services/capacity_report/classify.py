"""
What a Perch market answer means.

Two outcomes REPLACE the previous figures for a utility, because they are
genuine answers about capacity:

    ok            200 with a project_details list
    no_capacity   503 whose body is a JSON object: Perch's API itself
                  answering with its documented "no open capacity"

CONSERVATIVE ABOUT 503. A 503 can come from Perch's API or from anything in
front of it. Only a JSON-object body shows the API answered, so:

    503 + JSON object          -> no_capacity              (replaces figures)
    503 + empty / other body   -> no_capacity_unconfirmed  (keeps figures)
    503 + HTML (gateway page)  -> perch_unavailable        (keeps figures)

Every outcome other than ok / no_capacity is a FAILURE: the utility keeps its
previous successful figures, marked stale, and the outcome is shown for what
it is. A temporary failure can never turn good figures into zero.
"""

OK = "ok"
NO_CAPACITY = "no_capacity"
NO_CAPACITY_UNCONFIRMED = "no_capacity_unconfirmed"  # 503 without Perch's JSON body

NOT_IN_TERRITORY = "not_in_territory"   # 400/422 "not valid for the given utility"
REJECTED = "rejected"                   # other 4xx
AUTH_FAILED = "auth_failed"             # 401/403: credentials rejected
PERCH_UNAVAILABLE = "perch_unavailable" # gateway 503, other 5xx, or every utility 503
TRANSPORT_ERROR = "transport_error"     # no HTTP answer at all
MALFORMED = "malformed_response"        # 200 that is not the documented shape
NEEDS_SAMPLE_ZIP = "needs_sample_zip"   # Perch lists a utility we have no ZIP for
NOT_ATTEMPTED = "not_attempted"         # request cap reached before this utility

# Outcomes that are real answers about capacity and replace previous data.
CAPACITY_ANSWERS = frozenset({OK, NO_CAPACITY})

# When every capacity read in a refresh comes back 503 (and there are at least
# this many), the "all no capacity" reading is implausible: treat it as Perch
# being unavailable and keep everyone's previous figures. Applies to confirmed
# and unconfirmed no-capacity answers alike.
ALL_503_MIN_UTILITIES = 3


def _looks_like_gateway_page(answer) -> bool:
    """An HTML body, or an HTML content type, is a proxy or gateway page, not
    Perch's API answering. Perch's API answers in JSON (or with no body)."""
    content_type = (answer.content_type or "").lower()
    if "html" in content_type:
        return True
    body = (answer.body or "").lstrip()
    return body.startswith("<")


def classify_capacity(answer) -> str:
    if answer.transport_error is not None or answer.status is None:
        return TRANSPORT_ERROR
    status = answer.status
    if status == 200:
        data = answer.data
        if isinstance(data, dict) and isinstance(data.get("project_details"), list):
            return OK
        return MALFORMED
    if status == 503:
        if _looks_like_gateway_page(answer):
            return PERCH_UNAVAILABLE
        return NO_CAPACITY if isinstance(answer.data, dict) else NO_CAPACITY_UNCONFIRMED
    if status in (400, 422):
        text = (answer.body or "").lower()
        return NOT_IN_TERRITORY if "not valid for the given utility" in text else REJECTED
    if status in (401, 403):
        return AUTH_FAILED
    if status >= 500:
        return PERCH_UNAVAILABLE
    return REJECTED


def classify_utilities(answer) -> str:
    """The utility list for a state: ok, or a failure outcome."""
    if answer.transport_error is not None or answer.status is None:
        return TRANSPORT_ERROR
    status = answer.status
    if status == 200:
        data = answer.data
        if isinstance(data, dict) and isinstance(data.get("utilities"), list):
            return OK
        return MALFORMED
    if status in (401, 403):
        return AUTH_FAILED
    if status >= 500:
        return PERCH_UNAVAILABLE
    return REJECTED


def is_retryable(answer) -> bool:
    """One retry, for failures that a second attempt can plausibly fix:
    no HTTP answer, or a 5xx other than 503 (503 is Perch's business answer)."""
    if answer.transport_error is not None or answer.status is None:
        return True
    return answer.status >= 500 and answer.status != 503


def utility_slugs(data) -> list:
    """Slugs from a /markets/utilities body (strings, or objects with a slug)."""
    out = []
    for u in (data or {}).get("utilities") or []:
        slug = u if isinstance(u, str) else (u or {}).get("slug") or (u or {}).get("utility_name")
        if slug and slug not in out:
            out.append(str(slug))
    return out
