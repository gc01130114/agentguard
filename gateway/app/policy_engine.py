"""Fail-closed RBAC + ABAC Policy Engine for AgentGuard."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import json
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from pydantic import BaseModel, Field, ValidationError

from gateway.app.config import Settings


SPEND_ACTIONS: Set[str] = {"transfers:create", "refunds:create"}


class PolicyEngineError(Exception):
    """Base exception raised by the policy engine."""


class PolicyEngineUnavailableError(PolicyEngineError):
    """Raised when policy definitions are unloaded, missing, or corrupt (fail-closed -> 503)."""


class PolicyDeniedError(PolicyEngineError):
    """Raised when an agent request violates RBAC or ABAC rules (fail-closed -> 403)."""

    def __init__(
        self,
        reason: str,
        message: str,
        action: str = "",
        role: str = "",
        details: Optional[Dict[str, Any]] = None,
    ) -> None:
        super().__init__(message)
        self.reason = reason
        self.message = message
        self.action = action
        self.role = role
        self.details = details or {}


class RolePolicy(BaseModel):
    """RBAC + ABAC bounds assigned to a logical agent role."""

    name: str
    description: str = ""
    allowed_actions: List[str] = Field(default_factory=list)
    max_per_tx_usd: float = Field(default=0.0, ge=0.0)
    rolling_window_cap_usd: float = Field(default=0.0, ge=0.0)
    rolling_window_seconds: int = Field(default=60, ge=1)
    blocked_accounts: List[str] = Field(default_factory=list)
    allowed_source_accounts: Optional[List[str]] = None
    allowed_dest_accounts: Optional[List[str]] = None


class AgentPolicy(BaseModel):
    """Agent-to-role binding with optional per-agent ABAC overrides."""

    agent_id: str
    role: str
    enabled: bool = True
    max_per_tx_usd: Optional[float] = Field(default=None, ge=0.0)
    rolling_window_cap_usd: Optional[float] = Field(default=None, ge=0.0)
    rolling_window_seconds: Optional[int] = Field(default=None, ge=1)
    blocked_accounts: List[str] = Field(default_factory=list)
    extra_allowed_actions: List[str] = Field(default_factory=list)
    denied_actions: List[str] = Field(default_factory=list)
    allowed_source_accounts: Optional[List[str]] = None
    allowed_dest_accounts: Optional[List[str]] = None


class PolicySet(BaseModel):
    """Complete validated RBAC/ABAC policy catalog."""

    version: str = "1.0"
    fleet_rolling_cap_usd: float = Field(default=10000.0, ge=0.0)
    fleet_rolling_window_seconds: int = Field(default=60, ge=1)
    global_blocked_accounts: List[str] = Field(default_factory=list)
    roles: Dict[str, RolePolicy] = Field(default_factory=dict)
    agents: Dict[str, AgentPolicy] = Field(default_factory=dict)


@dataclass(frozen=True)
class PolicyDecision:
    """Resolved authorization decision and effective spend limits."""

    allowed: bool
    agent_id: str
    role: str
    action: str
    canonical_path: str
    requires_spend_check: bool
    amount_cents: int
    max_per_tx_cents: int
    agent_window_cap_cents: int
    agent_window_seconds: int
    fleet_window_cap_cents: int
    fleet_window_seconds: int
    source_account: Optional[str] = None
    dest_account: Optional[str] = None


def usd_to_cents(value: Any) -> int:
    """Convert a numeric USD amount to exact integer cents."""
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal, str)):
        raise ValueError("Amount must be numeric")
    try:
        dec = Decimal(str(value))
    except (InvalidOperation, ValueError) as exc:
        raise ValueError("Invalid numeric amount") from exc
    if not dec.is_finite():
        raise ValueError("Amount must be finite")
    cents = int((dec * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return cents


def normalize_gateway_path(path: str) -> str:
    """Canonicalize direct and /bank-prefixed paths so policies apply identically."""
    clean = path.strip() or "/"
    if clean != "/" and clean.endswith("/"):
        clean = clean.rstrip("/")
    if clean == "/bank":
        return "/"
    if clean.startswith("/bank/"):
        clean = clean[len("/bank") :]
    return clean


def resolve_action(method: str, path: str) -> tuple[str, str]:
    """Map HTTP method and gateway path to a canonical RBAC action string."""
    upper_method = method.upper()
    canonical = normalize_gateway_path(path)
    parts = [p for p in canonical.split("/") if p]

    if upper_method == "GET":
        if parts == ["accounts"] or (len(parts) == 2 and parts[0] == "accounts"):
            return "accounts:read", canonical
        if parts == ["transactions"]:
            return "transactions:read", canonical

    if upper_method == "POST":
        if parts == ["transfers"]:
            return "transfers:create", canonical
        if parts == ["refunds"]:
            return "refunds:create", canonical
        if parts == ["reset"]:
            return "bank:reset", canonical

    return f"unknown:{upper_method}:{canonical}", canonical


class PolicyEngine:
    """Evaluates RBAC and ABAC rules strictly fail-closed."""

    def __init__(
        self,
        settings: Optional[Settings] = None,
        policy_set: Optional[PolicySet] = None,
    ) -> None:
        self.settings = settings or Settings()
        self._lock = asyncio.Lock()
        self._policy_set: Optional[PolicySet] = policy_set
        self._load_error: Optional[str] = None

        if self._policy_set is None:
            self._load_from_disk_sync()

    def _load_from_disk_sync(self) -> None:
        """Load and validate PolicySet JSON from disk; store load error if unavailable."""
        path = Path(self.settings.policy_file_path)
        try:
            raw = path.read_text(encoding="utf-8")
            parsed = json.loads(raw)
            self._policy_set = PolicySet.model_validate(parsed)
            self._load_error = None
        except (OSError, json.JSONDecodeError, ValidationError) as exc:
            self._policy_set = None
            self._load_error = f"Failed to load policy file '{path}': {exc}"

    async def start(self) -> None:
        """Ensure policies are loaded when gateway starts (do not crash boot so /health works)."""
        async with self._lock:
            if self._policy_set is None and self._load_error is None:
                self._load_from_disk_sync()

    async def reload(self) -> PolicySet:
        """Reload and validate policies from disk under lock."""
        async with self._lock:
            self._load_from_disk_sync()
            if self._policy_set is None:
                raise PolicyEngineUnavailableError(
                    self._load_error or "Policy engine unavailable after reload."
                )
            return self._policy_set

    async def replace_policy_set(self, new_policy_set: PolicySet) -> PolicySet:
        """Atomically replace active PolicySet in memory."""
        async with self._lock:
            self._policy_set = new_policy_set
            self._load_error = None
            return self._policy_set

    async def upsert_role_policy(self, role: RolePolicy) -> RolePolicy:
        """Create or update a role policy in memory."""
        policy_set = self._require_policy_set()
        async with self._lock:
            updated_roles = dict(policy_set.roles)
            updated_roles[role.name] = role
            self._policy_set = policy_set.model_copy(update={"roles": updated_roles})
            return role

    async def upsert_agent_policy(self, agent: AgentPolicy) -> AgentPolicy:
        """Create or update an agent policy binding in memory."""
        policy_set = self._require_policy_set()
        if agent.role not in policy_set.roles:
            raise PolicyEngineError(f"Unknown role '{agent.role}'")
        async with self._lock:
            updated_agents = dict(policy_set.agents)
            updated_agents[agent.agent_id] = agent
            self._policy_set = policy_set.model_copy(update={"agents": updated_agents})
            return agent

    def _require_policy_set(self) -> PolicySet:
        policy_set = self._policy_set
        if policy_set is None:
            raise PolicyEngineUnavailableError(
                self._load_error or "Policy engine has no active policy catalog."
            )
        return policy_set

    def is_ready(self) -> tuple[bool, Optional[str]]:
        """Return whether the policy engine holds a valid policy set."""
        return (self._policy_set is not None, self._load_error)

    def get_policy_summary(self) -> Dict[str, Any]:
        """Return active policy configuration for inspection/admin UI."""
        policy_set = self._require_policy_set()
        return policy_set.model_dump()

    def _extract_spend_params(
        self,
        action: str,
        role_name: str,
        body_bytes: bytes,
    ) -> tuple[int, Optional[str], Optional[str], List[str]]:
        """Parse and validate ABAC financial payload fields strictly fail-closed."""
        if not body_bytes:
            raise PolicyDeniedError(
                reason="invalid_request_payload",
                message=f"Action '{action}' requires a JSON payload.",
                action=action,
                role=role_name,
            )

        try:
            payload = json.loads(body_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise PolicyDeniedError(
                reason="invalid_request_payload",
                message=f"Invalid JSON payload for '{action}': {exc}",
                action=action,
                role=role_name,
            ) from exc

        if not isinstance(payload, dict):
            raise PolicyDeniedError(
                reason="invalid_request_payload",
                message="Request payload must be a JSON object.",
                action=action,
                role=role_name,
            )

        raw_amount = payload.get("amount")
        try:
            amount_cents = usd_to_cents(raw_amount)
        except ValueError as exc:
            raise PolicyDeniedError(
                reason="invalid_amount",
                message=f"Invalid transaction amount: {exc}",
                action=action,
                role=role_name,
            ) from exc

        if amount_cents <= 0:
            raise PolicyDeniedError(
                reason="invalid_amount",
                message="Transaction amount must be greater than $0.00.",
                action=action,
                role=role_name,
            )

        if action == "transfers:create":
            from_acc = payload.get("from_account")
            to_acc = payload.get("to_account")
            if not isinstance(from_acc, str) or not from_acc.strip() or not isinstance(to_acc, str) or not to_acc.strip():
                raise PolicyDeniedError(
                    reason="missing_account_parameter",
                    message="Transfer payload requires non-empty 'from_account' and 'to_account'.",
                    action=action,
                    role=role_name,
                )
            src = from_acc.strip()
            dst = to_acc.strip()
            return amount_cents, src, dst, [src, dst]

        if action == "refunds:create":
            cust_acc = payload.get("customer_account")
            if not isinstance(cust_acc, str) or not cust_acc.strip():
                raise PolicyDeniedError(
                    reason="missing_account_parameter",
                    message="Refund payload requires non-empty 'customer_account'.",
                    action=action,
                    role=role_name,
                )
            src = "acc_merchant"
            dst = cust_acc.strip()
            return amount_cents, src, dst, [src, dst]

        raise PolicyDeniedError(
            reason="unsupported_spend_action",
            message=f"Unsupported spend action '{action}'.",
            action=action,
            role=role_name,
        )

    async def evaluate(
        self,
        agent_id: str,
        method: str,
        path: str,
        body_bytes: bytes = b"",
    ) -> PolicyDecision:
        """Evaluate RBAC + ABAC constraints for an incoming agent request."""
        policy_set = self._require_policy_set()
        action, canonical_path = resolve_action(method, path)

        agent_policy = policy_set.agents.get(agent_id)
        if agent_policy is None:
            raise PolicyDeniedError(
                reason="unknown_agent",
                message=f"Agent '{agent_id}' is not registered in policy catalog (fail-closed).",
                action=action,
            )

        if not agent_policy.enabled:
            raise PolicyDeniedError(
                reason="agent_disabled",
                message=f"Agent '{agent_id}' is disabled by policy.",
                action=action,
                role=agent_policy.role,
            )

        role_policy = policy_set.roles.get(agent_policy.role)
        if role_policy is None:
            raise PolicyDeniedError(
                reason="unknown_role",
                message=f"Role '{agent_policy.role}' for agent '{agent_id}' is undefined (fail-closed).",
                action=action,
                role=agent_policy.role,
            )

        # 1. RBAC action check
        allowed_actions = set(role_policy.allowed_actions) | set(agent_policy.extra_allowed_actions)
        denied_actions = set(agent_policy.denied_actions)
        if action in denied_actions or ("*" not in allowed_actions and action not in allowed_actions):
            raise PolicyDeniedError(
                reason="action_not_allowed",
                message=f"Agent '{agent_id}' (role '{role_policy.name}') is not permitted to perform '{action}'.",
                action=action,
                role=role_policy.name,
            )

        # Effective limits
        max_per_tx_usd = (
            agent_policy.max_per_tx_usd
            if agent_policy.max_per_tx_usd is not None
            else role_policy.max_per_tx_usd
        )
        agent_window_cap_usd = (
            agent_policy.rolling_window_cap_usd
            if agent_policy.rolling_window_cap_usd is not None
            else role_policy.rolling_window_cap_usd
        )
        agent_window_seconds = (
            agent_policy.rolling_window_seconds
            if agent_policy.rolling_window_seconds is not None
            else role_policy.rolling_window_seconds
        )

        max_per_tx_cents = usd_to_cents(max_per_tx_usd)
        agent_window_cap_cents = usd_to_cents(agent_window_cap_usd)
        fleet_window_cap_cents = usd_to_cents(policy_set.fleet_rolling_cap_usd)

        # Read-only actions do not hit Redis Lua spend caps
        if action not in SPEND_ACTIONS:
            return PolicyDecision(
                allowed=True,
                agent_id=agent_id,
                role=role_policy.name,
                action=action,
                canonical_path=canonical_path,
                requires_spend_check=False,
                amount_cents=0,
                max_per_tx_cents=max_per_tx_cents,
                agent_window_cap_cents=agent_window_cap_cents,
                agent_window_seconds=agent_window_seconds,
                fleet_window_cap_cents=fleet_window_cap_cents,
                fleet_window_seconds=policy_set.fleet_rolling_window_seconds,
            )

        # 2. ABAC payload & account parameter checks
        amount_cents, src_acc, dst_acc, touched_accounts = self._extract_spend_params(
            action=action,
            role_name=role_policy.name,
            body_bytes=body_bytes,
        )

        blocked_accounts = (
            set(policy_set.global_blocked_accounts)
            | set(role_policy.blocked_accounts)
            | set(agent_policy.blocked_accounts)
        )
        for acc in touched_accounts:
            if acc in blocked_accounts:
                raise PolicyDeniedError(
                    reason="blocked_account",
                    message=f"Account '{acc}' is blocked by policy for agent '{agent_id}'.",
                    action=action,
                    role=role_policy.name,
                    details={"blocked_account": acc},
                )

        allowed_sources = (
            agent_policy.allowed_source_accounts
            if agent_policy.allowed_source_accounts is not None
            else role_policy.allowed_source_accounts
        )
        if allowed_sources is not None and src_acc not in allowed_sources:
            raise PolicyDeniedError(
                reason="source_account_not_allowed",
                message=f"Source account '{src_acc}' is not in allowed source accounts for '{agent_id}'.",
                action=action,
                role=role_policy.name,
                details={"source_account": src_acc},
            )

        allowed_dests = (
            agent_policy.allowed_dest_accounts
            if agent_policy.allowed_dest_accounts is not None
            else role_policy.allowed_dest_accounts
        )
        if allowed_dests is not None and dst_acc not in allowed_dests:
            raise PolicyDeniedError(
                reason="destination_account_not_allowed",
                message=f"Destination account '{dst_acc}' is not in allowed destination accounts for '{agent_id}'.",
                action=action,
                role=role_policy.name,
                details={"destination_account": dst_acc},
            )

        # 3. ABAC Per-Transaction limit check (also re-enforced atomically inside Redis Lua)
        if amount_cents > max_per_tx_cents:
            raise PolicyDeniedError(
                reason="per_tx_limit_exceeded",
                message=(
                    f"Requested ${amount_cents / 100:.2f} exceeds per-transaction cap "
                    f"${max_per_tx_cents / 100:.2f} for agent '{agent_id}'."
                ),
                action=action,
                role=role_policy.name,
                details={
                    "requested_usd": round(amount_cents / 100, 2),
                    "max_per_tx_usd": round(max_per_tx_cents / 100, 2),
                },
            )

        return PolicyDecision(
            allowed=True,
            agent_id=agent_id,
            role=role_policy.name,
            action=action,
            canonical_path=canonical_path,
            requires_spend_check=True,
            amount_cents=amount_cents,
            max_per_tx_cents=max_per_tx_cents,
            agent_window_cap_cents=agent_window_cap_cents,
            agent_window_seconds=agent_window_seconds,
            fleet_window_cap_cents=fleet_window_cap_cents,
            fleet_window_seconds=policy_set.fleet_rolling_window_seconds,
            source_account=src_acc,
            dest_account=dst_acc,
        )
