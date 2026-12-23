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


# --- Currency: report the bookings' own currency, never sum across currencies -

def test_summary_reports_the_reservations_currency():
    summary = reservations._summarise("prop-001", "tenant-a", [("EUR", Decimal("10.500"), 2)])

    assert summary["currency"] == "EUR"
    assert summary["total"] == "10.500"
    assert summary["count"] == 2


def test_mixed_currencies_are_not_summed():
    import pytest

    rows = [("EUR", Decimal("100.00"), 1), ("USD", Decimal("100.00"), 1)]

    with pytest.raises(reservations.MixedCurrencyError):
        reservations._summarise("prop-001", "tenant-a", rows)


def test_dashboard_answers_409_for_mixed_currencies(monkeypatch):
    import pytest
    from fastapi import HTTPException
    from app.api.v1 import dashboard

    async def mixed(property_id, tenant_id, month=None, year=None):
        raise reservations.MixedCurrencyError("EUR, USD")

    monkeypatch.setattr(dashboard, "get_revenue_summary", mixed)

    with pytest.raises(HTTPException) as exc:
        asyncio.run(dashboard.get_dashboard_summary(property_id="prop-001", current_user=_user("tenant-a")))

    assert exc.value.status_code == 409
