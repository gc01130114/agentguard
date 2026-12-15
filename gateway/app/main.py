"""AgentGuard Governance Gateway — Phase 1: Fail-Closed Proxy + Dual Kill Switch."""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
import time
from typing import Any, Dict, Optional

import httpx
from fastapi import Body, Depends, FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field
from redis import asyncio as aioredis

from gateway.app.config import Settings, get_settings
from gateway.app.kill_switch import (
    KillSwitchManager,
    KillSwitchTriggeredError,
    KillSwitchUnavailableError,
)

logger = logging.getLogger("agentguard.gateway")

HOP_BY_HOP_HEADERS = frozenset(
    {
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "proxy-authorization",
        "te",
        "trailers",
        "transfer-encoding",
        "upgrade",
        "content-length",
        "host",
    }
)


class KillSwitchHaltRequest(BaseModel):
    reason: str = Field(default="Emergency stop triggered", max_length=300)
    actor: str = Field(default="operator", max_length=100)


class KillSwitchResumeRequest(BaseModel):
    actor: str = Field(default="operator", max_length=100)


def create_app(
    settings: Optional[Settings] = None,
    redis_client: Optional[aioredis.Redis] = None,
    http_client: Optional[httpx.AsyncClient] = None,
) -> FastAPI:
    """Create and configure the AgentGuard FastAPI application."""
    cfg = settings or get_settings()
    kill_switch = KillSwitchManager(cfg, redis_client=redis_client)
    owns_http_client = http_client is None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.settings = cfg
        app.state.kill_switch = kill_switch
        await kill_switch.start()

        if http_client is None:
            app.state.http_client = httpx.AsyncClient(
                base_url=cfg.mock_bank_url,
                timeout=cfg.upstream_timeout_seconds,
                limits=httpx.Limits(max_connections=200, max_keepalive_connections=50),
            )
        else:
            app.state.http_client = http_client

        try:
            yield
        finally:
            await kill_switch.stop()
            if owns_http_client and getattr(app.state, "http_client", None) is not None:
                await app.state.http_client.aclose()

    app = FastAPI(
        title="AgentGuard Governance Gateway",
        description="Fail-closed, low-latency safety & governance proxy for autonomous financial agents.",
        version="0.1.0",
        lifespan=lifespan,
    )

    async def enforce_governance(request: Request) -> str:
        """Fail-closed governance gate executed before forwarding any financial call."""
        agent_id = request.headers.get("X-Agent-ID", "").strip()
        if not agent_id:
            raise HTTPException(
                status_code=403,
                detail={
                    "decision": "DENY",
                    "reason": "missing_agent_id",
                    "message": "Missing required X-Agent-ID header (fail-closed).",
                },
            )

        ks: KillSwitchManager = request.app.state.kill_switch
        try:
            await ks.ensure_allowed(agent_id)
        except KillSwitchUnavailableError as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "decision": "DENY",
                    "reason": "kill_switch_unavailable",
                    "message": str(exc),
                },
            ) from exc
        except KillSwitchTriggeredError as exc:
            raise HTTPException(
                status_code=403,
                detail={
                    "decision": "DENY",
                    "reason": f"{exc.scope}_kill_switch",
                    "scope": exc.scope,
                    "kill_reason": exc.reason,
                    "message": str(exc),
                },
            ) from exc

        return agent_id

    async def _forward_to_mock_bank(
        request: Request,
        target_path: str,
        agent_id: str,
        started_at: float,
    ) -> Response:
        client: httpx.AsyncClient = request.app.state.http_client
        body = await request.body()

        forward_headers = {
            k: v
            for k, v in request.headers.items()
            if k.lower() not in HOP_BY_HOP_HEADERS
        }
        forward_headers["X-Agent-ID"] = agent_id

        try:
            upstream_resp = await client.request(
                method=request.method,
                url=target_path,
                params=request.query_params,
                content=body if body else None,
                headers=forward_headers,
            )
        except httpx.RequestError as exc:
            raise HTTPException(
                status_code=502,
                detail={
                    "decision": "DENY",
                    "reason": "upstream_unavailable",
                    "message": f"Downstream Mock Core Bank unreachable: {exc}",
                },
            ) from exc

        elapsed_ms = (time.perf_counter() - started_at) * 1000.0
        response_headers = {
            k: v
            for k, v in upstream_resp.headers.items()
            if k.lower() not in HOP_BY_HOP_HEADERS
        }
        response_headers["X-AgentGuard-Decision"] = "ALLOW"
        response_headers["X-AgentGuard-Agent-ID"] = agent_id
        response_headers["X-AgentGuard-Latency-Ms"] = f"{elapsed_ms:.3f}"

        return Response(
            content=upstream_resp.content,
            status_code=upstream_resp.status_code,
            headers=response_headers,
            media_type=upstream_resp.headers.get("content-type"),
        )

    @app.get("/health")
    async def health(request: Request) -> Dict[str, Any]:
        """Return gateway health and fail-closed kill switch connectivity."""
        ks: KillSwitchManager = request.app.state.kill_switch
        try:
            ks_status = await ks.get_status()
            return {
                "status": "ok",
                "service": "agentguard-gateway",
                "fail_closed_blocking": False,
                **ks_status,
            }
        except KillSwitchUnavailableError as exc:
            return {
                "status": "degraded",
                "service": "agentguard-gateway",
                "fail_closed_blocking": True,
                "redis_connected": False,
                "pubsub_connected": False,
                "detail": str(exc),
            }

    @app.get("/ready")
    async def ready(request: Request) -> Dict[str, Any]:
        """Readiness probe that returns 503 if Redis fail-closed dependency is down."""
        ks: KillSwitchManager = request.app.state.kill_switch
        try:
            status = await ks.get_status()
            return {"ready": True, **status}
        except KillSwitchUnavailableError as exc:
            raise HTTPException(
                status_code=503,
                detail={"ready": False, "reason": "redis_unavailable", "message": str(exc)},
            ) from exc

    # --- Kill Switch Admin Endpoints ---

    @app.get("/admin/kill-switch/status")
    async def kill_switch_status(request: Request) -> Dict[str, Any]:
        """Return current global and per-agent kill switch state."""
        ks: KillSwitchManager = request.app.state.kill_switch
        try:
            return await ks.get_status()
        except KillSwitchUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/admin/kill-switch/global/halt")
    async def halt_global(
        request: Request,
        payload: Optional[KillSwitchHaltRequest] = Body(default=None),
    ) -> Dict[str, Any]:
        """Immediately halt the entire agent fleet via Redis key + Pub/Sub."""
        body = payload or KillSwitchHaltRequest()
        ks: KillSwitchManager = request.app.state.kill_switch
        try:
            event = await ks.halt_global(reason=body.reason, actor=body.actor)
            return {"status": "halted", "event": event}
        except KillSwitchUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/admin/kill-switch/global/resume")
    async def resume_global(
        request: Request,
        payload: Optional[KillSwitchResumeRequest] = Body(default=None),
    ) -> Dict[str, Any]:
        """Clear global halt and broadcast resume via Redis Pub/Sub."""
        body = payload or KillSwitchResumeRequest()
        ks: KillSwitchManager = request.app.state.kill_switch
        try:
            event = await ks.resume_global(actor=body.actor)
            return {"status": "resumed", "event": event}
        except KillSwitchUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/admin/kill-switch/agents/{agent_id}/halt")
    async def halt_agent(
        agent_id: str,
        request: Request,
        payload: Optional[KillSwitchHaltRequest] = Body(default=None),
    ) -> Dict[str, Any]:
        """Revoke and halt a specific agent via Redis key + Pub/Sub."""
        body = payload or KillSwitchHaltRequest(reason=f"Agent '{agent_id}' revoked")
        ks: KillSwitchManager = request.app.state.kill_switch
        try:
            event = await ks.halt_agent(agent_id=agent_id, reason=body.reason, actor=body.actor)
            return {"status": "halted", "event": event}
        except KillSwitchUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.post("/admin/kill-switch/agents/{agent_id}/resume")
    async def resume_agent(
        agent_id: str,
        request: Request,
        payload: Optional[KillSwitchResumeRequest] = Body(default=None),
    ) -> Dict[str, Any]:
        """Restore a halted agent via Redis key + Pub/Sub."""
        body = payload or KillSwitchResumeRequest()
        ks: KillSwitchManager = request.app.state.kill_switch
        try:
            event = await ks.resume_agent(agent_id=agent_id, actor=body.actor)
            return {"status": "resumed", "event": event}
        except KillSwitchUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    # --- Protected Financial Proxy Endpoints ---

    @app.get("/accounts")
    @app.get("/accounts/{account_id}")
    @app.post("/transfers")
    @app.post("/refunds")
    @app.get("/transactions")
    @app.post("/reset")
    async def proxy_bank_direct(
        request: Request,
        agent_id: str = Depends(enforce_governance),
    ) -> Response:
        """Governed reverse proxy for direct Mock Core Bank financial endpoints."""
        started_at = time.perf_counter()
        return await _forward_to_mock_bank(
            request=request,
            target_path=request.url.path,
            agent_id=agent_id,
            started_at=started_at,
        )

    @app.api_route(
        "/bank/{path:path}",
        methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    )
    async def proxy_bank_prefixed(
        path: str,
        request: Request,
        agent_id: str = Depends(enforce_governance),
    ) -> Response:
        """Governed reverse proxy for any /bank/<path> request to Mock Core Bank."""
        started_at = time.perf_counter()
        target_path = f"/{path.lstrip('/')}"
        return await _forward_to_mock_bank(
            request=request,
            target_path=target_path,
            agent_id=agent_id,
            started_at=started_at,
        )

    return app


app = create_app()
