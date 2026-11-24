from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator


class ProjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=4000)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Project name must not be blank.")
        return normalized


class ProjectFileUpload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    path: str
    content: str


class ProjectFilesUpload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    files: list[ProjectFileUpload]


class ProjectCreateFromFiles(ProjectCreate):
    files: list[ProjectFileUpload]


class ProjectUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=4000)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = value.strip()
        if not normalized:
            raise ValueError("Project name must not be blank.")
        return normalized


class ProjectResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    description: str | None
    created_at: datetime
    updated_at: datetime


class ProjectWorkspaceResponse(BaseModel):
    file_count: int
    sample_files: list[str]
    truncated: bool
    max_archive_bytes: int
    max_file_bytes: int


class ProjectWorkspaceFileResponse(BaseModel):
    path: str
    content: str


class ProjectWorkspaceImportResponse(BaseModel):
    files_imported: int
    files_skipped: int
    bytes_imported: int


class ProjectFileVersionResponse(BaseModel):
    id: str
    task_id: str
    change_id: str
    file_path: str
    previous_content: str | None = None
    content: str | None = None
    created_at: datetime


class ProjectIndexResponse(BaseModel):
    files_seen: int
    files_indexed: int
    files_unchanged: int
    files_skipped: int
    chunks_indexed: int
    chunks_removed: int
    embedding_model: str
    vector_storage: str
