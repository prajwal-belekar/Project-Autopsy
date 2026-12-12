from pydantic_settings import BaseSettings
from pydantic import field_validator
from typing import List
import os


class Settings(BaseSettings):
    DATABASE_URL: str = "sqlite:///./project_autopsy.db"
    # Accept either a JSON list or the comma-separated form used in .env.example.
    CORS_ORIGINS: List[str] = ["http://localhost:5173"]
    REPOSITORY_WORKSPACE: str = ""
    LOG_LEVEL: str = "INFO"
    API_PREFIX: str = "/api"
    # Optional: raises GitHub API rate limits for issues/PR endpoints.
    GITHUB_TOKEN: str = ""

    @field_validator("CORS_ORIGINS", mode="before")
    @classmethod
    def _split_cors(cls, value):
        if isinstance(value, str):
            return [v.strip() for v in value.split(",") if v.strip()]
        return value

    class Config:
        env_file = ".env"
        case_sensitive = True


settings = Settings()


def get_workspace_dir() -> str:
    if settings.REPOSITORY_WORKSPACE:
        return settings.REPOSITORY_WORKSPACE
    return os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "workspace")
