# syntax=docker/dockerfile:1.7
#
# One-off database jobs, run before the apps start, never as a long-lived service.
#
#     docker compose run --rm setup                          # apply pending migrations
#     docker compose run --rm setup scripts/load_reference.py  # airports, airlines, routes
#     docker compose run --rm setup scripts/seed.py            # DESTRUCTIVE: sample data
#     docker compose run --rm setup scripts/demo_accounts.py   # the demo logins
#     docker compose run --rm setup scripts/demo_reset.py      # DESTRUCTIVE: back to the starting demo
#
# Built from the REPO ROOT:  docker build -f deploy/setup.Dockerfile .
#
# The scripts are the same ones `make migrate` / `make seed` run locally; they
# read DATABASE_URL from the environment. Keeping deploys and laptops on one
# code path is the point: a migration that works locally works here.

FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
# The union of the scripts' inline `# dependencies` headers.
RUN pip install "psycopg[binary]>=3.2" "httpx>=0.27" "bcrypt>=4.2"

WORKDIR /src
COPY db db
COPY scripts/migrate.py scripts/load_reference.py scripts/seed.py scripts/demo_accounts.py \
     scripts/demo_reset.py scripts/

RUN useradd --system --uid 10001 --no-create-home app \
    && mkdir -p data/reference && chown app data/reference
USER app

ENTRYPOINT ["python"]
CMD ["scripts/migrate.py"]
