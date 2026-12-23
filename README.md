# Property Revenue Dashboard: debugging notes

Three client reports, five root causes, plus hardening found on the way and clear messages for
when something is wrong. Each fix stays inside the existing structure
(`dashboard.py` → `services/cache.py` → `services/reservations.py` → `core/database_pool.py`).

## Run it

```bash
docker-compose up --build
# Frontend: http://localhost:3000   API docs: http://localhost:8000/docs
```

The database lives in a fresh named volume (`pgdata_rls`), so the schema, seed and row-level
security scripts run on first start, even on a machine that ran this project before. To start
again from the seed: `docker compose down -v`.

Log in as `sunset@propertyflow.com` / `client_a_2024` (Sunset Properties) or
`ocean@propertyflow.com` / `client_b_2024` (Ocean Rentals).

Regression tests (run inside the backend container):

```bash
docker compose exec backend sh -c "pip install -q pytest && python -m pytest tests -q"
```

## What was wrong

### 1. Ocean Rentals: "revenue numbers that belong to another company"

**Root causes**
- The revenue cache key was `revenue:{property_id}`. Property IDs are only unique per tenant:
  `prop-001` is *Beach House Alpha* for Sunset and *Mountain Lodge Beta* for Ocean. Whichever
  client loaded it first filled the cache for 5 minutes, which is why it only happened "sometimes".
- When the database call failed (it always did, see 2), the service returned hard-coded figures
  keyed by property ID only, so every client got the same numbers, including other clients'
  properties (Sunset could read the revenue of Ocean's `prop-004` and `prop-005`).
- The dashboard's property dropdown was hard-coded with all five properties, so every client saw
  every other client's property names, and Ocean's `prop-001` was labelled with Sunset's house.
- A user without a tenant fell into a shared `default_tenant` bucket.

**Fixes**
- Cache key is now `revenue:v2:{tenant_id}:{yyyy-mm|all}:{property_id}`. The period comes before
  the free-text property ID so no ID can collide with a monthly entry, and the version changes
  whenever the cached shape does.
- New `GET /api/v1/dashboard/properties` returns only the signed-in tenant's properties; the
  dashboard loads its dropdown from it.
- No tenant → `403`, never a shared bucket.

### 2. Sunset Properties: March totals don't match their records

**Root causes**
- **The dashboard never read the database.** `DatabasePool` built its URL from
  `settings.supabase_db_*`, which don't exist. The `AttributeError` was swallowed and
  `calculate_total_revenue` fell back to mock figures. Behind it were three more faults:
  `QueuePool` is rejected by async engines, `get_session()` was a coroutine used with
  `async with`, and `requirements.txt` lacked `sqlalchemy[asyncio]` (greenlet). It also built a
  new 20-connection pool on every request.
- **Months were cut in UTC, not in the property's time zone.** `res-tz-1` checks in at
  `2024-02-29 23:30 UTC`, which is 1 March 00:30 in Paris. Counted in UTC it lands in February, so
  March for Beach House Alpha showed **1000.00 / 3 bookings instead of 2250.00 / 4**. The monthly
  calculation also had no `tenant_id` parameter, although its SQL filtered on one.

**Fixes**
- The pool is built once from `DATABASE_URL` (asyncpg driver) and shared; sessions work with
  `async with`; the dependency is declared.
- `month_bounds_utc(year, month, tz)` computes the month in the property's own zone (zoneinfo, so
  DST is handled: March 2024 in Paris is `02-29 23:00Z` to `03-31 22:00Z`), and the monthly query
  is scoped by tenant.
- `/dashboard/summary` takes optional `month` and `year`; the dashboard has a month picker.
- If the database is down the API answers `503`. It never invents numbers again.

### 3. Finance: totals "slightly off by a few cents"

**Root cause:** amounts are `NUMERIC(10,3)` (sub-cent). The API turned the total into a `float`
and the frontend rounded it again with `Math.round(x * 100) / 100`. A float cannot hold most
decimal values exactly: `1475.505` is stored as `1475.50499…`, so it shows `1475.50`, not `1475.51`.

**Fix:** `Decimal` end to end. Sum at full precision, round **once** to cents with
`ROUND_HALF_UP` (`to_money`), and send the amount as a string (`"2250.00"`). The frontend formats
that string for display (`formatMoney`) without turning it back into a float. Summing first matters: `333.333 + 333.333 + 333.334` is
`1000.00`, while rounding each booking first gives `999.99`.

### 4. Hardening found on the way

- **Unknown users got Sunset's tenant.** `TenantResolver.resolve_tenant_id` ended with
  `return "tenant-a"`, so any authenticated email it did not recognise was treated as Sunset. It
  now returns `None`, and the dashboard answers `403`. The other callers already handle `None`.
  The challenge-mode debug account `candidate@propertyflow.com` (it signs in with any password,
  and the static `mock-token-123` resolves to it) was mapped to Sunset too; it now has no tenant.
- **Currency was hard-coded to `USD`.** The summary now reports the reservations' own `currency`,
  and amounts in different currencies are never added together. The response carries `totals`,
  one line per currency (`[{"currency": "EUR", "total_revenue": "800.01", ...}, ...]`). With one
  currency, `total_revenue` and `currency` are filled as before; with several they are `null` and
  the dashboard lists each currency. A booking with no currency counts as `USD`, the column
  default, and codes are compared without case or spaces (`usd`, `USD ` and `USD` are one line).
- **Row-level security was switched on but did nothing.** `schema.sql` enabled RLS with no
  policies, and the app connected as the `postgres` superuser, which bypasses RLS anyway.
  `database/rls.sql` adds an `app_user` role (not a superuser, no `BYPASSRLS`, `SELECT` only)
  and a `tenant_isolation` policy on `properties` and `reservations`. Each request sets
  `app.tenant_id` for its own transaction (`set_config(..., true)`), so a pooled connection never
  carries one tenant into the next request. With no tenant set, no rows are visible. The
  `WHERE tenant_id = …` filters stay in the code; RLS is the second wall if one is ever forgotten.

### 5. What the client sees when something is wrong

Before, every failure showed the same "Failed to load revenue data", after three retries, even
when retrying could not help. Now the API client keeps the HTTP status (`ApiError`), does not
retry `4xx`, and each case gets its own message:

| Case | API | Dashboard |
|---|---|---|
| Account has no company | `403` | Blue note: not linked to a company yet, contact support. No retry. |
| Database down | `503` | Red note: temporarily unavailable, nothing is lost, with a **Try again** button. |
| Bookings in several currencies | `200` + `totals` | One total per currency and an amber note that they are not added together. |
| Half-typed or out-of-range month (Firefox/Safari show a text box) | - | Hint to use `YYYY-MM` between 2000 and 2100; the all-time total is shown until then. |
| Company with no properties | `200 []` | "No properties yet for your company." |

The backend logs each denied (`403`) and failed (`503`) call, and each mixed-currency summary, with
tenant and property (quoted, so a crafted ID cannot forge a log line), so support can see who hit
what. A failed property list also offers Try again; timeouts (`408`) and rate limits (`429`) are
still retried. A slower, older response can no longer
overwrite the property or month picked since.

### Also removed

- A hard-coded "↑ 12%" trend badge on the revenue card (commented in the code as a fake trend
  indicator). A finance dashboard should not show a figure nothing computes.

## Before / after (API, `GET /dashboard/summary`)

| Property | Client | Before | After |
|---|---|---|---|
| prop-001 | Sunset | 1000.0 (3), mock | **2250.00 (4)** |
| prop-001 | Ocean | 1000.0 (3), Sunset's mock | **0.00 (0)** |
| prop-001, March 2024 | Sunset | (not available) | **2250.00 (4)** incl. 1 March in Paris |
| prop-004 | Sunset | 1776.5 (4), Ocean's figures | 0.00, and not in Sunset's list |
| prop-002 | Ocean | 4975.5 (4), Sunset's figures | 0.00, and not in Ocean's list |
| any | `candidate@` debug account | Sunset's figures | `403`, no client data |

## Proof

- `backend/tests/test_revenue_fixes.py`: tests for each root cause. Seven were committed failing
  first (commit `313783d2b`), each for the reason above, and the tenant and currency tests the
  same way (`ab42848d0`). The tenant-guard test came with its fix.
- `backend/tests/test_rls.py`: runs against the compose database, connected as the app connects.
  It checks that another tenant's rows stay hidden even when a query has no tenant filter. Four of
  its five tests failed against the superuser connection (`1d1dafe68`).
- The per-currency, cache-key and debug-account tests were committed failing first (`ddd949144`).
  The two earlier `409` tests were rewritten into breakdown tests when that behaviour changed.
- All 23 tests pass.
- Live check against the seeded database, as both clients, after `docker-compose up --build`. The
  error states were checked in the browser too: database stopped (`503` and Try again), debug
  account (`403`), and a temporary EUR booking on `prop-003` (EUR and USD shown apart).

## Decisions and trade-offs

- **Money as a string in JSON.** `total_revenue` changed from number to string. Its only consumer
  (`RevenueSummary.tsx`) is updated. Integer cents would also work; a string keeps the exact value
  readable and is what most payment APIs do.
- **The default stays "all time"**, and `month`/`year` are optional, so existing callers keep working.
- **A booking belongs to the month of its check-in, in the property's local time.** Splitting a
  stay across months by nights is a revenue-recognition rule for finance to decide, so I did not do it.
- **An error instead of a fallback.** On a finance dashboard, a wrong number is worse than no number.
- **No rebuild.** Same endpoints, services and cache, with one small new endpoint for the dropdown.

## Not done / next

- **Mixed currencies** are shown side by side, not converted. A single converted total needs an
  exchange rate recorded at booking time, which is a finance decision.
- If Redis is down the summary fails with a `500`; it should fall back to the database and log.
- The challenge-mode debug account and `mock-token-123` still authenticate. They now see no client
  data, but both should be removed before anything real runs on this code.
- The `app_user` password is a dev value in `docker-compose.yml`, like the existing `postgres`
  one, and so is the JWT signing key (`SECRET_KEY=debug_challenge_secret`): anyone with this
  repository can sign a valid token. In production both belong in a secret.
- The frontend still sends an `X-Simulated-Tenant` header. The backend ignores it (correctly), but
  it should be removed so nobody ever trusts it.
- Invalidate the revenue cache when a reservation changes; today it can be up to 5 minutes stale.
- Add pytest to the dev dependencies and CI; `node_modules` is committed to the repository.
