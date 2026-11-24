from fastapi import APIRouter, Depends
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.agent.redaction import redact_text
from app.api.dependencies.auth import get_current_user
from app.db.session import get_db
from app.models import AgentTask, Project, User
from app.schemas.dashboard import DashboardSummaryResponse, RecentTaskResponse

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/summary", response_model=DashboardSummaryResponse)
def get_dashboard_summary(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> DashboardSummaryResponse:
    project_count = db.scalar(
        select(func.count(Project.id)).where(Project.user_id == user.id)
    ) or 0
    counts = db.execute(
        select(
            func.count(AgentTask.id).label("total"),
            func.count(AgentTask.id)
            .filter(AgentTask.status == "completed")
            .label("completed"),
            func.count(AgentTask.id)
            .filter(AgentTask.status == "failed")
            .label("failed"),
            func.count(AgentTask.id)
            .filter(AgentTask.status == "running")
            .label("running"),
            func.count(AgentTask.id)
            .filter(AgentTask.status == "awaiting_approval")
            .label("awaiting_approval"),
            func.count(AgentTask.id)
            .filter(AgentTask.status == "queued")
            .label("queued"),
        ).where(AgentTask.user_id == user.id)
    ).one()
    recent = db.execute(
        select(AgentTask, Project.name)
        .join(
            Project,
            (Project.id == AgentTask.project_id)
            & (Project.user_id == AgentTask.user_id),
        )
        .where(
            AgentTask.user_id == user.id,
            Project.user_id == user.id,
        )
        .order_by(AgentTask.updated_at.desc(), AgentTask.id)
        .limit(8)
    ).all()
    return DashboardSummaryResponse(
        total_projects=project_count,
        total_tasks=counts.total,
        completed_tasks=counts.completed,
        failed_tasks=counts.failed,
        running_tasks=counts.running,
        awaiting_approval_tasks=counts.awaiting_approval,
        queued_tasks=counts.queued,
        recent_tasks=[
            RecentTaskResponse(
                id=task.id,
                project_id=task.project_id,
                project_name=project_name,
                title=redact_text(task.title),
                status=task.status,
                updated_at=task.updated_at,
            )
            for task, project_name in recent
        ],
    )
