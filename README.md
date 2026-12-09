# Airrigate — Field Telemetry API

A REST API that ingests sensor readings from irrigation farm gateways, validates and stores them, and answers analytical queries: daily water usage, data gaps, and irrigation events.

---

## Quick Start

```bash
# 1. Clone and enter the repo
git clone <repo-url>
cd airrigate

# 2. Start the API and database
docker compose up --build

# API available at http://localhost:8000
# Swagger UI:        http://localhost:8000/docs
# ReDoc:             http://localhost:8000/redoc
```

`docker compose up` runs the application startup process automatically:

1. `alembic upgrade head` — applies all schema migrations.
2. `python -m scripts.seed` — loads farms, zones, and devices from `seed.json` and generates/hashes gateway keys.
3. `uvicorn` — starts the API server on port 8000.

---

## Replay the Sample Telemetry

In a second terminal, after the API is running:

```bash
python -m scripts.replay

# Options:
# --url http://localhost:8000
# --batch-size 100
```

---

## Run the Tests

Install dependencies:

```bash
pip install -r requirements.txt
```

Run the test suite:

```bash
pytest -v
```

Tests use an in-memory SQLite database, so a running PostgreSQL database instance is not required for testing.

---

## API Reference

| Method | Path | Description |
|---|---|---|
| `POST` | `/telemetry` | Ingest a batch of readings (`X-GatewayKey` header required) |
| `GET` | `/devices/{id}/readings` | Readings sorted by `ts`, cursor-paginated |
| `GET` | `/devices/{id}/gaps` | Missing-data periods for a device |
| `GET` | `/zones/{id}/daily` | Daily rollup (`from` and `to` as `YYYY-MM-DD`) |
| `GET` | `/zones/{id}/irrigation-events` | Irrigation events, with optional over-irrigation flag |
| `GET` | `/farms/{id}/rejections` | Rejected readings, filterable by `reason` |

Full interactive API documentation is available at `/docs` (Swagger UI) and `/redoc`.

### Example: Ingest Readings

```bash
curl -X POST http://localhost:8000/telemetry \
  -H "Content-Type: application/json" \
  -H "X-GatewayKey: ga-gw-7f3c91" \
  -d '{
    "readings": [
      {
        "device_id": "GA-Z1-FLOW",
        "seq": 1,
        "ts": "2026-11-10T00:00:00Z",
        "value": 150.0
      }
    ]
  }'
```

Example response:

```json
{
  "accepted": 1,
  "duplicates": 0,
  "rejected": []
}
```

---

## Schema

```text
farms
  id                 uuid PK
  name               varchar(255)
  timezone           varchar(64)       IANA timezone (e.g. "Asia/Kolkata")
  gateway_key        varchar(128)
  gateway_key_hash   varchar(128)      bcrypt hash used for authentication
  gateway_key_prefix varchar(8)        first 8 chars, indexed for fast pre-filter

zones
  id                 uuid PK
  farm_id            uuid FK → farms   CASCADE DELETE
  name               varchar(255)
  area_hectares      float

devices
  id                 varchar(64) PK    string IDs like "GA-Z1-FLOW"
  zone_id            uuid FK → zones   CASCADE DELETE
  type               varchar(32)       "flow_meter" | "soil_moisture"

readings
  id                 bigserial PK
  device_id          varchar(64) FK → devices  CASCADE DELETE
  seq                bigint
  ts                 timestamptz
  value              float
  UNIQUE(device_id, seq)              ← idempotency constraint

rejections
  id                 uuid PK
  farm_id            uuid FK → farms   CASCADE DELETE
  received_at        timestamptz
  raw_payload        jsonb             full original reading
  reason             varchar(64)
```

---

## Ingestion Rules

Each reading is validated in this order. The first failure stops processing for that reading:

1. **`unknown_device`** — `device_id` does not belong to the authenticated gateway's farm.
2. **`invalid_timestamp`** — `ts` is not a valid ISO 8601 string with a timezone offset.
3. **`future_timestamp`** — `ts` is more than 5 minutes ahead of server time.
4. **`out_of_range`** — flow meter value is outside [0, 2000] L or soil moisture is outside [0, 100] %.
5. **Duplicate (silent skip)** — `(device_id, seq)` already exists; counted as `duplicates`.

The maximum batch size is configurable through `MAX_BATCH_SIZE`, which defaults to 500 readings.

---

## Additional Features

### 1. Hashed Gateway Keys

Implemented in `app/core/security.py`.

Gateway keys are hashed using **bcrypt (cost factor 12)** before being used for authentication. The implementation uses a two-step lookup to avoid verifying every farm on every request:

1. **Prefix lookup:** `WHERE gateway_key_prefix = key[:8]` — uses an indexed column to narrow down candidate farms.
2. **Hash verification:** `bcrypt.checkpw(key, hash)` — verifies the supplied key against the stored bcrypt hash.

Authentication uses `gateway_key_hash` rather than comparing raw gateway keys.

Example authentication outcomes:

```text
Wrong key, correct prefix:
Prefix filter matches → bcrypt verification fails → 401 Unauthorized

Correct key:
Prefix filter matches → bcrypt verification succeeds → 200 OK

Completely wrong key:
Prefix filter returns no candidates → 401 Unauthorized
```

### 2. Over-Irrigation Flag

Available through:

`GET /zones/{id}/irrigation-events?over_irrigation=true`

When enabled, each irrigation event includes an `over_irrigation` field based on the last soil-moisture reading recorded **before the event started**.

Possible values:

- `true` — previous soil-moisture reading was greater than or equal to 40%.
- `false` — previous soil-moisture reading was below 40%.
- `null` — no previous soil-moisture reading exists for the zone.

Example request:

```bash
curl "http://localhost:8000/zones/{zone_id}/irrigation-events?over_irrigation=true"
```

Example response:

```json
[
  {
    "start": "2026-11-10T06:00:00Z",
    "end": "2026-11-10T06:45:00Z",
    "readings": 4,
    "total_litres": 620.0,
    "over_irrigation": true
  }
]
```

---

## Design Decisions

### Why bcrypt with a prefix index?

Bcrypt is intentionally computationally expensive, which makes it suitable for securely hashing gateway keys.

However, verifying every farm's hash on every request would be inefficient. The `gateway_key_prefix` column stores the first eight characters of the key and is indexed.

This narrows down the candidate farms before bcrypt verification, usually requiring only one hash comparison.

### Why Python for Sequential Analytics Instead of SQL?

Gap detection and irrigation-event splitting require processing readings in chronological order while maintaining running state.

Implementing this logic in Python makes it easier to understand, test, and maintain.

Daily rollup bucketing uses SQL `AT TIME ZONE` because PostgreSQL handles timezone conversion and daylight-saving transitions correctly.

### Idempotent Ingestion

The `UNIQUE(device_id, seq)` database constraint is the authority on duplicate detection.

`INSERT ... ON CONFLICT DO NOTHING` prevents duplicate readings from being inserted. The affected row count is used to calculate the number of duplicates.

A separate Python pre-check is avoided because it could introduce a race condition when multiple batches are processed concurrently.

### Timestamps: Always UTC in the Database

All timestamps are stored as `timestamptz` (UTC).

The farm's configured timezone is applied during analytical queries. This avoids ambiguity around daylight-saving transitions and keeps timestamp storage consistent.

### Cursor-Based Pagination

Reading pagination uses an opaque Base64-encoded `(ts, seq)` cursor.

This provides stable pagination using chronological ordering and supports efficient queries with the `(device_id, ts)` composite index.

---

## Configuration Reference

| Variable | Default | Description |
|---|---|---|
| `DATABASE_URL` | `postgresql+asyncpg://...` | Async PostgreSQL connection string |
| `MAX_BATCH_SIZE` | `500` | Maximum readings per `POST /telemetry` request |
| `FUTURE_TOLERANCE_SECONDS` | `300` | Maximum allowed future timestamp tolerance in seconds |

Copy `.env.example` to `.env` and update the values as needed.

---

## Technologies Used

- **Backend:** Python, FastAPI
- **Database:** PostgreSQL
- **ORM / Database Access:** SQLAlchemy (async)
- **Migrations:** Alembic
- **Authentication:** bcrypt
- **Validation:** Pydantic
- **Testing:** Pytest, SQLite
- **Containerization:** Docker, Docker Compose

