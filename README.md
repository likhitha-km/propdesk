# PropDesk — Property Management Helpdesk CRM (MVP)

PropDesk replaces the Excel ticket log. A helpdesk employee logs a resident's phone call. PropDesk then links the ticket to the resident, unit, lease and property, suggests the category, priority and tone, and assigns it to an available person (or their backup). It tracks response and resolution targets and escalates when they are missed. Managers see everything on a live dashboard, and daily and monthly Excel/PDF reports are produced automatically from the same data.

| Part | Technology |
|---|---|
| Web app | Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS 4, React Query |
| API | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 (async) + asyncpg, Alembic |
| Data | PostgreSQL 16: **one database per organisation** plus a Licence Registry database |
| Cache | Redis 7+ (sessions, licence lookups, rate limiting, dashboard cache); optional |
| Background work | FastAPI BackgroundTasks (ticket analysis) + APScheduler (service-level monitor, scheduled reports) |
| Analysis | Local ONNX Runtime models: RoBERTa (sentiment), DistilBERT-MNLI (zero-shot category), plus a scikit-learn model trained on each organisation's own history |
| Reports | OpenPyXL (Excel), ReportLab (PDF) |

Demo accounts: [DEMO_CREDENTIALS.md](DEMO_CREDENTIALS.md).

## Run it locally

Prerequisites: PostgreSQL 16, Redis, Python 3.12, Node 20+.

```bash
# macOS example
brew install postgresql@16 redis && brew services start postgresql@16 && brew services start redis
psql -d postgres -c "CREATE ROLE propdesk LOGIN CREATEDB PASSWORD 'change-me'"

# API
cd backend
python3.12 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env                       # set PROPDESK_DB_PASSWORD
.venv/bin/python -m scripts.download_models  # ~190 MB, optional (keyword fallback without it)
.venv/bin/python -m scripts.manage migrate
.venv/bin/python -m scripts.manage seed-demo
.venv/bin/python -m scripts.manage import-history --customer lakeview --property SOR --file ../../Sample_Tickets.csv           # check only
.venv/bin/python -m scripts.manage import-history --customer lakeview --property SOR --file ../../Sample_Tickets.csv --commit  # import
.venv/bin/uvicorn app.main:app --port 8000

# Web app (second terminal, repository root)
npm install
cp .env.example .env.local                 # PROPDESK_API_URL=http://localhost:8000
npm run dev                                # http://localhost:3000
```

Sign in with any account from [DEMO_CREDENTIALS.md](DEMO_CREDENTIALS.md). The demo password is for local demonstrations only.

**Sample data:** the company's `Sample_Tickets.csv` is not included in this repository. To load the sample property and its ticket history, place the file in the folder that *contains* this repository (the commands above read `../../Sample_Tickets.csv` from `backend/`). The backend tests need it in the same place.

### Tests

```bash
cd backend && .venv/bin/python -m pytest      # 24 end-to-end workflow tests against real PostgreSQL databases
npm test && npm run typecheck && npm run build # web app
```

The backend tests create their own databases (`propdesk_test_*`) and use Redis database 15. They cover the whole Phase 1 story:

- logging a call and linking it to CRM records
- category, sentiment and urgency analysis, and what happens when analysis fails
- primary and backup allocation, declining a ticket, reassigning and correcting it
- the ticket lifecycle
- service-level breaches, escalation levels 1 and 2, and alerts
- dashboard figures matching report figures, and Excel/PDF downloads
- the historical import: re-run safety and error reporting
- role permissions, property scoping, cross-organisation isolation, and expired licences

### Management commands (`backend/`)

| Command | Purpose |
|---|---|
| `python -m scripts.manage migrate` | Upgrade the registry and every organisation database |
| `python -m scripts.manage provision --id acme --name "Acme Homes" --admin-email … --admin-name …` | New organisation = new database + registry entry |
| `python -m scripts.manage import-history --customer … --property CODE --file … [--commit]` | One-time ticket log import |
| `python -m scripts.manage monitor` / `reports` | Run the service-level monitor or the scheduled reports once |
| `python -m scripts.manage seed-demo [--reset]` | Demo organisations |

## Scope

**In the MVP:**

- staff-logged tickets linked to resident, unit, lease and property
- automatic category, sentiment and urgency
- configurable allocation with backups and a team pool
- service-level tracking and two-level escalation
- in-app alerts
- a manager dashboard
- automated daily and monthly reports (Excel and PDF)
- a one-time Excel history import
- configurable roles, multi-organisation isolation and licence checks

**Deliberately not built** (excluded by the approved scope): email/SMS notifications, payments or billing, vendor work orders, voice transcription, multi-language sentiment, and resident self-service. The UI shows no placeholders for these.

## Repository layout

```
app/                Next.js pages (app router). (app)/ holds signed-in pages
components/         Shell, UI primitives, charts, settings tabs
lib/                API client, types, formatting, React Query hooks
backend/app/        FastAPI modular monolith
  core/             config-driven auth context, permissions, security, cache
  db/               registry + per-organisation database access, migrations runner
  modules/          auth, tickets, crm, allocation, sla, notifications, dashboard, analytics, reports, migration, admin, platform, ai/
  jobs/             background scheduler
backend/migrations/ Alembic: registry/ and tenant/ environments
backend/scripts/    manage.py, demo_seed.py, download_models.py
backend/tests/      end-to-end workflow tests
```
