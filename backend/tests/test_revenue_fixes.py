"""Regression tests for the revenue dashboard bugs reported by Sunset Properties,
Ocean Rentals and the finance team."""
import asyncio
from datetime import datetime, timezone
from decimal import Decimal

from app.core.database_pool import DatabasePool
from app.models.auth import AuthenticatedUser
from app.services import cache as cache_module
from app.services import reservations


class FakeRedis:
    """In-memory stand-in for the async Redis client."""

    def __init__(self):
        self.store = {}

    async def get(self, key):
        return self.store.get(key)

    async def setex(self, key, ttl, value):
        self.store[key] = value


def _user(tenant_id):
    return AuthenticatedUser(
        id=f"user-{tenant_id}",
        email=f"{tenant_id}@example.com",
        permissions=[],
        cities=[],
        is_admin=False,
        tenant_id=tenant_id,
    )


# --- Ocean Rentals: "revenue numbers that belong to another company" ---------

def test_revenue_cache_is_scoped_per_tenant(monkeypatch):
    monkeypatch.setattr(cache_module, "redis_client", FakeRedis())

    async def fake_total(property_id, tenant_id):
        totals = {"tenant-a": "2250.000", "tenant-b": "0.00"}
        return {
            "property_id": property_id,
            "tenant_id": tenant_id,
            "total": totals[tenant_id],
            "currency": "USD",
            "count": 0,
        }

    monkeypatch.setattr(reservations, "calculate_total_revenue", fake_total)

    # Both tenants own a property called prop-001.
    a = asyncio.run(cache_module.get_revenue_summary("prop-001", "tenant-a"))
    b = asyncio.run(cache_module.get_revenue_summary("prop-001", "tenant-b"))

    assert a["tenant_id"] == "tenant-a"
    assert b["tenant_id"] == "tenant-b"
    assert b["total"] == "0.00"


# --- Sunset Properties: totals don't match their records -------------------

def test_database_pool_initializes_from_database_url():
    pool = DatabasePool()
    asyncio.run(pool.initialize())

    assert pool.session_factory is not None
    assert pool.engine.url.drivername == "postgresql+asyncpg"


def test_database_pool_session_is_async_context_manager():
    pool = DatabasePool()

    async def open_session():
        await pool.initialize()
        async with pool.get_session() as session:
            return session is not None

    assert asyncio.run(open_session())


def test_march_bounds_use_property_timezone():
    start, end = reservations.month_bounds_utc(2024, 3, "Europe/Paris")

    # Paris is UTC+1 in winter and moves to UTC+2 on 31 March 2024.
    assert start == datetime(2024, 2, 29, 23, 0, tzinfo=timezone.utc)
    assert end == datetime(2024, 3, 31, 22, 0, tzinfo=timezone.utc)

    # res-tz-1 checks in at 2024-02-29 23:30 UTC = 1 March 00:30 in Paris.
    check_in = datetime(2024, 2, 29, 23, 30, tzinfo=timezone.utc)
    assert start <= check_in < end


def test_december_bounds_roll_over_the_year():
    start, end = reservations.month_bounds_utc(2024, 12, "America/New_York")

    assert start == datetime(2024, 12, 1, 5, 0, tzinfo=timezone.utc)
    assert end == datetime(2025, 1, 1, 5, 0, tzinfo=timezone.utc)


# --- Finance: totals "slightly off by a few cents" ---------------------------

def test_dashboard_rounds_money_half_up_without_floats(monkeypatch):
    from app.api.v1 import dashboard

    async def fake_summary(property_id, tenant_id, month=None, year=None):
        return {
            "property_id": property_id,
            "tenant_id": tenant_id,
            "total": "1475.505",
            "currency": "USD",
            "count": 1,
        }

    monkeypatch.setattr(dashboard, "get_revenue_summary", fake_summary)

    result = asyncio.run(
        dashboard.get_dashboard_summary(property_id="prop-002", current_user=_user("tenant-a"))
    )

    # float(1475.505) is 1475.50499..., which rounds down to 1475.50.
    assert result["total_revenue"] == "1475.51"


def test_sub_cent_amounts_are_summed_before_rounding():
    # prop-001 in March: 333.333 + 333.333 + 333.334 must be 1000.00, not 999.99.
    amounts = [Decimal("333.333"), Decimal("333.333"), Decimal("333.334")]

    assert reservations.to_money(sum(amounts)) == Decimal("1000.00")


# --- Tenant guard -------------------------------------------------------------

def test_summary_refuses_user_without_tenant():
    import pytest
    from fastapi import HTTPException
    from app.api.v1 import dashboard

    with pytest.raises(HTTPException) as exc:
        asyncio.run(dashboard.get_dashboard_summary(property_id="prop-001", current_user=_user(None)))

    assert exc.value.status_code == 403


# --- Unknown users must not inherit a client's tenant -----------------------

def test_unknown_email_resolves_to_no_tenant():
    from app.core.tenant_resolver import TenantResolver

    tenant = asyncio.run(TenantResolver.resolve_tenant_id(user_id="u-1", user_email="stranger@example.com"))

    assert tenant is None


def test_known_clients_keep_their_tenant():
    from app.core.tenant_resolver import TenantResolver

    assert asyncio.run(TenantResolver.resolve_tenant_id(user_id="a", user_email="sunset@propertyflow.com")) == "tenant-a"
    assert asyncio.run(TenantResolver.resolve_tenant_id(user_id="b", user_email="ocean@propertyflow.com")) == "tenant-b"


def test_candidate_debug_account_has_no_tenant():
    # The challenge-mode candidate account logs in with any password and the static
    # "mock-token-123" resolves to it; neither may see a client's data.
    from app.core.tenant_resolver import TenantResolver

    assert asyncio.run(TenantResolver.resolve_tenant_id(user_id="c", user_email="candidate@propertyflow.com")) is None


# --- Currency: one total per currency, never summed across currencies --------

def test_summary_reports_the_reservations_currency():
    summary = reservations._summarise("prop-001", "tenant-a", [("EUR", Decimal("10.500"), 2)])

    assert summary["currency"] == "EUR"
    assert summary["total"] == "10.500"
    assert summary["count"] == 2
    assert summary["totals"] == [{"currency": "EUR", "total": "10.500", "count": 2}]


def test_mixed_currencies_are_reported_separately():
    rows = [("USD", Decimal("100.00"), 1), ("EUR", Decimal("250.005"), 2)]

    summary = reservations._summarise("prop-001", "tenant-a", rows)

    # No single total: EUR and USD are never added together.
    assert summary["total"] is None
    assert summary["currency"] is None
    assert summary["count"] == 3
    assert summary["totals"] == [
        {"currency": "EUR", "total": "250.005", "count": 2},
        {"currency": "USD", "total": "100.00", "count": 1},
    ]


def test_missing_currency_counts_as_the_default():
    rows = [(None, Decimal("5.00"), 1), ("USD", Decimal("10.00"), 2)]

    summary = reservations._summarise("prop-001", "tenant-a", rows)

    assert summary["currency"] == "USD"
    assert summary["total"] == "15.00"
    assert summary["count"] == 3


def test_dashboard_returns_per_currency_breakdown(monkeypatch):
    from app.api.v1 import dashboard

    async def mixed(property_id, tenant_id, month=None, year=None):
        return reservations._summarise(
            property_id, tenant_id, [("EUR", Decimal("250.005"), 2), ("USD", Decimal("100.00"), 1)]
        )

    monkeypatch.setattr(dashboard, "get_revenue_summary", mixed)

    result = asyncio.run(dashboard.get_dashboard_summary(property_id="prop-001", current_user=_user("tenant-a")))

    assert result["total_revenue"] is None
    assert result["currency"] is None
    assert result["reservations_count"] == 3
    assert result["totals"] == [
        {"currency": "EUR", "total_revenue": "250.01", "reservations_count": 2},
        {"currency": "USD", "total_revenue": "100.00", "reservations_count": 1},
    ]


# --- Cache keys ---------------------------------------------------------------

def test_cache_keys_cannot_collide_across_periods(monkeypatch):
    fake = FakeRedis()
    monkeypatch.setattr(cache_module, "redis_client", fake)

    async def fake_total(property_id, tenant_id):
        return reservations._summarise(property_id, tenant_id, [("USD", Decimal("1.00"), 1)])

    async def fake_month(property_id, tenant_id, month, year):
        return reservations._summarise(property_id, tenant_id, [("USD", Decimal("2.00"), 1)])

    monkeypatch.setattr(reservations, "calculate_total_revenue", fake_total)
    monkeypatch.setattr(reservations, "calculate_monthly_revenue", fake_month)

    # A crafted property id must not land on the key of a real monthly entry.
    asyncio.run(cache_module.get_revenue_summary("prop-001:2024-03", "tenant-a"))
    march = asyncio.run(cache_module.get_revenue_summary("prop-001", "tenant-a", 3, 2024))

    assert march["total"] == "2.00"
    assert len(fake.store) == 2
    # Versioned, so entries written in an older shape are never read by newer code.
    assert all(key.startswith("revenue:v2:") for key in fake.store)


def test_currency_codes_are_normalised_before_grouping():
    rows = [("usd", Decimal("1.00"), 1), ("USD ", Decimal("2.00"), 1), ("", Decimal("3.00"), 1)]

    summary = reservations._summarise("prop-001", "tenant-a", rows)

    # "usd", "USD " and an empty code are all US dollars: one line, not three.
    assert summary["currency"] == "USD"
    assert summary["total"] == "6.00"
    assert [t["currency"] for t in summary["totals"]] == ["USD"]


def test_log_lines_quote_the_property_id(monkeypatch, caplog):
    import logging
    from app.api.v1 import dashboard

    async def mixed(property_id, tenant_id, month=None, year=None):
        return reservations._summarise(
            property_id, tenant_id, [("EUR", Decimal("1.00"), 1), ("USD", Decimal("1.00"), 1)]
        )

    monkeypatch.setattr(dashboard, "get_revenue_summary", mixed)

    with caplog.at_level(logging.WARNING, logger="app.api.v1.dashboard"):
        asyncio.run(dashboard.get_dashboard_summary(property_id="p1\nFAKE: forged", current_user=_user("tenant-a")))

    # A newline in a client-supplied id must not start a forged log line.
    assert all("\n" not in r.getMessage() for r in caplog.records)
