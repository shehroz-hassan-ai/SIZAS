from datetime import datetime

from pydantic import BaseModel


class AdminSummaryResponse(BaseModel):
    total_users: int
    total_admins: int
    total_projects: int
    total_tasks: int
    completed_tasks: int
    failed_tasks: int
    running_tasks: int
    awaiting_approval_tasks: int
    queued_tasks: int


class AdminUserResponse(BaseModel):
    id: str
    email: str
    full_name: str | None
    role: str
    created_at: datetime
    last_login: datetime
    session_status: str
    project_count: int
    total_tasks: int
    completed_tasks: int
    failed_tasks: int
    running_tasks: int
    queued_tasks: int
    awaiting_approval_tasks: int


class AdminUsersResponse(BaseModel):
    items: list[AdminUserResponse]
    total: int
    limit: int
    offset: int


class AdminProjectResponse(BaseModel):
    id: str
    name: str
    owner_name: str | None
    owner_email: str
    created_at: datetime
    task_count: int
    current_activity: str


class AdminProjectsResponse(BaseModel):
    items: list[AdminProjectResponse]
    total: int
    limit: int
    offset: int


class AdminTaskResponse(BaseModel):
    id: str
    title: str
    project_id: str
    project_name: str
    owner_name: str | None
    owner_email: str
    status: str
    created_at: datetime
    updated_at: datetime
    completed_at: datetime | None
    approval_status: str


class AdminTasksResponse(BaseModel):
    items: list[AdminTaskResponse]
    total: int
    limit: int
    offset: int


class AdminActivityResponse(BaseModel):
    id: str
    event_type: str
    actor_name: str | None
    actor_email: str | None
    timestamp: datetime
    target_type: str | None
    target_id: str | None
    result: str


class AdminActivityListResponse(BaseModel):
    items: list[AdminActivityResponse]
    total: int
    limit: int
    offset: int


class AdminHealthResponse(BaseModel):
    api: str
    database: str
    agent_execution: str
    total_users: int | None
    total_projects: int | None
    total_tasks: int | None
