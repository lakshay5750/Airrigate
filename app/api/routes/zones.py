
from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.models.models import Zone
from app.schemas.schemas import DailyRollupOut, IrrigationEventOut
from app.services import analytics as svc

router = APIRouter(prefix="/zones", tags=["zones"])


async def _get_zone_or_404(zone_id: str, db: AsyncSession) -> Zone:
    result = await db.execute(
        select(Zone).where(Zone.id == zone_id)
    )

    zone = result.scalar_one_or_none()

    if zone is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Zone not found",
        )

    return zone


@router.get("/{zone_id}/daily", response_model=list[DailyRollupOut])
async def get_daily_rollup(
    zone_id: str,
    from_date: date = Query(..., alias="from"),
    to_date: date = Query(..., alias="to"),
    db: AsyncSession = Depends(get_db),
):
    await _get_zone_or_404(zone_id, db)

    return await svc.get_zone_daily(
        db,
        zone_id,
        from_date,
        to_date,
    )


@router.get(
    "/{zone_id}/irrigation-events",
    response_model=list[IrrigationEventOut],
)
async def get_irrigation_events(
    zone_id: str,
    from_date: date | None = Query(None, alias="from"),
    to_date: date | None = Query(None, alias="to"),
    over_irrigation: bool = Query(False),
    db: AsyncSession = Depends(get_db),
):
    await _get_zone_or_404(zone_id, db)

    return await svc.get_zone_irrigation_events(
        db,
        zone_id,
        from_date,
        to_date,
        over_irrigation,
    )
