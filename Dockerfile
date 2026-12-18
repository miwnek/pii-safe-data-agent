FROM python:3.12-slim

# uv from its official image; use the image's Python instead of downloading one.
COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

# Dependencies first, so code changes don't reinstall them.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project

COPY pii_agent ./pii_agent
COPY apps ./apps
COPY semantic ./semantic
COPY sql ./sql
RUN uv sync --frozen --no-dev

# Run as a non-root user. Credentials are never baked in: pass .env with --env-file and mount
# the gcloud application-default credentials file at /secrets/adc.json (see `make docker-run`).
RUN useradd --create-home app && chown -R app /app
USER app

EXPOSE 8000
CMD ["adk", "web", "--host", "0.0.0.0", "--port", "8000", "apps"]
