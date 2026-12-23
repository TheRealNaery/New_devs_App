import json
import redis.asyncio as redis
from typing import Dict, Any, Optional
import os

# Initialize Redis client (typically configured centrally).
redis_client = redis.Redis.from_url(os.getenv("REDIS_URL", "redis://localhost:6379/0"))

CACHE_VERSION = "v2"  # bump when the shape of a cached summary changes

async def get_revenue_summary(
    property_id: str,
    tenant_id: str,
    month: Optional[int] = None,
    year: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Fetches revenue summary, utilizing caching to improve performance.
    """
    # Property IDs are only unique per tenant (prop-001 exists for several clients),
    # so the tenant must be part of the key or one client is served another's figures.
    # The period comes before the free-text property id so no id can collide with it, and
    # the version changes whenever the cached shape does.
    period = f"{year:04d}-{month:02d}" if month and year else "all"
    cache_key = f"revenue:{CACHE_VERSION}:{tenant_id}:{period}:{property_id}"

    # Try to get from cache
    cached = await redis_client.get(cache_key)
    if cached:
        return json.loads(cached)

    # Revenue calculation is delegated to the reservation service.
    from app.services import reservations

    # Calculate revenue
    if month and year:
        result = await reservations.calculate_monthly_revenue(property_id, tenant_id, month, year)
    else:
        result = await reservations.calculate_total_revenue(property_id, tenant_id)

    # Cache the result for 5 minutes
    await redis_client.setex(cache_key, 300, json.dumps(result))

    return result
