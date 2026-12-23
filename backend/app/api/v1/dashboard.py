import logging
from fastapi import APIRouter, Depends, HTTPException, Query
from typing import Annotated, Dict, Any, List, Optional
from app.services.cache import get_revenue_summary
from app.services.reservations import RevenueUnavailableError, list_properties, to_money
from app.core.auth import authenticate_request as get_current_user
from app.models.auth import AuthenticatedUser

router = APIRouter()
logger = logging.getLogger(__name__)


def _require_tenant(current_user: AuthenticatedUser) -> str:
    # No shared "default" tenant: a user without a tenant must not see anyone's data.
    tenant_id = getattr(current_user, "tenant_id", None)
    if not tenant_id:
        logger.warning(f"DASHBOARD: denied {getattr(current_user, 'email', '?')!r}: no tenant on the account")
        raise HTTPException(status_code=403, detail="No tenant associated with this account")
    return tenant_id


@router.get("/dashboard/properties")
async def get_dashboard_properties(
    current_user: AuthenticatedUser = Depends(get_current_user)
) -> List[Dict[str, str]]:
    tenant_id = _require_tenant(current_user)

    try:
        return await list_properties(tenant_id)
    except RevenueUnavailableError as e:
        logger.error(f"DASHBOARD: property list unavailable (tenant={tenant_id!r}): {e}")
        raise HTTPException(status_code=503, detail="Property list is temporarily unavailable")


@router.get("/dashboard/summary")
async def get_dashboard_summary(
    property_id: str,
    month: Annotated[Optional[int], Query(ge=1, le=12)] = None,
    year: Annotated[Optional[int], Query(ge=2000, le=2100)] = None,
    current_user: AuthenticatedUser = Depends(get_current_user)
) -> Dict[str, Any]:

    tenant_id = _require_tenant(current_user)

    if (month is None) != (year is None):
        raise HTTPException(status_code=400, detail="month and year must be given together")

    try:
        revenue_data = await get_revenue_summary(property_id, tenant_id, month, year)
    except RevenueUnavailableError as e:
        logger.error(f"DASHBOARD: revenue unavailable (tenant={tenant_id!r}, property={property_id!r}): {e}")
        raise HTTPException(status_code=503, detail="Revenue data is temporarily unavailable")

    # Money stays Decimal until it is sent, as a string rounded once to cents ("1475.51").
    # Different currencies are never added: each one has its own line in "totals", and the
    # single total_revenue/currency are null when there is more than one.
    totals = [
        {
            "currency": t["currency"],
            "total_revenue": str(to_money(t["total"])),
            "reservations_count": t["count"],
        }
        for t in revenue_data.get("totals", [])
    ]
    if len(totals) > 1:
        logger.warning(
            # !r quotes client-supplied values, so a newline in them cannot forge a log line.
            f"DASHBOARD: mixed currencies for tenant={tenant_id!r}, property={property_id!r}: "
            f"{', '.join(t['currency'] for t in totals)}; shown per currency"
        )

    total = revenue_data["total"]

    return {
        "property_id": revenue_data['property_id'],
        "total_revenue": str(to_money(total)) if total is not None else None,
        "currency": revenue_data['currency'],
        "reservations_count": revenue_data['count'],
        "totals": totals,
    }
