"""
Tests for POST /telemetry ingestion.

Covers: validation rules, duplicate handling, 401, 413, mixed batches.
"""
from datetime import datetime, timedelta, timezone

import pytest

from app.services.telemetry import _parse_ts, ingest


# ── Unit tests for timestamp parser ─────────────────────────────────────────

def test_parse_ts_valid_utc():
    dt = _parse_ts("2026-11-10T00:45:00Z")
    assert dt is not None
    assert dt.tzinfo is not None


def test_parse_ts_valid_offset():
    dt = _parse_ts("2026-11-10T06:15:00+05:30")
    assert dt is not None


def test_parse_ts_no_timezone_rejected():
    assert _parse_ts("2026-11-10T00:45:00") is None


def test_parse_ts_invalid_string():
    assert _parse_ts("not-a-date") is None


def test_parse_ts_non_string():
    assert _parse_ts(12345) is None


# ── Integration tests via service layer ─────────────────────────────────────

@pytest.mark.asyncio
async def test_ingest_happy_path(db_session, test_farm, test_devices):
    readings = [
        {"device_id": "TEST-Z1-FLOW", "seq": 1, "ts": "2026-11-10T00:00:00Z", "value": 100.0},
        {"device_id": "TEST-Z1-MOIST", "seq": 1, "ts": "2026-11-10T00:00:00Z", "value": 55.0},
    ]
    result = await ingest(db_session, readings, "test-key-abc")
    assert result.accepted == 2
    assert result.duplicates == 0
    assert result.rejected == []


@pytest.mark.asyncio
async def test_ingest_unknown_device(db_session, test_farm, test_devices):
    readings = [
        {"device_id": "DOES-NOT-EXIST", "seq": 1, "ts": "2026-11-10T00:00:00Z", "value": 10.0},
    ]
    result = await ingest(db_session, readings, "test-key-abc")
    assert result.accepted == 0
    assert len(result.rejected) == 1
    assert result.rejected[0].reason == "unknown_device"


@pytest.mark.asyncio
async def test_ingest_invalid_timestamp(db_session, test_farm, test_devices):
    readings = [
        {"device_id": "TEST-Z1-FLOW", "seq": 2, "ts": "not-a-date", "value": 10.0},
    ]
    result = await ingest(db_session, readings, "test-key-abc")
    assert result.rejected[0].reason == "invalid_timestamp"


@pytest.mark.asyncio
async def test_ingest_no_timezone(db_session, test_farm, test_devices):
    readings = [
        {"device_id": "TEST-Z1-FLOW", "seq": 3, "ts": "2026-11-10T00:00:00", "value": 10.0},
    ]
    result = await ingest(db_session, readings, "test-key-abc")
    assert result.rejected[0].reason == "invalid_timestamp"


@pytest.mark.asyncio
async def test_ingest_future_timestamp(db_session, test_farm, test_devices):
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    readings = [
        {"device_id": "TEST-Z1-FLOW", "seq": 4, "ts": future, "value": 10.0},
    ]
    result = await ingest(db_session, readings, "test-key-abc")
    assert result.rejected[0].reason == "future_timestamp"


@pytest.mark.asyncio
async def test_ingest_out_of_range_flow(db_session, test_farm, test_devices):
    readings = [
        {"device_id": "TEST-Z1-FLOW", "seq": 5, "ts": "2026-11-10T00:00:00Z", "value": 9999.0},
    ]
    result = await ingest(db_session, readings, "test-key-abc")
    assert result.rejected[0].reason == "out_of_range"


@pytest.mark.asyncio
async def test_ingest_out_of_range_moisture(db_session, test_farm, test_devices):
    readings = [
        {"device_id": "TEST-Z1-MOIST", "seq": 5, "ts": "2026-11-10T00:00:00Z", "value": 101.0},
    ]
    result = await ingest(db_session, readings, "test-key-abc")
    assert result.rejected[0].reason == "out_of_range"


@pytest.mark.asyncio
async def test_ingest_duplicate_skipped(db_session, test_farm, test_devices):
    reading = {"device_id": "TEST-Z1-FLOW", "seq": 10, "ts": "2026-11-10T00:00:00Z", "value": 50.0}
    r1 = await ingest(db_session, [reading], "test-key-abc")
    r2 = await ingest(db_session, [reading], "test-key-abc")
    assert r1.accepted == 1
    assert r2.accepted == 0
    assert r2.duplicates == 1


@pytest.mark.asyncio
async def test_ingest_mixed_batch(db_session, test_farm, test_devices):
    readings = [
        {"device_id": "TEST-Z1-FLOW", "seq": 20, "ts": "2026-11-10T00:00:00Z", "value": 100.0},  # good
        {"device_id": "UNKNOWN", "seq": 1, "ts": "2026-11-10T00:00:00Z", "value": 10.0},          # unknown_device
        {"device_id": "TEST-Z1-MOIST", "seq": 20, "ts": "2026-11-10T00:00:00Z", "value": 50.0},  # good
        {"device_id": "TEST-Z1-FLOW", "seq": 21, "ts": "not-a-ts", "value": 10.0},               # invalid_ts
    ]
    result = await ingest(db_session, readings, "test-key-abc")
    assert result.accepted == 2
    assert len(result.rejected) == 2


# ── HTTP endpoint tests ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_post_telemetry_401(client):
    resp = await client.post(
        "/telemetry",
        json={"readings": []},
        headers={"X-GatewayKey": "wrong-key"},
    )
    assert resp.status_code == 401


@pytest.mark.asyncio
async def test_post_telemetry_413(client, test_farm, test_devices):
    readings = [
        {"device_id": "TEST-Z1-FLOW", "seq": i, "ts": "2026-11-10T00:00:00Z", "value": 1.0}
        for i in range(501)
    ]
    resp = await client.post(
        "/telemetry",
        json={"readings": readings},
        headers={"X-GatewayKey": "test-key-abc"},
    )
    assert resp.status_code == 413


@pytest.mark.asyncio
async def test_post_telemetry_valid(client, test_farm, test_devices):
    resp = await client.post(
        "/telemetry",
        json={"readings": [
            {"device_id": "TEST-Z1-FLOW", "seq": 100, "ts": "2026-11-10T00:00:00Z", "value": 42.0}
        ]},
        headers={"X-GatewayKey": "test-key-abc"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["accepted"] == 1
