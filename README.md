# PropDesk

PropDesk is a helpdesk CRM for property management companies. It replaces the Excel sheet that the helpdesk team uses today to log resident calls.

When a resident calls, a helpdesk executive logs the call in PropDesk. The ticket is linked to the resident, unit, lease and property. PropDesk then suggests a category, priority and sentiment, and assigns the ticket to the right person, or to their backup if they are away. Response and resolution targets are tracked, and tickets are escalated when targets are missed. Managers get a live dashboard, and daily and monthly reports (Excel and PDF) are generated automatically from the same data.

## Contents

- [Tech stack](#tech-stack)
- [Design documents](#design-documents)
- [How it works](#how-it-works)
- [Running it locally](#running-it-locally)
- [Configuration](#configuration)
- [Integrating with the API](#integrating-with-the-api)
- [API reference](#api-reference)
- [Roles and permissions](#roles-and-permissions)
- [Deploying to production](#deploying-to-production)
- [Tests](#tests)
- [Management commands](#management-commands)
- [Project layout](#project-layout)
- [Scope](#scope)

## Tech stack

| Part | Technology |
|---|---|
| Web app | Next.js 16 (App Router), React 19, TypeScript, Tailwind CSS 4, React Query |
| API | Python 3.12, FastAPI, Pydantic v2, SQLAlchemy 2 (async) with asyncpg, Alembic |
| Database | PostgreSQL 16. One database per organisation, plus a shared Licence Registry database |
| Cache | Redis 7 or later for sessions, licence lookups, rate limiting and dashboard caching. Optional: the API falls back to in-process caching without it |
| Background work | FastAPI BackgroundTasks for ticket analysis, APScheduler for the SLA monitor and scheduled reports |
| Ticket analysis | Local ONNX Runtime models: RoBERTa for sentiment, DistilBERT MNLI for zero-shot category, and a scikit-learn model trained on each organisation's own ticket history. Nothing is sent to an outside service |
| Reports | OpenPyXL for Excel, ReportLab for PDF |

## Design documents

The design this build follows is in the `design` folder:

- [High level design](design/high-level-design.png): the ten layers, from the call being logged through to automated reports.
- [Low level design](design/low-level-design.png): the end to end flow for a single ticket.

A few places where the build differs from the design, and why:

| Design | What was built | Why |
|---|---|---|
| Shared schema with row level security | One database per organisation | Follows the company's multi-tenant standard |
| Redis cache for staff availability | Availability is read from PostgreSQL inside the allocation transaction | A stale cache could assign work to someone who has just gone on leave |
| WebSocket live updates and email alerts | In-app alerts, with screens refreshing every 20 to 30 seconds | Email is outside the MVP scope, and polling needs no extra infrastructure |
| Four level category tree | Two levels (category and sub-category) | The company's ticket data has two levels and there is no labelled data for four |
| SLA check every 5 minutes | Every 60 seconds by default, configurable | Alerts arrive sooner. Set `PROPDESK_SLA_CHECK_INTERVAL_S=300` to match the design |
| Business hours SLA calendars | 24x7 clocks, with time on hold excluded | Business hour rules were not provided. Targets are configurable per priority and category |

## How it works

### Ticket flow

1. A helpdesk executive logs the call (`POST /api/v1/tickets`). The API checks that the unit, resident, lease and common area all belong to the chosen property, fills in the active lease, gives the ticket a number per property (for example `SOR-00101`) and returns `201` straight away.
2. In the background, PropDesk analyses the text for category, sentiment and urgency and stores every result. It then applies the service level targets and runs the allocation engine.
3. If analysis fails, the monitor retries it up to three times. After that the ticket carries on with what the executive entered and is flagged for a category check. Creating a ticket never waits on analysis.
4. Staff work the ticket through `new`, `assigned`, `in_progress`, `on_hold`, `resolved` and `closed`. Tickets can also be `reopened`, `cancelled` or marked `duplicate`. Every change is written to an append-only history.
5. Every 60 seconds the monitor marks breaches, sends "due soon" alerts and escalates. Level 1 goes to property management, on a breach or after two negative interactions in a row. Level 2 goes organisation wide when level 1 is not acknowledged in time. It also auto-closes resolved tickets after a set number of days.
6. Every 15 minutes the scheduler checks whether the previous day's or month's reports are due, and creates them after the organisation's local report hour.

### Allocation

The most specific active rule wins: property plus sub-category, then property plus category, then property only, then the same three without a property. For each rule PropDesk tries the primary contact, then the backups in order, then the team pool (least busy first). A person is only picked if they are active, cover the property, are available right now, are under their workload limit and have not already declined the ticket. If nobody fits, the ticket waits in the unassigned queue and managers are alerted.

Each decision is saved with a plain explanation, for example "Venkatesh B is on leave. Assigned to backup Mahesh Naik."

### Multi-tenancy and licences

- Each organisation has its own database (`propdesk_cust_<id>`). There is no organisation column on business tables because the data is physically separate.
- The organisation comes from the signed-in session, never from request input.
- The licence is checked on every request (cached for 60 seconds). An expired or suspended licence blocks the whole organisation with `LICENCE_EXPIRED`. Licences also control the number of properties and users, and which modules are switched on (`ai`, `reports`, `migration`).
- Adding a customer means creating one new database and one Licence Registry entry. Existing customers are not touched.

## Running it locally

You need PostgreSQL 16, Redis, Python 3.12 and Node 20 or later.

### 1. Database and Redis (macOS example)

```bash
brew install postgresql@16 redis
brew services start postgresql@16
brew services start redis
psql -d postgres -c "CREATE ROLE propdesk LOGIN CREATEDB PASSWORD 'change-me'"
```

The `propdesk` role needs `CREATEDB`, because a new database is created whenever an organisation is added.

### 2. API

```bash
cd backend
python3.12 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env                           # set PROPDESK_DB_PASSWORD
.venv/bin/python -m scripts.download_models    # about 190 MB, optional
.venv/bin/python -m scripts.manage migrate
.venv/bin/python -m scripts.manage seed-demo
.venv/bin/uvicorn app.main:app --port 8000
```

Without the downloaded models, analysis falls back to keyword matching and everything else works the same. Interactive API docs are at http://localhost:8000/api/docs when `PROPDESK_ENV` is not `production`.

**Sample ticket history (optional).** `Sample_Tickets.csv` holds company data, so it is not in this repository. If you have it, put it in the folder that contains this repository and run, from `backend`:

```bash
.venv/bin/python -m scripts.manage import-history --customer lakeview --property SOR --file ../../Sample_Tickets.csv           # check only
.venv/bin/python -m scripts.manage import-history --customer lakeview --property SOR --file ../../Sample_Tickets.csv --commit  # import
```

### 3. Web app

In a second terminal, from the repository root:

```bash
npm install
cp .env.example .env.local      # PROPDESK_API_URL=http://localhost:8000
npm run dev
```

Open http://localhost:3000 and sign in with any account from [DEMO_CREDENTIALS.md](DEMO_CREDENTIALS.md). The demo password is for local use only.

## Configuration

### API (`backend/.env`)

All variables start with `PROPDESK_`.

| Variable | Default | Notes |
|---|---|---|
| `ENV` | `development` | `development`, `test` or `production`. Production turns off the API docs |
| `DB_HOST` / `DB_PORT` | `localhost` / `5432` | |
| `DB_USER` / `DB_PASSWORD` | `propdesk` / empty | User needs `CREATEDB` |
| `REGISTRY_DB` | `propdesk_registry` | Licence Registry database |
| `CUSTOMER_DB_PREFIX` | `propdesk_cust_` | Organisation databases are named `<prefix><organisation id>` |
| `DB_POOL_SIZE` / `DB_MAX_OVERFLOW` | `5` / `5` | Per organisation database. Lower these and put PgBouncer in front if you host many organisations |
| `REDIS_URL` | `redis://localhost:6379/0` | |
| `COOKIE_SECURE` | `false` | Must be `true` behind HTTPS |
| `SESSION_TTL_HOURS` | `12` | |
| `ALLOWED_ORIGINS` | `["http://localhost:3000"]` | JSON list. Only needed if a browser calls the API directly rather than through the web app |
| `LOGIN_RATE_LIMIT` / `LOGIN_RATE_WINDOW_S` | `10` / `900` | Sign-in attempts per IP and email |
| `LOCKOUT_THRESHOLD` / `LOCKOUT_MINUTES` | `8` / `15` | Failed sign-ins before a temporary lock |
| `SCHEDULER_ENABLED` | `true` | SLA monitor and scheduled reports |
| `SLA_CHECK_INTERVAL_S` | `60` | |
| `REPORT_HOUR_LOCAL` | `7` | Scheduled reports are created after this hour, in each organisation's time zone |
| `AI_ENABLED` | `true` | Set `false` to skip model analysis |
| `MAX_UPLOAD_MB` | `10` | History import file size limit |

### Web app (`.env.local`)

| Variable | Notes |
|---|---|
| `PROPDESK_API_URL` | Where the web app forwards `/api` requests. Server side only; the browser never sees it |

## Integrating with the API

All business endpoints are under `/api/v1`. The full OpenAPI schema is served at `/api/openapi.json`.

### Signing in and sessions

PropDesk uses cookie sessions with a CSRF token.

1. `POST /api/v1/auth/login` with `{"email": "...", "password": "..."}`. The response sets two cookies:
   - `pd_session`: httpOnly session token.
   - `pd_csrf`: readable CSRF token.
2. Send both cookies on every request.
3. On every `POST`, `PUT`, `PATCH` and `DELETE`, also send the `pd_csrf` value in an `X-CSRF-Token` header. Without it the API returns `403` with code `CSRF`.
4. If the login response has `"must_change_password": true`, call `POST /api/v1/auth/password` before anything else.
5. `POST /api/v1/auth/logout` ends the session.

Example with curl:

```bash
curl -c jar -H 'Content-Type: application/json' \
  -d '{"email":"priya.sharma@lakeview.example","password":"PropDesk@2026"}' \
  http://localhost:8000/api/v1/auth/login

CSRF=$(awk '$6=="pd_csrf"{print $7}' jar)

curl -b jar -H 'Content-Type: application/json' -H "X-CSRF-Token: $CSRF" \
  -d '{"property_id":1,"unit_id":1,"caller_name":"Abdul Bhat","subject":"Kitchen sink leaking","description":"Water pooling under the kitchen sink since morning."}' \
  http://localhost:8000/api/v1/tickets
```

The easiest setup is to serve the web app and API under one domain, with the web app forwarding `/api` (this is what `next.config.ts` does). The cookies then stay first-party and no CORS setup is needed. If your platform calls the API from a different origin, add that origin to `PROPDESK_ALLOWED_ORIGINS` and send requests with credentials.

### Errors

Every error has the same shape:

```json
{ "error": { "code": "INVALID", "message": "Choose the unit or the common area the issue is about.", "field": "unit_id" } }
```

`message` is written for end users and is safe to show as is. `field` only appears on validation errors. Codes you will see most often:

| Status | Code | Meaning |
|---|---|---|
| 401 | `BAD_CREDENTIALS`, `NOT_SIGNED_IN` | Wrong sign-in details, or no valid session |
| 403 | `FORBIDDEN`, `CSRF`, `LICENCE_EXPIRED`, `LICENCE_LIMIT` | Missing permission, missing CSRF header, licence ended, or licence limit reached |
| 404 | `NOT_FOUND` | Not found, or outside the caller's properties |
| 409 | `CONFLICT`, `INVALID_TRANSITION`, `DUPLICATE_LAYOUT` | The action clashes with the current state |
| 422 | `INVALID` | Request failed validation |
| 423 | `ACCOUNT_LOCKED` | Too many failed sign-ins |
| 429 | `TOO_MANY_ATTEMPTS` | Sign-in rate limit |
| 500 | `SERVER_ERROR` | Logged on the server; no internal details are returned |

### Lists and pagination

List endpoints take `page` (from 1) and `page_size` (up to 100) and return:

```json
{ "total": 132, "page": 1, "page_size": 25, "items": [ ... ] }
```

Filters that accept several values are sent as repeated query parameters, for example `?status=new&status=assigned`.

### Values to know

| Field | Values |
|---|---|
| Ticket status | `new`, `assigned`, `in_progress`, `on_hold`, `reopened`, `resolved`, `closed`, `cancelled`, `duplicate` |
| Priority | `Urgent`, `High`, `Normal`, `Low` |
| Ticket actions | `take`, `start`, `hold`, `resume`, `resolve`, `close`, `reopen`, `cancel`, `duplicate` |
| Comment kind | `reply`, `note` |
| Staff availability | `available`, `busy`, `on_leave`, `off_duty` |
| Report format | `xlsx`, `pdf` |

`GET /api/v1/tickets/{number}` includes the actions the current user is allowed to take on that ticket, so a client can show only those.

## API reference

Every endpoint below has been tested against a running server. Paths are relative to `/api/v1`, except health.

### Health
| Method | Path | Purpose |
|---|---|---|
| GET | `/api/health` | Liveness check, plus whether the analysis models are loaded. No sign-in needed |

### Auth
| Method | Path | Purpose |
|---|---|---|
| POST | `/auth/login` | Sign in |
| POST | `/auth/logout` | Sign out |
| GET | `/auth/me` | Current user, organisation, permissions and properties |
| POST | `/auth/password` | Change own password |
| POST | `/auth/switch` | Switch organisation, for accounts that belong to more than one |

### Tickets
| Method | Path | Purpose |
|---|---|---|
| GET | `/tickets` | Search and filter tickets |
| POST | `/tickets` | Log a call |
| GET | `/tickets/counts` | Queue counts for the sidebar |
| GET | `/tickets/{number}` | Full ticket with history, comments and allowed actions |
| PATCH | `/tickets/{number}` | Edit call details and links |
| POST | `/tickets/{number}/actions` | Move through the lifecycle |
| POST | `/tickets/{number}/comments` | Add a reply or internal note |
| POST | `/tickets/{number}/assign` | Assign by hand, or return to the queue |
| POST | `/tickets/{number}/auto-assign` | Run allocation again |
| POST | `/tickets/{number}/decline` | Decline an assigned ticket |
| PATCH | `/tickets/{number}/classification` | Change category, sub-category or priority |
| POST | `/tickets/{number}/escalation/acknowledge` | Acknowledge an escalation |
| POST | `/analysis/preview` | Suggest category, sentiment and urgency for text before saving |
| GET | `/decline-reasons` | Active decline reasons |

### Properties, residents and leases
| Method | Path | Purpose |
|---|---|---|
| GET, POST | `/properties` | List or add properties |
| PUT | `/properties/{property_id}` | Update a property |
| GET, POST | `/properties/{property_id}/units` | List or add units |
| GET, POST | `/properties/{property_id}/common-areas` | List or add common areas |
| GET, POST | `/residents` | Search or add residents |
| GET, PUT | `/residents/{resident_id}` | Resident profile, or update it |
| POST | `/leases` | Start a lease |
| POST | `/leases/{lease_id}/end` | End a lease |

### Allocation and service levels
| Method | Path | Purpose |
|---|---|---|
| GET, POST | `/allocation-rules` | List or add rules |
| PUT, DELETE | `/allocation-rules/{rule_id}` | Update or remove a rule |
| POST | `/allocation/preview` | Show who would get a ticket, and why |
| GET, PUT | `/sla-policies` | Read or replace response and resolution targets |

### Staff, roles and organisation settings
| Method | Path | Purpose |
|---|---|---|
| GET, POST | `/staff` | List or add staff. A new account gets a temporary password |
| PUT | `/staff/{user_id}` | Update staff, or deactivate with `active: false` |
| PATCH | `/staff/{user_id}/availability` | Set leave or busy status, optionally moving unstarted tickets |
| POST | `/staff/{user_id}/reset-password` | Issue a new temporary password |
| GET, POST | `/roles` | List or add roles |
| PUT, DELETE | `/roles/{role_id}` | Update or remove a role |
| GET, POST | `/departments` | List or add departments |
| PUT | `/departments/{dept_id}` | Update a department |
| GET, POST | `/categories` | List or add categories and sub-categories |
| PUT | `/categories/{cat_id}` | Update a category |
| GET, PUT | `/settings` | Organisation settings |
| GET, POST | `/settings/decline-reasons` | All decline reasons, or add one |
| PUT | `/settings/decline-reasons/{reason_id}` | Update a decline reason |
| GET | `/audit` | Configuration change history |
| GET | `/smart-assist` | How well suggestions match what staff choose |
| POST | `/smart-assist/retrain` | Retrain the organisation's category model |

### Alerts, dashboard and reports
| Method | Path | Purpose |
|---|---|---|
| GET | `/notifications` | In-app alerts |
| POST | `/notifications/read` | Mark some or all alerts as read |
| GET | `/dashboard` | Manager dashboard figures. Filters: `start`, `end`, `property_id`, `category_id`, `priority`, `status`, `assignee_id`, `sentiment` (comma separated for several values) |
| GET | `/reports` | Generated reports |
| POST | `/reports/generate` | Create a daily, monthly or custom report now |
| GET | `/reports/{report_id}/download?format=xlsx` | Download as Excel or PDF |
| GET | `/reports/setup` | Report options, saved layouts and schedule |
| POST | `/reports/layouts` | Save a report layout |
| PUT, DELETE | `/reports/layouts/{layout_id}` | Update or remove a layout |
| PUT | `/reports/schedule` | Choose which reports run automatically |

### History import
| Method | Path | Purpose |
|---|---|---|
| POST | `/imports/validate` | Upload an .xlsx or .csv file (multipart: `property_id`, `file`) and check it |
| GET | `/imports` | Past imports |
| GET | `/imports/{job_id}` | Row by row results |
| POST | `/imports/{job_id}/commit` | Import a checked file. Safe to run again |

### Platform (platform admins only)
| Method | Path | Purpose |
|---|---|---|
| GET, POST | `/platform/customers` | List organisations, or add one. Adding creates its database and first admin |
| PUT | `/platform/customers/{customer_id}/licence` | Renew or change a licence |

## Roles and permissions

Roles belong to each organisation and can be renamed, edited, added and removed. A new organisation starts with Organisation Administrator, Regional Manager, Property Manager, Helpdesk Executive and Field Staff. Each role has a set of permissions and covers either every property or only assigned ones.

Permission keys: `tickets.create`, `tickets.edit`, `tickets.work`, `tickets.assign`, `tickets.reclassify`, `tickets.close`, `tickets.view_all`, `residents.view`, `residents.manage`, `dashboard.view`, `alerts.escalations`, `reports.view`, `reports.customise`, `reports.configure`, `allocation.manage`, `staff.manage`, `roles.manage`, `settings.manage`, `history.import`, `audit.view`.

Every check happens on the server. The web app only hides what the server would refuse anyway. The owner role always keeps staff, role and settings management, nobody can grant more access than they have, and a role that still has members cannot be removed.

## Deploying to production

- Set `PROPDESK_ENV=production` and `PROPDESK_COOKIE_SECURE=true`, and serve everything over HTTPS.
- Use a strong database password and keep `.env` files out of version control (they are already in `.gitignore`).
- Build the web app with `PROPDESK_API_URL` set to the API's internal address, then run `npm run build` and `npm start`. The `/api` forwarding is fixed at build time.
- Run the API with `uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 2` (or behind gunicorn). Several API instances can run at once: the monitor uses PostgreSQL advisory locks so each job runs only once.
- Behind a reverse proxy, have it send `X-Forwarded-For $proxy_add_x_forwarded_for`. The web app passes it on, and uvicorn trusts it from `127.0.0.1` by default. If the web app runs on a different host from the API, set `FORWARDED_ALLOW_IPS` on the API to the web app's address, so sign-in limits and sign-in logs use the real client address.
- Create a platform administrator with `python -m scripts.manage platform-admin --email ... --name ...` to manage organisations and licences from the web app.
- Run `python -m scripts.manage migrate` on every deploy. It upgrades the registry and every organisation database.
- Download the analysis models once on each API host (`python -m scripts.download_models`), or set `PROPDESK_AI_ENABLED=false`.
- Redis is recommended in production so sessions, rate limits and caches are shared between instances.
- With many organisations, put PgBouncer in front of PostgreSQL and lower `PROPDESK_DB_POOL_SIZE`.

## Tests

```bash
cd backend && .venv/bin/python -m pytest              # 27 end to end tests against real PostgreSQL databases
npm test && npm run typecheck && npm run build        # web app
```

The backend tests create their own databases (`propdesk_test_*`), use Redis database 15 and need `Sample_Tickets.csv` in the folder that contains this repository. They cover:

- logging a call and linking it to CRM records
- category, sentiment and urgency analysis, including when analysis fails
- primary and backup allocation, declining, reassigning and correcting a ticket
- the full ticket lifecycle
- service level breaches, escalation levels 1 and 2, and alerts
- dashboard figures matching report figures, and Excel and PDF downloads
- multi-value filters, report layouts and scheduled reports
- the history import, including running it twice and error reporting
- role permissions, property scoping, isolation between organisations, and expired licences

## Management commands

Run these from `backend` with `.venv/bin/python -m scripts.manage <command>`.

| Command | Purpose |
|---|---|
| `migrate` | Upgrade the registry and every organisation database |
| `provision --id acme --name "Acme Homes" --admin-email ... --admin-name ...` | Add an organisation (new database plus registry entry) |
| `platform-admin --email ... --name ...` | Create a platform administrator for the organisations and licences console, or give an existing account that access |
| `import-history --customer ... --property CODE --file ... [--commit]` | One-time import of the old ticket log |
| `monitor` | Run the SLA monitor once |
| `reports` | Run the scheduled reports once |
| `seed-demo [--reset]` | Create the demo organisations |

## Project layout

```
app/                  Next.js pages. app/(app)/ holds the signed-in screens
components/           Shell, UI pieces, charts, settings tabs
lib/                  API client, types, formatting, React Query hooks
design/               High level and low level design diagrams
backend/app/
  core/               Auth context, permissions, security, caching, errors
  db/                 Registry and per-organisation database access
  modules/            auth, tickets, crm, allocation, sla, notifications, dashboard,
                      analytics, reports, migration, admin, platform, ai
  jobs/               Background scheduler
backend/migrations/   Alembic, with separate registry and tenant environments
backend/scripts/      manage.py, demo_seed.py, download_models.py
backend/tests/        End to end tests
```

## Scope

**Included in the MVP**

- Staff-logged tickets linked to resident, unit, lease and property
- Automatic category, sentiment and urgency
- Configurable allocation with backups and a team pool
- Service level tracking and two-level escalation
- In-app alerts
- Manager dashboard
- Automatic daily and monthly reports (Excel and PDF) with configurable sections, columns, formats, filters and saved layouts
- One-time import of the old Excel ticket log
- Configurable roles, isolation between organisations and licence checks

**Not included** (outside the agreed scope): email and SMS notifications, payments and billing, vendor work orders, voice transcription, sentiment in languages other than English, and resident self-service. The app has no placeholder screens for these.
