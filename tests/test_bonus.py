
"""
Tests for the implemented bonus features:

1. Hashed gateway keys — authentication uses bcrypt.
2. Over-irrigation flag — true when the last moisture reading
   before an irrigation event is >= 40%.
"""

from datetime import datetime, timedelta, timezone

import pytest

from app.core.security import hash_key, key_prefix, verify_key
from app.models.models import Reading
from app.services.analytics import get_zone_irrigation_events
from tests.conftest import TEST_GATEWAY_KEY


# ── 1. Hashed gateway keys ────────────────────────────────────────────────

class TestHashedGatewayKeys:

    def test_hash_is_not_plaintext(self):
        hashed = hash_key("ga-gw-7f3c91")
        assert hashed != "ga-gw-7f3c91"
        assert hashed.startswith("$2b$")

    def test_verify_correct_key(self):
        raw = "my-secret-key-xyz"
        hashed = hash_key(raw)
        assert verify_key(raw, hashed) is True

    def test_verify_wrong_key(self):
        hashed = hash_key("correct-key")
        assert verify_key("wrong-key", hashed) is False

    def test_verify_empty_string(self):
        hashed = hash_key("some-key")
        assert verify_key("", hashed) is False

    def test_different_hashes_for_same_key(self):
        h1 = hash_key("same-key")
        h2 = hash_key("same-key")
        assert h1 != h2
        assert verify_key("same-key", h1)
        assert verify_key("same-key", h2)

    def test_key_prefix_length(self):
        assert len(key_prefix("ga-gw-7f3c91")) == 8
        assert key_prefix("ga-gw-7f3c91") == "ga-gw-7f"

    def test_key_prefix_short_key(self):
        assert key_prefix("short") == "short"

    @pytest.mark.asyncio
    async def test_401_with_wrong_key(self, client, test_farm, test_devices):
        resp = await client.post(
            "/telemetry",
            json={"readings": []},
            headers={"X-GatewayKey": "completely-wrong-key"},
        )
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_401_with_correct_prefix_wrong_key(
        self, client, test_farm, test_devices
    ):
        resp = await client.post(
            "/telemetry",
            json={"readings": []},
            headers={"X-GatewayKey": "test-key-WRONG"},
        )
        assert resp.status_code == 401

    @pytest.mark.asyncio
    async def test_200_with_correct_key(self, client, test_farm, test_devices):
        resp = await client.post(
            "/telemetry",
            json={"readings": []},
            headers={"X-GatewayKey": TEST_GATEWAY_KEY},
        )
        assert resp.status_code == 200


# ── 2. Over-irrigation flag ───────────────────────────────────────────────

def _ts(minutes: int) -> datetime:
    return datetime(2026, 11, 10, tzinfo=timezone.utc) + timedelta(
        minutes=minutes
    )


class TestOverIrrigationFlag:

    @pytest.mark.asyncio
    async def test_over_irrigation_true_when_moisture_high(
        self, db_session, test_farm, test_zone, test_devices
    ):
        flow, moist = test_devices

        db_session.add(
            Reading(device_id=moist.id, seq=1, ts=_ts(0), value=42.0)
        )
        db_session.add(
            Reading(device_id=flow.id, seq=1, ts=_ts(15), value=100.0)
        )
        db_session.add(
            Reading(device_id=flow.id, seq=2, ts=_ts(30), value=100.0)
        )
        await db_session.commit()

        events = await get_zone_irrigation_events(
            db_session, str(test_zone.id), include_over_irrigation=True
        )

        assert len(events) == 1
        assert events[0].over_irrigation is True

    @pytest.mark.asyncio
    async def test_over_irrigation_false_when_moisture_low(
        self, db_session, test_farm, test_zone, test_devices
    ):
        flow, moist = test_devices

        db_session.add(
            Reading(device_id=moist.id, seq=1, ts=_ts(0), value=25.0)
        )
        db_session.add(
            Reading(device_id=flow.id, seq=1, ts=_ts(15), value=100.0)
        )
        db_session.add(
            Reading(device_id=flow.id, seq=2, ts=_ts(30), value=100.0)
        )
        await db_session.commit()

        events = await get_zone_irrigation_events(
            db_session, str(test_zone.id), include_over_irrigation=True
        )

        assert len(events) == 1
        assert events[0].over_irrigation is False

    @pytest.mark.asyncio
    async def test_over_irrigation_exactly_40_is_true(
        self, db_session, test_farm, test_zone, test_devices
    ):
        flow, moist = test_devices

        db_session.add(
            Reading(device_id=moist.id, seq=1, ts=_ts(0), value=40.0)
        )
        db_session.add(
            Reading(device_id=flow.id, seq=1, ts=_ts(15), value=50.0)
        )
        await db_session.commit()

        events = await get_zone_irrigation_events(
            db_session, str(test_zone.id), include_over_irrigation=True
        )

        assert events[0].over_irrigation is True

    @pytest.mark.asyncio
    async def test_over_irrigation_none_when_no_prior_moisture(
        self, db_session, test_farm, test_zone, test_devices
    ):
        flow, moist = test_devices

        db_session.add(
            Reading(device_id=flow.id, seq=1, ts=_ts(15), value=100.0)
        )
        await db_session.commit()

        events = await get_zone_irrigation_events(
            db_session, str(test_zone.id), include_over_irrigation=True
        )

        assert events[0].over_irrigation is None

    @pytest.mark.asyncio
    async def test_over_irrigation_not_set_when_flag_false(
        self, db_session, test_farm, test_zone, test_devices
    ):
        flow, moist = test_devices

        db_session.add(
            Reading(device_id=moist.id, seq=1, ts=_ts(0), value=90.0)
        )
        db_session.add(
            Reading(device_id=flow.id, seq=1, ts=_ts(15), value=100.0)
        )
        await db_session.commit()

        events = await get_zone_irrigation_events(
            db_session, str(test_zone.id), include_over_irrigation=False
        )

        assert events[0].over_irrigation is None

    @pytest.mark.asyncio
    async def test_over_irrigation_uses_last_reading_before_event(
        self, db_session, test_farm, test_zone, test_devices
    ):
        flow, moist = test_devices

        db_session.add(
            Reading(device_id=moist.id, seq=1, ts=_ts(0), value=80.0)
        )
        db_session.add(
            Reading(device_id=moist.id, seq=2, ts=_ts(10), value=20.0)
        )
        db_session.add(
            Reading(device_id=flow.id, seq=1, ts=_ts(15), value=100.0)
        )
        await db_session.commit()

        events = await get_zone_irrigation_events(
            db_session, str(test_zone.id), include_over_irrigation=True
        )

        assert events[0].over_irrigation is False
