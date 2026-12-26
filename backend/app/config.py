"""Application configuration via environment variables."""

from pydantic_settings import BaseSettings, SettingsConfigDict
from functools import lru_cache


class Settings(BaseSettings):
    """Fathom backend configuration.

    Reads from environment variables or .env file.
    """

    DATABASE_URL: str = "postgresql+asyncpg://fathom:fathom@localhost:5432/fathom"
    FATHOM_ENDPOINT: str = "http://localhost:8000/api/v1"

    # With a key set, every request must send "Authorization: Bearer <key>".
    # Without one, anyone who can reach the server can read all traces and re-run agents.
    FATHOM_API_KEY: str | None = None

    # Folder of the built frontend. The server then shows it at "/", next to the API.
    UI_DIR: str | None = None

    # CORS origins allowed (frontend dev server)
    CORS_ORIGINS: list[str] = ["http://localhost:3000", "http://localhost:5173"]

    # Evaluation Engine configuration (Abhishek)
    JUDGE_LLM_API_KEY: str | None = None
    JUDGE_LLM_MODEL: str = "gpt-4o-mini"
    OPENAI_BASE_URL: str | None = None

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    """Cached settings singleton."""
    return Settings()
