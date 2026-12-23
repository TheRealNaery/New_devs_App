from contextlib import asynccontextmanager
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Dict, Any, List, Sequence, Tuple
from zoneinfo import ZoneInfo

from sqlalchemy import text

from app.core.database_pool import db_pool

CENT = Decimal("0.01")
DEFAULT_CURRENCY = "USD"  # the reservations.currency column default


class RevenueUnavailableError(Exception):
    """Raised when revenue cannot be read from the database."""


class MixedCurrencyError(Exception):
    """Raised when one total would add up amounts in different currencies."""


def to_money(amount) -> Decimal:
    """Round an amount to cents, half up, without going through float."""
    return Decimal(str(amount)).quantize(CENT, rounding=ROUND_HALF_UP)


def month_bounds_utc(year: int, month: int, tz_name: str) -> Tuple[datetime, datetime]:
    """
    Returns the [start, end) of a calendar month in the property's local time, as UTC.
    A March booking in Paris starts at 1 March 00:00 Paris time, not UTC.
    """
    tz = ZoneInfo(tz_name)
    start_local = datetime(year, month, 1, tzinfo=tz)
    if month < 12:
        end_local = datetime(year, month + 1, 1, tzinfo=tz)
    else:
        end_local = datetime(year + 1, 1, 1, tzinfo=tz)
    return start_local.astimezone(timezone.utc), end_local.astimezone(timezone.utc)


@asynccontextmanager
async def _tenant_session(tenant_id: str):
    """
    A database session scoped to one tenant for row-level security (database/rls.sql).
    set_config(..., true) lasts for this transaction only, so a pooled connection never
    carries one tenant's id into another request.
    """
    await db_pool.initialize()
    if not db_pool.session_factory:
        raise RevenueUnavailableError("Database pool not available")

    async with db_pool.get_session() as session:
        await session.execute(
            text("SELECT set_config('app.tenant_id', :tenant_id, true)"), {"tenant_id": tenant_id}
        )
        yield session


def _summarise(property_id: str, tenant_id: str, rows: Sequence[Tuple[str, Any, int]]) -> Dict[str, Any]:
    """
    Builds a summary from (currency, total, count) rows, one row per currency.
    Amounts in different currencies are never added together.
    """
    if len(rows) > 1:
        raise MixedCurrencyError(", ".join(sorted(r[0] for r in rows)))

    currency, total, count = rows[0] if rows else (DEFAULT_CURRENCY, 0, 0)
    return {
        "property_id": property_id,
        "tenant_id": tenant_id,
        # Exact sum (sub-cent precision kept); rounding happens once, when it is displayed.
        "total": str(Decimal(str(total or 0))),
        "currency": currency or DEFAULT_CURRENCY,
        "count": count or 0,
    }


async def list_properties(tenant_id: str) -> List[Dict[str, str]]:
    """
    Lists the properties that belong to one tenant.
    """
    try:
        async with _tenant_session(tenant_id) as session:
            rows = (await session.execute(
                text("SELECT id, name, timezone FROM properties WHERE tenant_id = :tenant_id ORDER BY id"),
                {"tenant_id": tenant_id},
            )).all()
            return [{"id": r.id, "name": r.name, "timezone": r.timezone} for r in rows]

    except RevenueUnavailableError:
        raise
    except Exception as e:
        print(f"Database error listing properties (tenant: {tenant_id}): {e}")
        raise RevenueUnavailableError(str(e)) from e


async def calculate_monthly_revenue(
    property_id: str, tenant_id: str, month: int, year: int
) -> Dict[str, Any]:
    """
    Calculates revenue for a specific month, in the property's own time zone.
    """
    try:
        async with _tenant_session(tenant_id) as session:
            tz_name = (await session.execute(
                text("SELECT timezone FROM properties WHERE id = :property_id AND tenant_id = :tenant_id"),
                {"property_id": property_id, "tenant_id": tenant_id},
            )).scalar_one_or_none()

            if tz_name is None:
                # Not this tenant's property: report nothing rather than another tenant's data.
                return _summarise(property_id, tenant_id, [])

            start_date, end_date = month_bounds_utc(year, month, tz_name)

            rows = (await session.execute(
                text("""
                    SELECT currency, SUM(total_amount) AS total, COUNT(*) AS reservation_count
                    FROM reservations
                    WHERE property_id = :property_id
                    AND tenant_id = :tenant_id
                    AND check_in_date >= :start_date
                    AND check_in_date < :end_date
                    GROUP BY currency
                """),
                {
                    "property_id": property_id,
                    "tenant_id": tenant_id,
                    "start_date": start_date,
                    "end_date": end_date,
                },
            )).all()

            return _summarise(property_id, tenant_id, [tuple(r) for r in rows])

    except (RevenueUnavailableError, MixedCurrencyError):
        raise
    except Exception as e:
        print(f"Database error for {property_id} (tenant: {tenant_id}): {e}")
        raise RevenueUnavailableError(str(e)) from e


async def calculate_total_revenue(property_id: str, tenant_id: str) -> Dict[str, Any]:
    """
    Aggregates revenue from database.
    """
    try:
        async with _tenant_session(tenant_id) as session:
            query = text("""
                SELECT
                    currency,
                    SUM(total_amount) as total_revenue,
                    COUNT(*) as reservation_count
                FROM reservations
                WHERE property_id = :property_id AND tenant_id = :tenant_id
                GROUP BY currency
            """)

            result = await session.execute(query, {
                "property_id": property_id,
                "tenant_id": tenant_id
            })

            # No rows means no reservations for this property
            return _summarise(property_id, tenant_id, [tuple(r) for r in result.all()])

    except (RevenueUnavailableError, MixedCurrencyError):
        raise
    except Exception as e:
        # No made-up fallback figures: a wrong number on a finance dashboard is worse than an error.
        print(f"Database error for {property_id} (tenant: {tenant_id}): {e}")
        raise RevenueUnavailableError(str(e)) from e
