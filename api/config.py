"""Application configuration loaded from environment variables."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for the PTLC Pipeline API and engines."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    log_level: str = "INFO"
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    api_base_url: str = "http://localhost:8000"

    database_url: str = "sqlite:///./data/ptlc.db"

    storage_backend: str = "local"
    local_artifact_dir: str = "./data/artifacts"
    azure_storage_connection_string: str = ""
    azure_storage_container: str = "ptlc-artifacts"

    github_token: str = ""
    github_repo: str = ""
    github_branch: str = "main"
    ptlc_webhook_token: str = "change-me-webhook-secret"

    blazemeter_api_key: str = ""
    blazemeter_api_secret: str = ""
    blazemeter_project_id: str = ""

    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_use_tls: bool = True
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""

    regression_p95_threshold_pct: float = 10.0

    ai_provider: str = "none"
    ai_correlation_fallback: bool = False
    ai_report_summary: bool = False
    gemini_api_key: str = ""
    gemini_model: str = "gemini-2.0-flash"
    groq_api_key: str = ""
    groq_model: str = "llama-3.1-8b-instant"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "llama3.2"

    @property
    def artifact_dir_path(self) -> Path:
        """Return resolved local artifact directory path."""
        return Path(self.local_artifact_dir)


@lru_cache
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
