# syntax=docker/dockerfile:1.7
#
# Queue workers and the scheduler (retries, flight sync, timeouts).
#
# Built from the REPO ROOT (depends on packages/ by path):
#     docker build -f services/worker/Dockerfile -t voiceops-worker .

FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /uvx /bin/

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/venv \
    PATH="/venv/bin:$PATH"

WORKDIR /src

COPY packages/queue-py packages/queue-py
COPY packages/telemetry-py packages/telemetry-py
COPY services/worker/pyproject.toml services/worker/uv.lock services/worker/
RUN cd services/worker && uv sync --frozen --no-dev --no-cache

COPY services/worker/app services/worker/app
# The public demo's nightly reset (job `reset_demo`) runs these, unchanged from
# the repo: one source of truth for what the demo data looks like.
COPY scripts/demo_reset.py scripts/demo_accounts.py scripts/

RUN useradd --system --uid 10001 --no-create-home app
USER app
WORKDIR /src/services/worker

# No HTTP API to probe. The worker exposes Prometheus metrics on METRICS_PORT,
# and that server only runs while the process is alive and past startup.
HEALTHCHECK --interval=15s --timeout=3s --start-period=20s --retries=5 \
    CMD python -c "import os,sys,urllib.request; sys.exit(0 if urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"METRICS_PORT\",\"9101\")}/metrics', timeout=2).status==200 else 1)"

CMD ["python", "-m", "app.main"]
