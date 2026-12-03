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
    # "Accedi con Mamify" (OAuth 2.0 authorization code + PKCE). The app's address must be
    # listed in Mamify > Impostazioni > App > Accedi con Mamify > "Web app autorizzate".
    public_url: str = "https://ibruapp.mamify.ai"
    mamify_authorize_url: str = "https://www.mamify.app/m/mamify/sso/authorize"
    mamify_token_url: str = "https://www.mamify.app/m/api/plugins/mamify/sso/token"
    mamify_userinfo_url: str = "https://www.mamify.app/m/api/plugins/mamify/sso/userinfo"
    # Empty = the app's address with the final slash (what is written in Mamify).
    mamify_client_id: str = ""
    # Old client login with email + password (registration form, password change, admin reset).
    # Off: clients use only Mamify. Set CLIENT_PASSWORD_LOGIN=true in .env to switch it back on.
    client_password_login: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
