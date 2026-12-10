from functools import lru_cache
from pathlib import Path
import re
from fnmatch import fnmatchcase
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _strip_wrapping_quotes(value: object) -> object:
    if not isinstance(value, str):
        return value
    value = value.strip()
    while len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1].strip()
    return value


def _clean_csv_item(value: str) -> str:
    return value.strip().strip("\"'").strip()


class Settings(BaseSettings):
    app_name: str = "SIZAS API"
    app_env: str = "development"
    api_prefix: str = "/api/v1"
    frontend_origin: str = "http://localhost:3000"
    database_url: str | None = None
    database_pool_size: int = Field(default=5, ge=1, le=50)
    database_max_overflow: int = Field(default=10, ge=0, le=100)
    database_pool_timeout_seconds: int = Field(default=30, ge=1, le=300)
    database_pool_recycle_seconds: int = Field(default=1800, ge=60, le=86400)
    gemini_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("gemini_api_key", "google_api_key"),
    )
    gemini_model: str = "gemini-1.5-flash"
    gemini_embedding_model: str = "gemini-embedding-001"
    gemini_use_vertex: bool = False
    agent_workspace_root: Path = Path("data/workspaces")
    agent_max_iterations: int = Field(default=5, ge=1, le=10)
    agent_max_tool_calls: int = Field(default=10, ge=1, le=10)
    agent_tool_timeout_seconds: int = Field(default=120, ge=1, le=120)
    agent_max_input_chars: int = Field(default=16000, ge=1024, le=64000)
    agent_max_output_chars: int = Field(default=12000, ge=1024, le=64000)
    agent_max_file_bytes: int = Field(default=65536, ge=1024, le=1048576)
    agent_max_files: int = Field(default=500, ge=1, le=2000)
    agent_max_archive_bytes: int = Field(default=25000000, ge=1048576, le=100000000)
    agent_max_archive_uncompressed_bytes: int = Field(
        default=128000000,
        ge=1048576,
        le=500000000,
    )
    agent_rag_chunk_chars: int = Field(default=3200, ge=512, le=8000)
    agent_rag_chunk_overlap_chars: int = Field(default=400, ge=0, le=2000)
    agent_rag_top_k: int = Field(default=6, ge=1, le=20)
    agent_rag_max_chunks: int = Field(default=12000, ge=1, le=20000)
    google_client_id: str = ""
    google_client_ids: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:3000/api/auth/google/callback"
    allowed_origins: str = ""
    admin_google_subs: str = ""
    session_ttl_seconds: int = 604800
    oauth_state_ttl_seconds: int = 600

    @field_validator(
        "frontend_origin",
        "google_client_id",
        "google_client_ids",
        "google_client_secret",
        "google_redirect_uri",
        "allowed_origins",
        mode="before",
    )
    @classmethod
    def clean_auth_environment_values(cls, value: object) -> object:
        return _strip_wrapping_quotes(value)

    @property
    def google_oauth_client_ids(self) -> tuple[str, ...]:
        values = [
            self.google_client_id,
            *(
                _clean_csv_item(value)
                for value in self.google_client_ids.split(",")
            ),
        ]
        return tuple(
            dict.fromkeys(
                _clean_csv_item(value)
                for value in values
                if isinstance(value, str) and _clean_csv_item(value)
            )
        )

    @property
    def allowed_origin_patterns(self) -> tuple[str, ...]:
        values = (
            tuple(
                _clean_csv_item(value)
                for value in self.allowed_origins.split(",")
            )
            if self.allowed_origins
            else (self.frontend_origin,)
        )
        return tuple(dict.fromkeys(value for value in values if value))

    @property
    def cors_allowed_origins(self) -> list[str]:
        return [
            origin
            for origin in self.allowed_origin_patterns
            if "*" not in origin
        ]

    @property
    def cors_allowed_origin_regex(self) -> str | None:
        wildcard_patterns = [
            re.escape(origin).replace(r"\*", "[^/]+")
            for origin in self.allowed_origin_patterns
            if "*" in origin
        ]
        if not wildcard_patterns:
            return None
        return "^(?:" + "|".join(wildcard_patterns) + ")$"

    @property
    def origins_configured(self) -> bool:
        return any(
            _clean_csv_item(value)
            for value in self.allowed_origins.split(",")
        )

    def is_origin_allowed(self, origin: str | None) -> bool:
        if not origin:
            return False
        try:
            parsed = urlsplit(origin)
        except ValueError:
            return False
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.netloc
            or parsed.path
            or parsed.query
            or parsed.fragment
            or parsed.username is not None
            or parsed.password is not None
        ):
            return False
        return any(
            fnmatchcase(origin, pattern)
            for pattern in self.allowed_origin_patterns
        )

    @property
    def configured_admin_google_subs(self) -> frozenset[str]:
        return frozenset(
            subject.strip()
            for subject in self.admin_google_subs.split(",")
            if subject.strip()
        )

    @property
    def secure_cookies(self) -> bool:
        return self.app_env.lower() != "development"

    model_config = SettingsConfigDict(
        env_file=(
            Path(__file__).resolve().parent.parent.parent / ".env",
            ".env",
        ),
        env_file_encoding="utf-8",
        extra="ignore",
    )


@lru_cache
def get_settings() -> Settings:
    return Settings()