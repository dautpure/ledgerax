# syntax=docker/dockerfile:1.7
# Ledgerax web image. One image per git SHA; the same image runs in staging
# and production, so a release is exactly what was tested.

# --- 1. Front-end assets (Tailwind CSS, fonts, htmx) ---------------------
FROM node:22-slim AS assets
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY scripts/vendor-assets.mjs scripts/
COPY assets assets
COPY templates templates
COPY ledgerax ledgerax
RUN npm run build

# --- 2. Python dependencies ------------------------------------------------
FROM python:3.13-slim AS deps
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/venv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# --- 3. Runtime ----------------------------------------------------------
FROM python:3.13-slim AS runtime
ARG GIT_SHA=unknown
ENV PATH="/venv/bin:$PATH" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    DJANGO_SETTINGS_MODULE=config.settings.prod \
    LEDGERAX_VERSION=${GIT_SHA}
RUN useradd --system --uid 10001 --home /app ledgerax
WORKDIR /app
COPY --from=deps /venv /venv
COPY --chown=ledgerax . .
COPY --from=assets --chown=ledgerax /app/static/build static/build
RUN DJANGO_SECRET_KEY=build-only python manage.py collectstatic --noinput -v0
USER ledgerax
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000", "--workers", "3", "--access-logfile", "-", "--forwarded-allow-ips", "*"]
