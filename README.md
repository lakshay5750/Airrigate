# Airrigate — Field Telemetry API

A REST API that ingests sensor readings from irrigation farm gateways, validates and stores them, and answers analytical queries: daily water usage, data gaps, and irrigation events.

---

## Quick Start

```bash
# 1. Clone and enter the repo
git clone <repo-url> && cd airrigate

# 2. Start the API, database, and Redis
docker-compose up --build

# API available at http://localhost:8000
# Swagger UI:        http://localhost:8000/docs
```

`docker-compose up` runs three things automatically:
1. `alembic upgrade head` — applies all schema migrations
2. `python -m scripts.seed` — loads farms, zones and devices from `seed.json` (hashes gateway keys)
3. `uvicorn` — starts the API server on port 8000

---

## Replay the sample telemetry

In a second terminal, after the API is running:

```bash
python -m scripts.replay
# Options: --url http://localhost:8000  --batch-size 100
```

---

## Run the tests

```bash
pip install -r requirements.txt
pytest -v
```

Tests use an in-memory SQLite database — no running Postgres or Redis required.

---

## API Reference

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/telemetry` | Ingest a batch of readings (`X-GatewayKey` header required) |
| `GET` | `/devices/{id}/readings` | Readings sorted by `ts`, cursor-paginated |
| `GET` | `/devices/{id}/gaps` | Missing-data periods for a device |
| `GET` | `/zones/{id}/daily` | Daily rollup (`from` and `to` as `YYYY-MM-DD`) |
| `GET` | `/zones/{id}/irrigation-events` | Irrigation events (`over_irrigation=true` for bonus flag) |
| `GET` | `/farms/{id}/rejections` | Rejected readings, filterable by `reason` |

Full interactive docs at `/docs` (Swagger UI) and `/redoc`.

### Example: ingest readings

```bash
curl -X POST http://localhost:8000/telemetry \
  -H "Content-Type: application/json" \
  -H "X-GatewayKey: ga-gw-7f3c91" \
  -d '{
    "readings": [
      {"device_id": "GA-Z1-FLOW", "seq": 1, "ts": "2026-11-10T00:00:00Z", "value": 150.0}
    ]
  }'
```

```json
{"accepted": 1, "duplicates": 0, "rejected": []}
```

---

## Schema

```
farms
  id                 uuid PK
  name               varchar(255)
  timezone           varchar(64)       IANA timezone (e.g. "Asia/Kolkata")
  gateway_key        varchar(128)      raw key — displayed once at seed time only
  gateway_key_hash   varchar(128)      bcrypt hash — used for all auth comparisons
  gateway_key_prefix varchar(8)        first 8 chars — indexed for fast pre-filter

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

## Ingestion rules

Each reading is validated in this order; the first failure stops processing for that reading:

1. **`unknown_device`** — `device_id` not in this gateway's farm
2. **`invalid_timestamp`** — `ts` is not a valid ISO 8601 string with a timezone offset
3. **`future_timestamp`** — `ts` is more than 5 minutes ahead of server time
4. **`out_of_range`** — flow meter outside [0, 2000] L or moisture outside [0, 100] %
5. **Duplicate (silent skip)** — `(device_id, seq)` already stored; counted as `duplicates`

---

## Additional features

### 1 — Hashed gateway keys (`app/core/security.py`)

Gateway keys are hashed with **bcrypt (cost 12)** before being stored. Auth uses a two-step lookup to avoid verifying every farm on every request:

1. `WHERE gateway_key_prefix = key[:8]` — fast indexed filter to narrow candidates
2. `bcrypt.checkpw(key, hash)` — constant-time verification on the O(1) candidates

The raw key is stored in `gateway_key` only so the seed script can print it once. All auth code paths use `gateway_key_hash` exclusively.

```
wrong key, correct prefix  → prefix filter matches, bcrypt compare fails → 401
correct key                → prefix filter matches, bcrypt compare passes → 200
completely wrong key       → prefix filter returns no rows               → 401
```

### 2 — Over-irrigation flag (`GET /zones/{id}/irrigation-events?over_irrigation=true`)

Each irrigation event gets an `over_irrigation` boolean:

- `true` — the last soil-moisture reading recorded **before the event started** was ≥ 40%
- `false` — it was < 40%
- `null` — no prior moisture reading exists for the zone

```bash
curl "http://localhost:8000/zones/{zone_id}/irrigation-events?over_irrigation=true"
```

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

### 3 — Structured JSON logging (`app/core/logging.py`, `app/core/middleware.py`)

Every log line is a JSON object. A UUID4 **request ID** is injected into structlog's context-var store by `RequestIDMiddleware` at the start of each request and cleared after, so it appears on every line produced during that request — including deep inside service functions.

```json
{"event": "telemetry batch processed", "request_id": "a3f1c...", "farm_id": "...",
 "accepted": 96, "duplicates": 2, "rejected": 0,
 "logger": "app.api.routes.telemetry", "level": "info",
 "timestamp": "2026-12-07T10:00:00.123456Z"}
```

The `X-Request-ID` response header echoes the ID back so callers can correlate their own logs with ours. If the caller supplies `X-Request-ID`, that value is reused unchanged.

Set `JSON_LOGS=false` in `.env` for pretty coloured console output during local development.

### 4 — Rate limiting per gateway key (`app/core/rate_limit.py`)

`POST /telemetry` is rate-limited to **60 requests per minute per gateway key** using [slowapi](https://github.com/laurentS/slowapi). Exceeding the limit returns `429 Too Many Requests`.

- Key function: `X-GatewayKey` header, falling back to client IP
- Backend: **Redis** when `REDIS_URL` is set (distributed, works across multiple API instances); **in-memory** otherwise (suitable for single-process dev/test)
- Limit is configurable via `RATE_LIMIT_TELEMETRY` in `.env` (e.g. `"120/minute"`, `"10/second"`)

```bash
# Redis is included in docker-compose and wired automatically
REDIS_URL=redis://redis:6379
RATE_LIMIT_TELEMETRY=60/minute
```

### 5 — GitHub Actions CI (`.github/workflows/ci.yml`)

Three jobs run on every push and pull request:

| Job | What it does |
|-----|-------------|
| **test** | Installs deps, runs `pytest` on Python 3.11 |
| **lint** | Runs `ruff check` on all source files |
| **docker** | Builds the Docker image (runs only after `test` passes) |

---

## Design decisions

### Why bcrypt with a prefix index?

Bcrypt is intentionally slow (that's the point), so verifying every farm row on every request would be unacceptably expensive at scale. The `gateway_key_prefix` column (first 8 chars, indexed) narrows the candidate list to effectively one row in practice, making auth O(one bcrypt verify) regardless of how many farms exist.

### Why Python for sequential analytics instead of SQL?

Gap detection and irrigation event splitting both require walking a sorted sequence and maintaining running state. This is clearer and more testable in Python. Daily rollup bucketing uses SQL `AT TIME ZONE` because PostgreSQL handles DST-safe local-date conversion correctly server-side.

### Idempotent ingestion

The `UNIQUE(device_id, seq)` constraint is the authority on duplicates. `INSERT … ON CONFLICT DO NOTHING` returns the rowcount, so we count duplicates from the difference. A Python pre-check would have a TOCTOU race under concurrent batches.

### Timestamps: always UTC in the DB

All `ts` values are stored as `timestamptz` (UTC). The farm's timezone is applied only at query time. This avoids ambiguity at DST transitions.

### Pagination

Cursor-based on readings uses an opaque base64-encoded `(ts, seq)` cursor. Stable under inserts, efficient with the `(device_id, ts)` composite index.

---

## Configuration reference

| Variable | Default | Description |
|----------|---------|-------------|
| `DATABASE_URL` | `postgresql+asyncpg://...` | Async Postgres DSN |
| `MAX_BATCH_SIZE` | `500` | Max readings per POST /telemetry |
| `FUTURE_TOLERANCE_SECONDS` | `300` | How far ahead a timestamp can be |
| `JSON_LOGS` | `true` | `false` for pretty dev console output |
| `REDIS_URL` | `""` | Redis DSN for distributed rate limiting |
| `RATE_LIMIT_TELEMETRY` | `"60/minute"` | Per-key rate limit on POST /telemetry |

Copy `.env.example` to `.env` and edit as needed.
