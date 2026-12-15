"""Dual Kill Switch (Redis Pub/Sub + Fail-Closed Durable Key Check)."""

from __future__ import annotations

import asyncio
import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set

from redis import asyncio as aioredis
from redis.exceptions import RedisError

from gateway.app.config import Settings

logger = logging.getLogger("agentguard.kill_switch")

KillSwitchCallback = Callable[[Dict[str, Any]], Awaitable[None] | None]


class KillSwitchError(Exception):
    """Base error for kill switch failures."""


class KillSwitchUnavailableError(KillSwitchError):
    """Raised when Redis or kill switch state cannot be verified (fail-closed)."""


class KillSwitchTriggeredError(KillSwitchError):
    """Raised when a request is blocked by global or per-agent halt."""

    def __init__(self, message: str, scope: str, reason: str = "") -> None:
        super().__init__(message)
        self.scope = scope
        self.reason = reason


@dataclass(frozen=True)
class KillSwitchDecision:
    """Result of evaluating kill switch state for a request."""

    allowed: bool
    scope: Optional[str] = None
    reason: Optional[str] = None


class KillSwitchManager:
    """Manages global and per-agent kill switches with fail-closed guarantees.

    Design:
    - Redis Pub/Sub (`agentguard:killswitch`) provides sub-200ms push notifications
      to all running gateway/agent instances and keeps an in-memory mirror updated.
    - Redis keys (`agentguard:halted:global`, `agentguard:halted:agent:{id}`) serve
      as the durable source of truth checked on every request so reconnects never
      miss a halt and Redis outages fail closed immediately.
    """

    def __init__(self, settings: Settings, redis_client: Optional[aioredis.Redis] = None) -> None:
        self.settings = settings
        self._owns_redis = redis_client is None
        self._redis: Optional[aioredis.Redis] = redis_client
        self._pubsub: Optional[aioredis.client.PubSub] = None
        self._listener_task: Optional[asyncio.Task[None]] = None
        self._running = False

        # In-memory state mirror updated via Pub/Sub and Redis sync.
        # Starts as None (unknown) until verified against Redis.
        self._global_halted: Optional[bool] = None
        self._global_reason: str = ""
        self._halted_agents: Dict[str, str] = {}
        self._pubsub_connected: bool = False
        self._callbacks: List[KillSwitchCallback] = []

    def add_listener(self, callback: KillSwitchCallback) -> None:
        """Register an async or sync callback invoked on Pub/Sub kill switch events."""
        self._callbacks.append(callback)

    def _agent_key(self, agent_id: str) -> str:
        return f"{self.settings.agent_halt_key_prefix}{agent_id}"

    async def start(self) -> None:
        """Initialize Redis client, sync durable state, and start Pub/Sub listener."""
        if self._redis is None:
            self._redis = aioredis.from_url(
                self.settings.redis_url,
                decode_responses=True,
                socket_timeout=self.settings.redis_socket_timeout_seconds,
                socket_connect_timeout=self.settings.redis_connect_timeout_seconds,
            )

        self._running = True
        await self._sync_from_redis()
        self._listener_task = asyncio.create_task(
            self._pubsub_loop(),
            name="agentguard-killswitch-pubsub",
        )

    async def stop(self) -> None:
        """Stop Pub/Sub listener and close owned Redis connections."""
        self._running = False
        self._pubsub_connected = False

        if self._listener_task is not None:
            self._listener_task.cancel()
            try:
                await self._listener_task
            except asyncio.CancelledError:
                pass
            self._listener_task = None

        if self._pubsub is not None:
            try:
                await self._pubsub.unsubscribe(self.settings.kill_switch_channel)
                await self._pubsub.aclose()
            except Exception:
                pass
            self._pubsub = None

        if self._owns_redis and self._redis is not None:
            try:
                await self._redis.aclose()
            except Exception:
                pass
            self._redis = None

    async def _sync_from_redis(self) -> bool:
        """Refresh local state from durable Redis keys. Returns True on success."""
        if self._redis is None:
            self._global_halted = None
            return False

        try:
            global_val = await self._redis.get(self.settings.global_halt_key)
            self._global_halted = global_val is not None
            self._global_reason = self._extract_reason(global_val) if global_val else ""

            halted_agents: Dict[str, str] = {}
            prefix = self.settings.agent_halt_key_prefix
            async for key in self._redis.scan_iter(match=f"{prefix}*"):
                agent_id = key[len(prefix) :]
                val = await self._redis.get(key)
                if val is not None:
                    halted_agents[agent_id] = self._extract_reason(val)
            self._halted_agents = halted_agents
            return True
        except (RedisError, OSError, asyncio.TimeoutError) as exc:
            logger.warning("Failed to sync kill switch state from Redis (fail-closed): %s", exc)
            self._global_halted = None
            return False

    async def _pubsub_loop(self) -> None:
        """Maintain Redis Pub/Sub subscription with automatic reconnect."""
        while self._running:
            if self._redis is None:
                await asyncio.sleep(0.2)
                continue

            pubsub: Optional[aioredis.client.PubSub] = None
            try:
                pubsub = self._redis.pubsub(ignore_subscribe_messages=True)
                self._pubsub = pubsub
                await pubsub.subscribe(self.settings.kill_switch_channel)
                self._pubsub_connected = True
                # Re-sync durable keys right after subscribing so no event between
                # disconnect and reconnect is missed.
                await self._sync_from_redis()

                while self._running:
                    message = await pubsub.get_message(timeout=1.0)
                    if message is not None and message.get("type") == "message":
                        await self._handle_pubsub_message(message.get("data"))
                    await asyncio.sleep(0)
            except asyncio.CancelledError:
                raise
            except (RedisError, OSError, asyncio.TimeoutError) as exc:
                self._pubsub_connected = False
                self._global_halted = None
                logger.warning("Kill switch Pub/Sub disconnected (%s); reconnecting...", exc)
                await asyncio.sleep(0.25)
            except Exception as exc:
                self._pubsub_connected = False
                self._global_halted = None
                logger.exception("Unexpected error in kill switch Pub/Sub loop: %s", exc)
                await asyncio.sleep(0.25)
            finally:
                self._pubsub_connected = False
                if pubsub is not None:
                    try:
                        await pubsub.aclose()
                    except Exception:
                        pass
                    if self._pubsub is pubsub:
                        self._pubsub = None

    async def _handle_pubsub_message(self, raw_data: Any) -> None:
        """Apply incoming Pub/Sub kill switch event immediately to local state."""
        try:
            payload = json.loads(raw_data) if isinstance(raw_data, str) else dict(raw_data)
        except Exception:
            logger.warning("Ignoring malformed kill switch Pub/Sub payload: %r", raw_data)
            return

        scope = payload.get("scope")
        action = payload.get("action")
        reason = str(payload.get("reason") or "")

        if scope == "global":
            if action == "halt":
                self._global_halted = True
                self._global_reason = reason
            elif action == "resume":
                self._global_halted = False
                self._global_reason = ""
        elif scope == "agent":
            agent_id = payload.get("agent_id")
            if isinstance(agent_id, str) and agent_id:
                if action == "halt":
                    self._halted_agents[agent_id] = reason
                elif action == "resume":
                    self._halted_agents.pop(agent_id, None)

        for callback in list(self._callbacks):
            try:
                result = callback(payload)
                if asyncio.iscoroutine(result):
                    await result
            except Exception:
                logger.exception("Kill switch listener callback failed")

    @staticmethod
    def _extract_reason(raw_value: Optional[str]) -> str:
        if not raw_value:
            return ""
        try:
            parsed = json.loads(raw_value)
            if isinstance(parsed, dict):
                return str(parsed.get("reason") or "")
        except Exception:
            pass
        return str(raw_value)

    async def ensure_allowed(self, agent_id: str) -> KillSwitchDecision:
        """Verify request is permitted. Raises KillSwitchError on halt or Redis failure.

        Fail-closed guarantee:
        - If Redis client is missing or unreachable, raises KillSwitchUnavailableError.
        - If global or per-agent halt flag is active (in memory or Redis), raises
          KillSwitchTriggeredError.
        """
        if self._redis is None:
            raise KillSwitchUnavailableError("Kill switch Redis client is not initialized")

        # Fast-path deny if Pub/Sub already alerted this instance of a halt
        if self._global_halted is True:
            raise KillSwitchTriggeredError(
                "Global emergency kill switch is active",
                scope="global",
                reason=self._global_reason,
            )
        if agent_id in self._halted_agents:
            raise KillSwitchTriggeredError(
                f"Agent '{agent_id}' is halted",
                scope="agent",
                reason=self._halted_agents[agent_id],
            )

        # Authoritative fail-closed Redis check on every request
        try:
            global_val, agent_val = await self._redis.mget(
                self.settings.global_halt_key,
                self._agent_key(agent_id),
            )
        except (RedisError, OSError, asyncio.TimeoutError) as exc:
            self._global_halted = None
            raise KillSwitchUnavailableError(
                f"Redis unreachable during fail-closed kill switch check: {exc}"
            ) from exc

        if global_val is not None:
            reason = self._extract_reason(global_val)
            self._global_halted = True
            self._global_reason = reason
            raise KillSwitchTriggeredError(
                "Global emergency kill switch is active",
                scope="global",
                reason=reason,
            )

        if agent_val is not None:
            reason = self._extract_reason(agent_val)
            self._halted_agents[agent_id] = reason
            raise KillSwitchTriggeredError(
                f"Agent '{agent_id}' is halted",
                scope="agent",
                reason=reason,
            )

        self._global_halted = False
        return KillSwitchDecision(allowed=True)

    async def halt_global(
        self,
        reason: str = "Emergency stop triggered",
        actor: str = "operator",
    ) -> Dict[str, Any]:
        """Activate global kill switch in Redis and broadcast via Pub/Sub."""
        event = {
            "scope": "global",
            "action": "halt",
            "reason": reason,
            "actor": actor,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        await self._set_and_publish(self.settings.global_halt_key, event)
        self._global_halted = True
        self._global_reason = reason
        return event

    async def resume_global(self, actor: str = "operator") -> Dict[str, Any]:
        """Clear global kill switch in Redis and broadcast resume via Pub/Sub."""
        event = {
            "scope": "global",
            "action": "resume",
            "reason": "",
            "actor": actor,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        await self._delete_and_publish(self.settings.global_halt_key, event)
        self._global_halted = False
        self._global_reason = ""
        return event

    async def halt_agent(
        self,
        agent_id: str,
        reason: str = "Agent revoked",
        actor: str = "operator",
    ) -> Dict[str, Any]:
        """Halt a specific agent in Redis and broadcast via Pub/Sub."""
        event = {
            "scope": "agent",
            "agent_id": agent_id,
            "action": "halt",
            "reason": reason,
            "actor": actor,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        await self._set_and_publish(self._agent_key(agent_id), event)
        self._halted_agents[agent_id] = reason
        return event

    async def resume_agent(self, agent_id: str, actor: str = "operator") -> Dict[str, Any]:
        """Resume a specific agent in Redis and broadcast via Pub/Sub."""
        event = {
            "scope": "agent",
            "agent_id": agent_id,
            "action": "resume",
            "reason": "",
            "actor": actor,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        await self._delete_and_publish(self._agent_key(agent_id), event)
        self._halted_agents.pop(agent_id, None)
        return event

    async def _set_and_publish(self, key: str, event: Dict[str, Any]) -> None:
        if self._redis is None:
            raise KillSwitchUnavailableError("Redis client is not initialized")
        payload = json.dumps(event)
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.set(key, payload)
                pipe.publish(self.settings.kill_switch_channel, payload)
                await pipe.execute()
        except (RedisError, OSError, asyncio.TimeoutError) as exc:
            raise KillSwitchUnavailableError(f"Failed to activate kill switch in Redis: {exc}") from exc

    async def _delete_and_publish(self, key: str, event: Dict[str, Any]) -> None:
        if self._redis is None:
            raise KillSwitchUnavailableError("Redis client is not initialized")
        payload = json.dumps(event)
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.delete(key)
                pipe.publish(self.settings.kill_switch_channel, payload)
                await pipe.execute()
        except (RedisError, OSError, asyncio.TimeoutError) as exc:
            raise KillSwitchUnavailableError(f"Failed to update kill switch in Redis: {exc}") from exc

    async def get_status(self) -> Dict[str, Any]:
        """Return live kill switch state from Redis (or raise if Redis unreachable)."""
        if self._redis is None:
            raise KillSwitchUnavailableError("Redis client is not initialized")
        try:
            await self._redis.ping()
            synced = await self._sync_from_redis()
            if not synced:
                raise KillSwitchUnavailableError("Failed to read kill switch keys from Redis")
        except (RedisError, OSError, asyncio.TimeoutError) as exc:
            self._global_halted = None
            raise KillSwitchUnavailableError(f"Redis unreachable: {exc}") from exc

        return {
            "redis_connected": True,
            "pubsub_connected": self._pubsub_connected,
            "global_halted": bool(self._global_halted),
            "global_reason": self._global_reason,
            "halted_agents": [
                {"agent_id": agent_id, "reason": reason}
                for agent_id, reason in sorted(self._halted_agents.items())
            ],
        }
