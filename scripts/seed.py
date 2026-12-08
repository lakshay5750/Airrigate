"""
Seed script: load farms, zones and devices from seed.json into the database.
Gateway keys are hashed with bcrypt before storage (bonus feature).
Run with:  python -m scripts.seed
"""
import asyncio
import json
import sys
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import settings
from app.core.security import hash_key, key_prefix
from app.models.models import Device, Farm, Zone

SEED_FILE = Path(__file__).parent.parent / "seed.json"


async def seed(session: AsyncSession) -> None:
    data = json.loads(SEED_FILE.read_text())

    for farm_data in data["farms"]:
        result = await session.execute(
            select(Farm).where(Farm.gateway_key == farm_data["gateway_key"])
        )
        farm = result.scalar_one_or_none()
        if farm is None:
            raw_key = farm_data["gateway_key"]
            farm = Farm(
                id=uuid.uuid4(),
                name=farm_data["name"],
                timezone=farm_data["timezone"],
                gateway_key=raw_key,
                gateway_key_hash=hash_key(raw_key),
                gateway_key_prefix=key_prefix(raw_key),
            )
            session.add(farm)
            await session.flush()
            print(f"  Created farm: {farm.name} ({farm.id})")
            print(f"    gateway_key: {raw_key}  [hashed in DB]")
        else:
            # Backfill hash if missing (upgrade path)
            if not farm.gateway_key_hash:
                farm.gateway_key_hash = hash_key(farm.gateway_key)
                farm.gateway_key_prefix = key_prefix(farm.gateway_key)
                await session.flush()
            print(f"  Farm already exists: {farm.name}")

        for zone_data in farm_data["zones"]:
            result = await session.execute(
                select(Zone).where(Zone.farm_id == farm.id, Zone.name == zone_data["name"])
            )
            zone = result.scalar_one_or_none()
            if zone is None:
                zone = Zone(
                    id=uuid.uuid4(),
                    farm_id=farm.id,
                    name=zone_data["name"],
                    area_hectares=zone_data["area_hectares"],
                )
                session.add(zone)
                await session.flush()
                print(f"    Created zone: {zone.name} ({zone.id})")
            else:
                print(f"    Zone already exists: {zone.name}")

            for dev_data in zone_data["devices"]:
                result = await session.execute(
                    select(Device).where(Device.id == dev_data["id"])
                )
                device = result.scalar_one_or_none()
                if device is None:
                    device = Device(
                        id=dev_data["id"],
                        zone_id=zone.id,
                        type=dev_data["type"],
                    )
                    session.add(device)
                    print(f"      Created device: {device.id}")
                else:
                    print(f"      Device already exists: {device.id}")

    await session.commit()
    print("Seed complete.")


async def main() -> None:
    engine = create_async_engine(settings.DATABASE_URL, echo=False)
    async_session = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)
    async with async_session() as session:
        await seed(session)
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
