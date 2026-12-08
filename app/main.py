from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from app.api.routes import devices, farms, telemetry, zones
from app.core.config import settings
from app.core.logging import configure_logging
from app.core.middleware import RequestIDMiddleware
from app.core.rate_limit import limiter

# Configure structured JSON logging before anything else logs
configure_logging(json_logs=settings.JSON_LOGS)

app = FastAPI(
    title="Airrigate Field Telemetry API",
    description="Ingest and query irrigation sensor data.",
    version="1.0.0",
)

# ── Middleware (order matters: outermost = first to run on request) ───────────

# 1. Request-ID: inject request_id into every structlog line
app.add_middleware(RequestIDMiddleware)

# 2. Rate limiting via slowapi
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
app.add_middleware(SlowAPIMiddleware)

# ── Routers ───────────────────────────────────────────────────────────────────

app.include_router(telemetry.router, tags=["telemetry"])
app.include_router(devices.router)
app.include_router(zones.router)
app.include_router(farms.router)


@app.get("/health", include_in_schema=False)
async def health():
    return JSONResponse({"status": "ok"})
