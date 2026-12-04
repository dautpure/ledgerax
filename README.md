# Ledgerax

Bookkeeping, invoicing, VAT returns and compliance for Dutch freelancers and
small companies (holding + operating B.V.), with accountant access.

**Stack:** Python 3.13 · Django 6 · HTMX · Tailwind CSS 4 · PostgreSQL 16 with
row-level security · AWS (ECS Fargate, RDS, S3 Object Lock, Cognito) · CDK in
Python · GitHub Actions with OIDC.

## Quick start

```bash
cp .env.example .env
docker compose up -d db
uv sync && npm install && npm run build
uv run python manage.py migrate
uv run python manage.py createsuperuser --email you@example.com
uv run python manage.py seed_demo --admin-email you@example.com
uv run python manage.py runserver
```

See [docs/getting-started.md](docs/getting-started.md), and
[CLAUDE.md](CLAUDE.md) for the coding conventions.

## Deploys

Merge to `main` → staging. Publish a release → production (with approval).
Re-run the Deploy workflow with an older tag → rollback. Details:
[docs/operations/deploy-and-rollback.md](docs/operations/deploy-and-rollback.md).
