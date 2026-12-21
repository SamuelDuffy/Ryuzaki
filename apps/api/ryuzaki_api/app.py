"""Application factory. Everything stateful (clock, store, scorers) is injectable."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from .accommodation import case_accommodation as _case_accommodation  # noqa: F401  (on cases_router)
from .account_sample import account_sample_router
from .activity import case_heatmap as _case_heatmap  # noqa: F401  (on cases_router)
from .agent_alternatives import (
    AlternativesPhraser,
    alternatives_phraser_from_env,
    alternatives_router,
)
from .agent_describe import Describer, describe_router, describer_from_env
from .agent_mapping import Mapper, mapper_from_env, mapping_router
from .agent_plan import Extractor, extractor_from_env, plan_router
from .agent_review import Phraser, phraser_from_env, review_router
from .artifacts_routes import case_artifacts as _case_artifacts  # noqa: F401  (on cases_router)
from .audit import AuditLog
from .body_limit import BodySizeLimitMiddleware
from .case_manifest import case_manifest as _case_manifest  # noqa: F401  (on cases_router)
from .cases import CaseStore, cases_router
from .context_views import case_thread as _case_thread  # noqa: F401  (on cases_router)
from .cross import cross_compare as _cross_compare  # noqa: F401  (registers on cases_router)
from .errors import install_error_handlers
from .evidence_channels import case_evidence_channels as _channels  # noqa: F401  (on cases_router)
from .evidence_events import evidence_events as _evidence_events  # noqa: F401  (on cases_router)
from .evidence_routes import check_evidence as _check_evidence  # noqa: F401  (registers on router)
from .explain_messages import explain_messages_router
from .failures import failures_router
from .fusion_benchmark import fusion_router
from .lambdag_view import grammar_router
from .locations import case_locations as _case_locations  # noqa: F401  (on cases_router)
from .log_redaction import SafeStr, install_log_redaction
from .objections import list_objections as _list_objections  # noqa: F401  (on cases_router)
from .precedents import default_precedents_dir, precedents_router
from .previews import artifact_previews as _artifact_previews  # noqa: F401  (on cases_router)
from .removed_sample import removed_sample_router
from .replay import get_manifest as _get_manifest  # noqa: F401  (registers on router)
from .request_id import RequestIdMiddleware, current_request_id
from .research import default_artifacts_dir, research_router
from .research_accommodation import research_accommodation_router
from .reuse import case_reuse as _case_reuse  # noqa: F401  (on cases_router)
from .review import review_bulk as _review_bulk  # noqa: F401  (on cases_router)
from .routes import Services, router
from .scoring import ModelProfile, default_profiles
from .sessions import SessionStore
from .settings import API_VERSION as API_VERSION  # re-exported (scripts import it from here)
from .settings import Clock, Settings, default_code_version, utc_now
from .specs import create_spec as _create_spec  # noqa: F401  (registers on cases_router)
from .style_change import case_style_change as _case_style_change  # noqa: F401  (on cases_router)
from .timeline import case_timeline as _case_timeline  # noqa: F401  (on cases_router)
from .timeline_mixed import case_mixed_timeline as _case_mixed_timeline  # noqa: F401
from .writing_features import case_writing_features as _case_writing_features  # noqa: F401  (on cases_router)

# isort: split
# Registered last so the earlier routes keep their order on cases_router (and in openapi.json).
from .case_export import export_case as _export_case  # noqa: F401

# Last, so the earlier routes keep their registration (and OpenAPI) order.
from .communications import case_communications as _comms  # noqa: F401  (on cases_router)

# isort: split
from .acquisitions import list_acquisitions as _acquisitions  # noqa: F401  (on cases_router)
from .clock_declarations import save_clock_declaration as _clock_decl  # noqa: F401
from .clocks import reconcile_clocks as _clocks  # noqa: F401  (on cases_router)
from .device_logs import add_device_log as _device_logs  # noqa: F401  (on cases_router)
from .footwear import case_footwear as _footwear  # noqa: F401  (BT06, on cases_router)
from .fragility import create_fragility_run as _fragility  # noqa: F401  (ER03, on cases_router)
from .hypotheses import list_hypotheses as _hypotheses  # noqa: F401  (on cases_router)
from .intake import IntakeRunner, intake_body_limits  # RP02 intake queue (on cases_router)
from .lead_reviews import list_lead_reviews as _lead_reviews  # noqa: F401  (on cases_router)
from .parser_compare import parser_compare as _parser_compare  # noqa: F401  (on cases_router)
from .plane_measure import measure_plane_route as _plane_measure  # noqa: F401  (on cases_router)
from .redaction import create_redaction as _redaction  # noqa: F401  (RP10 redaction)
from .review_sessions import start_review_session as _review  # noqa: F401  (on cases_router)
from .search import search_case as _search_case  # noqa: F401  (search + derivatives: RP04)
from .sectors import check_sector_records as _sectors  # noqa: F401  (on cases_router)

# isort: split
from .exhibit_package import plan_exhibit as _plan_exhibit  # noqa: F401  (RP09, last)

# isort: split
from .audio_review import audio_overview as _audio_overview  # noqa: F401  (BT03, on cases_router)
from .dependencies import case_dependencies as _dependencies  # noqa: F401  (on cases_router)
from .reconstruction import case_reconstruction as _reconstruction  # noqa: F401  (Phase 08)
from .sqlite_inspect import sqlite_inspect as _sqlite_inspect  # noqa: F401  (LOWLEVEL, on cases_router)
from .video_timing import video_timing as _video_timing  # noqa: F401  (BT02, on cases_router)

# isort: split
from .correlation import correlate_artifact as _correlation  # noqa: F401  (XCASE, on cases_router)
from .custody import get_custody as _custody  # noqa: F401  (LE01, cases and lab routers)
from .entities import entities_overview as _entities  # noqa: F401  (optional 11)
from .file_checks import case_file_checks as _file_checks  # noqa: F401  (file-triage)
from .identifiers import artifact_identifiers as _identifiers  # noqa: F401  (XCASE-PHONE)
from .investigations import list_investigations as _investigations  # noqa: F401  (AI-1)
from .jobs import list_jobs as _jobs  # noqa: F401  (LE04, on lab_router)
from .lab import lab_router  # lab slice: requests, runs, retention (also on cases_router)
from .lifecycle import get_holds as _holds  # noqa: F401  (LE03, cases and lab routers)
from .model_runtime.service import models_router  # Settings > Models: local model runtime
from .system_settings import settings_router  # Settings: effective settings, read-only

# isort: split
from .findings import list_findings as _findings  # noqa: F401  (case findings, last)

# isort: split
from .boundary_review import get_boundary_review as _boundaries  # noqa: F401  (Phase 06)
from .cross_platform import cross_platform_overview as _xplat  # noqa: F401  (Phase 10)
from .investigation_notes import get_notes_review as _notes_review  # noqa: F401  (after findings)
from .research_phase06 import research_phase06_router  # Phase 06 research view, read-only

# isort: split
from .citations import resolve_citations as _citations  # noqa: F401  (shared citation resolver)

# isort: split
from .examiner_report import issue_examiner_report as _examiner_report  # noqa: F401  (FF12)

log = logging.getLogger("ryuzaki_api.access")


class AccessLogMiddleware:
    """One line per request: method, route template, status, duration. No bodies, no queries."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        start = time.perf_counter()
        status = 500

        async def capture(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, capture)
        finally:
            route = scope.get("route")
            path = getattr(route, "path", "<unmatched>")
            log.info(
                "request id=%s method=%s route=%s status=%d ms=%.1f",
                SafeStr(current_request_id()),
                SafeStr(scope["method"]),
                SafeStr(path),
                status,
                (time.perf_counter() - start) * 1000,
            )


def _strip_default_validation_responses(schema: dict[str, Any]) -> dict[str, Any]:
    """FastAPI documents a 422 HTTPValidationError we never send (validation errors are 400)."""
    for path in schema.get("paths", {}).values():
        for op in path.values():
            resp = op.get("responses", {}).get("422")
            if resp is not None and "HTTPValidationError" in str(resp):
                del op["responses"]["422"]
    comps = schema.get("components", {}).get("schemas", {})
    comps.pop("HTTPValidationError", None)
    comps.pop("ValidationError", None)
    return schema


def create_app(
    settings: Settings | None = None,
    clock: Clock = utc_now,
    profiles: dict[str, ModelProfile] | None = None,
    extractor: Extractor | None = None,
    describer: Describer | None = None,
    review_phraser: Phraser | None = None,
    alternatives_phraser: AlternativesPhraser | None = None,
    mapper: Mapper | None = None,
    audit: AuditLog | None = None,
    artifacts_dir: Path | None = None,
    precedents_dir: Path | None = None,
) -> FastAPI:
    install_log_redaction()
    settings = settings or Settings()
    app = FastAPI(
        title="Ryuzaki API",
        version=API_VERSION,
        description=(
            "Writing-style consistency comparison (authorship verification, not identity "
            "detection). Model profiles are listed at /v1/models: the mock profile is always "
            "present; the validated 'luar' profile is enabled by RYUZAKI_PROFILE_BUNDLE."
        ),
    )
    app.state.services = Services(
        settings=settings,
        store=SessionStore(clock, settings.session_ttl, settings.job_ttl),
        profiles=default_profiles() if profiles is None else profiles,
        audit=audit if audit is not None else AuditLog.from_env(clock),
        code_version=default_code_version(),
    )
    # Saved cases on this machine; anything past its retention deadline is deleted now.
    app.state.cases = CaseStore(settings.cases_dir, clock, app.state.services.audit)
    app.state.cases.purge_expired()
    # Intake queue (RP02): finish or roll back what a killed process left in any case.
    app.state.intake = IntakeRunner(app.state.cases, app.state.services)
    app.state.intake.recover()
    # Local plan agent (optional): injected in tests, else from RYUZAKI_AGENT_URL.
    app.state.extractor = extractor if extractor is not None else extractor_from_env()
    app.state.describer = describer if describer is not None else describer_from_env()
    app.state.review_phraser = review_phraser if review_phraser is not None else phraser_from_env()
    app.state.alternatives_phraser = alternatives_phraser or alternatives_phraser_from_env()
    app.state.mapper = mapper if mapper is not None else mapper_from_env()
    # Read-only research artifacts (W3-E): committed run summaries under artifacts/.
    app.state.artifacts_dir = artifacts_dir or default_artifacts_dir()
    # Local precedent corpus (ER01), optional: injected in tests, else RYUZAKI_PRECEDENTS_DIR.
    app.state.precedents_dir = (
        precedents_dir if precedents_dir is not None else default_precedents_dir()
    )
    install_error_handlers(app)
    app.include_router(router)
    app.include_router(plan_router)
    app.include_router(describe_router)
    app.include_router(review_router)
    app.include_router(alternatives_router)
    app.include_router(cases_router)
    app.include_router(account_sample_router)
    app.include_router(removed_sample_router)
    app.include_router(mapping_router)
    app.include_router(research_router)
    app.include_router(research_accommodation_router)
    app.include_router(precedents_router)
    app.include_router(failures_router)
    app.include_router(research_phase06_router)
    app.include_router(fusion_router)
    app.include_router(explain_messages_router)
    app.include_router(grammar_router)
    app.include_router(lab_router)
    app.include_router(settings_router)
    app.include_router(models_router)
    # Added last = outermost: request id wraps everything, so every response carries it.
    app.add_middleware(
        BodySizeLimitMiddleware,
        max_bytes=settings.max_request_bytes,
        routes=intake_body_limits(settings),
    )
    app.add_middleware(AccessLogMiddleware)
    app.add_middleware(RequestIdMiddleware)
    # Outermost: preflights are answered first and every response (errors too) gets CORS headers.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type", "X-Request-ID"],
        expose_headers=["X-Request-ID", "Location"],
    )

    def openapi() -> dict[str, Any]:
        if app.openapi_schema is None:
            app.openapi_schema = _strip_default_validation_responses(FastAPI.openapi(app))
        return app.openapi_schema

    app.openapi = openapi  # type: ignore[method-assign]
    return app
