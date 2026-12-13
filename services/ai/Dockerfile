# syntax=docker/dockerfile:1.7
#
# The AI service: orchestration, tool calling, browser voice calls.
#
# Built from the REPO ROOT (it depends on packages/queue-py and
# packages/telemetry-py by path):
#     docker build -f services/ai/Dockerfile -t voiceops-ai .
#
# Speech-to-text and the LLM are hosted (Groq), so there is no Whisper or Ollama
# in here. Speech output is Piper, on the CPU: the binary plus one ~60MB voice.

FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /uvx /bin/

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/venv \
    PATH="/venv/bin:/opt/piper/bin:$PATH"

# Piper in its own environment, so its onnxruntime pin can never fight
# pipecat's. Same version as the one the local setup uses.
RUN UV_TOOL_DIR=/opt/piper-tools UV_TOOL_BIN_DIR=/opt/piper/bin \
    uv tool install --no-cache piper-tts==1.8.0

# The voice, pinned to a tagged release and checked against the hash of the
# file the service was developed with. A changed or tampered download fails
# the build instead of silently changing how the agent sounds.
# --chmod: ADD saves URL downloads as 0600 root-owned, which the non-root user
# below can't read. Piper then fails on every call and the agent is silent.
ADD --chmod=644 --checksum=sha256:5efe09e69902187827af646e1a6e9d269dee769f9877d17b16b1b46eeaaf019f \
    https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/lessac/medium/en_US-lessac-medium.onnx \
    /models/piper/en_US-lessac-medium.onnx
ADD --chmod=644 --checksum=sha256:efe19c417bed055f2d69908248c6ba650fa135bc868b0e6abb3da181dab690a0 \
    https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json \
    /models/piper/en_US-lessac-medium.onnx.json
# --chmod covers the files, not the directories ADD creates for them.
RUN chmod -R a+rX /models

WORKDIR /src

# Dependencies first, from the lockfile, as their own layer: editing app code
# then rebuilds in seconds instead of reinstalling pipecat.
COPY packages/queue-py packages/queue-py
COPY packages/telemetry-py packages/telemetry-py
COPY services/ai/pyproject.toml services/ai/uv.lock services/ai/
RUN cd services/ai && uv sync --frozen --no-dev --no-cache

COPY services/ai/app services/ai/app
COPY services/ai/flows services/ai/flows

RUN useradd --system --uid 10001 --no-create-home app
USER app
WORKDIR /src/services/ai

ENV PIPER_BIN=piper \
    PIPER_VOICE=/models/piper/en_US-lessac-medium.onnx \
    AI_PORT=8000

EXPOSE 8000

# AI_BIND is where it listens. In production the container shares the host's
# network (WebRTC audio needs real UDP ports), so it binds to the Docker
# bridge's gateway address: reachable by the API and Caddy containers, never on
# the server's public interface.
HEALTHCHECK --interval=15s --timeout=3s --start-period=40s --retries=5 \
    CMD python -c "import os,sys,urllib.request; h=os.environ.get('AI_BIND','127.0.0.1'); h='127.0.0.1' if h=='0.0.0.0' else h; sys.exit(0 if urllib.request.urlopen(f'http://{h}:{os.environ.get(\"AI_PORT\",\"8000\")}/health', timeout=2).status==200 else 1)"

CMD ["sh", "-c", "exec uvicorn app.main:app --host \"${AI_BIND:-0.0.0.0}\" --port \"${AI_PORT}\" --proxy-headers"]
