"""Configuration management and environment settings for ForgeReview."""

from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application-wide settings loaded from environment or .env file."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    host: str = Field(default="127.0.0.1", description="Server host")
    port: int = Field(default=8000, description="Server port")
    debug: bool = Field(default=False, description="Debug mode")
    log_level: str = Field(default="INFO", description="Logging level")

    # GitHub integration
    github_app_id: str | None = Field(default=None, description="GitHub App ID")
    github_app_private_key_path: Path | None = Field(
        default=None, description="Path to GitHub App private key PEM file"
    )
    github_webhook_secret: str | None = Field(
        default=None, description="GitHub webhook HMAC secret"
    )

    # AI integration
    gemini_api_key: str | None = Field(default=None, description="Google Gemini API key")
    openai_api_key: str | None = Field(default=None, description="OpenAI API key")


settings = Settings()
