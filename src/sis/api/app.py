"""FastAPI application with mandatory freshness serialisation across all routes (D13)."""

from __future__ import annotations

import hmac
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any, Literal, cast

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request, Response
from pymongo import AsyncMongoClient
from pymongo.asynchronous.database import AsyncDatabase

from sis.api.schemas import (
    AgentRetrieveRequest,
    AssessmentListResponse,
    AssessmentResponse,
    EntitySearchRequest,
    EstimateItemResponse,
    FreezeOutageRequest,
    LinkOutageRequest,
    LinkTicketRequest,
    OutageEstimatesResponse,
    OutageListResponse,
    OutageResponse,
    OutageSearchHit,
    OutageSearchRequest,
    OutageSearchResponse,
    ProjectionListResponse,
    ProjectionResponse,
    SiaAssessmentRequest,
)
from sis.config import Settings, get_settings
from sis.db import create_mongo_client, ensure_collections_and_indexes, get_database
from sis.freshness.assess import (
    assess_assessment_freshness,
    assess_estimate_freshness,
    assess_outage_freshness,
    assess_projection_freshness,
    format_agent_context_text,
)
from sis.freshness.metrics import compute_freshness_metrics, render_prometheus_metrics
from sis.graph.repo import GraphRepository
from sis.impact.assessments import AssessmentService
from sis.impact.projections import ProjectionService
from sis.ingestion.adapters.base import ReadOnlyHttpClient
from sis.ingestion.adapters.netbox import NetBoxAdapter
from sis.ingestion.adapters.servicenow import ServiceNowAdapter
from sis.ingestion.runner import IngestionRunner
from sis.ingestion.webhooks import WebhookDebouncer, verify_hmac_signature
from sis.models import (
    EdgeType,
    EngineAssessmentDocument,
    EstimateRecordDocument,
    FreezeState,
    ImpactProjectionDocument,
    OutageKind,
    OutageLifecycleState,
    TicketLink,
    Zone2Status,
    utc_now,
)
from sis.outages.envelope import OutageEnvelopeStore
from sis.outages.freeze import OutageFrozenError, freeze_outage
from sis.outages.intake import OutageIntakeService
from sis.rag.embed import Embedder, build_embedder
from sis.rag.estimate import RagEstimator
from sis.rag.retrieve import AgentRetriever
from sis.versioning import get_live_inventory_version


class AppContext:
    """Shared runtime dependencies attached to FastAPI app.state."""

    def __init__(
        self,
        client: AsyncMongoClient[dict[str, Any]],
        db: AsyncDatabase[dict[str, Any]],
        settings: Settings,
        embedder: Embedder,
        owns_client: bool = True,
    ) -> None:
        self.client = client
        self.db = db
        self.settings = settings
        self.embedder = embedder
        self.owns_client = owns_client
        self.runner = IngestionRunner(client, db, settings, embedder)
        self.debouncer = WebhookDebouncer(
            db,
            self.runner,
            debounce_seconds=settings.webhook_debounce_seconds,
        )
        self.graph = GraphRepository(db, settings, embedder)
        self.assessments = AssessmentService(db, settings)
        self.projections = ProjectionService(db, settings)
        self.outages = OutageEnvelopeStore(db, settings, embedder)
        self.intake = OutageIntakeService(db, settings, embedder)
        self.estimator = RagEstimator(db, settings, embedder)
        self.retriever = AgentRetriever(db, settings, embedder)


def create_app(
    *,
    client: AsyncMongoClient[dict[str, Any]] | None = None,
    db: AsyncDatabase[dict[str, Any]] | None = None,
    settings: Settings | None = None,
    embedder: Embedder | None = None,
) -> FastAPI:
    cfg = settings or get_settings()
    if not cfg.api_key:
        raise RuntimeError(
            "SIS_API_KEY is required. Set a non-empty API key in the environment or settings."
        )
    if not cfg.netbox_webhook_secret:
        raise RuntimeError(
            "SIS_NETBOX_WEBHOOK_SECRET is required. "
            "Set a non-empty webhook secret in the environment or settings."
        )
    if not cfg.servicenow_webhook_secret:
        raise RuntimeError(
            "SIS_SERVICENOW_WEBHOOK_SECRET is required. "
            "Set a non-empty webhook secret in the environment or settings."
        )

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        owns = client is None
        emb = embedder or build_embedder(cfg)
        mongo_client = client or create_mongo_client(cfg)
        mongo_db = db if db is not None else get_database(mongo_client, cfg)
        await ensure_collections_and_indexes(mongo_db, cfg)
        application.state.ctx = AppContext(
            mongo_client,
            mongo_db,
            cfg,
            emb,
            owns_client=owns,
        )
        try:
            yield
        finally:
            if owns:
                await mongo_client.close()

    application = FastAPI(
        title="Service Impact Store",
        version="0.1.0",
        lifespan=lifespan,
    )

    def get_ctx(request: Request) -> AppContext:
        return cast(AppContext, request.app.state.ctx)

    def check_api_key(
        x_api_key: str | None = Header(default=None),
        ctx: AppContext = Depends(get_ctx),
    ) -> None:
        configured = ctx.settings.api_key
        presented = x_api_key or ""
        if (
            not configured
            or not presented
            or not hmac.compare_digest(
                presented.encode("utf-8"),
                configured.encode("utf-8"),
            )
        ):
            raise HTTPException(status_code=401, detail="Invalid API key")

    @application.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok"}

    # ---- Zone 1: Assurance Graph & Entities ----

    @application.get("/entities/{entity_id:path}/dependants", dependencies=[Depends(check_api_key)])
    async def get_entity_dependants(
        entity_id: str,
        edge_type: EdgeType | None = Query(default=None, alias="type"),
        at_version: int | None = Query(default=None),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        deps = await ctx.graph.find_dependants(
            entity_id,
            edge_type=edge_type,
            at_version=at_version,
        )
        return {
            "entity_id": entity_id,
            "at_version": at_version,
            "dependants": [d.model_dump(by_alias=True, exclude={"embedding"}) for d in deps],
        }

    @application.get("/entities/{entity_id:path}", dependencies=[Depends(check_api_key)])
    async def get_entity(
        entity_id: str,
        at_version: int | None = Query(default=None),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        ent = await ctx.graph.get_entity(entity_id, at_version=at_version)
        if ent is None:
            raise HTTPException(status_code=404, detail=f"Entity not found: {entity_id}")
        return ent.model_dump(by_alias=True, exclude={"embedding"})

    @application.post("/entities/search", dependencies=[Depends(check_api_key)])
    async def search_entities(
        req: EntitySearchRequest,
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        hits = await ctx.graph.vector_search(
            req.query,
            level=req.level,
            kind=req.kind,
            site=req.site,
            source_system=req.source_system,
            limit=req.limit,
        )
        live = await get_live_inventory_version(ctx.db)
        return {
            "live_version": live,
            "hits": [
                {
                    "score": round(score, 4),
                    "entity": ent.model_dump(by_alias=True, exclude={"embedding"}),
                }
                for ent, score in hits
            ],
        }

    # ---- Zone 2: Engine Assessments & Derived Customer/Site Projections ----

    @application.post(
        "/sia/assessments",
        response_model=AssessmentResponse,
        dependencies=[Depends(check_api_key)],
    )
    async def post_sia_assessment(
        req: SiaAssessmentRequest,
        ctx: AppContext = Depends(get_ctx),
    ) -> AssessmentResponse:
        outcome = await ctx.assessments.intake_assessment(
            req.payload,
            engine_id=req.engine_id,
            assessment_id=req.assessment_id,
            format_hint=req.format,
            expires_in_seconds=req.expires_in_seconds,
        )
        outage_id: str | None = None
        if outcome.projection is not None:
            envelope = await ctx.intake.on_assessment_and_projection(
                outcome.assessment,
                outcome.projection,
            )
            if envelope is not None:
                outage_id = envelope.id
                await ctx.estimator.compute_and_store_estimates(envelope.id)

        fb = await assess_assessment_freshness(ctx.db, outcome.assessment)
        return AssessmentResponse(
            assessment=outcome.assessment,
            projection_id=outcome.projection.id if outcome.projection else None,
            outage_id=outage_id,
            created=outcome.created,
            cleared_assessment_ids=outcome.cleared_assessment_ids,
            freshness=fb,
        )

    @application.get(
        "/assessments/{assessment_doc_id:path}",
        response_model=AssessmentResponse,
        dependencies=[Depends(check_api_key)],
    )
    async def get_assessment(
        assessment_doc_id: str,
        ctx: AppContext = Depends(get_ctx),
    ) -> AssessmentResponse:
        asm = await ctx.assessments.get_assessment(assessment_doc_id)
        if asm is None:
            raise HTTPException(
                status_code=404, detail=f"Assessment not found: {assessment_doc_id}"
            )
        fb = await assess_assessment_freshness(ctx.db, asm)
        return AssessmentResponse(assessment=asm, freshness=fb)

    @application.get(
        "/assessments",
        response_model=AssessmentListResponse,
        dependencies=[Depends(check_api_key)],
    )
    async def list_assessments(
        engine_id: str | None = Query(default=None),
        status: Zone2Status | None = Query(default=None),
        require_current: bool = Query(default=False),
        ctx: AppContext = Depends(get_ctx),
    ) -> AssessmentListResponse:
        query: dict[str, Any] = {}
        if engine_id is not None:
            query["engine_id"] = engine_id
        if status is not None:
            query["status"] = status

        items: list[AssessmentResponse] = []
        excluded = 0
        async for doc in ctx.db["engine_assessments"].find(query):
            asm = EngineAssessmentDocument.model_validate(doc)
            fb = await assess_assessment_freshness(ctx.db, asm)
            if require_current and not fb.is_current:
                excluded += 1
                continue
            items.append(AssessmentResponse(assessment=asm, freshness=fb))
        return AssessmentListResponse(excluded_count=excluded, items=items)

    @application.get(
        "/projections/{projection_id:path}",
        response_model=ProjectionResponse,
        dependencies=[Depends(check_api_key)],
    )
    async def get_projection(
        projection_id: str,
        ctx: AppContext = Depends(get_ctx),
    ) -> ProjectionResponse:
        prj = await ctx.projections.get_projection(projection_id)
        if prj is None:
            raise HTTPException(status_code=404, detail=f"Projection not found: {projection_id}")
        fb = await assess_projection_freshness(ctx.db, prj)
        return ProjectionResponse(projection=prj, freshness=fb)

    @application.get(
        "/projections",
        response_model=ProjectionListResponse,
        dependencies=[Depends(check_api_key)],
    )
    async def list_projections(
        engine_id: str | None = Query(default=None),
        customer: str | None = Query(default=None),
        site: str | None = Query(default=None),
        status: Zone2Status | None = Query(default="active"),
        require_current: bool = Query(default=False),
        ctx: AppContext = Depends(get_ctx),
    ) -> ProjectionListResponse:
        query: dict[str, Any] = {}
        if engine_id is not None:
            query["engine_id"] = engine_id
        if status is not None:
            query["status"] = status
        if customer is not None:
            query["customer_site_rows.customer_id"] = customer
        if site is not None:
            query["customer_site_rows.site"] = site

        items: list[ProjectionResponse] = []
        excluded = 0
        async for doc in ctx.db["impact_projections"].find(query):
            prj = ImpactProjectionDocument.model_validate(doc)
            fb = await assess_projection_freshness(ctx.db, prj)
            if require_current and not fb.is_current:
                excluded += 1
                continue
            items.append(ProjectionResponse(projection=prj, freshness=fb))
        return ProjectionListResponse(excluded_count=excluded, items=items)

    # ---- Zone 3: Outage Event Envelopes & Estimates ----

    @application.get(
        "/outages",
        response_model=OutageListResponse,
        dependencies=[Depends(check_api_key)],
    )
    async def list_outages(
        kind: OutageKind | None = Query(default=None),
        lifecycle_state: OutageLifecycleState | None = Query(default=None),
        freeze_state: FreezeState | None = Query(default=None),
        customer: str | None = Query(default=None),
        site: str | None = Query(default=None),
        ticket_id: str | None = Query(default=None),
        from_dt: datetime | None = Query(default=None, alias="from"),
        to_dt: datetime | None = Query(default=None, alias="to"),
        require_current: bool = Query(default=False),
        include_projections: bool = Query(default=False),
        ctx: AppContext = Depends(get_ctx),
    ) -> OutageListResponse:
        envelopes = await ctx.outages.list_outages(
            kind=kind,
            lifecycle_state=lifecycle_state,
            freeze_state=freeze_state,
            ticket_id=ticket_id,
            customer=customer,
            site=site,
            from_dt=from_dt,
            to_dt=to_dt,
        )
        items: list[OutageResponse] = []
        excluded = 0
        for env in envelopes:
            fb = await assess_outage_freshness(ctx.db, env)
            if require_current and not fb.is_current:
                excluded += 1
                continue
            if include_projections:
                view = await ctx.outages.resolve_view(env)
                items.append(
                    OutageResponse(
                        envelope=env.model_copy(update={"embedding": None}),
                        assessments=view.assessments,
                        customer_site_rows=view.customer_site_rows,
                        freshness=fb,
                    )
                )
            else:
                items.append(
                    OutageResponse(
                        envelope=env.model_copy(update={"embedding": None}),
                        freshness=fb,
                    )
                )
        return OutageListResponse(excluded_count=excluded, items=items)

    @application.post(
        "/outages/search",
        response_model=OutageSearchResponse,
        dependencies=[Depends(check_api_key)],
    )
    async def search_outages(
        req: OutageSearchRequest,
        ctx: AppContext = Depends(get_ctx),
    ) -> OutageSearchResponse:
        raw_hits = await ctx.outages.vector_search(
            req.query,
            kind=req.kind,
            lifecycle_states=req.lifecycle_states,
            limit=req.limit,
        )
        hits: list[OutageSearchHit] = []
        excluded = 0
        for env, score in raw_hits:
            fb = await assess_outage_freshness(ctx.db, env)
            if req.require_current and not fb.is_current:
                excluded += 1
                continue
            hits.append(
                OutageSearchHit(
                    score=round(score, 4),
                    envelope=env.model_copy(update={"embedding": None}),
                    text=format_agent_context_text(env.summary, fb),
                    freshness=fb,
                )
            )
        return OutageSearchResponse(query=req.query, excluded_count=excluded, hits=hits)

    @application.get(
        "/outages/{outage_id:path}/estimates",
        response_model=OutageEstimatesResponse,
        dependencies=[Depends(check_api_key)],
    )
    async def get_outage_estimates(
        outage_id: str,
        ctx: AppContext = Depends(get_ctx),
    ) -> OutageEstimatesResponse:
        env = await ctx.outages.get_envelope(outage_id)
        if env is None:
            raise HTTPException(status_code=404, detail=f"Outage not found: {outage_id}")
        outage_fresh = await assess_outage_freshness(ctx.db, env)

        history_items: list[EstimateItemResponse] = []
        cursor = ctx.db["estimate_history"].find({"outage_id": outage_id}).sort("computed_at", -1)
        async for doc in cursor:
            est = EstimateRecordDocument.model_validate(doc)
            ef = await assess_estimate_freshness(ctx.db, est, outage=env)
            history_items.append(EstimateItemResponse(estimate=est, freshness=ef))

        return OutageEstimatesResponse(
            outage_id=outage_id,
            current=history_items[0] if history_items else None,
            history=history_items,
            freshness=outage_fresh,
        )

    @application.post(
        "/outages/{outage_id:path}/tickets",
        response_model=OutageResponse,
        dependencies=[Depends(check_api_key)],
    )
    async def link_ticket(
        outage_id: str,
        req: LinkTicketRequest,
        ctx: AppContext = Depends(get_ctx),
    ) -> OutageResponse:
        ttype = cast(Literal["incident", "problem", "change_request"], req.ticket_type)
        try:
            updated = await ctx.intake.link_ticket_explicit(
                outage_id,
                TicketLink(
                    system=req.system,
                    ticket_type=ttype,
                    ticket_id=req.ticket_id,
                    role=req.role,
                    linked_at=utc_now(),
                ),
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except OutageFrozenError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc

        await ctx.estimator.compute_and_store_estimates(updated.id)
        fb = await assess_outage_freshness(ctx.db, updated)
        return OutageResponse(envelope=updated.model_copy(update={"embedding": None}), freshness=fb)

    @application.post(
        "/outages/{outage_id:path}/link",
        response_model=OutageResponse,
        dependencies=[Depends(check_api_key)],
    )
    async def link_outages(
        outage_id: str,
        req: LinkOutageRequest,
        ctx: AppContext = Depends(get_ctx),
    ) -> OutageResponse:
        try:
            src, _ = await ctx.intake.link_outages_explicit(
                outage_id,
                req.target_outage_id,
                relation=req.relation,
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        fb = await assess_outage_freshness(ctx.db, src)
        return OutageResponse(envelope=src.model_copy(update={"embedding": None}), freshness=fb)

    @application.post(
        "/outages/{outage_id:path}/freeze",
        response_model=OutageResponse,
        dependencies=[Depends(check_api_key)],
    )
    async def post_freeze_outage(
        outage_id: str,
        req: FreezeOutageRequest,
        ctx: AppContext = Depends(get_ctx),
    ) -> OutageResponse:
        try:
            frozen = await freeze_outage(
                ctx.db, ctx.settings, ctx.embedder, outage_id, reason=req.reason
            )
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        fb = await assess_outage_freshness(ctx.db, frozen)
        return OutageResponse(envelope=frozen.model_copy(update={"embedding": None}), freshness=fb)

    @application.get(
        "/outages/{outage_id:path}",
        response_model=OutageResponse,
        dependencies=[Depends(check_api_key)],
    )
    async def get_outage(
        outage_id: str,
        include_projections: bool = Query(default=True),
        ctx: AppContext = Depends(get_ctx),
    ) -> OutageResponse:
        env = await ctx.outages.get_envelope(outage_id)
        if env is None:
            raise HTTPException(status_code=404, detail=f"Outage not found: {outage_id}")
        fb = await assess_outage_freshness(ctx.db, env)
        if include_projections:
            view = await ctx.outages.resolve_view(env)
            return OutageResponse(
                envelope=env.model_copy(update={"embedding": None}),
                assessments=view.assessments,
                customer_site_rows=view.customer_site_rows,
                freshness=fb,
            )
        return OutageResponse(envelope=env.model_copy(update={"embedding": None}), freshness=fb)

    # ---- Agent Memory & Observability ----

    @application.post("/agent/retrieve", dependencies=[Depends(check_api_key)])
    async def agent_retrieve(
        req: AgentRetrieveRequest,
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        return await ctx.retriever.retrieve(
            req.query,
            kinds=req.kinds,
            level=req.level,
            site=req.site,
            require_current=req.require_current,
            limit=req.limit,
        )

    @application.get("/freshness", dependencies=[Depends(check_api_key)])
    async def get_freshness(ctx: AppContext = Depends(get_ctx)) -> dict[str, Any]:
        return await compute_freshness_metrics(ctx.db)

    @application.get("/metrics")
    async def get_metrics(ctx: AppContext = Depends(get_ctx)) -> Response:
        metrics = await compute_freshness_metrics(ctx.db)
        text = render_prometheus_metrics(metrics)
        return Response(content=text, media_type="text/plain; version=0.0.4; charset=utf-8")

    # ---- Webhooks & Poll Trigger ----

    @application.post("/webhooks/netbox")
    async def webhook_netbox(
        request: Request,
        x_hook_signature: str | None = Header(default=None),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.body()
        if not verify_hmac_signature(body, x_hook_signature, ctx.settings.netbox_webhook_secret):
            raise HTTPException(status_code=401, detail="Invalid NetBox webhook HMAC signature")
        payload = await request.json()
        adapter = NetBoxAdapter(ReadOnlyHttpClient(base_url=ctx.settings.netbox_url))
        objs = adapter.parse_webhook(payload)
        res = await ctx.debouncer.enqueue(
            system="netbox",
            object_id=objs[0].source_id,
            action=str(payload.get("event", "updated")),
            timestamp=str(payload.get("timestamp", utc_now().isoformat())),
            objects=objs,
        )
        return {"accepted": res.accepted, "duplicate": res.duplicate}

    @application.post("/webhooks/servicenow")
    async def webhook_servicenow(
        request: Request,
        x_hook_signature: str | None = Header(default=None),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        body = await request.body()
        if not verify_hmac_signature(
            body, x_hook_signature, ctx.settings.servicenow_webhook_secret
        ):
            raise HTTPException(status_code=401, detail="Invalid ServiceNow webhook HMAC signature")
        payload = await request.json()
        adapter = ServiceNowAdapter(ReadOnlyHttpClient(base_url=ctx.settings.servicenow_url))
        objs = adapter.parse_webhook(payload)
        res = await ctx.debouncer.enqueue(
            system="servicenow",
            object_id=objs[0].source_id,
            action=str(payload.get("action", "updated")),
            timestamp=str(payload.get("timestamp", utc_now().isoformat())),
            objects=objs,
        )
        return {"accepted": res.accepted, "duplicate": res.duplicate}

    @application.post("/ingestion/poll", dependencies=[Depends(check_api_key)])
    async def trigger_poll(
        use_hwm: bool = Query(default=True),
        ctx: AppContext = Depends(get_ctx),
    ) -> dict[str, Any]:
        async with (
            ReadOnlyHttpClient(base_url=ctx.settings.netbox_url) as nb_http,
            ReadOnlyHttpClient(base_url=ctx.settings.servicenow_url) as sn_http,
        ):
            nb = NetBoxAdapter(nb_http)
            sn = ServiceNowAdapter(sn_http)
            res = await ctx.runner.run_poll([nb, sn], use_hwm=use_hwm)
            all_gets = all(
                r["method"] == "GET" for r in (*nb_http.request_log, *sn_http.request_log)
            )
        return {
            "run_id": res.run_id,
            "inventory_version": res.inventory_version,
            "version_advanced": res.version_advanced,
            "entities_written": res.entities_written,
            "itsm_written": res.itsm_written,
            "status": res.status,
            "all_requests_get_only": all_gets,
        }

    return application


app = create_app()
