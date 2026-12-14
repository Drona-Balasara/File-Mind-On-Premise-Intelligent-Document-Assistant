# File Mind's Main Server: the API, which runs behind Caddy in deploy/compose.yaml.

FROM ghcr.io/astral-sh/uv:0.13.13 AS uv

FROM python:3.12.16-slim-trixie AS build
COPY --from=uv /uv /bin/uv
# Compile bytecode once here, not at each start. Copy files, since the cache is a mount.
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev --no-install-project

FROM python:3.12.16-slim-trixie
RUN useradd --system --uid 10001 --no-create-home filemind \
    && mkdir -p /data/files && chown filemind /data/files
WORKDIR /app
# Owned by root: the server can read its code but not change it. The dependencies get their
# own layer, which stays cached while only the app's code changes.
COPY --from=build /app/.venv .venv
COPY alembic.ini ./
COPY migrations migrations
COPY app app
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    FILEMIND_STORAGE_DIR=/data/files
USER filemind
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s --start-period=30s --start-interval=2s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=2)"]
# Migrate, then serve. Only Caddy can reach this port, and Caddy replaces any X-Forwarded-For
# a client sends, so the header names the real client: sign-in throttling counts per address.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --forwarded-allow-ips '*'"]
