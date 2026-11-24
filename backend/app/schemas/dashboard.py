from datetime import datetime

from pydantic import BaseModel


class RecentTaskResponse(BaseModel):
    id: str
    project_id: str
    project_name: str
    title: str
    status: str
    updated_at: datetime


class DashboardSummaryResponse(BaseModel):
    total_projects: int
    total_tasks: int
    completed_tasks: int
    failed_tasks: int
    running_tasks: int
    awaiting_approval_tasks: int
    queued_tasks: int
    recent_tasks: list[RecentTaskResponse]
