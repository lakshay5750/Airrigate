
import logging

from fastapi import APIRouter, Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import verify_key
from app.db.session import get_db
from app.models.models import Farm
from app.schemas.schemas import TelemetryRequest, TelemetryResponse
from app.services import telemetry as svc

router = APIRouter()
logger = logging.getLogger(__name__)


async def _authenticate(key: str, db: AsyncSession) -> Farm:
    """
    Authenticate a gateway key using bcrypt hash comparison.
    """
    prefix = key[:8]

    result = await db.execute(
        select(Farm).where(Farm.gateway_key_prefix == prefix)
    )
    candidates = result.scalars().all()

    for farm in candidates:
        if verify_key(key, farm.gateway_key_hash):
            return farm

    logger.warning("Gateway authentication failed. Prefix: %s", prefix)

    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Invalid gateway key",
    )


@router.post(
    "/telemetry",
    response_model=TelemetryResponse,
    summary="Ingest a batch of sensor readings",
)
async def post_telemetry(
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
        "Telemetry batch received: farm_id=%s, farm_name=%s, batch_size=%s",
        farm.id,
        farm.name,
        len(payload.readings),
    )

    raw_readings = [r.model_dump() for r in payload.readings]

    result = await svc.ingest(db, raw_readings, x_gateway_key)

    logger.info(
        "Telemetry batch processed: farm_id=%s, accepted=%s, duplicates=%s, rejected=%s",
        farm.id,
        result.accepted,
        result.duplicates,
        len(result.rejected),
    )

    return result
