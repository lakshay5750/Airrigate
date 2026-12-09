
"""
SQLAlchemy ORM models for Airrigate.

Design decisions:
- Timestamps stored in UTC (timestamptz) throughout. Timezone conversion for
  display/grouping happens at query time.
- (device_id, seq) has a UNIQUE constraint enforced at the DB level to guarantee
  idempotent ingestion even under concurrent requests.
- Indexes on Reading.ts and Reading.device_id support time-range and device queries.
- Rejection stores the raw payload as JSONB so we never lose context.
- gateway_key_hash stores a bcrypt hash of the raw key; auth uses hash comparison.
  gateway_key_prefix (first 8 chars) lets us do a fast indexed lookup before
  the expensive bcrypt verify so we never bcrypt-verify every farm on every request.
"""

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Integer,
    DateTime,
    Float,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


class Base(DeclarativeBase):
    pass


class Farm(Base):
    __tablename__ = "farms"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    timezone: Mapped[str] = mapped_column(String(64), nullable=False)

    # Raw key kept only for the seed script to show users the plaintext once.
    # Auth NEVER compares this directly — it uses gateway_key_hash.
    gateway_key: Mapped[str] = mapped_column(
        String(128), nullable=False, unique=True
    )

    # bcrypt hash of the raw key (60-char string)
    gateway_key_hash: Mapped[str] = mapped_column(
        String(128), nullable=False, server_default=""
    )

    # First 8 chars of the raw key — indexed so auth can narrow candidates
    # before the expensive bcrypt compare
    gateway_key_prefix: Mapped[str] = mapped_column(
        String(8), nullable=False, server_default=""
    )

    zones: Mapped[list["Zone"]] = relationship(
        "Zone", back_populates="farm"
    )
    rejections: Mapped[list["Rejection"]] = relationship(
        "Rejection", back_populates="farm"
    )


class Zone(Base):
    __tablename__ = "zones"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    farm_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("farms.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    area_hectares: Mapped[float] = mapped_column(Float, nullable=False)

    farm: Mapped["Farm"] = relationship(
        "Farm", back_populates="zones"
    )
    devices: Mapped[list["Device"]] = relationship(
        "Device", back_populates="zone"
    )


class Device(Base):
    __tablename__ = "devices"

    # String IDs like "GA-Z1-FLOW" as specified
    id: Mapped[str] = mapped_column(String(64), primary_key=True)

    zone_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("zones.id", ondelete="CASCADE"),
        nullable=False,
    )

    type: Mapped[str] = mapped_column(
        String(32), nullable=False
    )  # flow_meter | soil_moisture

    zone: Mapped["Zone"] = relationship(
        "Zone", back_populates="devices"
    )
    readings: Mapped[list["Reading"]] = relationship(
        "Reading", back_populates="device"
    )


class Reading(Base):
    __tablename__ = "readings"

    __table_args__ = (
        UniqueConstraint(
            "device_id", "seq", name="uq_reading_device_seq"
        ),
        # Fast lookup by device + time range (the most common query pattern)
        Index("ix_reading_device_ts", "device_id", "ts"),
        # Support time-range queries without a device filter
        Index("ix_reading_ts", "ts"),
    )

    # BIGINT in PostgreSQL, INTEGER in SQLite for autoincrement compatibility
    id: Mapped[int] = mapped_column(
        BigInteger().with_variant(Integer, "sqlite"),
        primary_key=True,
        autoincrement=True,
    )

    device_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("devices.id", ondelete="CASCADE"),
        nullable=False,
    )

    seq: Mapped[int] = mapped_column(BigInteger, nullable=False)

    ts: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    value: Mapped[float] = mapped_column(
        Float, nullable=False
    )

    device: Mapped["Device"] = relationship(
        "Device", back_populates="readings"
    )


class Rejection(Base):
    __tablename__ = "rejections"

    __table_args__ = (
        Index("ix_rejection_farm_reason", "farm_id", "reason"),
        Index("ix_rejection_received_at", "received_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )

    farm_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("farms.id", ondelete="CASCADE"),
        nullable=False,
    )

    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )

    raw_payload: Mapped[dict] = mapped_column(
        JSONB, nullable=False
    )

    reason: Mapped[str] = mapped_column(
        String(64), nullable=False
    )

    farm: Mapped["Farm"] = relationship(
        "Farm", back_populates="rejections"
    )
