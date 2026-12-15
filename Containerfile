FROM docker.io/library/python:3.12.16-alpine3.24@sha256:c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89 AS dependencies
WORKDIR /app
ENV UV_PYTHON_DOWNLOADS=never UV_NO_PROGRESS=1
RUN python -m pip install --no-cache-dir 'uv==0.11.15'
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

FROM docker.io/library/python:3.12.16-alpine3.24@sha256:c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89
LABEL org.opencontainers.image.source="https://github.com/JustBeanie/research-desk" \
      org.opencontainers.image.licenses="MIT"
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 RD_DATABASE=/data/research.sqlite3
COPY --from=dependencies /app/.venv .venv
COPY research_desk ./research_desk
COPY scripts/backup_sqlite.py ./scripts/backup_sqlite.py
RUN apk add --no-cache --upgrade 'krb5-libs>=1.22.3-r0' 'busybox>=1.37.0-r32' 'busybox-binsh>=1.37.0-r32' 'ssl_client>=1.37.0-r32' 'sqlite-libs>=3.54.1-r0' && install -d -m 0700 -o 10001 -g 10001 /data
USER 10001:10001
EXPOSE 8080
CMD ["/app/.venv/bin/uvicorn", "research_desk.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--no-access-log", "--limit-concurrency", "32"]
