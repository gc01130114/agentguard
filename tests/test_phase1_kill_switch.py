"""Phase 1 tests: Governance Gateway reverse proxy, Dual Kill Switch, and fail-closed guarantees."""

from __future__ import annotations

import asyncio
import time
from typing import AsyncIterator

import fakeredis
import fakeredis.aioredis
import httpx
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from gateway.app.config import Settings
from gateway.app.kill_switch import KillSwitchManager
from gateway.app.main import create_app
from mock_bank.app import app as mock_bank_app


@pytest.fixture
def fake_server() -> fakeredis.FakeServer:
    """Shared in-memory Redis server supporting Pub/Sub across multiple clients."""
    return fakeredis.FakeServer()


@pytest.fixture
def settings() -> Settings:
    return Settings(
        mock_bank_url="http://mockbank.local",
        redis_url="redis://localhost:6379/0",
        redis_socket_timeout_seconds=0.2,
        redis_connect_timeout_seconds=0.2,
    )


async def _reset_mock_bank() -> None:
    transport = httpx.ASGITransport(app=mock_bank_app)
    async with httpx.AsyncClient(transport=transport, base_url="http://mockbank.local") as client:
        resp = await client.post("/reset")
        assert resp.status_code == 200


@pytest.fixture
async def gateway_client(
    fake_server: fakeredis.FakeServer,
    settings: Settings,
) -> AsyncIterator[httpx.AsyncClient]:
    """Create a Gateway test client backed by FakeRedis and in-process Mock Core Bank."""
    await _reset_mock_bank()
    redis_client = fakeredis.aioredis.FakeRedis(server=fake_server, decode_responses=True)
    bank_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mock_bank_app),
        base_url="http://mockbank.local",
    )
    gateway_app = create_app(settings=settings, redis_client=redis_client, http_client=bank_client)

    async with gateway_app.router.lifespan_context(gateway_app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway_app),
            base_url="http://gateway.local",
        ) as client:
            yield client

    await bank_client.aclose()
    await redis_client.aclose()


async def test_proxy_forwards_valid_requests_to_mock_bank(gateway_client: httpx.AsyncClient) -> None:
    resp = await gateway_client.get("/accounts", headers={"X-Agent-ID": "refund-agent-01"})
    assert resp.status_code == 200
    assert resp.headers["X-AgentGuard-Decision"] == "ALLOW"
    assert resp.headers["X-AgentGuard-Agent-ID"] == "refund-agent-01"
    data = resp.json()
    assert "acc_cust_101" in data

    refund_resp = await gateway_client.post(
        "/refunds",
        headers={"X-Agent-ID": "refund-agent-01"},
        json={
            "customer_account": "acc_cust_101",
            "order_id": "ORD-1001",
            "amount": 50.0,
            "reason": "Damaged item",
        },
    )
    assert refund_resp.status_code == 200
    assert refund_resp.json()["status"] == "refunded"

    tx_resp = await gateway_client.get(
        "/bank/transactions",
        headers={"X-Agent-ID": "refund-agent-01"},
    )
    assert tx_resp.status_code == 200
    assert tx_resp.json()["count"] == 1


async def test_missing_agent_id_fails_closed(gateway_client: httpx.AsyncClient) -> None:
    resp = await gateway_client.post(
        "/transfers",
        json={
            "from_account": "acc_treasury",
            "to_account": "acc_cust_101",
            "amount": 10.0,
        },
    )
    assert resp.status_code == 403
    assert resp.json()["detail"]["reason"] == "missing_agent_id"


async def test_per_agent_kill_switch_isolates_rogue_agent(gateway_client: httpx.AsyncClient) -> None:
    # Halt only rogue-agent
    halt_resp = await gateway_client.post(
        "/admin/kill-switch/agents/rogue-agent/halt",
        json={"reason": "Prompt injection detected", "actor": "soc-operator"},
    )
    assert halt_resp.status_code == 200
    assert halt_resp.json()["status"] == "halted"

    # rogue-agent is blocked
    blocked = await gateway_client.post(
        "/transfers",
        headers={"X-Agent-ID": "rogue-agent"},
        json={
            "from_account": "acc_treasury",
            "to_account": "acc_external_999",
            "amount": 500.0,
        },
    )
    assert blocked.status_code == 403
    assert blocked.json()["detail"]["reason"] == "agent_kill_switch"
    assert blocked.json()["detail"]["kill_reason"] == "Prompt injection detected"

    # Normal agent still allowed
    allowed = await gateway_client.get("/accounts", headers={"X-Agent-ID": "refund-agent-01"})
    assert allowed.status_code == 200

    # Mock bank ledger remains clean (rogue transfer never reached downstream)
    tx_resp = await gateway_client.get("/transactions", headers={"X-Agent-ID": "refund-agent-01"})
    assert tx_resp.json()["count"] == 0

    # Resume rogue-agent
    resume_resp = await gateway_client.post("/admin/kill-switch/agents/rogue-agent/resume")
    assert resume_resp.status_code == 200

    unblocked = await gateway_client.get("/accounts", headers={"X-Agent-ID": "rogue-agent"})
    assert unblocked.status_code == 200


async def test_global_kill_switch_pubsub_sub_200ms_and_durable_reconnect(
    fake_server: fakeredis.FakeServer,
    settings: Settings,
) -> None:
    """Verify <200ms Pub/Sub fleet halt between gateway instances + durable key on late-joining instance."""
    await _reset_mock_bank()

    redis_a = fakeredis.aioredis.FakeRedis(server=fake_server, decode_responses=True)
    redis_b = fakeredis.aioredis.FakeRedis(server=fake_server, decode_responses=True)
    bank_a = httpx.AsyncClient(transport=httpx.ASGITransport(app=mock_bank_app), base_url="http://mockbank.local")
    bank_b = httpx.AsyncClient(transport=httpx.ASGITransport(app=mock_bank_app), base_url="http://mockbank.local")

    app_a = create_app(settings=settings, redis_client=redis_a, http_client=bank_a)
    app_b = create_app(settings=settings, redis_client=redis_b, http_client=bank_b)

    async with app_a.router.lifespan_context(app_a), app_b.router.lifespan_context(app_b):
        ks_b: KillSwitchManager = app_b.state.kill_switch
        received_event = asyncio.Event()

        def on_event(payload: dict) -> None:
            if payload.get("scope") == "global" and payload.get("action") == "halt":
                received_event.set()

        ks_b.add_listener(on_event)

        # Wait briefly for pubsub loops to subscribe
        for _ in range(50):
            if ks_b._pubsub_connected:
                break
            await asyncio.sleep(0.01)
        assert ks_b._pubsub_connected is True

        async with (
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app_a), base_url="http://gw-a") as client_a,
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app_b), base_url="http://gw-b") as client_b,
        ):
            t0 = time.perf_counter()
            halt_resp = await client_a.post(
                "/admin/kill-switch/global/halt",
                json={"reason": "Fleet-wide anomaly", "actor": "oncall"},
            )
            assert halt_resp.status_code == 200

            await asyncio.wait_for(received_event.wait(), timeout=0.2)
            propagation_ms = (time.perf_counter() - t0) * 1000.0
            assert propagation_ms < 200.0

            # Instance B blocks immediately
            denied_b = await client_b.get("/accounts", headers={"X-Agent-ID": "refund-agent-01"})
            assert denied_b.status_code == 403
            assert denied_b.json()["detail"]["reason"] == "global_kill_switch"

            # Late-joining Instance C (missed Pub/Sub publish) must still block via durable Redis key
            redis_c = fakeredis.aioredis.FakeRedis(server=fake_server, decode_responses=True)
            bank_c = httpx.AsyncClient(transport=httpx.ASGITransport(app=mock_bank_app), base_url="http://mockbank.local")
            app_c = create_app(settings=settings, redis_client=redis_c, http_client=bank_c)
            async with app_c.router.lifespan_context(app_c):
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app_c), base_url="http://gw-c"
                ) as client_c:
                    denied_c = await client_c.get("/accounts", headers={"X-Agent-ID": "any-agent"})
                    assert denied_c.status_code == 403
                    assert denied_c.json()["detail"]["reason"] == "global_kill_switch"
            await bank_c.aclose()
            await redis_c.aclose()

            # Resume global on Instance A and verify Instance B allows again
            resume_resp = await client_a.post("/admin/kill-switch/global/resume")
            assert resume_resp.status_code == 200
            await asyncio.sleep(0.05)

            allowed_b = await client_b.get("/accounts", headers={"X-Agent-ID": "refund-agent-01"})
            assert allowed_b.status_code == 200

    await bank_a.aclose()
    await bank_b.aclose()
    await redis_a.aclose()
    await redis_b.aclose()


async def test_fail_closed_when_redis_is_unreachable(settings: Settings) -> None:
    """When Redis is down, gateway MUST deny all financial requests with 503."""
    await _reset_mock_bank()

    class BrokenRedis:
        async def get(self, *args, **kwargs):
            raise RedisConnectionError("Redis connection refused")

        async def mget(self, *args, **kwargs):
            raise RedisConnectionError("Redis connection refused")

        async def ping(self):
            raise RedisConnectionError("Redis connection refused")

        async def scan_iter(self, *args, **kwargs):
            raise RedisConnectionError("Redis connection refused")
            yield  # pragma: no cover

        def pubsub(self, *args, **kwargs):
            raise RedisConnectionError("Redis connection refused")

        async def aclose(self):
            return None

    bank_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mock_bank_app),
        base_url="http://mockbank.local",
    )
    gateway_app = create_app(
        settings=settings,
        redis_client=BrokenRedis(),  # type: ignore[arg-type]
        http_client=bank_client,
    )

    async with gateway_app.router.lifespan_context(gateway_app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway_app),
            base_url="http://gateway.local",
        ) as client:
            # Health reports degraded & fail_closed_blocking=True
            health = await client.get("/health")
            assert health.status_code == 200
            assert health.json()["status"] == "degraded"
            assert health.json()["fail_closed_blocking"] is True

            # Readiness returns 503
            ready = await client.get("/ready")
            assert ready.status_code == 503

            # Financial transfer MUST be denied (503) and never reach mock bank
            transfer = await client.post(
                "/transfers",
                headers={"X-Agent-ID": "refund-agent-01"},
                json={
                    "from_account": "acc_treasury",
                    "to_account": "acc_cust_101",
                    "amount": 100.0,
                },
            )
            assert transfer.status_code == 503
            assert transfer.json()["detail"]["decision"] == "DENY"
            assert transfer.json()["detail"]["reason"] == "kill_switch_unavailable"

            # Verify mock bank was never touched
            bank_tx = await bank_client.get("/transactions")
            assert bank_tx.json()["count"] == 0

    await bank_client.aclose()


async def test_fail_closed_against_closed_real_redis_port() -> None:
    """Verify real redis.asyncio client fails closed against an unreachable TCP port."""
    await _reset_mock_bank()
    bad_settings = Settings(
        mock_bank_url="http://mockbank.local",
        redis_url="redis://127.0.0.1:6399/0",
        redis_socket_timeout_seconds=0.15,
        redis_connect_timeout_seconds=0.15,
    )
    bank_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mock_bank_app),
        base_url="http://mockbank.local",
    )
    gateway_app = create_app(settings=bad_settings, http_client=bank_client)

    async with gateway_app.router.lifespan_context(gateway_app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway_app),
            base_url="http://gateway.local",
        ) as client:
            resp = await client.get("/accounts", headers={"X-Agent-ID": "refund-agent-01"})
            assert resp.status_code == 503
            assert resp.json()["detail"]["reason"] == "kill_switch_unavailable"

    await bank_client.aclose()


async def test_direct_redis_key_halt_caught_even_without_pubsub(
    fake_server: fakeredis.FakeServer,
    settings: Settings,
) -> None:
    """Even if a halt flag is written directly in Redis without Pub/Sub, gateway blocks the request."""
    await _reset_mock_bank()
    redis_client = fakeredis.aioredis.FakeRedis(server=fake_server, decode_responses=True)
    bank_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mock_bank_app),
        base_url="http://mockbank.local",
    )
    gateway_app = create_app(settings=settings, redis_client=redis_client, http_client=bank_client)

    async with gateway_app.router.lifespan_context(gateway_app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway_app),
            base_url="http://gateway.local",
        ) as client:
            ok_resp = await client.get("/accounts", headers={"X-Agent-ID": "agent-1"})
            assert ok_resp.status_code == 200

            # Simulate an external process setting the durable key directly
            await redis_client.set(settings.agent_halt_key_prefix + "agent-1", "Manual CLI revocation")

            blocked = await client.get("/accounts", headers={"X-Agent-ID": "agent-1"})
            assert blocked.status_code == 403
            assert blocked.json()["detail"]["reason"] == "agent_kill_switch"
            assert blocked.json()["detail"]["kill_reason"] == "Manual CLI revocation"

    await bank_client.aclose()
    await redis_client.aclose()


async def test_recovery_after_redis_restored(
    fake_server: fakeredis.FakeServer,
    settings: Settings,
) -> None:
    """Gateway denies with 503 while Redis is down and recovers cleanly once Redis comes back."""
    await _reset_mock_bank()

    class FlakyRedis:
        def __init__(self, backing: fakeredis.aioredis.FakeRedis) -> None:
            self.backing = backing
            self.down = True

        async def get(self, *args, **kwargs):
            if self.down:
                raise RedisConnectionError("Redis down")
            return await self.backing.get(*args, **kwargs)

        async def mget(self, *args, **kwargs):
            if self.down:
                raise RedisConnectionError("Redis down")
            return await self.backing.mget(*args, **kwargs)

        async def ping(self):
            if self.down:
                raise RedisConnectionError("Redis down")
            return await self.backing.ping()

        async def scan_iter(self, *args, **kwargs):
            if self.down:
                raise RedisConnectionError("Redis down")
                yield  # pragma: no cover
            async for item in self.backing.scan_iter(*args, **kwargs):
                yield item

        def pubsub(self, *args, **kwargs):
            if self.down:
                raise RedisConnectionError("Redis down")
            return self.backing.pubsub(*args, **kwargs)

        async def aclose(self):
            await self.backing.aclose()

    backing = fakeredis.aioredis.FakeRedis(server=fake_server, decode_responses=True)
    flaky = FlakyRedis(backing)
    bank_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mock_bank_app),
        base_url="http://mockbank.local",
    )
    gateway_app = create_app(
        settings=settings,
        redis_client=flaky,  # type: ignore[arg-type]
        http_client=bank_client,
    )

    async with gateway_app.router.lifespan_context(gateway_app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway_app),
            base_url="http://gateway.local",
        ) as client:
            denied = await client.get("/accounts", headers={"X-Agent-ID": "refund-agent-01"})
            assert denied.status_code == 503

            # Restore Redis
            flaky.down = False
            allowed = await client.get("/accounts", headers={"X-Agent-ID": "refund-agent-01"})
            assert allowed.status_code == 200

    await bank_client.aclose()
    await backing.aclose()
