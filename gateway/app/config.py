"""Configuration settings for the AgentGuard Governance Gateway."""

from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


_REPO_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_POLICY_FILE = str(_REPO_ROOT / "policies" / "default_policies.json")
DEFAULT_LUA_SPEND_SCRIPT = str(_REPO_ROOT / "gateway" / "lua" / "check_and_spend.lua")


class Settings(BaseSettings):
    """Application settings loaded from environment variables and .env."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Service URLs & networking
    mock_bank_url: str = "http://localhost:8001"
    gateway_port: int = 8000
    upstream_timeout_seconds: float = 5.0

    # Redis & Kill Switch
    redis_url: str = "redis://localhost:6379/0"
    redis_socket_timeout_seconds: float = 0.5
    redis_connect_timeout_seconds: float = 0.5
    kill_switch_channel: str = "agentguard:killswitch"
    global_halt_key: str = "agentguard:halted:global"
    agent_halt_key_prefix: str = "agentguard:halted:agent:"

    # Phase 2: Policy Engine & Redis Atomic Spend Caps
    policy_file_path: str = DEFAULT_POLICY_FILE
    lua_spend_script_path: str = DEFAULT_LUA_SPEND_SCRIPT
    spend_key_prefix: str = "agentguard:spend:"

    # PostgreSQL (used in Phase 3+)
    database_url: str = "postgresql://agentguard:agentguard@localhost:5432/agentguard"


@lru_cache
def get_settings() -> Settings:
    """Return cached settings instance."""
    return Settings()
