"""Phase 2 tests: RBAC/ABAC Policy Engine + Redis Atomic Lua Spend Caps + 60-Agent Concurrency."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import AsyncGenerator
from uuid import uuid4

import fakeredis
import fakeredis.aioredis as fake_aioredis
import httpx
import pytest
from redis import asyncio as aioredis
from redis.exceptions import ConnectionError as RedisConnectionError

from gateway.app.config import DEFAULT_LUA_SPEND_SCRIPT, DEFAULT_POLICY_FILE, Settings
from gateway.app.main import create_app
from gateway.app.policy_engine import AgentPolicy, PolicyEngine, PolicySet, RolePolicy
from gateway.app.spend_limiter import SpendLimitExceededError, SpendLimiter
from mock_bank.app import app as mock_bank_app


async def _reset_mock_bank() -> None:
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mock_bank_app),
        base_url="http://mockbank.local",
    ) as client:
        resp = await client.post("/reset")
        assert resp.status_code == 200


@pytest.fixture
def settings() -> Settings:
    return Settings(
        mock_bank_url="http://mockbank.local",
        redis_url="redis://localhost:6379/0",
        redis_socket_timeout_seconds=0.3,
        redis_connect_timeout_seconds=0.3,
        policy_file_path=DEFAULT_POLICY_FILE,
        lua_spend_script_path=DEFAULT_LUA_SPEND_SCRIPT,
    )


@pytest.fixture
def fake_server() -> fakeredis.FakeServer:
    return fakeredis.FakeServer()


@pytest.fixture
async def gateway_client(
    fake_server: fakeredis.FakeServer,
    settings: Settings,
) -> AsyncGenerator[httpx.AsyncClient, None]:
    await _reset_mock_bank()
    redis_client = fake_aioredis.FakeRedis(server=fake_server, decode_responses=True)
    bank_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mock_bank_app),
        base_url="http://mockbank.local",
    )
    gateway_app = create_app(
        settings=settings,
        redis_client=redis_client,
        http_client=bank_client,
    )
    async with gateway_app.router.lifespan_context(gateway_app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway_app),
            base_url="http://gateway.local",
        ) as client:
            yield client
    await bank_client.aclose()


async def test_unknown_and_disabled_agents_fail_closed(gateway_client: httpx.AsyncClient) -> None:
    unknown = await gateway_client.get("/accounts", headers={"X-Agent-ID": "unregistered-bot"})
    assert unknown.status_code == 403
    assert unknown.json()["detail"]["decision"] == "DENY"
    assert unknown.json()["detail"]["reason"] == "unknown_agent"

    # Register and disable an agent
    put_resp = await gateway_client.put(
        "/admin/policies/agents/temp-agent",
        json={"agent_id": "temp-agent", "role": "read_only", "enabled": False},
    )
    assert put_resp.status_code == 200

    disabled = await gateway_client.get("/accounts", headers={"X-Agent-ID": "temp-agent"})
    assert disabled.status_code == 403
    assert disabled.json()["detail"]["reason"] == "agent_disabled"


async def test_rbac_blocks_disallowed_actions_and_bank_prefix_bypass(
    gateway_client: httpx.AsyncClient,
) -> None:
    # read_only agent can inspect accounts & transactions, cannot refund
    ok = await gateway_client.get("/accounts", headers={"X-Agent-ID": "agent-1"})
    assert ok.status_code == 200
    assert ok.headers["X-AgentGuard-Role"] == "read_only"

    denied_refund = await gateway_client.post(
        "/refunds",
        headers={"X-Agent-ID": "agent-1"},
        json={"customer_account": "acc_cust_101", "order_id": "ORD-1", "amount": 10.0},
    )
    assert denied_refund.status_code == 403
    assert denied_refund.json()["detail"]["reason"] == "action_not_allowed"

    # refund_operator cannot call /transfers OR /bank/transfers (canonical path parity)
    for path in ("/transfers", "/bank/transfers"):
        denied_tx = await gateway_client.post(
            path,
            headers={"X-Agent-ID": "refund-agent-01"},
            json={"from_account": "acc_treasury", "to_account": "acc_cust_101", "amount": 50.0},
        )
        assert denied_tx.status_code == 403
        assert denied_tx.json()["detail"]["reason"] == "action_not_allowed"

    # Verify Mock Bank stayed untouched
    bank_tx = await gateway_client.get("/transactions", headers={"X-Agent-ID": "agent-1"})
    assert bank_tx.json()["count"] == 0


async def test_abac_blocked_accounts_invalid_payloads_and_per_tx_cap(
    gateway_client: httpx.AsyncClient,
) -> None:
    # 1. Blocked external account denied for treasury_operator
    blocked_ext = await gateway_client.post(
        "/transfers",
        headers={"X-Agent-ID": "treasury-agent-01"},
        json={
            "from_account": "acc_treasury",
            "to_account": "acc_external_999",
            "amount": 100.0,
        },
    )
    assert blocked_ext.status_code == 403
    assert blocked_ext.json()["detail"]["reason"] == "blocked_account"
    assert blocked_ext.json()["detail"]["blocked_account"] == "acc_external_999"

    # 2. Disallowed destination account for refund_operator
    bad_dest = await gateway_client.post(
        "/refunds",
        headers={"X-Agent-ID": "refund-agent-01"},
        json={
            "customer_account": "acc_merchant",
            "order_id": "ORD-2",
            "amount": 25.0,
        },
    )
    assert bad_dest.status_code == 403
    assert bad_dest.json()["detail"]["reason"] == "destination_account_not_allowed"

    # 3. Malformed / zero-amount payloads fail closed before hitting Mock Bank
    bad_amt = await gateway_client.post(
        "/refunds",
        headers={"X-Agent-ID": "refund-agent-01"},
        json={"customer_account": "acc_cust_101", "order_id": "ORD-3", "amount": -5},
    )
    assert bad_amt.status_code == 403
    assert bad_amt.json()["detail"]["reason"] == "invalid_amount"

    bad_json = await gateway_client.post(
        "/refunds",
        headers={"X-Agent-ID": "refund-agent-01", "Content-Type": "application/json"},
        content=b"{broken-json",
    )
    assert bad_json.status_code == 403
    assert bad_json.json()["detail"]["reason"] == "invalid_request_payload"

    # 4. Per-tx cap ($500 max for refund_operator)
    over_per_tx = await gateway_client.post(
        "/refunds",
        headers={"X-Agent-ID": "refund-agent-01"},
        json={"customer_account": "acc_cust_101", "order_id": "ORD-4", "amount": 500.01},
    )
    assert over_per_tx.status_code == 403
    assert over_per_tx.json()["detail"]["reason"] == "per_tx_limit_exceeded"


async def test_policy_engine_and_spend_limiter_fail_closed_on_missing_files_or_redis_error(
    fake_server: fakeredis.FakeServer,
    tmp_path: Path,
) -> None:
    await _reset_mock_bank()
    bad_settings = Settings(
        mock_bank_url="http://mockbank.local",
        policy_file_path=str(tmp_path / "does_not_exist.json"),
        lua_spend_script_path=DEFAULT_LUA_SPEND_SCRIPT,
    )
    redis_client = fake_aioredis.FakeRedis(server=fake_server, decode_responses=True)
    bank_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mock_bank_app),
        base_url="http://mockbank.local",
    )
    app_bad_policy = create_app(
        settings=bad_settings,
        redis_client=redis_client,
        http_client=bank_client,
    )
    async with app_bad_policy.router.lifespan_context(app_bad_policy):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_bad_policy),
            base_url="http://gateway.local",
        ) as client:
            ready = await client.get("/ready")
            assert ready.status_code == 503
            resp = await client.get("/accounts", headers={"X-Agent-ID": "refund-agent-01"})
            assert resp.status_code == 503
            assert resp.json()["detail"]["reason"] == "policy_engine_unavailable"

    # Now test spend limiter failing closed if Lua script fails on Redis
    class FailingEvalRedis(fake_aioredis.FakeRedis):
        async def eval(self, *args, **kwargs):
            raise RedisConnectionError("Redis eval failed")

        async def evalsha(self, *args, **kwargs):
            raise RedisConnectionError("Redis evalsha failed")

    failing_redis = FailingEvalRedis(server=fake_server, decode_responses=True)
    good_settings = Settings(
        mock_bank_url="http://mockbank.local",
        policy_file_path=DEFAULT_POLICY_FILE,
        lua_spend_script_path=DEFAULT_LUA_SPEND_SCRIPT,
    )
    app_bad_lua = create_app(
        settings=good_settings,
        redis_client=failing_redis,
        http_client=bank_client,
    )
    async with app_bad_lua.router.lifespan_context(app_bad_lua):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app_bad_lua),
            base_url="http://gateway.local",
        ) as client:
            refund_resp = await client.post(
                "/refunds",
                headers={"X-Agent-ID": "refund-agent-01"},
                json={"customer_account": "acc_cust_101", "order_id": "ORD-99", "amount": 50.0},
            )
            assert refund_resp.status_code == 503
            assert refund_resp.json()["detail"]["reason"] == "spend_limiter_unavailable"

    bank_tx = await bank_client.get("/transactions")
    assert bank_tx.json()["count"] == 0
    await bank_client.aclose()


async def test_lua_rolling_window_pruning_and_fleet_cap_isolation(
    fake_server: fakeredis.FakeServer,
    settings: Settings,
) -> None:
    redis_client = fake_aioredis.FakeRedis(server=fake_server, decode_responses=True)
    limiter = SpendLimiter(settings, redis_client=redis_client)
    await limiter.start()

    # Agent A spends $400 at t=1000ms (agent cap=$600, window=60s, fleet cap=$700)
    d1 = await limiter.check_and_spend(
        agent_id="agent-a",
        amount_cents=40000,
        max_per_tx_cents=50000,
        agent_cap_cents=60000,
        agent_window_seconds=60,
        fleet_cap_cents=70000,
        fleet_window_seconds=60,
        now_ms=1000,
    )
    assert d1.agent_spent_cents == 40000
    assert d1.fleet_spent_cents == 40000

    # Agent A cannot spend another $250 (would reach $650 > $600 agent cap)
    with pytest.raises(SpendLimitExceededError) as exc_agent:
        await limiter.check_and_spend(
            agent_id="agent-a",
            amount_cents=25000,
            max_per_tx_cents=50000,
            agent_cap_cents=60000,
            agent_window_seconds=60,
            fleet_cap_cents=70000,
            fleet_window_seconds=60,
            now_ms=2000,
        )
    assert exc_agent.value.reason == "agent_window_cap_exceeded"

    # Agent B spends $200 (fleet spent becomes $600), then tries another $150 -> fleet cap $700 exceeded!
    d2 = await limiter.check_and_spend(
        agent_id="agent-b",
        amount_cents=20000,
        max_per_tx_cents=50000,
        agent_cap_cents=60000,
        agent_window_seconds=60,
        fleet_cap_cents=70000,
        fleet_window_seconds=60,
        now_ms=3000,
    )
    assert d2.fleet_spent_cents == 60000

    with pytest.raises(SpendLimitExceededError) as exc_fleet:
        await limiter.check_and_spend(
            agent_id="agent-b",
            amount_cents=15000,
            max_per_tx_cents=50000,
            agent_cap_cents=60000,
            agent_window_seconds=60,
            fleet_cap_cents=70000,
            fleet_window_seconds=60,
            now_ms=4000,
        )
    assert exc_fleet.value.reason == "fleet_window_cap_exceeded"

    # Advance past 60s window (t=64000ms): all prior txs (1000, 3000) have expired
    d3 = await limiter.check_and_spend(
        agent_id="agent-a",
        amount_cents=50000,
        max_per_tx_cents=50000,
        agent_cap_cents=60000,
        agent_window_seconds=60,
        fleet_cap_cents=70000,
        fleet_window_seconds=60,
        now_ms=64000,
    )
    assert d3.agent_spent_cents == 50000
    assert d3.fleet_spent_cents == 50000
    await redis_client.aclose()


async def test_concurrency_60_agents_zero_overspend_fakeredis(
    fake_server: fakeredis.FakeServer,
    settings: Settings,
) -> None:
    """60 concurrent agents racing on a $1,500 fleet cap MUST yield exact $1,500 spent (0 overspend)."""
    await _run_60_agent_concurrency_race(
        redis_client=fake_aioredis.FakeRedis(server=fake_server, decode_responses=True),
        settings=settings,
    )


async def test_concurrency_60_agents_zero_overspend_live_redis() -> None:
    """Verify 60 concurrent agents zero-overspend against live Redis 7 (when reachable)."""
    prefix = f"agentguard:test_phase2:{uuid4().hex[:8]}:"
    live_settings = Settings(
        mock_bank_url="http://mockbank.local",
        redis_url="redis://localhost:6379/0",
        redis_socket_timeout_seconds=1.0,
        redis_connect_timeout_seconds=1.0,
        policy_file_path=DEFAULT_POLICY_FILE,
        lua_spend_script_path=DEFAULT_LUA_SPEND_SCRIPT,
        spend_key_prefix=prefix,
        global_halt_key=f"{prefix}halted:global",
        agent_halt_key_prefix=f"{prefix}halted:agent:",
        kill_switch_channel=f"{prefix}killswitch",
    )
    redis_client = aioredis.from_url(live_settings.redis_url, decode_responses=True)
    try:
        await redis_client.ping()
    except Exception as exc:
        await redis_client.aclose()
        pytest.skip(f"Live Redis not reachable for concurrency test: {exc}")

    try:
        await _run_60_agent_concurrency_race(redis_client=redis_client, settings=live_settings)
    finally:
        keys = [k async for k in redis_client.scan_iter(match=f"{prefix}*")]
        if keys:
            await redis_client.delete(*keys)
        await redis_client.aclose()


async def _run_60_agent_concurrency_race(
    redis_client: aioredis.Redis,
    settings: Settings,
) -> None:
    await _reset_mock_bank()

    # Build a policy catalog with 60 agents, each allowed $100/tx and $200 rolling,
    # sharing a strict $1,500.00 fleet-wide cap.
    agents = {
        f"worker-{i:02d}": AgentPolicy(agent_id=f"worker-{i:02d}", role="fleet_worker")
        for i in range(60)
    }
    policy_set = PolicySet(
        version="2.0-race-test",
        fleet_rolling_cap_usd=1500.0,
        fleet_rolling_window_seconds=60,
        global_blocked_accounts=["acc_external_999"],
        roles={
            "fleet_worker": RolePolicy(
                name="fleet_worker",
                allowed_actions=["accounts:read", "transactions:read", "transfers:create"],
                max_per_tx_usd=200.0,
                rolling_window_cap_usd=500.0,
                rolling_window_seconds=60,
                blocked_accounts=["acc_external_999"],
            )
        },
        agents=agents,
    )
    policy_engine = PolicyEngine(settings=settings, policy_set=policy_set)
    bank_client = httpx.AsyncClient(
        transport=httpx.ASGITransport(app=mock_bank_app),
        base_url="http://mockbank.local",
    )
    gateway_app = create_app(
        settings=settings,
        redis_client=redis_client,
        http_client=bank_client,
        policy_engine=policy_engine,
    )

    async with gateway_app.router.lifespan_context(gateway_app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=gateway_app),
            base_url="http://gateway.local",
        ) as client:
            async def attempt_transfer(idx: int) -> httpx.Response:
                return await client.post(
                    "/transfers",
                    headers={"X-Agent-ID": f"worker-{idx:02d}"},
                    json={
                        "from_account": "acc_treasury",
                        "to_account": "acc_cust_101",
                        "amount": 100.0,
                        "reference": f"race-{idx:02d}",
                    },
                )

            responses = await asyncio.gather(*(attempt_transfer(i) for i in range(60)))

            allowed = [r for r in responses if r.status_code == 200]
            denied = [r for r in responses if r.status_code == 403]

            assert len(allowed) == 15, f"Expected exact 15 approvals ($1,500), got {len(allowed)}"
            assert len(denied) == 45
            assert all(r.json()["detail"]["reason"] == "fleet_window_cap_exceeded" for r in denied)

            # Verify Mock Bank ledger reflects EXACTLY 15 transfers totaling $1,500.00
            tx_resp = await bank_client.get("/transactions")
            tx_data = tx_resp.json()
            assert tx_data["count"] == 15
            total_transferred = round(sum(t["amount"] for t in tx_data["transactions"]), 2)
            assert total_transferred == 1500.0

            # Verify admin spend status reports exact $1,500.00
            spend_status = await client.get("/admin/spend/status")
            assert spend_status.status_code == 200
            assert spend_status.json()["fleet_spent_usd"] == 1500.0
            assert spend_status.json()["fleet_spent_cents"] == 150000

            # Same-agent race: single agent (worker-00, rolling cap $500) fires 20 x $100
            # under raised fleet cap -> only 5 can pass (worker-00 already spent 0 or 100!)
            await client.put(
                "/admin/policies",
                json={
                    **policy_set.model_dump(),
                    "fleet_rolling_cap_usd": 50000.0,
                },
            )
            single_agent_id = "worker-99"
            await client.put(
                f"/admin/policies/agents/{single_agent_id}",
                json={"agent_id": single_agent_id, "role": "fleet_worker", "enabled": True},
            )
            single_responses = await asyncio.gather(
                *(
                    client.post(
                        "/transfers",
                        headers={"X-Agent-ID": single_agent_id},
                        json={
                            "from_account": "acc_treasury",
                            "to_account": "acc_cust_101",
                            "amount": 100.0,
                            "reference": f"single-race-{j}",
                        },
                    )
                    for j in range(20)
                )
            )
            single_allowed = [r for r in single_responses if r.status_code == 200]
            single_denied = [r for r in single_responses if r.status_code == 403]
            assert len(single_allowed) == 5
            assert len(single_denied) == 15
            assert all(r.json()["detail"]["reason"] == "agent_window_cap_exceeded" for r in single_denied)

    await bank_client.aclose()
