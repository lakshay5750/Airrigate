import structlog
from fastapi import APIRouter, Depends, Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.rate_limit import limiter
from app.core.security import verify_key
from app.db.session import get_db
from app.models.models import Farm
from app.schemas.schemas import TelemetryRequest, TelemetryResponse
from app.services import telemetry as svc

router = APIRouter()
logger = structlog.get_logger(__name__)


async def _authenticate(key: str, db: AsyncSession) -> Farm:
    """
    Authenticate a gateway key using bcrypt hash comparison.

    Two-step lookup:
      1. Filter by gateway_key_prefix (indexed, cheap) to get O(1) candidates.
      2. bcrypt.verify on each candidate hash (expensive but rare).

    Returns the matching Farm or raises 401.
    """
    prefix = key[:8]
    result = await db.execute(
        select(Farm).where(Farm.gateway_key_prefix == prefix)
    )
    candidates = result.scalars().all()

    for farm in candidates:
        if verify_key(key, farm.gateway_key_hash):
            return farm

    logger.warning("auth failed", prefix=prefix)
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid gateway key",
    )


@router.post(
    "/telemetry",
    response_model=TelemetryResponse,
    summary="Ingest a batch of sensor readings",
)
@limiter.limit(settings.RATE_LIMIT_TELEMETRY)
async def post_telemetry(
    request: Request,  # required by slowapi
    payload: TelemetryRequest,
    x_gateway_key: str = Header(alias="X-GatewayKey"),
    db: AsyncSession = Depends(get_db),
):
    if len(payload.readings) > settings.MAX_BATCH_SIZE:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Batch exceeds maximum size of {settings.MAX_BATCH_SIZE}",
        )

    farm = await _authenticate(x_gateway_key, db)

    logger.info(
        "telemetry batch received",
        farm_id=str(farm.id),
        farm_name=farm.name,
        batch_size=len(payload.readings),
    )

    raw_readings = [r.model_dump() for r in payload.readings]
    result = await svc.ingest(db, raw_readings, x_gateway_key)

    logger.info(
        "telemetry batch processed",
        farm_id=str(farm.id),
        accepted=result.accepted,
        duplicates=result.duplicates,
        rejected=len(result.rejected),
    )
    return result
