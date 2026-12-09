
"""
Analytics service: daily rollup, gap detection, irrigation events.

Time-series logic is implemented in Python (not pure SQL) for clarity and
testability. SQL aggregates are used for simple sums/averages, but the
sequential-pair logic (gaps, irrigation events) is easier to reason about
and test when expressed as Python loops over an ordered result set.

The only exception is grouping readings by local date: we push that into SQL
using AT TIME ZONE so PostgreSQL handles DST-safe date bucketing server-side.
"""

from __future__ import annotations

import base64
import json
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

import structlog
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.models import Device, Farm, Reading, Rejection, Zone
from app.schemas.schemas import (
    DailyRollupOut,
    DeviceCompleteness,
    GapOut,
    IrrigationEventOut,
    ReadingOut,
    ReadingsPage,
    RejectionOut,
)

logger = structlog.get_logger(__name__)

SLOT_MINUTES = 15
GAP_THRESHOLD_MINUTES = 30


# ── Helpers ──────────────────────────────────────────────────────────────────


def _encode_cursor(ts: datetime, seq: int) -> str:
    payload = json.dumps({"ts": ts.isoformat(), "seq": seq})
    return base64.urlsafe_b64encode(payload.encode()).decode()


def _decode_cursor(cursor: str) -> tuple[datetime, int] | None:
    try:
        payload = json.loads(base64.urlsafe_b64decode(cursor).decode())
        return datetime.fromisoformat(payload["ts"]), int(payload["seq"])
    except Exception:
        return None


# ── Readings with pagination ─────────────────────────────────────────────────


async def get_device_readings(
    session: AsyncSession,
    device_id: str,
    from_ts: datetime | None,
    to_ts: datetime | None,
    cursor: str | None,
    limit: int = 100,
) -> ReadingsPage:
    q = select(Reading).where(Reading.device_id == device_id)

    if from_ts:
        q = q.where(Reading.ts >= from_ts)

    if to_ts:
        q = q.where(Reading.ts <= to_ts)

    if cursor:
        decoded = _decode_cursor(cursor)
        if decoded:
            cur_ts, cur_seq = decoded
            q = q.where(
                (Reading.ts > cur_ts)
                | ((Reading.ts == cur_ts) & (Reading.seq > cur_seq))
            )

    q = q.order_by(Reading.ts, Reading.seq).limit(limit + 1)

    result = await session.execute(q)
    rows = result.scalars().all()

    next_cursor = None

    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1]
        next_cursor = _encode_cursor(last.ts, last.seq)

    items = [ReadingOut.model_validate(r) for r in rows]

    return ReadingsPage(
        items=items,
        next_cursor=next_cursor,
    )


# ── Gaps ─────────────────────────────────────────────────────────────────────


async def get_device_gaps(
    session: AsyncSession,
    device_id: str,
    from_ts: datetime | None = None,
    to_ts: datetime | None = None,
) -> list[GapOut]:
    q = select(Reading.ts, Reading.seq).where(
        Reading.device_id == device_id
    )

    if from_ts:
        q = q.where(Reading.ts >= from_ts)

    if to_ts:
        q = q.where(Reading.ts <= to_ts)

    q = q.order_by(Reading.ts)

    result = await session.execute(q)
    readings = result.all()

    gaps: list[GapOut] = []

    for prev, curr in zip(readings, readings[1:]):
        diff_minutes = (curr.ts - prev.ts).total_seconds() / 60

        if diff_minutes > GAP_THRESHOLD_MINUTES:
            missing = int(diff_minutes // SLOT_MINUTES) - 1

            gaps.append(
                GapOut(
                    **{
                        "from": prev.ts,
                        "to": curr.ts,
                        "missing_readings": missing,
                    }
                )
            )

    return gaps


# ── Daily rollup ─────────────────────────────────────────────────────────────


async def get_zone_daily(
    session: AsyncSession,
    zone_id: str,
    from_date: date,
    to_date: date,
) -> list[DailyRollupOut]:

    # Fetch the zone
    zone_result = await session.execute(
        select(Zone).where(Zone.id == zone_id)
    )

    zone = zone_result.scalar_one_or_none()

    if zone is None:
        return []

    # Fetch the farm's timezone
    farm_result = await session.execute(
        select(Farm).where(Farm.id == zone.farm_id)
    )

    farm = farm_result.scalar_one_or_none()
    tz_name = farm.timezone if farm else "UTC"

    # Fetch all devices for this zone
    dev_result = await session.execute(
        select(Device).where(Device.zone_id == zone_id)
    )

    devices = dev_result.scalars().all()

    if not devices:
        return []

    device_ids = [d.id for d in devices]

    flow_devices = [
        d.id for d in devices
        if d.type == "flow_meter"
    ]

    moist_devices = [
        d.id for d in devices
        if d.type == "soil_moisture"
    ]

    # Group readings by local date using PostgreSQL AT TIME ZONE
    sql = text(
        """
        SELECT
            (ts AT TIME ZONE :tz)::date AS local_date,
            device_id,
            value
        FROM readings
        WHERE device_id = ANY(:device_ids)
          AND (ts AT TIME ZONE :tz)::date BETWEEN :from_date AND :to_date
        ORDER BY local_date, device_id, ts
        """
    )

    # FIX: Pass Python date objects directly.
    # Do not convert them to strings using isoformat().
    rows = (
        await session.execute(
            sql,
            {
                "tz": tz_name,
                "device_ids": device_ids,
                "from_date": from_date,
                "to_date": to_date,
            },
        )
    ).all()

    # Group readings by date and device
    by_date: dict[date, dict[str, list[float]]] = defaultdict(
        lambda: defaultdict(list)
    )

    for row in rows:
        by_date[row.local_date][row.device_id].append(row.value)

    # Generate daily rollup for every date in the requested range
    result: list[DailyRollupOut] = []

    cur = from_date

    while cur <= to_date:
        day_data = by_date.get(cur, {})

        # Total water consumed by flow meters
        water = sum(
            sum(day_data.get(device_id, []))
            for device_id in flow_devices
        )

        # Moisture statistics
        all_moist = [
            value
            for device_id in moist_devices
            for value in day_data.get(device_id, [])
        ]

        avg_moist = (
            round(sum(all_moist) / len(all_moist), 1)
            if all_moist
            else None
        )

        min_moist = (
            round(min(all_moist), 1)
            if all_moist
            else None
        )

        # Device completeness
        completeness = []

        for device in devices:
            count = len(day_data.get(device.id, []))

            completeness.append(
                DeviceCompleteness(
                    device_id=device.id,
                    completeness=round(count / 96 * 100, 1),
                )
            )

        result.append(
            DailyRollupOut(
                date=cur.isoformat(),
                water_litres=round(water, 2),
                avg_moisture=avg_moist,
                min_moisture=min_moist,
                completeness=completeness,
            )
        )

        cur += timedelta(days=1)

    return result


# ── Irrigation events ────────────────────────────────────────────────────────


async def get_zone_irrigation_events(
    session: AsyncSession,
    zone_id: str,
    from_date: date | None = None,
    to_date: date | None = None,
    include_over_irrigation: bool = False,
) -> list[IrrigationEventOut]:

    dev_result = await session.execute(
        select(Device).where(
            Device.zone_id == zone_id,
            Device.type == "flow_meter",
        )
    )

    flow_devices = dev_result.scalars().all()

    if not flow_devices:
        return []

    moist_dev_result = await session.execute(
        select(Device).where(
            Device.zone_id == zone_id,
            Device.type == "soil_moisture",
        )
    )

    moist_devices = moist_dev_result.scalars().all()

    all_events: list[IrrigationEventOut] = []

    for device in flow_devices:
        q = select(Reading).where(
            Reading.device_id == device.id
        )

        if from_date:
            q = q.where(
                Reading.ts >= datetime(
                    from_date.year,
                    from_date.month,
                    from_date.day,
                    tzinfo=timezone.utc,
                )
            )

        if to_date:
            end = datetime(
                to_date.year,
                to_date.month,
                to_date.day,
                23,
                59,
                59,
                tzinfo=timezone.utc,
            )

            q = q.where(Reading.ts <= end)

        q = q.order_by(Reading.ts)

        rows = (
            await session.execute(q)
        ).scalars().all()

        # Walk readings and find consecutive runs with value > 0,
        # broken by a 0-value reading OR a gap > 15 minutes.
        event_readings: list[Reading] = []

        def _flush(
            evs: list[IrrigationEventOut],
            rds: list[Reading],
        ) -> None:
            if not rds:
                return

            evs.append(
                IrrigationEventOut(
                    start=rds[0].ts,
                    end=rds[-1].ts,
                    readings=len(rds),
                    total_litres=round(
                        sum(r.value for r in rds),
                        2,
                    ),
                )
            )

        for r in rows:
            gap_break = False

            if event_readings:
                prev = event_readings[-1]

                diff = (
                    r.ts - prev.ts
                ).total_seconds() / 60

                if diff > SLOT_MINUTES:
                    gap_break = True

            if r.value > 0 and not gap_break:
                event_readings.append(r)

            else:
                _flush(all_events, event_readings)

                event_readings = (
                    [r] if r.value > 0 else []
                )

        _flush(all_events, event_readings)

    # Optional over-irrigation flag
    if include_over_irrigation and moist_devices:
        moist_device_ids = [
            d.id for d in moist_devices
        ]

        for ev in all_events:
            moist_q = (
                select(Reading.value)
                .where(
                    Reading.device_id.in_(moist_device_ids),
                    Reading.ts < ev.start,
                )
                .order_by(Reading.ts.desc())
                .limit(1)
            )

            moist_row = (
                await session.execute(moist_q)
            ).scalar_one_or_none()

            if moist_row is not None:
                ev.over_irrigation = moist_row >= 40.0

    all_events.sort(key=lambda e: e.start)

    return all_events


# ── Rejections ───────────────────────────────────────────────────────────────


async def get_farm_rejections(
    session: AsyncSession,
    farm_id: str,
    reason: str | None = None,
    limit: int = 100,
    offset: int = 0,
) -> list[RejectionOut]:

    q = select(Rejection).where(
        Rejection.farm_id == farm_id
    )

    if reason:
        q = q.where(Rejection.reason == reason)

    q = (
        q.order_by(Rejection.received_at.desc())
        .limit(limit)
        .offset(offset)
    )

    rows = (
        await session.execute(q)
    ).scalars().all()

    return [
        RejectionOut.model_validate(r)
        for r in rows
    ]
