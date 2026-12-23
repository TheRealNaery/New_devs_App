"""Row-level security: the database itself must hide other tenants' rows,
even from a query that forgets its WHERE tenant_id filter.

These run against the docker-compose database, connected the way the app connects."""
import asyncio

import pytest
from sqlalchemy import text

from app.core.database_pool import DatabasePool


async def _scalar(tenant_id, sql):
    pool = DatabasePool()
    await pool.initialize()
    try:
        async with pool.get_session() as session:
            if tenant_id is not None:
                await session.execute(
                    text("SELECT set_config('app.tenant_id', :tenant_id, true)"), {"tenant_id": tenant_id}
                )
            return (await session.execute(text(sql))).scalar_one()
    finally:
        await pool.close()


def _run(tenant_id, sql):
    try:
        return asyncio.run(_scalar(tenant_id, sql))
    except OSError as e:  # no database, e.g. tests run outside docker compose
        pytest.skip(f"database not reachable: {e}")


def test_rls_hides_other_tenants_reservations():
    # prop-002 belongs to Sunset (tenant-a) and has 4 reservations.
    assert _run("tenant-b", "SELECT COUNT(*) FROM reservations WHERE property_id = 'prop-002'") == 0


def test_rls_shows_a_tenant_its_own_reservations():
    assert _run("tenant-a", "SELECT COUNT(*) FROM reservations WHERE property_id = 'prop-002'") == 4


def test_rls_hides_other_tenants_properties():
    assert _run("tenant-b", "SELECT COUNT(*) FROM properties") == 3


def test_rls_without_a_tenant_shows_nothing():
    assert _run(None, "SELECT COUNT(*) FROM reservations") == 0


def test_app_role_cannot_bypass_rls():
    assert _run("tenant-a", "SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user") is False
