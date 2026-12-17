# Kinyo back end

FastAPI + SQLAlchemy 2 (async) + PostgreSQL API for [Kinyo](../README.md), a
multi-tenant e-commerce platform for Nepali sellers. Shared-schema multi-tenancy enforced with PostgreSQL Row-Level
Security; see `docs/` for design notes.

## Getting started

Requires Python 3.12 and PostgreSQL (Redis optional).

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1                # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env                       # fill DATABASE_URL, JWT_SECRET
alembic upgrade head
python -m app.scripts.create_admin admin@example.com "password" "Admin"
python -m app.scripts.seed_demo              # optional demo data
uvicorn app.main:app --reload --port 8765    # docs at http://localhost:8765/docs
pytest
```

All tables are prefixed `kinyo_` and migrations use `kinyo_alembic_version`, so Kinyo coexists with other projects in
the same database.

## Layout

| Path | Contents |
|---|---|
| `app/api/v1/` | Routes: auth, catalog, orders, customers, coupons, pages, stores, storefront, payments, invitations |
| `app/core/` | Config, database, security, tenancy, rate limiting |
| `app/models/` | SQLAlchemy models |
| `app/services/` | Business logic: payments (Khalti/eSewa), Discord, email, analytics, plans, media |
| `app/scripts/` | `create_admin`, `seed_demo`, `copy_db` |
| `alembic/` | Migrations |
| `tests/` | pytest suite |

## Tenancy

`app/core/tenancy.py` is the single layer: request-scoped tenant context, ORM select scoping, insert stamping, and the
`app.tenant_id` setting read by PostgreSQL RLS policies (`FORCE ROW LEVEL SECURITY`). With no tenant in context, tenant
tables return nothing.

- **Dashboard:** `Authorization: Bearer <jwt>` + `X-Store-Id: <tenant uuid>` (checked against membership).
- **Storefront:** `X-Store-Host: <host>` (Host header fallback), resolved to a store that must be `active`.

## Further reading

- [Discord integration](discord-integration.md)
- [Billing reminders](billing-reminders.md)
- [Proposal sources](README.md)

## License

[MIT](../LICENSE)
