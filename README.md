# Secure BI Copilot

An executive BI copilot for multi-tenant companies. Leaders ask a business question in natural
language (English or Vietnamese); a LangGraph workflow drafts one read-only SQL query, the server
enforces tenant isolation and role permissions, and the answer is grounded only in the returned rows.

| Part | Stack |
| --- | --- |
| `secure-bi-copilot-be/` | FastAPI, LangGraph + LangChain OpenAI, SQLAlchemy, sqlglot, PostgreSQL, Redis |
| `secure-bi-copilot-fe/` | Next.js 16 (App Router), React 19, Tailwind CSS 4, ECharts |

## How a question is answered

1. **Screening** – the prompt is checked for injection attempts (English and Vietnamese patterns) and
   the per-user API quota.
2. **Relevance + SQL draft** – the model sees only the tables its role may use and returns one
   `SELECT`, or says the question is out of scope.
3. **SQL guard** (`app/sql_guard.py`) – the draft must be a single read-only `SELECT` over the role's
   catalog, with no server functions (`pg_*`, `set_config`, `dblink`, …), locks, `SELECT INTO`,
   schema-qualified tables or extra parameters. Every table reference is then rewritten into a
   subquery filtered by the server-bound `:tenant_id` (child tables such as `order_items` or
   `payroll` through their parent), and a row limit is applied. A model cannot widen the tenant scope
   by writing its own filter.
4. **Execution** – the query runs as `secure_bi_reader` in a read-only transaction with a statement
   timeout. Rows are streamed from a server-side cursor and stop at `MAX_QUERY_ROWS` or
   `MAX_RESULT_BYTES`, and functions that can build huge values (`repeat`, `lpad`,
   `generate_series`, …) are rejected. PostgreSQL row-level security limits that role to `app.tenant_id`, so isolation holds
   even if the guard were bypassed. Failed SQL goes back to the model for up to two repairs.
5. **Grounded answer + audit** – the model writes the summary from the rows; the outcome, repair
   count, row count and tables read are written to `copilot_audit_events`.

Every model call is charged to a Redis quota per tenant, user and model, and smoothed by a
per-worker token bucket.

### Roles

| Role | Data | Admin pages |
| --- | --- | --- |
| `sales_manager` | orders, order items, products, customers, payments, shipments, returns | – |
| `operations_manager` | inventory, warehouses, products, support tickets | – |
| `hr_manager` | employees, payroll | – |
| `security_admin` | sales + operations (no payroll) | data source, invite sales/operations/security roles |
| `tenant_admin` | everything | data source, invite any role |

## Run it with Docker Compose

```bash
cp .env.example .env      # set POSTGRES_PASSWORD, SECURE_BI_READER_PASSWORD and OPENAI_API_KEY
docker compose up --build
```

- Web app: http://localhost:3000
- API docs: http://localhost:8000/docs

The database is created from `secure-bi-copilot-be/db/init/` on first start: the schema, row-level
security, the `secure_bi_reader` role and demo data for two tenants (Northstar Retail and Bluepeak
Outdoor). Each tenant has one user per role, named `<role>.<tenant>@example.test`, for example
`tenant_admin.northstar@example.test` or `hr_manager.bluepeak@example.test`. With
`DEMO_ACCOUNTS_ENABLED=true` (set in Compose) they all sign in with the password `Demo!2026`.
"Register company" is hidden unless `SELF_REGISTRATION_ENABLED=true`.

To start again from an empty database: `docker compose down --volumes`.

## Run the parts separately

Backend (Python 3.12, with PostgreSQL and Redis from Compose: `docker compose up postgres redis`):

```bash
cd secure-bi-copilot-be
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env      # set OPENAI_API_KEY
uvicorn app.main:app --reload
```

Frontend (Node.js 20.9 or newer):

```bash
cd secure-bi-copilot-fe
cp .env.example .env.local
npm ci
npm run dev
```

## Tests and checks

```bash
cd secure-bi-copilot-be
ruff check . && ruff format --check .
pytest                     # unit tests only
# Integration tests need a database built from db/init:
TEST_DATABASE_URL=postgresql+psycopg://secure_bi:secure_bi@localhost:5432/secure_bi_demo \
TEST_ANALYTICS_DATABASE_URL=postgresql+psycopg://secure_bi_reader:secure_bi_reader@localhost:5432/secure_bi_demo \
pytest

cd ../secure-bi-copilot-fe
npm run lint && npm run typecheck && npm run build
```

GitHub Actions runs all of this on every pull request, audits dependencies, then builds the Docker
images and smoke-tests the whole Compose stack. Dependabot opens grouped weekly updates for pip,
npm, Docker images and Actions.

## Configuration

Backend settings come from environment variables (see `secure-bi-copilot-be/.env.example`).

| Variable | Default | Purpose |
| --- | --- | --- |
| `APP_ENV` | `development` | `production` requires `AUTH_SECRET` and a separate `ANALYTICS_DATABASE_URL`, and forbids demo accounts |
| `AUTH_SECRET` | – | HMAC key for session tokens, 32+ random characters (`openssl rand -hex 32`) |
| `OPENAI_API_KEY`, `OPENAI_MODEL` | –, `gpt-5-mini` | Model used by the DAG |
| `DATABASE_URL` | owner role | Auth, audit and start-up migration |
| `ANALYTICS_DATABASE_URL` | `DATABASE_URL` in development | Read-only role for model SQL (`secure_bi_reader`); required in production |
| `REDIS_URL` | `redis://redis:6379/0` | Shared rate limits; empty uses a per-process fallback |
| `FRONTEND_ORIGIN` | localhost:3000 | Comma-separated CORS origins |
| `DEMO_ACCOUNTS_ENABLED` | `false` | Give seeded `@example.test` users the demo password |
| `SELF_REGISTRATION_ENABLED` | `false` | Show and allow "Register company" (no email verification) |
| `MAX_QUERY_ROWS`, `MAX_RESULT_BYTES`, `QUERY_TIMEOUT_SECONDS` | `500`, `2000000`, `20` | Row cap, result size cap and statement timeout |
| `API_RATE_LIMIT_PER_MINUTE`, `AUTH_RATE_LIMIT_PER_MINUTE`, `LLM_RATE_LIMIT_PER_MINUTE` | `60`, `10`, `10` | Quotas |

Frontend: `NEXT_PUBLIC_API_BASE_URL` and `NEXT_PUBLIC_SHOW_DEMO_LOGIN` (both inlined at build time).

## Before a real deployment

This is a teaching and portfolio project. Things to add before production use:

- Session tokens live in `localStorage` and cannot be revoked before they expire (8 hours). An
  HttpOnly cookie session with server-side revocation would be stronger.
- Invited users get a password chosen by the administrator; a one-time invitation link is better.
- "Register company" does not verify the email address. Keep `SELF_REGISTRATION_ENABLED=false`
  unless sign-up is limited some other way, or add email verification first.
- Sign-in rate limiting uses the client IP seen by the API. Behind a proxy, configure trusted proxy
  headers so the real client IP is used.
- Prompt screening is pattern based. The SQL guard, role catalog and row-level security are the real
  controls; keep them in place when changing prompts.
