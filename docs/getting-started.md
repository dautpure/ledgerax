# Getting started

## Requirements

* Python 3.13 and [uv](https://docs.astral.sh/uv/)
* Node.js 22 (for the CSS build)
* PostgreSQL 16 (`docker compose up -d db` starts one)

## First run

```bash
cp .env.example .env
docker compose up -d db            # Postgres with a non-superuser "ledgerax" role
uv sync                            # Python dependencies
npm install && npm run build       # Tailwind CSS, fonts, htmx -> static/build
uv run python manage.py migrate
uv run python manage.py createsuperuser --email you@example.com
uv run python manage.py seed_demo --accounts 3 --admin-email you@example.com
uv run python manage.py runserver
```

Open <http://localhost:8000>, sign in, and switch between the demo companies
from the top bar. The platform area (admin console) is at `/platform/`.

!!! warning "Never run the app as a database superuser"
    PostgreSQL superusers ignore row-level security. The local `ledgerax`
    role is deliberately `NOSUPERUSER`; a test fails if it is not.

## Checks (same as CI)

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy .
uv run interrogate -c pyproject.toml .   # 100% docstring coverage
uv run pytest
uv run mkdocs serve                      # docs on http://localhost:8001
```

## Regenerating the design briefs with Gemini

The UI direction comes from Google Gemini. With `GEMINI_API_KEY` set:

```bash
python scripts/gemini_design.py                    # original brief
python scripts/gemini_design.py --brief refresh    # 2026 modernisation brief
```

This rewrites `docs/design/gemini-design-brief.md` or `docs/design/gemini-design-refresh.md`. The implemented tokens
live in `assets/app.css`.
