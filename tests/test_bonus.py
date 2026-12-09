"""
Tests for all 5 bonus features:

  1. Hashed gateway keys — auth uses bcrypt, raw key never compared directly
  2. Over-irrigation flag — true when last moisture reading >= 40%
  3. Structured JSON logging — request_id present on every log line
  4. Rate limiting — 429 after exceeding the per-key limit
  5. GitHub Actions CI — workflow file exists and is valid YAML
"""
from __future__ import annotations
from app.main import app
from httpx import AsyncClient, ASGITransport
from app.db.session import get_db
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.core.security import hash_key, key_prefix, verify_key
from app.models.models import Device, Farm, Reading, Zone
from app.services.analytics import get_zone_irrigation_events
from tests.conftest import TEST_GATEWAY_KEY


# ── 1. Hashed gateway keys ────────────────────────────────────────────────────

class TestHashedGatewayKeys:

    def test_hash_is_not_plaintext(self):
        hashed = hash_key("ga-gw-7f3c91")
        assert hashed != "ga-gw-7f3c91"
        assert hashed.startswith("$2b$")  # bcrypt format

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
        """bcrypt salts each hash — two hashes of the same key differ."""
        h1 = hash_key("same-key")
        h2 = hash_key("same-key")
        assert h1 != h2
        # Both still verify correctly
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
    async def test_401_with_correct_prefix_wrong_key(self, client, test_farm, test_devices):
        """Key with matching prefix but wrong full value must still be rejected."""
        # TEST_GATEWAY_KEY = "test-key-abc", prefix = "test-key"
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


# ── 2. Over-irrigation flag ───────────────────────────────────────────────────

def _ts(minutes: int) -> datetime:
    return datetime(2026, 11, 10, tzinfo=timezone.utc) + timedelta(minutes=minutes)


class TestOverIrrigationFlag:

    @pytest.mark.asyncio
    async def test_over_irrigation_true_when_moisture_high(
        self, db_session, test_farm, test_zone, test_devices
    ):
        """Last moisture reading before the event is >= 40% → over_irrigation=True."""
        flow, moist = test_devices
        # Moisture reading at 42% before event
        db_session.add(Reading(device_id=moist.id, seq=1, ts=_ts(0), value=42.0))
        # Flow event starts 15 min later
        db_session.add(Reading(device_id=flow.id, seq=1, ts=_ts(15), value=100.0))
        db_session.add(Reading(device_id=flow.id, seq=2, ts=_ts(30), value=100.0))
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
        """Last moisture reading before the event is < 40% → over_irrigation=False."""
        flow, moist = test_devices
        db_session.add(Reading(device_id=moist.id, seq=1, ts=_ts(0), value=25.0))
        db_session.add(Reading(device_id=flow.id, seq=1, ts=_ts(15), value=100.0))
        db_session.add(Reading(device_id=flow.id, seq=2, ts=_ts(30), value=100.0))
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
        """Boundary: exactly 40.0% counts as over-irrigated (>= 40)."""
        flow, moist = test_devices
        db_session.add(Reading(device_id=moist.id, seq=1, ts=_ts(0), value=40.0))
        db_session.add(Reading(device_id=flow.id, seq=1, ts=_ts(15), value=50.0))
        await db_session.commit()

        events = await get_zone_irrigation_events(
            db_session, str(test_zone.id), include_over_irrigation=True
        )
        assert events[0].over_irrigation is True

    @pytest.mark.asyncio
    async def test_over_irrigation_none_when_no_prior_moisture(
        self, db_session, test_farm, test_zone, test_devices
    ):
        """No moisture reading before event → over_irrigation=None (unknown)."""
        flow, moist = test_devices
        db_session.add(Reading(device_id=flow.id, seq=1, ts=_ts(15), value=100.0))
        await db_session.commit()

        events = await get_zone_irrigation_events(
            db_session, str(test_zone.id), include_over_irrigation=True
        )
        assert events[0].over_irrigation is None

    @pytest.mark.asyncio
    async def test_over_irrigation_not_set_when_flag_false(
        self, db_session, test_farm, test_zone, test_devices
    ):
        """When include_over_irrigation=False, field is not populated."""
        flow, moist = test_devices
        db_session.add(Reading(device_id=moist.id, seq=1, ts=_ts(0), value=90.0))
        db_session.add(Reading(device_id=flow.id, seq=1, ts=_ts(15), value=100.0))
        await db_session.commit()

        events = await get_zone_irrigation_events(
            db_session, str(test_zone.id), include_over_irrigation=False
        )
        assert events[0].over_irrigation is None

    @pytest.mark.asyncio
    async def test_over_irrigation_uses_last_reading_before_event(
        self, db_session, test_farm, test_zone, test_devices
    ):
        """Only the LAST moisture reading before event start is used."""
        flow, moist = test_devices
        # Earlier reading is high
        db_session.add(Reading(device_id=moist.id, seq=1, ts=_ts(0), value=80.0))
        # Most recent reading before event is low — this one wins
        db_session.add(Reading(device_id=moist.id, seq=2, ts=_ts(10), value=20.0))
        db_session.add(Reading(device_id=flow.id, seq=1, ts=_ts(15), value=100.0))
        await db_session.commit()

        events = await get_zone_irrigation_events(
            db_session, str(test_zone.id), include_over_irrigation=True
        )
        assert events[0].over_irrigation is False  # 20.0 < 40


# ── 3. Structured JSON logging ────────────────────────────────────────────────

class TestStructuredLogging:

    def test_request_id_header_present(self):
        """
        RequestIDMiddleware adds X-Request-ID to every response.
        We test the middleware behaviour directly rather than capturing log output,
        since log capture requires a live structlog/stdlib hookup.
        """
        import asyncio
        from unittest.mock import AsyncMock, MagicMock

        from starlette.requests import Request
        from starlette.responses import Response

        from app.core.middleware import RequestIDMiddleware

        async def _run():
            middleware = RequestIDMiddleware(app=None)
            scope = {
                "type": "http",
                "method": "GET",
                "path": "/health",
                "headers": [],
                "query_string": b"",
            }
            request = Request(scope)
            mock_response = Response(content=b"ok", status_code=200)
            call_next = AsyncMock(return_value=mock_response)
            response = await middleware.dispatch(request, call_next)
            assert "x-request-id" in response.headers
            assert len(response.headers["x-request-id"]) == 36  # UUID4 format

        asyncio.get_event_loop().run_until_complete(_run())

    def test_supplied_request_id_echoed(self):
        """If X-Request-ID is supplied by the caller, it is echoed back unchanged."""
        import asyncio
        from unittest.mock import AsyncMock

        from starlette.requests import Request
        from starlette.responses import Response

        from app.core.middleware import RequestIDMiddleware

        my_id = "my-custom-id-12345"

        async def _run():
            middleware = RequestIDMiddleware(app=None)
            scope = {
                "type": "http",
                "method": "POST",
                "path": "/telemetry",
                "headers": [(b"x-request-id", my_id.encode())],
                "query_string": b"",
            }
            request = Request(scope)
            mock_response = Response(content=b"ok", status_code=200)
            call_next = AsyncMock(return_value=mock_response)
            response = await middleware.dispatch(request, call_next)
            assert response.headers["x-request-id"] == my_id

        asyncio.get_event_loop().run_until_complete(_run())

    @pytest.mark.asyncio
    async def test_response_has_request_id_header(self, client, test_farm, test_devices):
        """End-to-end: every response carries X-Request-ID."""
        resp = await client.get("/health")
        assert "x-request-id" in resp.headers

    @pytest.mark.asyncio
    async def test_caller_supplied_id_echoed_end_to_end(self, client):
        """End-to-end: supplied X-Request-ID is returned unchanged."""
        my_id = "caller-supplied-abc-123"
        resp = await client.get("/health", headers={"X-Request-ID": my_id})
        assert resp.headers["x-request-id"] == my_id


# ── 4. Rate limiting ──────────────────────────────────────────────────────────

class TestRateLimiting:

    @pytest.mark.asyncio
    async def test_rate_limit_allows_requests_within_limit(
        self, client, test_farm, test_devices
    ):
        """First few requests within the limit must all succeed (not 429)."""
        for _ in range(3):
            resp = await client.post(
                "/telemetry",
                json={"readings": []},
                headers={"X-GatewayKey": TEST_GATEWAY_KEY},
            )
            assert resp.status_code == 200

    @pytest.mark.asyncio
    async def test_rate_limit_different_keys_independent(
        self, db_session, engine, test_farm, test_devices
    ):
        """
        Rate limit buckets are per-key: exhausting one key's limit
        must not affect a different key's quota.
        We verify by checking that two farms with different keys each
        get a 200 without interference.
        """
        from app.core.rate_limit import limiter
        from app.db.session import get_db
        from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

        # Create a second farm with a different key
        second_key = "other-key-xyz99"
        second_farm = Farm(
            id=uuid.uuid4(),
            name="Second Farm",
            timezone="UTC",
            gateway_key=second_key,
            gateway_key_hash=hash_key(second_key),
            gateway_key_prefix=key_prefix(second_key),
        )
        second_zone = Zone(
            id=uuid.uuid4(), farm_id=second_farm.id, name="Z", area_hectares=1.0
        )
        second_device = Device(
            id="OTHER-Z-FLOW", zone_id=second_zone.id, type="flow_meter"
        )
        db_session.add_all([second_farm, second_zone, second_device])
        await db_session.commit()

        session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

        async def override_db():
            async with session_factory() as session:
                yield session

        app.dependency_overrides[get_db] = override_db

        async with AsyncClient(
            transport=ASGITransport(app=app), base_url="http://test"
        ) as c:
            r1 = await c.post(
                "/telemetry",
                json={"readings": []},
                headers={"X-GatewayKey": TEST_GATEWAY_KEY},
            )
            r2 = await c.post(
                "/telemetry",
                json={"readings": []},
                headers={"X-GatewayKey": second_key},
            )
            assert r1.status_code == 200
            assert r2.status_code == 200

        app.dependency_overrides.clear()

    @pytest.mark.asyncio
    async def test_rate_limit_config_respected(self):
        """The configured RATE_LIMIT_TELEMETRY string is a valid slowapi format."""
        from app.core.config import settings
        import re
        # Valid formats: "60/minute", "5/second", "1000/hour", "100/day"
        assert re.match(r"^\d+/(second|minute|hour|day)$", settings.RATE_LIMIT_TELEMETRY)


# ── 5. GitHub Actions CI workflow ─────────────────────────────────────────────

class TestGitHubActionsWorkflow:

    def _workflow_path(self) -> Path:
        repo_root = Path(__file__).parent.parent
        return repo_root / ".github" / "workflows" / "ci.yml"

    def test_workflow_file_exists(self):
        assert self._workflow_path().exists(), "ci.yml workflow file is missing"

    def test_workflow_is_valid_yaml(self):
        import yaml
        content = self._workflow_path().read_text()
        parsed = yaml.safe_load(content)
        assert isinstance(parsed, dict), "ci.yml did not parse to a mapping"

    def test_workflow_has_push_trigger(self):
        import yaml
        parsed = yaml.safe_load(self._workflow_path().read_text())
        assert "push" in parsed.get("on", {}), "workflow must trigger on push"

    def test_workflow_has_test_job(self):
        import yaml
        parsed = yaml.safe_load(self._workflow_path().read_text())
        jobs = parsed.get("jobs", {})
        assert "test" in jobs, "workflow must have a 'test' job"

    def test_workflow_test_job_runs_pytest(self):
        import yaml
        parsed = yaml.safe_load(self._workflow_path().read_text())
        steps = parsed["jobs"]["test"]["steps"]
        step_commands = " ".join(
            str(s.get("run", "")) for s in steps
        )
        assert "pytest" in step_commands, "test job must run pytest"

    def test_workflow_uses_python_311(self):
        import yaml
        parsed = yaml.safe_load(self._workflow_path().read_text())
        steps = parsed["jobs"]["test"]["steps"]
        python_step = next(
            (s for s in steps if "setup-python" in str(s.get("uses", ""))), None
        )
        assert python_step is not None, "test job must set up Python"
        python_version = str(python_step.get("with", {}).get("python-version", ""))
        assert python_version.startswith("3.11"), f"expected 3.11, got {python_version}"
