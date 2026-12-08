"""
Structured JSON logging using structlog.

Every log line emits a JSON object. A request-ID middleware injects
`request_id` into structlog's context-var store so it appears on every
log line produced during that request — including lines deep inside
service functions that never touch the request object.

Example output:
  {"event": "telemetry ingested", "request_id": "a3f1...", "accepted": 96,
   "duplicates": 2, "rejected": 3, "logger": "app.services.telemetry",
   "level": "info", "timestamp": "2026-12-07T10:00:00.123456Z"}
"""

import logging
import sys

import structlog


def configure_logging(json_logs: bool = True) -> None:
    """Call once at startup to configure structlog + stdlib logging."""
    shared_processors: list = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        structlog.processors.StackInfoRenderer(),
        structlog.processors.format_exc_info,
    ]

    if json_logs:
        renderer = structlog.processors.JSONRenderer()
    else:
        renderer = structlog.dev.ConsoleRenderer(colors=True)

    structlog.configure(
        processors=shared_processors + [
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            renderer,
        ],
        foreign_pre_chain=shared_processors,
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(logging.INFO)

    # Quiet noisy libraries
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.WARNING)
