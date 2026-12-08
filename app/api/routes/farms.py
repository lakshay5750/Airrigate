from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_db
from app.models.models import Farm
from app.schemas.schemas import RejectionOut
from app.services import analytics as svc

router = APIRouter(prefix="/farms", tags=["farms"])


@router.get("/{farm_id}/rejections", response_model=list[RejectionOut])
async def get_rejections(
    farm_id: str,
    reason: str | None = Query(None),
    limit: int = Query(100, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(Farm).where(Farm.id == farm_id))
    if result.scalar_one_or_none() is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Farm not found")

    return await svc.get_farm_rejections(db, farm_id, reason, limit, offset)
