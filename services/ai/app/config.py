"""Settings for the AI service."""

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

    database_url: str = "postgresql://voiceops:voiceops@localhost:5432/voiceops"
    redis_url: str = "redis://localhost:6379/0"
    queue_namespace: str = "vo"
    ai_port: int = 8000
    log_level: str = "info"

    # ---------- Provider selection ----------
    stt_provider: str = "groq"
    llm_provider: str = "groq"
    tts_provider: str = "piper"

    # ---------- Local runtimes ----------
    # These run natively on the host, never in Docker: Docker Desktop on macOS
    # has no Metal passthrough. See ADR 0001.
    whisper_bin: str = "whisper-cli"
    whisper_model: str = "./models/whisper/ggml-small.en.bin"
    piper_bin: str = "piper"
    piper_voice: str = "./models/piper/en_US-lessac-medium.onnx"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen2.5:7b-instruct"

    # ---------- Hosted providers (free tiers) ----------
    groq_api_key: str = ""
    groq_llm_model: str = "openai/gpt-oss-120b"
    # Answers when the primary is rate-limited or down. Groq counts the free
    # tier per model, so this has its own 8,000 tokens a minute. Empty disables.
    groq_llm_fallback_model: str = "openai/gpt-oss-20b"
    groq_stt_model: str = "whisper-large-v3"
    # Teaches Whisper what flight numbers and booking references look like.
    # Examples are deliberately not real bookings. Measured: 18/36 -> 27/36
    # identifiers intact. Empty disables.
    groq_stt_prompt: str = (
        "Airline customer service call. Flight numbers like 6E762, AI2421, QP1806, "
        "SG160, IX1265. Booking references are six letters and digits, like K7PQ2M or ZX81LB."
    )
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.0-flash"

    # ---------- Tools (MCP) ----------
    # The agent's tools live in the mcp-tools service; this one is only a client.
    mcp_tools_url: str = "http://127.0.0.1:8003/mcp"
    # Bearer secret for the tool server, and the separate key the confirmation
    # gate signs mutating calls with. Both are shared with mcp-tools via .env.
    mcp_auth_token: str = ""
    tools_confirmation_secret: str = ""
    # One tool call end to end. Covers the tool server's own call to the flight
    # service (10s) and reschedule's two of them, with room to spare.
    mcp_call_timeout_sec: float = 25.0
    # The tool list is fetched at startup; the tool server may still be booting.
    mcp_startup_attempts: int = 10

    # ---------- Browser calls (WebRTC) ----------
    # STUN servers, comma-separated (e.g. "stun:stun.l.google.com:19302").
    # Empty is right on a laptop, where the browser and this service share a
    # network. On a cloud VM the machine only knows its private address (Azure
    # maps the public IP 1:1 onto it), so without STUN it would offer the
    # browser an address the browser can't reach, and calls would connect
    # with no audio.
    webrtc_ice_servers: str = ""
    # Longest a browser call may run before the agent hangs up. Every visitor
    # shares one Groq quota; a forgotten open tab shouldn't spend it all.
    realtime_max_call_sec: int = 600

    # ---------- Phone calls (Twilio) ----------
    # All three set turns phone calls on. Put them in .env, never in code.
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_from_number: str = ""
    # The only numbers the agent will ring, comma-separated, in +<country><number>
    # form. A trial account can only ring verified numbers anyway; this makes
    # sure a paid one can't be turned into a free dialler for anyone with a login.
    phone_allowed_numbers: str = ""
    # Twilio streams the call's audio to a public wss:// URL. The service that
    # takes it listens here, on loopback, separate from everything else; a
    # tunnel (`make tunnel`) exposes this port and nothing more.
    phone_port: int = 8004
    # The tunnel's public https:// URL. Empty: ask cloudflared's quick tunnel
    # for it at dial time (its URL changes on every start).
    phone_public_url: str = ""
    phone_tunnel_metrics_url: str = "http://127.0.0.1:20241"
    phone_ring_timeout_sec: int = 30
    # Twilio's trial ends calls at 10 minutes regardless.
    phone_max_call_sec: int = 600
    phone_max_concurrent: int = 2

    # ---------- Orchestration ----------
    # Cap on tool-calling round trips within one turn. Without it, a model that
    # keeps requesting tools loops until something else times out.
    max_tool_iterations: int = 5
    llm_timeout_sec: float = 120.0
    # Attempt cap for work queued when a confirmed operation fails mid-call.
    max_attempts: int = 5


settings = Settings()


# Model paths in .env are written relative to the repo root (./models/...) so they
# read the same everywhere. Resolve them against the directory holding .env, and
# fall back to the process working directory when there is none (containers,
# where the paths are supplied absolute anyway).
_REPO_ROOT = _find_root_env().parent


def resolve_path(value: str) -> Path:
    path = Path(value).expanduser()
    return path if path.is_absolute() else (_REPO_ROOT / path).resolve()
