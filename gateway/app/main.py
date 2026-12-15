"""AgentGuard Governance Gateway — Fail-Closed Proxy, Kill Switch, Policy Engine & Spend Caps."""

from __future__ import annotations

from contextlib import asynccontextmanager
import logging
import time
from typing import Any, Dict, Optional

import httpx
from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field
from redis import asyncio as aioredis

from gateway.app.config import Settings, get_settings
from gateway.app.kill_switch import (
    KillSwitchManager,
    KillSwitchTriggeredError,
    KillSwitchUnavailableError,
)
from gateway.app.policy_engine import (
    AgentPolicy,
    PolicyDecision,
    PolicyDeniedError,
    PolicyEngine,
    PolicyEngineError,
    PolicyEngineUnavailableError,
    PolicySet,
    RolePolicy,
)
from gateway.app.spend_limiter import (
    SpendDecision,
    SpendLimiter,
    SpendLimiterUnavailableError,
    SpendLimitExceededError,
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
    policy_engine: Optional[PolicyEngine] = None,
    spend_limiter: Optional[SpendLimiter] = None,
) -> FastAPI:
    """Create and configure the AgentGuard FastAPI application."""
    cfg = settings or get_settings()
    kill_switch = KillSwitchManager(cfg, redis_client=redis_client)
    policy_mgr = policy_engine or PolicyEngine(cfg)
    limiter = spend_limiter or SpendLimiter(cfg, redis_client=redis_client)
    owns_http_client = http_client is None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.settings = cfg
        app.state.kill_switch = kill_switch
        app.state.policy_engine = policy_mgr
        app.state.spend_limiter = limiter
        await kill_switch.start()
        await policy_mgr.start()
        await limiter.start()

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
            await limiter.stop()
            await kill_switch.stop()
            if owns_http_client and getattr(app.state, "http_client", None) is not None:
                await app.state.http_client.aclose()

    app = FastAPI(
        title="AgentGuard Governance Gateway",
        description="Fail-closed, low-latency safety & governance proxy for autonomous financial agents.",
        version="0.2.0",
        lifespan=lifespan,
    )

    async def enforce_governance(request: Request) -> str:
        """Fail-closed governance gate: Kill Switch -> RBAC/ABAC Policy -> Redis Lua Spend Caps."""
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

        body_bytes = await request.body()
        pe: PolicyEngine = request.app.state.policy_engine
        try:
            policy_decision: PolicyDecision = await pe.evaluate(
                agent_id=agent_id,
                method=request.method,
                path=request.url.path,
                body_bytes=body_bytes,
            )
        except PolicyEngineUnavailableError as exc:
            raise HTTPException(
                status_code=503,
                detail={
                    "decision": "DENY",
                    "reason": "policy_engine_unavailable",
                    "message": str(exc),
                },
            ) from exc
        except PolicyDeniedError as exc:
            raise HTTPException(
                status_code=403,
                detail={
                    "decision": "DENY",
                    "reason": exc.reason,
                    "action": exc.action,
                    "role": exc.role,
                    "message": exc.message,
                    **exc.details,
                },
            ) from exc

        spend_decision: Optional[SpendDecision] = None
        if policy_decision.requires_spend_check:
            sl: SpendLimiter = request.app.state.spend_limiter
            try:
                spend_decision = await sl.check_and_spend(
                    agent_id=agent_id,
                    amount_cents=policy_decision.amount_cents,
                    max_per_tx_cents=policy_decision.max_per_tx_cents,
                    agent_cap_cents=policy_decision.agent_window_cap_cents,
                    agent_window_seconds=policy_decision.agent_window_seconds,
                    fleet_cap_cents=policy_decision.fleet_window_cap_cents,
                    fleet_window_seconds=policy_decision.fleet_window_seconds,
                )
            except SpendLimiterUnavailableError as exc:
                raise HTTPException(
                    status_code=503,
                    detail={
                        "decision": "DENY",
                        "reason": "spend_limiter_unavailable",
                        "message": str(exc),
                    },
                ) from exc
            except SpendLimitExceededError as exc:
                raise HTTPException(
                    status_code=403,
                    detail={
                        "decision": "DENY",
                        "reason": exc.reason,
                        "action": policy_decision.action,
                        "role": policy_decision.role,
                        "requested_usd": round(exc.requested_cents / 100, 2),
                        "agent_spent_usd": round(exc.agent_spent_cents / 100, 2),
                        "fleet_spent_usd": round(exc.fleet_spent_cents / 100, 2),
                        "cap_usd": round(exc.limit_cents / 100, 2),
                        "message": exc.message,
                    },
                ) from exc

        request.state.policy_decision = policy_decision
        request.state.spend_decision = spend_decision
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

        policy_decision: Optional[PolicyDecision] = getattr(request.state, "policy_decision", None)
        if policy_decision is not None:
            response_headers["X-AgentGuard-Role"] = policy_decision.role
            response_headers["X-AgentGuard-Action"] = policy_decision.action

        spend_decision: Optional[SpendDecision] = getattr(request.state, "spend_decision", None)
        if spend_decision is not None:
            response_headers["X-AgentGuard-Fleet-Spent-USD"] = f"{spend_decision.fleet_spent_cents / 100:.2f}"
            response_headers["X-AgentGuard-Agent-Spent-USD"] = f"{spend_decision.agent_spent_cents / 100:.2f}"

        return Response(
            content=upstream_resp.content,
            status_code=upstream_resp.status_code,
            headers=response_headers,
            media_type=upstream_resp.headers.get("content-type"),
        )

    @app.get("/health")
    async def health(request: Request) -> Dict[str, Any]:
        """Return gateway health and fail-closed subsystem readiness."""
        ks: KillSwitchManager = request.app.state.kill_switch
        pe: PolicyEngine = request.app.state.policy_engine
        sl: SpendLimiter = request.app.state.spend_limiter
        policy_ok, policy_err = pe.is_ready()
        lua_ok, lua_err = sl.is_script_loaded()

        try:
            ks_status = await ks.get_status()
            fail_closed = not (policy_ok and lua_ok)
            return {
                "status": "degraded" if fail_closed else "ok",
                "service": "agentguard-gateway",
                "fail_closed_blocking": fail_closed,
                "policy_engine_ready": policy_ok,
                "policy_error": policy_err,
                "spend_limiter_ready": lua_ok,
                "spend_limiter_error": lua_err,
                **ks_status,
            }
        except KillSwitchUnavailableError as exc:
            return {
                "status": "degraded",
                "service": "agentguard-gateway",
                "fail_closed_blocking": True,
                "policy_engine_ready": policy_ok,
                "policy_error": policy_err,
                "spend_limiter_ready": lua_ok,
                "spend_limiter_error": lua_err,
                "redis_connected": False,
                "pubsub_connected": False,
                "detail": str(exc),
            }

    @app.get("/ready")
    async def ready(request: Request) -> Dict[str, Any]:
        """Readiness probe that returns 503 if any fail-closed dependency is down."""
        ks: KillSwitchManager = request.app.state.kill_switch
        pe: PolicyEngine = request.app.state.policy_engine
        sl: SpendLimiter = request.app.state.spend_limiter

        policy_ok, policy_err = pe.is_ready()
        if not policy_ok:
            raise HTTPException(
                status_code=503,
                detail={"ready": False, "reason": "policy_engine_unavailable", "message": policy_err},
            )
        lua_ok, lua_err = sl.is_script_loaded()
        if not lua_ok:
            raise HTTPException(
                status_code=503,
                detail={"ready": False, "reason": "spend_limiter_unavailable", "message": lua_err},
            )

        try:
            status = await ks.get_status()
            return {"ready": True, "policy_engine_ready": True, "spend_limiter_ready": True, **status}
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

    # --- Policy & Spend Admin Endpoints ---

    @app.get("/admin/policies")
    async def get_policies(request: Request) -> Dict[str, Any]:
        """Return active RBAC/ABAC policy configuration."""
        pe: PolicyEngine = request.app.state.policy_engine
        try:
            return pe.get_policy_summary()
        except PolicyEngineUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.put("/admin/policies")
    async def replace_policies(
        request: Request,
        payload: PolicySet,
    ) -> Dict[str, Any]:
        """Replace active policy catalog atomically."""
        pe: PolicyEngine = request.app.state.policy_engine
        updated = await pe.replace_policy_set(payload)
        return {"status": "updated", "policy_set": updated.model_dump()}

    @app.put("/admin/policies/roles/{role_name}")
    async def upsert_role_policy(
        role_name: str,
        request: Request,
        payload: RolePolicy,
    ) -> Dict[str, Any]:
        """Create or update a role policy."""
        pe: PolicyEngine = request.app.state.policy_engine
        role = payload.model_copy(update={"name": role_name})
        try:
            saved = await pe.upsert_role_policy(role)
            return {"status": "updated", "role": saved.model_dump()}
        except PolicyEngineUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.put("/admin/policies/agents/{agent_id}")
    async def upsert_agent_policy(
        agent_id: str,
        request: Request,
        payload: AgentPolicy,
    ) -> Dict[str, Any]:
        """Create or update an agent policy binding."""
        pe: PolicyEngine = request.app.state.policy_engine
        agent = payload.model_copy(update={"agent_id": agent_id})
        try:
            saved = await pe.upsert_agent_policy(agent)
            return {"status": "updated", "agent": saved.model_dump()}
        except PolicyEngineUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except PolicyEngineError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/admin/policies/reload")
    async def reload_policies(request: Request) -> Dict[str, Any]:
        """Reload policies from configured disk path."""
        pe: PolicyEngine = request.app.state.policy_engine
        try:
            loaded = await pe.reload()
            return {"status": "reloaded", "version": loaded.version, "agent_count": len(loaded.agents)}
        except PolicyEngineUnavailableError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc

    @app.get("/admin/spend/status")
    async def get_spend_status(
        request: Request,
        agent_id: Optional[str] = Query(default=None),
    ) -> Dict[str, Any]:
        """Return live rolling window spend totals for fleet and optional agent."""
        sl: SpendLimiter = request.app.state.spend_limiter
        pe: PolicyEngine = request.app.state.policy_engine
        fleet_window = 60
        agent_window = 60
        if pe.is_ready()[0]:
            summary = pe.get_policy_summary()
            fleet_window = summary.get("fleet_rolling_window_seconds", 60)
            if agent_id and agent_id in summary.get("agents", {}):
                ag = summary["agents"][agent_id]
                role_name = ag.get("role")
                role_cfg = summary.get("roles", {}).get(role_name, {})
                agent_window = ag.get("rolling_window_seconds") or role_cfg.get("rolling_window_seconds", 60)

        try:
            return await sl.get_spend_status(
                agent_id=agent_id,
                agent_window_seconds=agent_window,
                fleet_window_seconds=fleet_window,
            )
        except SpendLimiterUnavailableError as exc:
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
