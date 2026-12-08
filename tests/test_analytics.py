"""
Tests for analytics: gap detection and irrigation events.
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.models.models import Reading
from app.services.analytics import get_device_gaps, get_zone_irrigation_events


def _ts(hours: float) -> datetime:
    """Create a UTC datetime N hours after epoch for convenience."""
    return datetime(2026, 11, 10, 0, 0, 0, tzinfo=timezone.utc) + timedelta(hours=hours)


async def _add_readings(session, device_id: str, readings: list[tuple[datetime, float]]):
    for seq, (ts, value) in enumerate(readings, start=1):
        session.add(Reading(device_id=device_id, seq=seq, ts=ts, value=value))
    await session.commit()


# ── Gaps ─────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_no_gaps_when_consecutive(db_session, test_farm, test_devices):
    flow, _ = test_devices
    times = [(_ts(i * 0.25), 0.0) for i in range(10)]  # every 15 min
    await _add_readings(db_session, flow.id, times)
    gaps = await get_device_gaps(db_session, flow.id)
    assert gaps == []


@pytest.mark.asyncio
async def test_gap_detected_after_30_minutes(db_session, test_farm, test_devices):
    flow, _ = test_devices
    readings = [
        (_ts(0), 0.0),
        (_ts(1), 0.0),   # 60-minute gap → should detect a gap
    ]
    await _add_readings(db_session, flow.id, readings)
    gaps = await get_device_gaps(db_session, flow.id)
    assert len(gaps) == 1
    assert gaps[0].missing_readings == 3  # 60 min / 15 min - 1 = 3


@pytest.mark.asyncio
async def test_gap_exactly_30_minutes_not_flagged(db_session, test_farm, test_devices):
    flow, _ = test_devices
    readings = [
        (_ts(0), 0.0),
        (_ts(0.5), 0.0),   # exactly 30 min — threshold is > 30, so not a gap
    ]
    await _add_readings(db_session, flow.id, readings)
    gaps = await get_device_gaps(db_session, flow.id)
    assert gaps == []


@pytest.mark.asyncio
async def test_multiple_gaps(db_session, test_farm, test_devices):
    flow, _ = test_devices
    readings = [
        (_ts(0), 0.0),
        (_ts(1), 0.0),   # 60-min gap
        (_ts(1.25), 0.0),
        (_ts(3), 0.0),   # 105-min gap
    ]
    await _add_readings(db_session, flow.id, readings)
    gaps = await get_device_gaps(db_session, flow.id)
    assert len(gaps) == 2


# ── Irrigation events ────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_single_irrigation_event(db_session, test_farm, test_devices, test_zone):
    flow, _ = test_devices
    readings = [
        (_ts(0), 0.0),
        (_ts(0.25), 150.0),
        (_ts(0.5), 200.0),
        (_ts(0.75), 100.0),
        (_ts(1.0), 0.0),
    ]
    await _add_readings(db_session, flow.id, readings)
    events = await get_zone_irrigation_events(db_session, str(test_zone.id))
    assert len(events) == 1
    assert events[0].total_litres == pytest.approx(450.0)
    assert events[0].readings == 3


@pytest.mark.asyncio
async def test_zero_reading_splits_events(db_session, test_farm, test_devices, test_zone):
    flow, _ = test_devices
    readings = [
        (_ts(0.0), 100.0),
        (_ts(0.25), 100.0),
        (_ts(0.5), 0.0),    # splits here
        (_ts(0.75), 100.0),
        (_ts(1.0), 100.0),
    ]
    await _add_readings(db_session, flow.id, readings)
    events = await get_zone_irrigation_events(db_session, str(test_zone.id))
    assert len(events) == 2


@pytest.mark.asyncio
async def test_gap_splits_event(db_session, test_farm, test_devices, test_zone):
    flow, _ = test_devices
    readings = [
        (_ts(0.0), 100.0),
        (_ts(0.25), 100.0),
        # 45-minute gap here → event breaks
        (_ts(1.0), 100.0),
        (_ts(1.25), 100.0),
    ]
    await _add_readings(db_session, flow.id, readings)
    events = await get_zone_irrigation_events(db_session, str(test_zone.id))
    assert len(events) == 2


@pytest.mark.asyncio
async def test_no_irrigation_events_when_all_zero(db_session, test_farm, test_devices, test_zone):
    flow, _ = test_devices
    readings = [(_ts(i * 0.25), 0.0) for i in range(8)]
    await _add_readings(db_session, flow.id, readings)
    events = await get_zone_irrigation_events(db_session, str(test_zone.id))
    assert events == []
