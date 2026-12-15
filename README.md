# Kinyo backend

FastAPI + SQLAlchemy 2 (async) + PostgreSQL. Multi-tenant shared-schema; see `docs/`.

```
python -m venv .venv && .venv\Scripts\activate or .\.venv\Scripts\Activate.ps1  
pip install -r requirements.txt
copy .env.example .env       # fill DATABASE_URL, JWT_SECRET
alembic upgrade head
python -m app.scripts.create_admin admin@example.com 'password' 'Admin'
uvicorn app.main:app --reload --port 8765     # docs at /docs
pytest
```

All tables are prefixed `kinyo_` and migrations use `kinyo_alembic_version`, so Kinyo coexists with other projects in the same database.

## Tenancy
`app/core/tenancy.py` is the single layer: request-scoped tenant context, ORM select scoping, insert stamping, and the
`app.tenant_id` setting read by PostgreSQL RLS policies (FORCE ROW LEVEL SECURITY). With no tenant in context, tenant tables return nothing.

- Dashboard: `Authorization: Bearer <jwt>` + `X-Store-Id: <tenant uuid>` (checked against membership).
- Storefront: `X-Store-Host: <host>` (Host header fallback) resolved by the 3.4.1 algorithm; stores must be `active`.
