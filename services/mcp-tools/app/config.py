"""Settings for the MCP tool server."""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


def _find_root_env() -> Path:
    for parent in Path(__file__).resolve().parents:
        candidate = parent / ".env"
        if candidate.is_file():
            return candidate
    return Path(".env")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(_find_root_env(), ".env"), extra="ignore")

    port: int = 8003
    log_level: str = "info"

    # ---------- Downstream ----------
    flight_api_base_url: str = "http://localhost:8002"
    flight_api_timeout_sec: float = 10.0

    # ---------- Policy search (Azure) ----------
    # From deploy/azure/create-rag.sh. Without them the server still starts and
    # `search_policy` says it is not set up. The search key is the read-only
    # query key; the admin key is only for scripts/policy_index.py.
    azure_openai_endpoint: str = ""
    azure_openai_api_key: str = ""
    azure_openai_chat_deployment: str = "gpt-4.1-mini"
    azure_openai_embedding_deployment: str = "text-embedding-3-small"
    azure_search_endpoint: str = ""
    azure_search_query_key: str = ""
    azure_search_index: str = "policies"
    # Per request; a policy question makes three.
    policy_timeout_sec: float = 7.0

    # ---------- Security ----------
    # Bearer secret every MCP request must carry. Empty refuses to start: a tool
    # server that cancels bookings must never come up open by accident.
    mcp_auth_token: str = ""
    # Key for the confirmation tokens the AI service's gate signs. Separate from
    # the bearer secret, so leaking one does not let anyone forge the other.
    tools_confirmation_secret: str = ""
    # Host headers accepted (DNS-rebinding protection). Requests carrying an
    # Origin header are refused outright: nothing legitimate calls this server
    # from a browser.
    mcp_allowed_hosts: str = "127.0.0.1:8003,localhost:8003,mcp-tools:8003"

    @property
    def policy_search_configured(self) -> bool:
        return all((self.azure_openai_endpoint, self.azure_openai_api_key,
                    self.azure_search_endpoint, self.azure_search_query_key))

    @property
    def allowed_hosts(self) -> list[str]:
        return [h.strip() for h in self.mcp_allowed_hosts.split(",") if h.strip()]


settings = Settings()
