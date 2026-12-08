"""
Per-gateway-key rate limiting using slowapi.

slowapi wraps limits.storage backends — Redis when configured, in-memory
otherwise. The rate-limit key function extracts the X-GatewayKey header so
each farm gateway has its own independent bucket.

Usage in a route:
    from app.core.rate_limit import limiter
    from app.core.config import settings

    @router.post("/telemetry")
    @limiter.limit(settings.RATE_LIMIT_TELEMETRY, key_func=gateway_key_func)
    async def post_telemetry(request: Request, ...):
        ...

The Request parameter must be present in the route signature for slowapi to
inject its limit checks — FastAPI routes can omit it normally, but slowapi
needs it.
"""

from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.core.config import settings


def gateway_key_func(request: Request) -> str:
    """Rate-limit key: gateway key header, falling back to IP."""
    return request.headers.get("X-GatewayKey") or get_remote_address(request)


def _build_limiter() -> Limiter:
    if settings.REDIS_URL:
        storage_uri = settings.REDIS_URL
    else:
        # In-memory — fine for a single-process deployment / tests
        storage_uri = "memory://"
    return Limiter(key_func=gateway_key_func, storage_uri=storage_uri)


limiter = _build_limiter()
