
from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    DATABASE_URL: str = "postgresql+asyncpg://airrigate:airrigate@db:5432/airrigate"
    MAX_BATCH_SIZE: int = 500
    FUTURE_TOLERANCE_SECONDS: int = 300

    model_config = {"env_file": ".env"}


settings = Settings()
