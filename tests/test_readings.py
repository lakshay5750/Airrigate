"""Tests for GET /devices/{id}/readings and /devices/{id}/gaps endpoints."""
from datetime import datetime, timedelta, timezone

import pytest

from app.models.models import Reading


def _ts(minutes: int) -> datetime:
    return datetime(2026, 11, 10, tzinfo=timezone.utc) + timedelta(minutes=minutes)


@pytest.mark.asyncio
async def test_device_not_found(client, test_farm):
    resp = await client.get("/devices/NONEXISTENT/readings")
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_get_readings_basic(client, db_session, test_farm, test_devices):
    flow, _ = test_devices
    for i in range(5):
        db_session.add(Reading(device_id=flow.id, seq=i + 1, ts=_ts(i * 15), value=float(i * 10)))
    await db_session.commit()

    resp = await client.get(f"/devices/{flow.id}/readings")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["items"]) == 5
    assert data["next_cursor"] is None


@pytest.mark.asyncio
async def test_get_readings_pagination(client, db_session, test_farm, test_devices):
    flow, _ = test_devices
    for i in range(10):
        db_session.add(Reading(device_id=flow.id, seq=i + 1, ts=_ts(i * 15), value=1.0))
    await db_session.commit()

    resp = await client.get(f"/devices/{flow.id}/readings?limit=5")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["items"]) == 5
    assert data["next_cursor"] is not None

    # Follow cursor
    resp2 = await client.get(f"/devices/{flow.id}/readings?limit=5&cursor={data['next_cursor']}")
    assert resp2.status_code == 200
    data2 = resp2.json()
    assert len(data2["items"]) == 5
    assert data2["next_cursor"] is None


@pytest.mark.asyncio
async def test_get_gaps(client, db_session, test_farm, test_devices):
    flow, _ = test_devices
    # 15-min reading then a 60-min gap
    db_session.add(Reading(device_id=flow.id, seq=1, ts=_ts(0), value=0.0))
    db_session.add(Reading(device_id=flow.id, seq=2, ts=_ts(60), value=0.0))
    await db_session.commit()

    resp = await client.get(f"/devices/{flow.id}/gaps")
    assert resp.status_code == 200
    gaps = resp.json()
    assert len(gaps) == 1
    assert gaps[0]["missing_readings"] == 3
