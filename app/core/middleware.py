"""
Middleware for the Airrigate API.

RequestIDMiddleware
-------------------
- Generates a UUID4 request ID for every incoming request (or reuses
  X-Request-ID if the caller supplies one).
- Binds it to structlog's context-var store so it appears on every log
  line produced during the request, regardless of which module logs it.
- Echoes it back in the X-Request-ID response header so callers can
  correlate their own logs with ours.

RateLimitMiddleware is handled via slowapi (see main.py).
"""

import uuid

import structlog
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import Response

logger = structlog.get_logger(__name__)


class RequestIDMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next) -> Response:
        request_id = request.headers.get("X-Request-ID") or str(uuid.uuid4())

        # Bind to structlog context vars — cleared automatically after response
        structlog.contextvars.clear_contextvars()
        structlog.contextvars.bind_contextvars(request_id=request_id)

        logger.info(
            "request started",
            method=request.method,
            path=request.url.path,
        )

        response: Response = await call_next(request)

        logger.info(
            "request finished",
            method=request.method,
            path=request.url.path,
            status_code=response.status_code,
        )

        response.headers["X-Request-ID"] = request_id
        return response
