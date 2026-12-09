
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from app.api.routes import devices, farms, telemetry, zones

app = FastAPI(
    title="Airrigate Field Telemetry API",
    description="Ingest and query irrigation sensor data.",
    version="1.0.0",
)


# Routers
app.include_router(telemetry.router, tags=["telemetry"])
app.include_router(devices.router)
app.include_router(zones.router)
app.include_router(farms.router)


@app.get("/health", include_in_schema=False)
async def health():
    return JSONResponse({"status": "ok"})
