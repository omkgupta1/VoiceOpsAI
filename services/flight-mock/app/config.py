"""Settings for the mock flight service, read from the environment."""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


def _find_root_env() -> Path:
    """
    Walk up from this file looking for the repo-root .env.

    The repo keeps one .env at its root rather than one per service. Inside a
    container that file is absent and the directory tree is shallower, so this
    must degrade to "no env file" rather than indexing off the end of parents.
    Real environment variables win in either case, which is what Docker and
    Kubernetes supply.
    """
    for parent in Path(__file__).resolve().parents:
        candidate = parent / ".env"
        if candidate.is_file():
            return candidate
    return Path(".env")


ROOT_ENV = _find_root_env()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(ROOT_ENV, ".env"), extra="ignore")

    database_url: str = "postgresql://voiceops:voiceops@localhost:5432/voiceops"
    flight_mock_port: int = 8002
    log_level: str = "info"

    # Chaos defaults applied at startup. Everything here can be changed at
    # runtime through /admin/chaos without restarting the service.
    chaos_enabled: bool = False
    chaos_error_rate: float = 0.0
    chaos_latency_ms: int = 0
    chaos_error_kind: str = "503"

    # How close to departure a booking stops being cancellable.
    cancellation_cutoff_hours: int = 2

    # ---------- Real flight data (AirLabs) ----------
    # "airlabs" syncs real departures; "seed" uses only scripts/seed.py's invented
    # flights. Left empty, the choice follows the key: real data when one is set,
    # seed otherwise — so CI and a fresh clone work offline without configuration.
    flight_data_source: str = ""
    airlabs_api_key: str = ""
    # One query per route per sync. Ten routes, three syncs a day is 900 of the
    # free plan's 1,000 queries a month (Dec 2026: was four, widened so a dozen
    # demo customers have trips on more of the network). Don't add more without
    # syncing less often: the monthly budget below stops the sync, not the bill.
    airlabs_routes: str = "DEL-BOM,BOM-DEL,DEL-BLR,BLR-DEL,BOM-BLR,BLR-BOM,DEL-HYD,HYD-DEL,DEL-CCU,BOM-GOI"
    # Hard stop for the month, under the plan's 1,000 to leave room for mistakes.
    airlabs_monthly_budget: int = 950
    # On-demand lookups (a caller asks about a flight we have not synced) are
    # capped per day so a burst of questions cannot eat the sync's budget.
    airlabs_lookup_daily_limit: int = 15

    @property
    def data_source(self) -> str:
        chosen = self.flight_data_source.strip().lower()
        if chosen in ("airlabs", "seed"):
            return chosen
        return "airlabs" if self.airlabs_api_key.strip() else "seed"

    @property
    def routes(self) -> list[tuple[str, str]]:
        pairs = []
        for item in self.airlabs_routes.split(","):
            origin, _, destination = item.strip().upper().partition("-")
            if len(origin) == 3 and len(destination) == 3:
                pairs.append((origin, destination))
        return pairs


settings = Settings()
