"""Redis Atomic Lua Spend Cap Limiter for AgentGuard."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import time
from typing import Any, Dict, Optional
from uuid import uuid4

import redis.asyncio as aioredis
from redis.exceptions import RedisError

from gateway.app.config import Settings


_READ_WINDOW_LUA = """
local zset_key = KEYS[1]
local sum_key = KEYS[2]
local cutoff_ms = tonumber(ARGV[1])
local ttl_ms = tonumber(ARGV[2])

local function parse_member_amount(member)
    local sep = string.find(member, ":", 1, true)
    if not sep then
        return 0
    end
    return tonumber(string.sub(member, sep + 1)) or 0
end

local raw_sum = redis.call("GET", sum_key)
if not raw_sum then
    redis.call("ZREMRANGEBYSCORE", zset_key, "-inf", cutoff_ms)
    local active = redis.call("ZRANGE", zset_key, 0, -1)
    local total = 0
    for i = 1, #active do
        total = total + parse_member_amount(active[i])
    end
    return total
end

local total = tonumber(raw_sum) or 0
local expired = redis.call("ZRANGEBYSCORE", zset_key, "-inf", cutoff_ms)
if #expired > 0 then
    local expired_sum = 0
    for i = 1, #expired do
        expired_sum = expired_sum + parse_member_amount(expired[i])
    end
    redis.call("ZREMRANGEBYSCORE", zset_key, "-inf", cutoff_ms)
    total = total - expired_sum
    if total < 0 then
        total = 0
    end
    redis.call("SET", sum_key, tostring(total), "PX", ttl_ms)
end
return total
"""


class SpendLimiterError(Exception):
    """Base exception for spend limiter failures."""


class SpendLimiterUnavailableError(SpendLimiterError):
    """Raised when Redis or Lua script is unavailable (fail-closed -> 503)."""


class SpendLimitExceededError(SpendLimiterError):
    """Raised when per-tx, per-agent, or fleet-wide spend cap is exceeded (fail-closed -> 403)."""

    def __init__(
        self,
        reason: str,
        message: str,
        requested_cents: int,
        agent_spent_cents: int,
        fleet_spent_cents: int,
        limit_cents: int,
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.requested_cents = requested_cents
        self.agent_spent_cents = agent_spent_cents
        self.fleet_spent_cents = fleet_spent_cents
        self.limit_cents = limit_cents


@dataclass(frozen=True)
class SpendDecision:
    """Result of an atomic Lua spend check and reservation."""

    allowed: bool
    agent_spent_cents: int
    fleet_spent_cents: int
    agent_remaining_cents: int
    fleet_remaining_cents: int
    tx_uid: str


class SpendLimiter:
    """Enforces atomic per-tx, rolling agent, and rolling fleet spend caps in Redis."""

    def __init__(
        self,
        settings: Settings,
        redis_client: Optional[aioredis.Redis] = None,
    ) -> None:
        self.settings = settings
        self._owns_redis = redis_client is None
        self.redis: aioredis.Redis = redis_client or aioredis.from_url(
            settings.redis_url,
            decode_responses=True,
            socket_timeout=settings.redis_socket_timeout_seconds,
            socket_connect_timeout=settings.redis_connect_timeout_seconds,
        )
        self._lua_source: Optional[str] = None
        self._load_error: Optional[str] = None
        self._check_script = None
        self._read_script = None

        self._load_lua_source()

    def _load_lua_source(self) -> None:
        script_path = Path(self.settings.lua_spend_script_path)
        try:
            self._lua_source = script_path.read_text(encoding="utf-8")
            self._load_error = None
            if hasattr(self.redis, "register_script"):
                self._check_script = self.redis.register_script(self._lua_source)
                self._read_script = self.redis.register_script(_READ_WINDOW_LUA)
            else:
                self._check_script = None
                self._read_script = None
        except OSError as exc:
            self._lua_source = None
            self._load_error = f"Failed to load Lua spend script '{script_path}': {exc}"
            self._check_script = None
            self._read_script = None

    async def start(self) -> None:
        """Ensure Lua script is registered on startup."""
        if self._lua_source is None:
            self._load_lua_source()

    async def stop(self) -> None:
        """Close owned Redis client cleanly."""
        if self._owns_redis:
            try:
                await self.redis.aclose()
            except Exception:
                pass

    def _keys_for_agent(self, agent_id: str) -> tuple[str, str, str, str]:
        prefix = self.settings.spend_key_prefix
        return (
            f"{prefix}agent:{agent_id}:txs",
            f"{prefix}fleet:txs",
            f"{prefix}agent:{agent_id}:sum",
            f"{prefix}fleet:sum",
        )

    def is_script_loaded(self) -> tuple[bool, Optional[str]]:
        """Return whether the Lua spend script is loaded from disk."""
        return (self._lua_source is not None, self._load_error)

    async def check_and_spend(
        self,
        agent_id: str,
        amount_cents: int,
        max_per_tx_cents: int,
        agent_cap_cents: int,
        agent_window_seconds: int,
        fleet_cap_cents: int,
        fleet_window_seconds: int,
        now_ms: Optional[int] = None,
        tx_uid: Optional[str] = None,
    ) -> SpendDecision:
        """Atomically verify all spend caps and record spend in Redis Lua."""
        if self._lua_source is None:
            raise SpendLimiterUnavailableError(
                self._load_error or "Spend limiter Lua script not loaded (fail-closed)."
            )

        uid = tx_uid or uuid4().hex
        ts_ms = now_ms if now_ms is not None else int(time.time() * 1000)
        agent_window_ms = max(1, int(agent_window_seconds) * 1000)
        fleet_window_ms = max(1, int(fleet_window_seconds) * 1000)
        keys = self._keys_for_agent(agent_id)
        args = [
            ts_ms,
            int(amount_cents),
            int(max_per_tx_cents),
            int(agent_cap_cents),
            agent_window_ms,
            int(fleet_cap_cents),
            fleet_window_ms,
            uid,
        ]

        try:
            if self._check_script is not None:
                raw = await self._check_script(keys=list(keys), args=args)
            elif hasattr(self.redis, "eval"):
                raw = await self.redis.eval(self._lua_source, len(keys), *keys, *args)
            else:
                raise SpendLimiterUnavailableError(
                    "Redis client lacks Lua execution capability (fail-closed)."
                )
        except SpendLimiterUnavailableError:
            raise
        except (RedisError, OSError, TimeoutError) as exc:
            raise SpendLimiterUnavailableError(
                f"Redis error during atomic spend check (fail-closed): {exc}"
            ) from exc

        if not isinstance(raw, (list, tuple)) or len(raw) < 5:
            raise SpendLimiterUnavailableError(
                f"Unexpected response from spend Lua script (fail-closed): {raw!r}"
            )

        ok = int(raw[0])
        reason = raw[1].decode("utf-8") if isinstance(raw[1], bytes) else str(raw[1])
        val2 = int(raw[2])
        val3 = int(raw[3])
        val4 = int(raw[4])

        if ok == 1:
            fleet_remaining = int(raw[5]) if len(raw) > 5 else max(0, fleet_cap_cents - val3)
            return SpendDecision(
                allowed=True,
                agent_spent_cents=val2,
                fleet_spent_cents=val3,
                agent_remaining_cents=val4,
                fleet_remaining_cents=fleet_remaining,
                tx_uid=uid,
            )

        if reason == "invalid_spend_args":
            raise SpendLimiterUnavailableError(
                "Spend limiter rejected malformed arguments (fail-closed)."
            )

        if reason == "per_tx_limit_exceeded":
            msg = (
                f"Requested ${amount_cents / 100:.2f} exceeds per-transaction cap "
                f"${val4 / 100:.2f}."
            )
        elif reason == "agent_window_cap_exceeded":
            msg = (
                f"Agent '{agent_id}' rolling cap exceeded: spent ${val2 / 100:.2f} + "
                f"requested ${amount_cents / 100:.2f} > cap ${val4 / 100:.2f}."
            )
        else:
            msg = (
                f"Fleet rolling cap exceeded: fleet spent ${val3 / 100:.2f} + "
                f"requested ${amount_cents / 100:.2f} > cap ${val4 / 100:.2f}."
            )

        raise SpendLimitExceededError(
            reason=reason,
            message=msg,
            requested_cents=amount_cents,
            agent_spent_cents=val2,
            fleet_spent_cents=val3,
            limit_cents=val4,
        )

    async def get_spend_status(
        self,
        agent_id: Optional[str] = None,
        agent_window_seconds: int = 60,
        fleet_window_seconds: int = 60,
        now_ms: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Return live rolling window spend totals without mutating spend history."""
        if self._lua_source is None:
            raise SpendLimiterUnavailableError(
                self._load_error or "Spend limiter Lua script not loaded."
            )

        ts_ms = now_ms if now_ms is not None else int(time.time() * 1000)
        prefix = self.settings.spend_key_prefix
        fleet_window_ms = max(1, int(fleet_window_seconds) * 1000)

        async def _read_window(zset_k: str, sum_k: str, cutoff: int, ttl: int) -> int:
            if self._read_script is not None:
                return int(await self._read_script(keys=[zset_k, sum_k], args=[cutoff, ttl]))
            if hasattr(self.redis, "eval"):
                return int(await self.redis.eval(_READ_WINDOW_LUA, 2, zset_k, sum_k, cutoff, ttl))
            raise SpendLimiterUnavailableError("Redis client lacks Lua execution capability.")

        try:
            fleet_spent_cents = await _read_window(
                f"{prefix}fleet:txs",
                f"{prefix}fleet:sum",
                ts_ms - fleet_window_ms,
                fleet_window_ms + 5000,
            )
            result: Dict[str, Any] = {
                "fleet_spent_usd": round(fleet_spent_cents / 100, 2),
                "fleet_spent_cents": fleet_spent_cents,
                "fleet_window_seconds": fleet_window_seconds,
            }
            if agent_id:
                agent_window_ms = max(1, int(agent_window_seconds) * 1000)
                agent_spent_cents = await _read_window(
                    f"{prefix}agent:{agent_id}:txs",
                    f"{prefix}agent:{agent_id}:sum",
                    ts_ms - agent_window_ms,
                    agent_window_ms + 5000,
                )
                result["agent_id"] = agent_id
                result["agent_spent_usd"] = round(agent_spent_cents / 100, 2)
                result["agent_spent_cents"] = agent_spent_cents
                result["agent_window_seconds"] = agent_window_seconds
            return result
        except SpendLimiterUnavailableError:
            raise
        except (RedisError, OSError, TimeoutError) as exc:
            raise SpendLimiterUnavailableError(
                f"Failed to read spend status from Redis: {exc}"
            ) from exc
