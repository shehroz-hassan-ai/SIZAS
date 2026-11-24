from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

ApprovedCheck = Literal[
    "python_tests",
    "python_compile",
    "frontend_tests",
    "frontend_lint",
    "frontend_typecheck",
    "frontend_build",
]


class AgentTaskCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: UUID
    objective: str = Field(min_length=1, max_length=4000)
    approved_checks: list[ApprovedCheck] = Field(default_factory=list, max_length=6)

    @field_validator("objective")
    @classmethod
    def normalize_objective(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Objective must not be blank.")
        return normalized

    @field_validator("approved_checks")
    @classmethod
    def unique_checks(cls, value: list[ApprovedCheck]) -> list[ApprovedCheck]:
        if len(set(value)) != len(value):
            raise ValueError("Approved checks must be unique.")
        return value


class AgentTaskResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str
    status: str
    objective: str
    plan: dict[str, object] | None
    result_data: dict[str, object] | None
    created_at: datetime
    updated_at: datetime


class AgentStepResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    sequence: int
    step_type: str
    status: str
    input_data: dict[str, object] | None
    output_data: dict[str, object] | None
    started_at: datetime | None
    completed_at: datetime | None


class ExecutionLogResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    level: str
    message: str
    created_at: datetime


class TaskReportResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    summary: str
    report_data: dict[str, object] | None
    created_at: datetime
    updated_at: datetime


class CodeChangeResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    file_path: str
    diff: str
    status: str
    created_at: datetime


class CodeChangeApprovalResponse(BaseModel):
    id: str
    status: str
    backup_path: str | None = None


class AgentConfigurationResponse(BaseModel):
    max_iterations: int
    max_tool_calls: int
    tool_timeout_seconds: int
    max_input_chars: int
    max_output_chars: int
    max_file_bytes: int
    max_files: int
    workspace_scope: str
    embedding_model: str
    vector_storage: str
    rag_chunk_chars: int
    rag_top_k: int
    rag_max_chunks: int
    approved_checks: list[ApprovedCheck]
