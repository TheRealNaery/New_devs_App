# Property Revenue Dashboard: debugging notes

Three client reports, five root causes. Each fix stays inside the existing structure
(`dashboard.py` → `services/cache.py` → `services/reservations.py` → `core/database_pool.py`).

## Run it

```bash
docker-compose up --build
# Frontend: http://localhost:3000   API docs: http://localhost:8000/docs
```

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
- Cache key is now `revenue:{tenant_id}:{property_id}` (plus `:{yyyy-mm}` for a month).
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
`ROUND_HALF_UP` (`to_money`), and send the amount as a string (`"2250.00"`). The frontend displays
that value without rounding it again. Summing first matters: `333.333 + 333.333 + 333.334` is
`1000.00`, while rounding each booking first gives `999.99`.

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

## Proof

- `backend/tests/test_revenue_fixes.py`: tests for each root cause. Seven were committed failing
  first (commit `313783d2b`), each for the reason above. The tenant-guard test came with its fix.
  All eight pass now.
- Live check against the seeded database, as both clients, after a fresh `docker-compose up --build`.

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

- **Currency.** The summary is hard-coded to `USD`, but reservations have a `currency` column.
  Mixed currencies would be summed together. Next: group by currency, or convert at a recorded rate.
- **`TenantResolver.resolve_tenant_id` falls back to `tenant-a`** for any unknown email. It should
  deny instead. I left it, since other endpoints depend on it, but it is the next privacy fix.
- **RLS** is enabled in `schema.sql` with no policies, and the app connects as the superuser, so it
  is bypassed. Next: real policies, with `SET app.tenant_id` per request as defence in depth.
- The frontend still sends an `X-Simulated-Tenant` header. The backend ignores it (correctly), but
  it should be removed so nobody ever trusts it.
- Invalidate the revenue cache when a reservation changes; today it can be up to 5 minutes stale.
- Add pytest to the dev dependencies and CI; `node_modules` is committed to the repository.
