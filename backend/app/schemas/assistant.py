from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AssistantConversationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    project_id: UUID | None = None


class AssistantMessageCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: str = Field(min_length=1, max_length=4000)
    client_message_id: UUID

    @field_validator("content")
    @classmethod
    def normalize_content(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("Message must not be blank.")
        return normalized


class AssistantConversationResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    project_id: str | None
    title: str
    created_at: datetime
    updated_at: datetime


class AssistantMessageResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    role: Literal["user", "assistant"]
    content: str
    message_metadata: dict[str, object] | None
    created_at: datetime


class AssistantTaskLink(BaseModel):
    id: str
    project_id: str
    status: str
    objective: str


class AssistantMessageResult(BaseModel):
    user_message: AssistantMessageResponse
    assistant_message: AssistantMessageResponse
    agent_task: AssistantTaskLink | None = None
