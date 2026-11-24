from datetime import datetime, timezone
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, literal, or_, select, text, union_all
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.agent.redaction import redact_text
from app.api.dependencies.auth import require_admin
from app.core.config import get_settings
from app.db.session import get_db
from app.models import (
    AdminAuditEvent,
    AgentTask,
    AuthSession,
    CodeChange,
    Project,
    User,
)
from app.schemas.admin import (
    AdminActivityListResponse,
    AdminActivityResponse,
    AdminHealthResponse,
    AdminProjectResponse,
    AdminProjectsResponse,
    AdminSummaryResponse,
    AdminTaskResponse,
    AdminTasksResponse,
    AdminUserResponse,
    AdminUsersResponse,
)

router = APIRouter(prefix="/admin", tags=["admin"])
PageLimit = Query(default=25, ge=1, le=100)
PageOffset = Query(default=0, ge=0, le=1_000_000)


def _record_admin_event(
    db: Session,
    admin: User,
    event_type: str,
    *,
    target_type: str | None = None,
    target_id: str | None = None,
) -> None:
    db.add(
        AdminAuditEvent(
            actor_user_id=admin.id,
            event_type=event_type,
            target_type=target_type,
            target_id=target_id,
            result="success",
        )
    )
    db.commit()


def _search_pattern(search: str | None) -> str | None:
    if search is None:
        return None
    value = search.strip()
    if not value:
        return None
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _user_metrics():
    active_sessions = (
        select(
            AuthSession.user_id.label("user_id"),
            func.count(AuthSession.id).label("active_sessions"),
        )
        .where(
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > datetime.now(timezone.utc),
        )
        .group_by(AuthSession.user_id)
        .subquery()
    )
    projects = (
        select(Project.user_id.label("user_id"), func.count(Project.id).label("project_count"))
        .group_by(Project.user_id)
        .subquery()
    )
    tasks = (
        select(
            AgentTask.user_id.label("user_id"),
            func.count(AgentTask.id).label("total_tasks"),
            func.count(AgentTask.id)
            .filter(AgentTask.status == "completed")
            .label("completed_tasks"),
            func.count(AgentTask.id)
            .filter(AgentTask.status == "failed")
            .label("failed_tasks"),
            func.count(AgentTask.id)
            .filter(AgentTask.status == "running")
            .label("running_tasks"),
            func.count(AgentTask.id)
            .filter(AgentTask.status == "queued")
            .label("queued_tasks"),
            func.count(AgentTask.id)
            .filter(AgentTask.status == "awaiting_approval")
            .label("awaiting_approval_tasks"),
        )
        .group_by(AgentTask.user_id)
        .subquery()
    )
    return active_sessions, projects, tasks


def _user_response(row) -> AdminUserResponse:
    user, active_sessions, project_count, total, completed, failed, running, queued, approval = row
    return AdminUserResponse(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role,
        created_at=user.created_at,
        last_login=user.last_login,
        session_status="active" if active_sessions else "inactive",
        project_count=project_count or 0,
        total_tasks=total or 0,
        completed_tasks=completed or 0,
        failed_tasks=failed or 0,
        running_tasks=running or 0,
        queued_tasks=queued or 0,
        awaiting_approval_tasks=approval or 0,
    )


def _get_users(
    db: Session,
    *,
    search: str | None,
    role: Literal["user", "admin"] | None,
    session_status: Literal["active", "inactive"] | None,
    limit: int,
    offset: int,
    user_id: str | None = None,
) -> tuple[list[AdminUserResponse], int]:
    active_sessions, projects, tasks = _user_metrics()
    active_count = func.coalesce(active_sessions.c.active_sessions, 0)
    filters = []
    pattern = _search_pattern(search)
    if pattern:
        filters.append(
            or_(
                User.email.ilike(pattern, escape="\\"),
                User.full_name.ilike(pattern, escape="\\"),
            )
        )
    if role:
        filters.append(User.role == role)
    if session_status == "active":
        filters.append(active_count > 0)
    elif session_status == "inactive":
        filters.append(active_count == 0)
    if user_id:
        filters.append(User.id == user_id)

    statement = (
        select(
            User,
            active_count,
            func.coalesce(projects.c.project_count, 0),
            func.coalesce(tasks.c.total_tasks, 0),
            func.coalesce(tasks.c.completed_tasks, 0),
            func.coalesce(tasks.c.failed_tasks, 0),
            func.coalesce(tasks.c.running_tasks, 0),
            func.coalesce(tasks.c.queued_tasks, 0),
            func.coalesce(tasks.c.awaiting_approval_tasks, 0),
        )
        .outerjoin(active_sessions, active_sessions.c.user_id == User.id)
        .outerjoin(projects, projects.c.user_id == User.id)
        .outerjoin(tasks, tasks.c.user_id == User.id)
        .where(*filters)
        .order_by(User.created_at.desc(), User.id)
        .limit(limit)
        .offset(offset)
    )
    rows = db.execute(statement).all()

    count_statement = (
        select(func.count(User.id))
        .outerjoin(active_sessions, active_sessions.c.user_id == User.id)
        .where(*filters)
    )
    total = db.scalar(count_statement) or 0
    return [_user_response(row) for row in rows], total


@router.get("/summary", response_model=AdminSummaryResponse)
def get_admin_summary(
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> AdminSummaryResponse:
    total_users = db.scalar(select(func.count(User.id))) or 0
    total_admins = db.scalar(select(func.count(User.id)).where(User.role == "admin")) or 0
    total_projects = db.scalar(select(func.count(Project.id))) or 0
    task_counts = db.execute(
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
        )
    ).one()
    _record_admin_event(db, admin, "admin.summary.viewed", target_type="dashboard")
    return AdminSummaryResponse(
        total_users=total_users,
        total_admins=total_admins,
        total_projects=total_projects,
        total_tasks=task_counts.total,
        completed_tasks=task_counts.completed,
        failed_tasks=task_counts.failed,
        running_tasks=task_counts.running,
        awaiting_approval_tasks=task_counts.awaiting_approval,
        queued_tasks=task_counts.queued,
    )


@router.get("/users", response_model=AdminUsersResponse)
def list_admin_users(
    search: str | None = Query(default=None, max_length=100),
    role: Literal["user", "admin"] | None = None,
    session_status: Literal["active", "inactive"] | None = None,
    limit: int = PageLimit,
    offset: int = PageOffset,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> AdminUsersResponse:
    items, total = _get_users(
        db,
        search=search,
        role=role,
        session_status=session_status,
        limit=limit,
        offset=offset,
    )
    _record_admin_event(db, admin, "admin.users.listed", target_type="users")
    return AdminUsersResponse(items=items, total=total, limit=limit, offset=offset)


@router.get("/users/{user_id}", response_model=AdminUserResponse)
def read_admin_user(
    user_id: UUID,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> AdminUserResponse:
    items, total = _get_users(
        db,
        search=None,
        role=None,
        session_status=None,
        limit=1,
        offset=0,
        user_id=str(user_id),
    )
    if not total:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found.")
    _record_admin_event(
        db, admin, "admin.user.viewed", target_type="user", target_id=str(user_id)
    )
    return items[0]


@router.get("/projects", response_model=AdminProjectsResponse)
def list_admin_projects(
    search: str | None = Query(default=None, max_length=100),
    limit: int = PageLimit,
    offset: int = PageOffset,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> AdminProjectsResponse:
    task_counts = (
        select(
            AgentTask.project_id.label("project_id"),
            func.count(AgentTask.id).label("task_count"),
            func.count(AgentTask.id)
            .filter(AgentTask.status == "running")
            .label("running"),
            func.count(AgentTask.id)
            .filter(AgentTask.status == "awaiting_approval")
            .label("awaiting_approval"),
            func.count(AgentTask.id)
            .filter(AgentTask.status == "queued")
            .label("queued"),
        )
        .group_by(AgentTask.project_id)
        .subquery()
    )
    filters = []
    pattern = _search_pattern(search)
    if pattern:
        filters.append(
            or_(
                Project.name.ilike(pattern, escape="\\"),
                User.email.ilike(pattern, escape="\\"),
                User.full_name.ilike(pattern, escape="\\"),
            )
        )
    query = (
        select(
            Project,
            User.full_name,
            User.email,
            func.coalesce(task_counts.c.task_count, 0),
            func.coalesce(task_counts.c.running, 0),
            func.coalesce(task_counts.c.awaiting_approval, 0),
            func.coalesce(task_counts.c.queued, 0),
        )
        .join(User, User.id == Project.user_id)
        .outerjoin(task_counts, task_counts.c.project_id == Project.id)
        .where(*filters)
        .order_by(Project.created_at.desc(), Project.id)
        .limit(limit)
        .offset(offset)
    )
    rows = db.execute(query).all()
    count_query = (
        select(func.count(Project.id))
        .join(User, User.id == Project.user_id)
        .where(*filters)
    )
    total = db.scalar(count_query) or 0
    items = [
        AdminProjectResponse(
            id=project.id,
            name=project.name,
            owner_name=owner_name,
            owner_email=owner_email,
            created_at=project.created_at,
            task_count=task_count,
            current_activity=(
                "running"
                if running
                else "awaiting_approval"
                if approval
                else "queued"
                if queued
                else "idle"
                if task_count
                else "no_tasks"
            ),
        )
        for project, owner_name, owner_email, task_count, running, approval, queued in rows
    ]
    _record_admin_event(db, admin, "admin.projects.listed", target_type="projects")
    return AdminProjectsResponse(items=items, total=total, limit=limit, offset=offset)


@router.get("/tasks", response_model=AdminTasksResponse)
def list_admin_tasks(
    search: str | None = Query(default=None, max_length=100),
    task_status: Literal[
        "queued", "running", "completed", "failed", "awaiting_approval"
    ] | None = Query(default=None, alias="status"),
    limit: int = PageLimit,
    offset: int = PageOffset,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> AdminTasksResponse:
    changes = (
        select(
            CodeChange.task_id.label("task_id"),
            func.count(CodeChange.id)
            .filter(CodeChange.status.in_(("proposed", "applying")))
            .label("pending"),
            func.count(CodeChange.id)
            .filter(CodeChange.status == "applied")
            .label("applied"),
            func.count(CodeChange.id)
            .filter(CodeChange.status == "rejected")
            .label("rejected"),
        )
        .group_by(CodeChange.task_id)
        .subquery()
    )
    filters = []
    if task_status:
        filters.append(AgentTask.status == task_status)
    pattern = _search_pattern(search)
    if pattern:
        filters.append(
            or_(
                AgentTask.id.ilike(pattern, escape="\\"),
                AgentTask.title.ilike(pattern, escape="\\"),
                Project.name.ilike(pattern, escape="\\"),
                User.email.ilike(pattern, escape="\\"),
                User.full_name.ilike(pattern, escape="\\"),
            )
        )
    query = (
        select(
            AgentTask,
            Project.name,
            User.full_name,
            User.email,
            func.coalesce(changes.c.pending, 0),
            func.coalesce(changes.c.applied, 0),
            func.coalesce(changes.c.rejected, 0),
        )
        .join(Project, Project.id == AgentTask.project_id)
        .join(User, User.id == AgentTask.user_id)
        .outerjoin(changes, changes.c.task_id == AgentTask.id)
        .where(*filters)
        .order_by(AgentTask.updated_at.desc(), AgentTask.id)
        .limit(limit)
        .offset(offset)
    )
    rows = db.execute(query).all()
    count_query = (
        select(func.count(AgentTask.id))
        .join(Project, Project.id == AgentTask.project_id)
        .join(User, User.id == AgentTask.user_id)
        .where(*filters)
    )
    total = db.scalar(count_query) or 0
    items = [
        AdminTaskResponse(
            id=task.id,
            title=redact_text(task.title)[:255],
            project_id=task.project_id,
            project_name=project_name,
            owner_name=owner_name,
            owner_email=owner_email,
            status=task.status,
            created_at=task.created_at,
            updated_at=task.updated_at,
            completed_at=(
                task.updated_at if task.status in {"completed", "failed"} else None
            ),
            approval_status=(
                "awaiting_approval"
                if task.status == "awaiting_approval" or pending
                else "approved"
                if applied
                else "rejected"
                if rejected
                else "not_required"
            ),
        )
        for task, project_name, owner_name, owner_email, pending, applied, rejected in rows
    ]
    _record_admin_event(db, admin, "admin.tasks.listed", target_type="tasks")
    return AdminTasksResponse(items=items, total=total, limit=limit, offset=offset)


@router.get("/activity", response_model=AdminActivityListResponse)
def list_admin_activity(
    limit: int = Query(default=25, ge=1, le=100),
    offset: int = PageOffset,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> AdminActivityListResponse:
    admin_events = select(
        AdminAuditEvent.id.label("id"),
        AdminAuditEvent.event_type.label("event_type"),
        User.full_name.label("actor_name"),
        User.email.label("actor_email"),
        AdminAuditEvent.created_at.label("timestamp"),
        AdminAuditEvent.target_type.label("target_type"),
        AdminAuditEvent.target_id.label("target_id"),
        AdminAuditEvent.result.label("result"),
    ).outerjoin(User, User.id == AdminAuditEvent.actor_user_id)
    login_events = select(
        (literal("login:") + AuthSession.id).label("id"),
        literal("auth.login").label("event_type"),
        User.full_name.label("actor_name"),
        User.email.label("actor_email"),
        AuthSession.created_at.label("timestamp"),
        literal("session").label("target_type"),
        literal(None, type_=AuthSession.id.type).label("target_id"),
        literal("success").label("result"),
    ).join(User, User.id == AuthSession.user_id).where(AuthSession.created_at.is_not(None))
    logout_events = select(
        (literal("logout:") + AuthSession.id).label("id"),
        literal("auth.logout").label("event_type"),
        User.full_name.label("actor_name"),
        User.email.label("actor_email"),
        AuthSession.revoked_at.label("timestamp"),
        literal("session").label("target_type"),
        literal(None, type_=AuthSession.id.type).label("target_id"),
        literal("success").label("result"),
    ).join(User, User.id == AuthSession.user_id).where(AuthSession.revoked_at.is_not(None))
    events = union_all(admin_events, login_events, logout_events).subquery()
    total = db.scalar(select(func.count()).select_from(events)) or 0
    rows = db.execute(
        select(events)
        .order_by(events.c.timestamp.desc(), events.c.id)
        .limit(limit)
        .offset(offset)
    ).all()
    items = [AdminActivityResponse(**row._mapping) for row in rows]
    _record_admin_event(db, admin, "admin.activity.viewed", target_type="audit_log")
    return AdminActivityListResponse(items=items, total=total, limit=limit, offset=offset)


@router.get("/health", response_model=AdminHealthResponse)
def get_admin_health(
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin),
) -> AdminHealthResponse:
    try:
        db.execute(text("SELECT 1"))
        total_users = db.scalar(select(func.count(User.id)))
        total_projects = db.scalar(select(func.count(Project.id)))
        total_tasks = db.scalar(select(func.count(AgentTask.id)))
    except SQLAlchemyError:
        db.rollback()
        return AdminHealthResponse(
            api="available",
            database="unavailable",
            agent_execution=(
                "configured" if get_settings().gemini_api_key else "not_configured"
            ),
            total_users=None,
            total_projects=None,
            total_tasks=None,
        )
    _record_admin_event(db, admin, "admin.health.checked", target_type="system")
    return AdminHealthResponse(
        api="available",
        database="available",
        agent_execution="configured" if get_settings().gemini_api_key else "not_configured",
        total_users=total_users or 0,
        total_projects=total_projects or 0,
        total_tasks=total_tasks or 0,
    )
