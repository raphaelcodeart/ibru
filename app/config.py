from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    session_secret: str
    # Cookie `Secure`: true behind HTTPS (Caddy). Set false only for local tests.
    cookie_secure: bool = True
    app_name: str = "IBRU"
    timezone: str = "Europe/Rome"


@lru_cache
def get_settings() -> Settings:
    return Settings()
