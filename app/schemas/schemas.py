from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


# ── Telemetry ingestion ──────────────────────────────────────────────────────

class RawReading(BaseModel):
    device_id: str
    seq: int
    ts: Any  # validated in service layer so we can capture the raw value on rejection
    value: Any


class TelemetryRequest(BaseModel):
    readings: list[RawReading]


class RejectionDetail(BaseModel):
    index: int
    reason: str


class TelemetryResponse(BaseModel):
    accepted: int
    duplicates: int
    rejected: list[RejectionDetail]


# ── Readings ─────────────────────────────────────────────────────────────────

class ReadingOut(BaseModel):
    device_id: str
    seq: int
    ts: datetime
    value: float

    model_config = {"from_attributes": True}


class ReadingsPage(BaseModel):
    items: list[ReadingOut]
    next_cursor: str | None = None


# ── Gaps ─────────────────────────────────────────────────────────────────────

class GapOut(BaseModel):
    from_ts: datetime = Field(alias="from")
    to_ts: datetime = Field(alias="to")
    missing_readings: int

    model_config = {"populate_by_name": True}


# ── Daily rollup ─────────────────────────────────────────────────────────────

class DeviceCompleteness(BaseModel):
    device_id: str
    completeness: float


class DailyRollupOut(BaseModel):
    date: str  # YYYY-MM-DD in farm's local timezone
    water_litres: float
    avg_moisture: float | None
    min_moisture: float | None
    completeness: list[DeviceCompleteness]


# ── Irrigation events ────────────────────────────────────────────────────────

class IrrigationEventOut(BaseModel):
    start: datetime
    end: datetime
    readings: int
    total_litres: float
    over_irrigation: bool | None = None


# ── Rejections ───────────────────────────────────────────────────────────────

class RejectionOut(BaseModel):
    id: uuid.UUID
    received_at: datetime
    raw_payload: dict
    reason: str

    model_config = {"from_attributes": True}


# ── Error ────────────────────────────────────────────────────────────────────

class ErrorResponse(BaseModel):
    detail: str
