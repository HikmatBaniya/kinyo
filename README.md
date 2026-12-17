<div align="center">

<img src="assets/logo.png" alt="Kinyo logo" width="120">

# Kinyo

**A multi-tenant e-commerce platform for Nepali sellers.**<br>
Open an online store in minutes, design it visually, take payments through Khalti or eSewa, and run the business from one dashboard.

### Built with

<a href="https://nextjs.org"><img src="https://img.shields.io/badge/Next.js_15-000000?style=for-the-badge&logo=nextdotjs&logoColor=white" alt="Next.js"></a>
<a href="https://react.dev"><img src="https://img.shields.io/badge/React_19-20232A?style=for-the-badge&logo=react&logoColor=61DAFB" alt="React"></a>
<a href="https://www.typescriptlang.org"><img src="https://img.shields.io/badge/TypeScript-3178C6?style=for-the-badge&logo=typescript&logoColor=white" alt="TypeScript"></a>
<a href="https://tailwindcss.com"><img src="https://img.shields.io/badge/Tailwind_CSS_4-06B6D4?style=for-the-badge&logo=tailwindcss&logoColor=white" alt="Tailwind CSS"></a>
<br>
<a href="https://www.python.org"><img src="https://img.shields.io/badge/Python_3.12-3776AB?style=for-the-badge&logo=python&logoColor=white" alt="Python"></a>
<a href="https://fastapi.tiangolo.com"><img src="https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white" alt="FastAPI"></a>
<a href="https://www.sqlalchemy.org"><img src="https://img.shields.io/badge/SQLAlchemy_2-D71F00?style=for-the-badge&logo=sqlalchemy&logoColor=white" alt="SQLAlchemy"></a>
<a href="https://www.postgresql.org"><img src="https://img.shields.io/badge/PostgreSQL-4169E1?style=for-the-badge&logo=postgresql&logoColor=white" alt="PostgreSQL"></a>
<a href="https://redis.io"><img src="https://img.shields.io/badge/Redis-DC382D?style=for-the-badge&logo=redis&logoColor=white" alt="Redis"></a>
<br>
<a href="https://supabase.com"><img src="https://img.shields.io/badge/Supabase-3ECF8E?style=for-the-badge&logo=supabase&logoColor=white" alt="Supabase"></a>
<a href="https://vercel.com"><img src="https://img.shields.io/badge/Vercel-000000?style=for-the-badge&logo=vercel&logoColor=white" alt="Vercel"></a>
<a href="https://khalti.com"><img src="https://img.shields.io/badge/Khalti-5C2D91?style=for-the-badge&logoColor=white" alt="Khalti"></a>
<a href="https://esewa.com.np"><img src="https://img.shields.io/badge/eSewa-60BB46?style=for-the-badge&logoColor=white" alt="eSewa"></a>
<a href="https://discord.com"><img src="https://img.shields.io/badge/Discord-5865F2?style=for-the-badge&logo=discord&logoColor=white" alt="Discord"></a>
<a href="https://resend.com"><img src="https://img.shields.io/badge/Resend-000000?style=for-the-badge&logo=resend&logoColor=white" alt="Resend"></a>

<a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT-F2A900?style=flat-square" alt="MIT License"></a>

<br><br>

<img src="screenshots/01-landing-page-hero.png" alt="Kinyo landing page" width="900">

</div>

---

## Contents

- [Overview](#overview)
- [Features](#features)
- [Screenshots](#screenshots)
- [Architecture](#architecture)
- [Tech stack](#tech-stack)
- [Repository layout](#repository-layout)
- [Getting started](#getting-started)
- [Configuration](#configuration)
- [Testing](#testing)
- [Deployment](#deployment)
- [Documentation](#documentation)
- [Authors](#authors)
- [License](#license)

## Overview

Kinyo is a software-as-a-service storefront builder. One deployment hosts many independent stores. Each seller gets a
subdomain (or a verified custom domain), a themeable storefront, and a dashboard for products, orders, customers, coupons
and analytics. A platform super-admin manages stores, plans and subscription payments.

It is built for Nepal: prices in NPR, local payment gateways (Khalti, eSewa, cash on delivery), Nepali
province and district address data, and order and sales reports delivered to Discord.

Kinyo has three apps in one deployment:

| App | Who uses it | What it does |
|---|---|---|
| **Storefront** | Shoppers | Browse, add to cart, pay, track orders |
| **Seller dashboard** | Store owners and their team | Run the store: catalogue, orders, design, payments, reports |
| **Platform admin** | Kinyo operators | Manage every store, user, plan and subscription payment |

## Features

### 🛍️ Storefront for shoppers

Every store gets its own fast, server-rendered shop that works well on phones.

- **Browse and search:** home page, collections, product pages with image galleries, variants, search and filters
- **Cart and wishlist:** save items for later and come back to them
- **Checkout with Nepali payments:** pay with **Khalti**, **eSewa** or **cash on delivery**, with province and district address picking and coupon codes
- **Order tracking:** check order status with no account needed
- **Custom pages and a branded 404,** all following the store's theme

<table>
<tr>
<td width="50%"><img src="screenshots/10-storefront-home.png" alt="Storefront home"><p align="center"><sub>Storefront home</sub></p></td>
<td width="50%"><img src="screenshots/73-khalti-shopper-checkout-pay-with-khalti.png" alt="Checkout with Khalti"><p align="center"><sub>Checkout with Khalti</sub></p></td>
</tr>
</table>

### 📊 Seller dashboard

Everything a store owner needs, in one place.

- **Store overview:** revenue, orders, visitors and top products at a glance
- **Analytics:** sales and traffic charts over time
- **Products and categories:** product editor with images, variants, stock and pricing
- **Orders:** list, filter and update order and payment status
- **Customers:** customer list with order history and Excel export
- **Discount coupons:** percentage or fixed discounts with limits and expiry dates

<table>
<tr>
<td width="50%"><img src="screenshots/31-store-overview-dashboard.png" alt="Store overview"><p align="center"><sub>Store overview</sub></p></td>
<td width="50%"><img src="screenshots/35-product-editor.png" alt="Product editor"><p align="center"><sub>Product editor</sub></p></td>
</tr>
</table>

### 🎨 Visual site editor and branding

Sellers design their store without writing code.

- **Drag-and-arrange sections** with per-section settings
- **Layout presets** to start from a ready-made design
- **Site styles:** colours, fonts and buttons applied across the store
- **Saved sections** to reuse a design block on other pages
- **Phone preview** to check the mobile layout before publishing
- **Brand and theme:** logo, colours and store identity

<table>
<tr>
<td width="50%"><img src="screenshots/43-site-editor.png" alt="Site editor"><p align="center"><sub>Site editor</sub></p></td>
<td width="50%"><img src="screenshots/57-site-editor-site-styles.png" alt="Site styles"><p align="center"><sub>Site styles</sub></p></td>
</tr>
</table>

### 💳 Payments, integrations and team

- **Khalti merchant payments:** each store connects its own Khalti credentials, stored encrypted
- **Discord notifications:** new orders and payments posted to separate channels, plus daily and weekly sales reports
- **Team members:** invite staff by email and give them roles
- **Plan and billing:** choose a plan, pay for it online, and get renewal reminders by email and Discord

<table>
<tr>
<td width="50%"><img src="screenshots/53-integrations-khalti-payments.png" alt="Khalti integration"><p align="center"><sub>Khalti integration</sub></p></td>
<td width="50%"><img src="screenshots/82-discord-daily-report.png" alt="Discord daily report"><p align="center"><sub>Discord daily report</sub></p></td>
</tr>
</table>

### 🛡️ Platform admin

- **Overview:** platform-wide statistics for stores, users and revenue
- **Stores and users:** search, inspect, suspend or activate
- **Plans:** create and price subscription plans
- **Payments:** review online and manual subscription payments
- **Activity log, platform settings and site-wide announcements**

<table>
<tr>
<td width="50%"><img src="screenshots/60-superadmin-overview.png" alt="Admin overview"><p align="center"><sub>Admin overview</sub></p></td>
<td width="50%"><img src="screenshots/62-superadmin-stores.png" alt="Store management"><p align="center"><sub>Store management</sub></p></td>
</tr>
</table>

### ✉️ Accounts and email

- Sign up with email or **Google**, password reset by email
- Branded emails for team invitations, password resets and subscription reminders


### ⚙️ Under the hood

- **Tenant isolation in the database:** shared schema protected by PostgreSQL Row-Level Security (`FORCE ROW LEVEL SECURITY`), so one store can never read another's data
- **Security:** JWT auth, Argon2 password hashing, rate limiting, encrypted payment secrets
- **Speed:** async SQLAlchemy, Redis caching, targeted database indexes
- **Coexists with other apps:** every table is prefixed `kinyo_`
- **Tested:** pytest suite covering isolation, auth, orders, coupons, plans and more

## Screenshots

The full walkthrough, with screenshots of every screen, is in the
[user manual](docs/Kinyo_User_Manual.pdf).

## Architecture

```
                ┌──────────────────────────────────────────────┐
  Browser ───►  │  Next.js front end (one deployment)          │
                │  src/middleware.ts picks the app by Host:    │
                │   • localhost          → marketing  (mkt)    │
                │   • app.localhost      → dashboard  (dash)   │
                │   • <slug>.localhost   → storefront (sf)     │
                └──────────────────┬───────────────────────────┘
                                   │ REST /v1  (JWT + X-Store-Id, or X-Store-Host)
                ┌──────────────────▼───────────────────────────┐
                │  FastAPI back end (async SQLAlchemy 2)       │
                │  app/core/tenancy.py → tenant context + RLS  │
                └───┬──────────────┬──────────────┬────────────┘
                    │              │              │
              PostgreSQL        Redis      Khalti · eSewa · Resend
               (RLS)           (cache)     Discord · Supabase Storage
```

- **Dashboard requests** send `Authorization: Bearer <jwt>` and `X-Store-Id: <tenant uuid>`; membership is checked.
- **Storefront requests** send `X-Store-Host: <host>`; the store is resolved by host and must be `active`.
- With no tenant in context, tenant tables return nothing.

For hosts without wildcard subdomains, set path routing (`/app` for the dashboard, `/s/<slug>` for stores).

## Tech stack

| Layer | Technology |
|---|---|
| Front end | Next.js 15 (App Router, Turbopack), React 19, TypeScript, Tailwind CSS 4 |
| Back end | Python 3.12, FastAPI, SQLAlchemy 2 (async), Pydantic 2, Alembic |
| Database | PostgreSQL (asyncpg) with Row-Level Security |
| Cache | Redis |
| Auth | PyJWT, Argon2, Google OAuth |
| Payments | Khalti, eSewa (ePay v2) |
| Email | Resend |
| Media | Supabase Storage, Pillow |
| Notifications | Discord |
| Testing | pytest, pytest-asyncio |
| Hosting | Vercel (with a cron job for billing reminders) |

## Repository layout

The code lives in two repositories: this one (back end) and [kinyo-front](https://github.com/nishanneupane/kinyo-front) (front end). Clone both side by side:

```powershell
git clone https://github.com/nishanneupane/kinyo.git kinyo-backend
git clone https://github.com/nishanneupane/kinyo-front.git kinyo-frontend
```

```
kinyo/
├──         FastAPI API, models, migrations, tests, project docs
│   ├── app/
│   │   ├── api/v1/       Route modules (auth, catalog, orders, storefront, …)
│   │   ├── core/         Config, database, security, tenancy, rate limiting
│   │   ├── models/       SQLAlchemy models
│   │   ├── services/     Business logic (payments, discord, analytics, …)
│   │   └── scripts/      create_admin, seed_demo, copy_db
│   ├── alembic/          Database migrations
│   ├── tests/            pytest suite
│   └── docs/             Proposal and integration notes
├── kinyo-frontend/       Next.js app
│   └── src/
│       ├── app/mkt/      Marketing site
│       ├── app/dash/     Seller dashboard + platform admin
│       ├── app/sf/       Storefront
│       ├── components/
│       ├── lib/
│       └── middleware.ts Host-based routing
├── manual/               User manual (DOCX/PDF) and its build script
└── screenshots/          Application screenshots
```

## Getting started

### Prerequisites

- Python **3.12**
- Node.js **20+** and npm
- PostgreSQL **14+**
- Redis (optional for local development)

### 1. Back end

```powershell
cd kinyo-backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env                 # then set DATABASE_URL and JWT_SECRET at minimum
alembic upgrade head
python -m app.scripts.create_admin admin@example.com "password" "Admin"
python -m app.scripts.seed_demo        # optional demo store and data
uvicorn app.main:app --reload --port 8765
```

API docs: <http://localhost:8765/docs>

### 2. Front end

```powershell
cd kinyo-frontend
copy .env.example .env.local
npm install
npm run dev
```

| URL | App |
|---|---|
| <http://localhost:3000> | Marketing site |
| <http://app.localhost:3000> | Seller dashboard (`/admin` for platform admin) |
| `http://<store-slug>.localhost:3000` | A store's storefront |

`*.localhost` resolves to `127.0.0.1` in Chrome, Edge and Firefox, so no hosts-file changes are needed.

## Configuration

The full list lives in [`.env.example`](.env.example) and
[`kinyo-frontend/.env.example`](https://github.com/nishanneupane/kinyo-front/blob/main/.env.example). The main ones:

| Variable | Where | Purpose |
|---|---|---|
| `DATABASE_URL` | back end | PostgreSQL connection (`postgresql+asyncpg://…`) |
| `JWT_SECRET`, `AUTH_SECRET` | back end | Signing secrets – use long random strings |
| `PAYMENT_SECRETS_KEY` | back end | Encrypts stores' payment credentials |
| `REDIS_URL` | back end | Cache |
| `CORS_ORIGINS` | back end | Allowed front-end origins |
| `AUTH_GOOGLE_ID`, `AUTH_GOOGLE_SECRET` | back end | Google sign-in |
| `RESEND_API_KEY`, `EMAIL_FROM` | back end | Email (logged to console when unset) |
| `KHALTI_*`, `ESEWA_*` | back end | Payment gateways (sandbox by default) |
| `SUPABASE_URL`, `SUPABASE_SERVICE_KEY` | back end | Media storage |
| `CRON_SECRET` | back end | Protects the internal billing-reminder endpoint |
| `API_URL`, `NEXT_PUBLIC_API_URL` | front end | Back-end address (server / browser) |
| `NEXT_PUBLIC_ROUTING` | front end | Set to `path` for single-hostname hosting |

> Never commit `.env` or `.env.local`. Keep payment keys on the back end only.

## Testing

```powershell
cd kinyo-backend
pytest
```

The suite covers tenant isolation, auth and password reset, products, orders, coupons, customers, pages, plans, team
invitations, rate limiting and the admin panel.

```powershell
cd kinyo-frontend
npm run lint
```

## Deployment

Both apps are set up for **Vercel** (`vercel.json` in each folder, region `bom1`). The back end registers a daily cron
for `/v1/internal/billing-reminders`. Before going live:

1. Run `alembic upgrade head` against the production database.
2. Set every secret to a fresh random value.
3. Switch `KHALTI_BASE_URL` and the `ESEWA_*` URLs to production after merchant approval.
4. Point `PAYMENT_API_URL`, `DASHBOARD_URL` and `PLATFORM_ROOT_URL` at the public HTTPS addresses.

## Documentation

- [User manual (PDF)](docs/Kinyo_User_Manual.pdf)
- [Project proposal](docs/Kinyo_ProjectVI_Proposal.pdf)
- [Discord integration](docs/discord-integration.md)
- [Billing reminders](docs/billing-reminders.md)
- [Back-end notes](docs/BACKEND.md) · [Front-end README](https://github.com/nishanneupane/kinyo-front)

## Authors

- **Nishan Neupane** – [@nishanneupane](https://github.com/nishanneupane)
- **Hikmat Baniya**

Built as a college project (Project VI).

## License

Released under the [MIT License](LICENSE).
