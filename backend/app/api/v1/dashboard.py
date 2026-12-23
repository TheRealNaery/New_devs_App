from fastapi import APIRouter, Depends, HTTPException, Query
from typing import Annotated, Dict, Any, Optional
from app.services.cache import get_revenue_summary
from app.services.reservations import RevenueUnavailableError, to_money
from app.core.auth import authenticate_request as get_current_user
from app.models.auth import AuthenticatedUser

router = APIRouter()

@router.get("/dashboard/summary")
async def get_dashboard_summary(
    property_id: str,
    month: Annotated[Optional[int], Query(ge=1, le=12)] = None,
    year: Annotated[Optional[int], Query(ge=2000, le=2100)] = None,
    current_user: AuthenticatedUser = Depends(get_current_user)
) -> Dict[str, Any]:

    # No shared "default" tenant: a user without a tenant must not see anyone's data.
    tenant_id = getattr(current_user, "tenant_id", None)
    if not tenant_id:
        raise HTTPException(status_code=403, detail="No tenant associated with this account")

    if (month is None) != (year is None):
        raise HTTPException(status_code=400, detail="month and year must be given together")

    try:
        revenue_data = await get_revenue_summary(property_id, tenant_id, month, year)
    except RevenueUnavailableError:
        raise HTTPException(status_code=503, detail="Revenue data is temporarily unavailable")

    # Money stays Decimal end to end and is sent as a string ("1475.51"); float() lost cents.
    total_revenue = to_money(revenue_data['total'])

    return {
        "property_id": revenue_data['property_id'],
        "total_revenue": str(total_revenue),
        "currency": revenue_data['currency'],
        "reservations_count": revenue_data['count']
    }
