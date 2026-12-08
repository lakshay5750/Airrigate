"""
Test configuration.

Uses SQLite in-memory via aiosqlite for fast, isolated tests.
PostgreSQL-specific column types (JSONB, UUID) are shimmed for SQLite compatibility.
Hashed gateway keys: test_farm fixture now stores a real bcrypt hash so auth works end-to-end.
Rate limiter: reset between tests so limits don't bleed across test functions.
"""
import uuid

import pytest
import pytest_asyncio
import sqlalchemy as sa
from httpx import ASGITransport, AsyncClient
from sqlalchemy.dialects import postgresql
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.security import hash_key, key_prefix
from app.db.session import get_db
from app.main import app
from app.models.models import Base, Device, Farm, Zone

TEST_DB_URL = "sqlite+aiosqlite:///:memory:"
TEST_GATEWAY_KEY = "test-key-abc"


# ── SQLite compatibility shims ────────────────────────────────────────────────

class _JsonFallback(sa.TypeDecorator):
    """Store JSONB as TEXT in SQLite."""
    impl = sa.Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        import json
        return json.dumps(value) if value is not None else None

    def process_result_value(self, value, dialect):
        import json
        return json.loads(value) if value is not None else None


class _UUIDFallback(sa.TypeDecorator):
    """Store UUID as TEXT in SQLite."""
    impl = sa.Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return str(value) if value is not None else None

    def process_result_value(self, value, dialect):
        return uuid.UUID(value) if value is not None else None


postgresql.JSONB = _JsonFallback       # type: ignore[attr-defined]
postgresql.UUID = _UUIDFallback        # type: ignore[attr-defined]


# ── Engine / session fixtures ─────────────────────────────────────────────────

@pytest_asyncio.fixture(scope="function")
async def engine():
    eng = create_async_engine(TEST_DB_URL, echo=False)
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    yield eng
    async with eng.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
    await eng.dispose()


@pytest_asyncio.fixture(scope="function")
async def db_session(engine):
    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with session_factory() as session:
        yield session


# ── Domain fixtures ───────────────────────────────────────────────────────────

@pytest_asyncio.fixture(scope="function")
async def test_farm(db_session):
    """Farm with a properly hashed gateway key so auth works in HTTP tests."""
    farm = Farm(
        id=uuid.uuid4(),
        name="Test Farm",
        timezone="Asia/Kolkata",
        gateway_key=TEST_GATEWAY_KEY,
        gateway_key_hash=hash_key(TEST_GATEWAY_KEY),
        gateway_key_prefix=key_prefix(TEST_GATEWAY_KEY),
    )
    db_session.add(farm)
    await db_session.commit()
    await db_session.refresh(farm)
    return farm


@pytest_asyncio.fixture(scope="function")
async def test_zone(db_session, test_farm):
    zone = Zone(
        id=uuid.uuid4(),
        farm_id=test_farm.id,
        name="Zone 1",
        area_hectares=2.0,
    )
    db_session.add(zone)
    await db_session.commit()
    await db_session.refresh(zone)
    return zone


@pytest_asyncio.fixture(scope="function")
async def test_devices(db_session, test_zone):
    flow = Device(id="TEST-Z1-FLOW", zone_id=test_zone.id, type="flow_meter")
    moist = Device(id="TEST-Z1-MOIST", zone_id=test_zone.id, type="soil_moisture")
    db_session.add_all([flow, moist])
    await db_session.commit()
    return flow, moist


# ── HTTP client fixture ───────────────────────────────────────────────────────

@pytest_asyncio.fixture(scope="function")
async def client(engine):
    """
    HTTP test client wired to the in-memory test DB.
    Rate limiter storage is reset before each test so limits don't bleed.
    """
    from app.core.rate_limit import limiter

    # Reset in-memory rate limit counters between tests
    try:
        limiter._storage.reset()
    except Exception:
        pass  # Redis or other backend — reset not needed in unit tests

    session_factory = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)

    async def override_db():
        async with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as c:
        yield c
    app.dependency_overrides.clear()
