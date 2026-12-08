"""
Telemetry ingestion service.

Validation order (per spec):
  1. Device exists and belongs to the gateway's farm → unknown_device
  2. ts is a valid ISO 8601 timestamp with timezone    → invalid_timestamp
  3. ts is not more than 5 min ahead of server time    → future_timestamp
  4. Value in range                                    → out_of_range
  5. (device_id, seq) not already stored               → skip as duplicate

Duplicates are detected via a DB-level UNIQUE constraint on (device_id, seq).
We use INSERT … ON CONFLICT DO NOTHING so that two concurrent identical batches
both resolve correctly without double-counting. Python-level pre-checks would have
a TOCTOU race; the DB constraint is the authoritative gate.
"""

from __future__ import annotations

from datetime import datetime, timezone

import structlog
from dateutil import parser as dtparser
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.security import verify_key
from app.models.models import Device, Farm, Reading, Rejection
from app.schemas.schemas import RejectionDetail, TelemetryResponse

logger = structlog.get_logger(__name__)

FLOW_MAX = 2000.0
MOISTURE_MAX = 100.0
MOISTURE_MIN = 0.0
FLOW_MIN = 0.0


def _parse_ts(raw: object) -> datetime | None:
    """Parse a timestamp value and return an aware datetime, or None."""
    if not isinstance(raw, str):
        return None
    try:
        dt = dtparser.parse(raw)
    except (ValueError, OverflowError):
        return None
    if dt.tzinfo is None:
        return None
    return dt.astimezone(timezone.utc)


async def _get_farm_by_key(session: AsyncSession, key: str) -> Farm | None:
    """Lookup farm by prefix filter then bcrypt verification."""
    prefix = key[:8]
    result = await session.execute(
        select(Farm).where(Farm.gateway_key_prefix == prefix)
    )
    for farm in result.scalars().all():
        if verify_key(key, farm.gateway_key_hash):
            return farm
    return None


async def ingest(
    session: AsyncSession,
    readings: list[dict],
    gateway_key: str,
) -> TelemetryResponse:
    farm = await _get_farm_by_key(session, gateway_key)
    if farm is None:
        # 401 handled upstream; this path shouldn't be reached normally
        raise ValueError("unknown gateway key")

    # Build set of valid device IDs for this farm
    result = await session.execute(
        select(Device.id, Device.type)
        .join(Device.zone)
        .where(Device.zone.has(farm_id=farm.id))
    )
    farm_devices: dict[str, str] = {row.id: row.type for row in result.all()}

    now_utc = datetime.now(timezone.utc)
    accepted = 0
    duplicates = 0
    rejected: list[RejectionDetail] = []
    new_readings: list[Reading] = []
    new_rejections: list[Rejection] = []

    for idx, raw in enumerate(readings):
        device_id = raw.get("device_id", "")
        seq = raw.get("seq")
        ts_raw = raw.get("ts")
        value_raw = raw.get("value")

        # Rule 1 – device must exist and belong to this farm
        if device_id not in farm_devices:
            new_rejections.append(
                Rejection(
                    farm_id=farm.id,
                    received_at=now_utc,
                    raw_payload=raw,
                    reason="unknown_device",
                )
            )
            rejected.append(RejectionDetail(index=idx, reason="unknown_device"))
            continue

        # Rule 2 – valid ISO 8601 timestamp with timezone
        ts = _parse_ts(ts_raw)
        if ts is None:
            new_rejections.append(
                Rejection(
                    farm_id=farm.id,
                    received_at=now_utc,
                    raw_payload=raw,
                    reason="invalid_timestamp",
                )
            )
            rejected.append(RejectionDetail(index=idx, reason="invalid_timestamp"))
            continue

        # Rule 3 – not more than 5 minutes in the future
        if (ts - now_utc).total_seconds() > settings.FUTURE_TOLERANCE_SECONDS:
            new_rejections.append(
                Rejection(
                    farm_id=farm.id,
                    received_at=now_utc,
                    raw_payload=raw,
                    reason="future_timestamp",
                )
            )
            rejected.append(RejectionDetail(index=idx, reason="future_timestamp"))
            continue

        # Rule 4 – value in range
        try:
            value = float(value_raw)
        except (TypeError, ValueError):
            value = None

        device_type = farm_devices[device_id]
        if value is None or not _in_range(value, device_type):
            new_rejections.append(
                Rejection(
                    farm_id=farm.id,
                    received_at=now_utc,
                    raw_payload=raw,
                    reason="out_of_range",
                )
            )
            rejected.append(RejectionDetail(index=idx, reason="out_of_range"))
            continue

        # Passes all checks – stage for insert (duplicates handled by DB)
        new_readings.append(
            Reading(device_id=device_id, seq=int(seq), ts=ts, value=value)
        )

    # Bulk-insert readings using ON CONFLICT DO NOTHING so the DB unique
    # constraint on (device_id, seq) handles concurrent duplicates safely.
    if new_readings:
        inserted = await _bulk_insert_readings(session, new_readings)
        accepted = inserted
        duplicates = len(new_readings) - inserted

    if new_rejections:
        session.add_all(new_rejections)

    await session.commit()

    return TelemetryResponse(accepted=accepted, duplicates=duplicates, rejected=rejected)


async def _bulk_insert_readings(session: AsyncSession, readings: list[Reading]) -> int:
    """Insert readings, skip duplicates via DB constraint. Returns number inserted."""
    rows = [
        {"device_id": r.device_id, "seq": r.seq, "ts": r.ts, "value": r.value}
        for r in readings
    ]
    result = await session.execute(
        text(
            "INSERT INTO readings (device_id, seq, ts, value) "
            "VALUES (:device_id, :seq, :ts, :value) "
            "ON CONFLICT (device_id, seq) DO NOTHING"
        ),
        rows,
    )
    return result.rowcount


def _in_range(value: float, device_type: str) -> bool:
    if device_type == "flow_meter":
        return FLOW_MIN <= value <= FLOW_MAX
    elif device_type == "soil_moisture":
        return MOISTURE_MIN <= value <= MOISTURE_MAX
    return False
