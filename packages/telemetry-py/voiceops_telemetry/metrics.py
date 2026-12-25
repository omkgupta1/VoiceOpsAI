"""
Prometheus metrics.

Every metric is declared here rather than beside the code that records it. Metric
names are a public interface — dashboards and alerts are written against them —
and a name that drifts breaks a dashboard silently, weeks later. One file can be
read in full before adding a fifth variant of the same counter.

Traces answer "what happened in this call". Metrics answer "is this normal", and
that question needs every call, not the ones that happened to be sampled.
"""

from __future__ import annotations

from typing import Any

from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
    make_asgi_app,
)

# Latency buckets are chosen for this system, not copied from a template. A local
# 7B model answers in 5-10s, so the default buckets (which top out at 10s) would
# put almost every LLM call in the last bucket and make p95 meaningless.
VOICE_BUCKETS = (0.1, 0.25, 0.5, 1, 2, 3, 5, 7.5, 10, 15, 20, 30, 60)
TOOL_BUCKETS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30)
JOB_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 300)

# ---------------------------------------------------------------- voice

voice_stage_seconds = Histogram(
    "voiceops_voice_stage_seconds",
    "Time spent in one stage of the voice pipeline.",
    ["stage", "provider"],
    buckets=VOICE_BUCKETS,
)

turns_total = Counter(
    "voiceops_turns_total",
    "Conversation turns completed, by how they ended.",
    ["outcome"],  # answered | escalated | degraded | failed
)

tool_calls_total = Counter(
    "voiceops_tool_calls_total",
    "Tool invocations by the model.",
    ["tool", "outcome"],  # ok | error | blocked
)

tool_duration_seconds = Histogram(
    "voiceops_tool_duration_seconds",
    "Time for one tool call, including the downstream HTTP request.",
    ["tool"],
    buckets=TOOL_BUCKETS,
)

llm_fallback_total = Counter(
    "voiceops_llm_fallback_total",
    "LLM requests answered by the fallback model instead of the primary, by why.",
    ["primary", "fallback", "reason"],  # reason: the primary's error code, or COOLDOWN
)

confirmation_gate_total = Counter(
    "voiceops_confirmation_gate_total",
    "Mutating tool calls the confirmation gate stopped, by reason.",
    ["reason"],
)

# Should stay at zero. The AI service only sends what its gate approved, so a
# refusal here means a misconfigured secret — or something other than the AI
# service calling the tool server.
mcp_refused_total = Counter(
    "voiceops_mcp_refused_total",
    "Requests the MCP tool server refused, by reason.",
    ["reason"],  # unauthorized | confirmation_required | invalid_arguments
)

policy_answers_total = Counter(
    "voiceops_policy_answers_total",
    "Policy questions, by how they ended.",
    # answered | not_covered | rejected (failed the citation checks) | unavailable
    # forced_search: also counted when the model stated a policy without looking
    ["outcome"],
)

realtime_events_total = Counter(
    "voiceops_realtime_events_total",
    "What happened in real-time calls that a hold-to-talk turn never does.",
    # interrupted | readback_unheard | stale_dropped | turn_failed | connected | disconnected
    ["channel", "event"],
)

# ---------------------------------------------------------------- queue

queue_depth = Gauge(
    "voiceops_queue_depth",
    "Jobs waiting in the queue right now.",
    ["priority", "state"],  # state: ready | scheduled | processing | dead_letter
)

jobs_total = Counter(
    "voiceops_jobs_total",
    "Job attempts that reached a terminal outcome.",
    ["job_type", "outcome"],  # success | failed | retry | dead_letter
)

job_duration_seconds = Histogram(
    "voiceops_job_duration_seconds",
    "Time to run one job attempt.",
    ["job_type"],
    buckets=JOB_BUCKETS,
)

job_backoff_seconds = Histogram(
    "voiceops_job_backoff_seconds",
    "Delay applied before a retry — the backoff curve, as measured.",
    ["job_type"],
    buckets=JOB_BUCKETS,
)

job_attempts = Histogram(
    "voiceops_job_attempts",
    "How many attempts a job needed before it stopped being retried.",
    ["job_type", "outcome"],
    buckets=(1, 2, 3, 4, 5, 6, 8, 10),
)

# ---------------------------------------------------------------- chaos

chaos_injections_total = Counter(
    "voiceops_chaos_injections_total",
    "Failures the chaos engine injected deliberately, by kind.",
    ["kind"],
)

chaos_requests_total = Counter(
    "voiceops_chaos_requests_total",
    "Requests the flight service saw, split by whether chaos touched them.",
    ["outcome"],  # passed | injected
)


# ---------------------------------------------------------------- downstream

upstream_errors_total = Counter(
    "voiceops_upstream_errors_total",
    "Errors from a downstream service, split by whether we retried them.",
    ["service", "error_class", "code"],  # error_class: RETRYABLE | PERMANENT
)


def install(app: Any) -> None:
    """
    Add `GET /metrics` to a FastAPI app.

    A plain route rather than `app.mount("/metrics", ...)`: a mount answers the
    un-slashed path with a 307 to `/metrics/`, so every scrape — once every five
    seconds, forever — would pay for a redirect before getting any data.
    """
    from fastapi import Response

    @app.get("/metrics", include_in_schema=False)
    def _metrics() -> Response:  # pragma: no cover - trivial
        return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


def asgi_app():
    """The raw ASGI app, for anything that is not FastAPI."""
    return make_asgi_app()


def serve(port: int) -> bool:
    """
    Expose /metrics from a process that is not already an HTTP server.

    The worker has no web server of its own, and Prometheus only scrapes — it is
    never pushed to — so the worker opens a port purely to be scraped.

    A port already in use is a warning, not a failure. `setup()` runs at import
    time, so raising here would make the module un-importable whenever another
    instance is running — which breaks a second worker, and breaks `pytest`
    collecting anything that imports it. Losing metrics is survivable; refusing
    to start is not.
    """
    import logging

    from prometheus_client import start_http_server

    try:
        start_http_server(port)
        return True
    except OSError as exc:
        logging.getLogger("telemetry").warning(
            "metrics endpoint unavailable on :%d (%s) — continuing without it", port, exc
        )
        return False


__all__ = [
    "CollectorRegistry",
    "asgi_app",
    "chaos_injections_total",
    "chaos_requests_total",
    "confirmation_gate_total",
    "install",
    "job_attempts",
    "job_backoff_seconds",
    "job_duration_seconds",
    "jobs_total",
    "mcp_refused_total",
    "policy_answers_total",
    "queue_depth",
    "realtime_events_total",
    "serve",
    "tool_calls_total",
    "tool_duration_seconds",
    "turns_total",
    "upstream_errors_total",
    "voice_stage_seconds",
]
