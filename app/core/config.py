from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    DATABASE_URL: str = "postgresql+asyncpg://airrigate:airrigate@db:5432/airrigate"
    MAX_BATCH_SIZE: int = 500
    FUTURE_TOLERANCE_SECONDS: int = 300  # 5 minutes

    # Structured logging: set to "false" for pretty console output in dev
    JSON_LOGS: bool = True

    # Rate limiting (slowapi)
    # Redis URL for distributed rate limiting; falls back to in-memory if empty
    REDIS_URL: str = ""
    # Maximum POST /telemetry calls per gateway key per minute
    RATE_LIMIT_TELEMETRY: str = "60/minute"

    model_config = {"env_file": ".env"}


settings = Settings()
