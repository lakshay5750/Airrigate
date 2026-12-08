from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.models.models import Device
from app.schemas.schemas import GapOut, ReadingsPage
from app.services import analytics as svc

router = APIRouter(prefix="/devices", tags=["devices"])


async def _get_device_or_404(device_id: str, db: AsyncSession) -> Device:
    result = await db.execute(select(Device).where(Device.id == device_id))
    device = result.scalar_one_or_none()
    if device is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Device not found")
    return device


@router.get("/{device_id}/readings", response_model=ReadingsPage)
async def get_readings(
    device_id: str,
    from_ts: datetime | None = Query(None, alias="from"),
    to_ts: datetime | None = Query(None, alias="to"),
    cursor: str | None = Query(None),
    limit: int = Query(100, ge=1, le=1000),
    db: AsyncSession = Depends(get_db),
):
    await _get_device_or_404(device_id, db)
    return await svc.get_device_readings(db, device_id, from_ts, to_ts, cursor, limit)


@router.get("/{device_id}/gaps", response_model=list[GapOut])
async def get_gaps(
    device_id: str,
    from_ts: datetime | None = Query(None, alias="from"),
    to_ts: datetime | None = Query(None, alias="to"),
    db: AsyncSession = Depends(get_db),
):
    await _get_device_or_404(device_id, db)
    return await svc.get_device_gaps(db, device_id, from_ts, to_ts)
