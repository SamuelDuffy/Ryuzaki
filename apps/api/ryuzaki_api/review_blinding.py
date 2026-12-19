"""ER07: what a case looks like while a review session is active, and the guard every case
route passes through.

Enforcement is server-side and sits at two points, so a route cannot forget it:

1. `CaseStore.get` and `CaseStore.list` return `session_view(case)`. That copy holds only the
   released exhibits, and context items that were not released are blanked. `file_bytes`
   refuses a withheld exhibit, and `history` drops audit events about withheld material. Every
   route that reads a case through the store therefore sees the released material only: the
   manifest, artifacts, evidence events, message view, timeline, communications, reuse,
   writing features, style change, clocks, cross-compare, specs, export and the file routes,
   and the message-view routes outside `/v1/cases` that check a case file with `check_view`.
2. `review_session_guard` is a dependency on `cases_router`, so it runs on every
   `/v1/cases/{case_id}/...` route, including routes added later. While a session is active
   it refuses:
   - a request naming an exhibit that is not released (path, query, or any `file_id`,
     `file_ids`, `*_file_id` or `*_file_ids` key of a JSON body), with 403 `not_released`.
     A label that does not exist gets the same answer, so the refusal says nothing about
     which withheld exhibits exist;
   - any route that is not listed as session-safe (`SESSION_GETS`, the read-only POSTs in
     `SESSION_READS`, and the review-session routes), with 409 `review_session_active`. Writes
     are refused because a write route re-reads the full case before saving and may answer
     with it; reads of a route's own storage (search runs, intake, derivatives) are refused
     because the session view does not reach them.

A new route is therefore refused while a session is active until it is classified.
`tests/w1_g_api/test_review_sessions.py` lists every case route and fails when one is not
classified.

Nothing here logs or returns a filename, a context value or message text.
"""

from __future__ import annotations

import contextlib
import copy
import json
import re
from pathlib import PurePosixPath
from typing import Any, Protocol

from fastapi import Request
from pydantic import ValidationError
from ryuzaki_core.schemas.disclosure import ContextItem, ReviewSession

from .errors import ApiError

SESSIONS_KEY = "review_sessions"
WITHHELD_NAME = "Case under review"
"""The case name shown while `case_name` is withheld."""

REVIEW_SESSION_ROUTES = "/v1/cases/{case_id}/review-sessions"
SESSION_READS = frozenset(
    {
        "/v1/cases/{case_id}/evidence/message-view",
        "/v1/cases/{case_id}/artifacts/resolve",
        "/v1/cases/{case_id}/artifacts/content",
        "/v1/cases/{case_id}/artifacts/view",
        "/v1/cases/{case_id}/exports",
        "/v1/cases/{case_id}/cross-compare",
        "/v1/cases/{case_id}/clocks/reconcile",
        "/v1/cases/{case_id}/clocks/fit",
        "/v1/cases/{case_id}/context/thread",
        "/v1/cases/{case_id}/locations",
        "/v1/cases/{case_id}/exhibits/{file_id}/parser-compare",
    }
)
"""POST routes that read the case (through the session view) and do not change it."""

SESSION_GETS = frozenset(
    {
        "/v1/cases/{case_id}",
        "/v1/cases/{case_id}/files",
        "/v1/cases/{case_id}/files/{file_id}/content",
        "/v1/cases/{case_id}/history",
        "/v1/cases/{case_id}/evidence/events",
        "/v1/cases/{case_id}/timeline",
        "/v1/cases/{case_id}/timeline/records",
        "/v1/cases/{case_id}/timeline/heatmap",
        "/v1/cases/{case_id}/timeline/event",
        "/v1/cases/{case_id}/timeline/latency",
        "/v1/cases/{case_id}/manifest",
        "/v1/cases/{case_id}/artifacts",
        "/v1/cases/{case_id}/specs/{spec_id}",
        "/v1/cases/{case_id}/reuse",
        "/v1/cases/{case_id}/style-change",
        "/v1/cases/{case_id}/writing-features",
        "/v1/cases/{case_id}/writing-features/records",
        "/v1/cases/{case_id}/communications",
        "/v1/cases/{case_id}/communications/edges",
        "/v1/cases/{case_id}/communications/edges/{edge_id}/records",
        "/v1/cases/{case_id}/communications/accounts",
        "/v1/cases/{case_id}/device-records",
        "/v1/cases/{case_id}/context/contacts",
    }
)
"""GET routes that read the case only through the store, so the session view filters them.
Any other route (a write, or a read of its own storage: search runs and saved queries, the
intake queue, derivatives) is refused while a session is active until it is shown to filter."""

_FILE_KEY = re.compile(r"^(?:.*_)?file_ids?$")
_BODY_SCAN_MAX = 2 * 1024 * 1024
EXPORTS_ROUTE = "/v1/cases/{case_id}/exports"
SESSION_EXPORT_KINDS = frozenset({"coverage", "timeline", "message"})
"""Export item kinds computed from the session view. Others (ER04 hypothesis matrices, kept
in their own storage) are refused while a session is active."""


class _RawStore(Protocol):
    def raw(self, case_id: str) -> dict[str, Any] | None: ...


def active_session(case: dict[str, Any] | None) -> ReviewSession | None:
    """The case's active review session, or None. A stored active session that does not
    validate fails closed: every route of the case answers 500 until it is repaired."""
    if case is None:
        return None
    for raw in case.get(SESSIONS_KEY, []):
        if raw.get("status") != "active":
            continue
        try:
            return ReviewSession.model_validate(raw)
        except ValidationError:
            raise ApiError(
                500, "internal_error", "The case's review session could not be read."
            ) from None
    return None


def _file_ids_in(obj: Any) -> set[str]:
    """Every `file_id` value anywhere in a stored entry (comparisons, specs, screens)."""
    out: set[str] = set()
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k == "file_id" and isinstance(v, str):
                out.add(v)
            else:
                out |= _file_ids_in(v)
    elif isinstance(obj, list):
        for v in obj:
            out |= _file_ids_in(v)
    return out


def _blind_filename(entry: dict[str, Any]) -> None:
    suffix = PurePosixPath(str(entry.get("filename") or "")).suffix.lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,8}", suffix):
        suffix = ""
    # The extension stays: some readers choose a format by it (cross-compare, specs).
    entry["filename"] = f"{entry['file_id']}{suffix}"


def session_view(case: dict[str, Any]) -> dict[str, Any]:
    """The case as a reviewer in its active session may read it (the case itself when no
    session is active). The copy is never written back."""
    session = active_session(case)
    if session is None:
        return case
    files = session.released_file_ids()
    context: set[ContextItem] = set(session.released_context())
    v = copy.deepcopy(case)
    for key in ("files", "artifacts", "device_logs"):
        if key in v:
            v[key] = [f for f in v[key] if f["file_id"] in files]
    exhibits = [*v["files"], *v.get("artifacts", []), *v.get("device_logs", [])]
    if "case_name" not in context:
        v["name"] = WITHHELD_NAME
    if "case_description" not in context:
        v["description"] = ""
    if "case_notes" not in context:
        v["notes"] = ""
        v["notes_revision"] = 0
        v.pop("notes_saved_at", None)
    if "exhibit_filenames" not in context:
        for f in exhibits:
            _blind_filename(f)
    if "exhibit_tags" not in context:
        for f in exhibits:
            f.pop("tags", None)

    def inside(entry: Any) -> bool:
        return _file_ids_in(entry) <= files

    v["links"] = [k for k in v.get("links", []) if inside(k)] if "account_links" in context else []
    choices = v.get("choices", {})
    v["choices"] = {
        side: c if "known_questioned" in context and c is not None and inside(c) else None
        for side, c in (("known", choices.get("known")), ("questioned", choices.get("questioned")))
    }
    prior = "prior_analyses" in context
    v["comparisons"] = [c for c in v.get("comparisons", []) if prior and inside(c)]
    v["screenings"] = [c for c in v.get("screenings", []) if prior and inside(c)]
    v["specs"] = {k: s for k, s in v.get("specs", {}).items() if prior and inside(s)}
    v[SESSIONS_KEY] = [s for s in v.get(SESSIONS_KEY, []) if s.get("status") == "active"]
    return v


def is_released(case: dict[str, Any], file_id: str) -> bool:
    session = active_session(case)
    return session is None or file_id in session.released_file_ids()


# -- history ----------------------------------------------------------------------------------

_EXHIBIT_EVENTS = frozenset(
    {
        "case_file_added",
        "case_device_log_added",
        "case_clock_declaration_saved",
        "content_viewed",
        "case_file_deleted",
    }
)
_CONTEXT_EVENTS: dict[str, ContextItem] = {
    "note_saved": "case_notes",
    "file_tagged": "exhibit_tags",
    "file_untagged": "exhibit_tags",
    "accounts_linked": "account_links",
    "accounts_unlinked": "account_links",
    "plan_proposed": "prior_analyses",
    "plan_approved": "prior_analyses",
    "plan_reviewed": "prior_analyses",
    "comparison_started": "prior_analyses",
    "comparison_specified": "prior_analyses",
    "report_exported": "prior_analyses",
    "comparison_deleted": "prior_analyses",
}
_ID_FIELDS = ("file_id", "a_file_id", "b_file_id", "known_file_id", "questioned_file_id")


def history_visible(case: dict[str, Any], entry: dict[str, Any]) -> bool:
    """Whether an audit event of the case may be listed in the active session's view. Only
    event types named here are listed (deny by default): the case's creation, events about
    released exhibits, released context, exports, and this session's own events."""
    session = active_session(case)
    if session is None:
        return True
    files = session.released_file_ids()
    context = set(session.released_context())
    event = entry.get("event")
    named = {entry[k] for k in _ID_FIELDS if isinstance(entry.get(k), str)}
    named |= set(entry.get("released_file_ids") or [])
    if not named <= files:
        return False
    if event == "case_created" or event == "case_exported":
        return True
    if isinstance(event, str) and event.startswith("review_"):
        return bool(entry.get("review_session_id") == session.session_id)
    if event in _EXHIBIT_EVENTS:
        return bool(named)
    item = _CONTEXT_EVENTS.get(str(event))
    return item is not None and item in context


# -- the guard --------------------------------------------------------------------------------


def _named_in_body(obj: Any, out: set[str]) -> None:
    if isinstance(obj, dict):
        for k, v in obj.items():
            if isinstance(k, str) and _FILE_KEY.match(k):
                for x in v if isinstance(v, list) else [v]:
                    if isinstance(x, str):
                        out.add(x)
            _named_in_body(v, out)
    elif isinstance(obj, list):
        for v in obj:
            _named_in_body(v, out)


def not_released() -> ApiError:
    return ApiError(403, "not_released", "That exhibit is not released in this review session.")


def session_closed() -> ApiError:
    return ApiError(
        409,
        "review_session_active",
        "A review session is active on this case: this is not available until the session ends.",
    )


def _check_export(route: str, parsed: Any) -> None:
    """An export item kind not computed from the session view is refused (409)."""
    if route != EXPORTS_ROUTE or not isinstance(parsed, dict):
        return
    items = parsed.get("items")
    kinds = (
        {x.get("kind") for x in items if isinstance(x, dict)} if isinstance(items, list) else set()
    )
    if not kinds <= SESSION_EXPORT_KINDS:
        raise session_closed()


async def _named(request: Request, route: str) -> set[str]:
    """Every exhibit label the request names (path, query, JSON body)."""
    named: set[str] = set()
    fid = request.path_params.get("file_id")
    if isinstance(fid, str):
        named.add(fid)
    for k, v in request.query_params.multi_items():
        if _FILE_KEY.match(k):
            named.add(v)
    if request.headers.get("content-type", "").startswith("application/json"):
        body = await request.body()
        if len(body) <= _BODY_SCAN_MAX:
            with contextlib.suppress(ValueError):  # the route answers malformed JSON itself
                parsed = json.loads(body or b"null")
                _named_in_body(parsed, named)
                _check_export(route, parsed)
    return named


async def review_session_guard(request: Request) -> None:
    """Runs before every `/v1/cases/{case_id}/...` route (see the module docstring)."""
    case_id = request.path_params.get("case_id")
    if not isinstance(case_id, str):
        return
    store: _RawStore = request.app.state.cases
    try:
        case = store.raw(case_id)
    except ValueError:
        return
    session = active_session(case)
    if session is None:
        return
    route = getattr(request.scope.get("route"), "path", "")
    own = route == REVIEW_SESSION_ROUTES or route.startswith(REVIEW_SESSION_ROUTES + "/")
    allowed = SESSION_GETS if request.method in ("GET", "HEAD") else SESSION_READS
    # A stored search run (RP04) was made outside the session view: its hits are refused too.
    if (not own and route not in allowed) or "search_id" in request.query_params:
        raise session_closed()
    released = session.released_file_ids()
    if any(n not in released for n in await _named(request, route)):
        raise not_released()
