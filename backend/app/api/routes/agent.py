from collections.abc import Iterator
from contextlib import ExitStack
import logging
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.agent import Agent, get_decision_provider, get_embedding_provider
from app.agent.execution_loop import CheckpointerUnavailableError
from app.agent.planner import DecisionProvider, GeminiConfigurationError
from app.agent.rag.embeddings import (
    EmbeddingConfigurationError,
    EmbeddingProvider,
)
from app.agent.redaction import redact_data, redact_text
from app.agent.run_lock import TaskAlreadyRunningError, TaskExecutionLockError
from app.agent.workspace import ProjectWorkspace, WorkspaceConflict, WorkspaceError
from app.api.dependencies.auth import AuthenticatedIdentity, get_current_user, require_csrf
from app.core.config import Settings, get_settings
from app.db.session import get_db, get_session_factory
from app.models import (
    AgentStep,
    AgentTask,
    CodeChange,
    ExecutionLog,
    Project,
    ProjectFileVersion,
    TaskReport,
    User,
)
from app.schemas.agent import (
    ApprovedCheck,
    AgentStepResponse,
    AgentConfigurationResponse,
    AgentTaskCreate,
    AgentTaskResponse,
    CodeChangeApprovalResponse,
    CodeChangeResponse,
    ExecutionLogResponse,
    TaskReportResponse,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/agent/tasks", tags=["agent"])
config_router = APIRouter(prefix="/agent", tags=["agent"])


def resume_agent_task(task_id: str, decision: str) -> None:
    """
    Resume an agent task after the proposed file change is approved or rejected.

    Opens a fresh DB session (the HTTP session is already closed), re-loads the
    task and project, then resumes the persisted LangGraph approval interrupt.

    Status transitions handled here:
      running  ->  completed | failed | awaiting_approval
    """
    db: Session = get_session_factory()()
    resources = ExitStack()
    try:
        task = db.scalar(select(AgentTask).where(AgentTask.id == task_id))
        if task is None:
            logger.warning("resume_agent_task: task %s not found", task_id)
            return
        # Only resume if still in running state (set just before this was scheduled)
        if task.status != "running":
            logger.info(
                "resume_agent_task: task %s is in status %s, skipping resume",
                task_id,
                task.status,
            )
            return
        project = db.scalar(
            select(Project).where(
                Project.id == task.project_id,
                Project.user_id == task.user_id,
            )
        )
        if project is None:
            logger.warning("resume_agent_task: project for task %s not found", task_id)
            task.status = "failed"
            db.add(task)
            db.commit()
            return

        settings = get_settings()
        try:
            provider = get_decision_provider()
            close = getattr(provider, "close", None)
            if callable(close):
                resources.callback(close)
        except GeminiConfigurationError:
            logger.error("resume_agent_task: Gemini not configured for task %s", task_id)
            task.status = "failed"
            db.add(
                ExecutionLog(
                    task_id=task.id,
                    user_id=task.user_id,
                    level="error",
                    message="Agent resume failed: Gemini API is not configured.",
                )
            )
            db.add(task)
            db.commit()
            return
        try:
            embeddings = get_embedding_provider()
            close = getattr(embeddings, "close", None)
            if callable(close):
                resources.callback(close)
        except EmbeddingConfigurationError:
            logger.error("resume_agent_task: embeddings not configured for task %s", task_id)
            task.status = "failed"
            db.add(
                ExecutionLog(
                    task_id=task.id,
                    user_id=task.user_id,
                    level="error",
                    message="Agent resume failed: Gemini embeddings are not configured.",
                )
            )
            db.add(task)
            db.commit()
            return

        db.add(
            ExecutionLog(
                task_id=task.id,
                user_id=task.user_id,
                level="info",
                message=f"Agent execution resuming after {decision} change decision.",
            )
        )
        db.commit()

        try:
            Agent(
                db=db,
                task=task,
                project=project,
                user=db.scalar(select(User).where(User.id == task.user_id)),
                settings=settings,
                provider=provider,
                embeddings=embeddings,
            ).run(resume_action=decision)
        except TaskAlreadyRunningError:
            # Another resume already in flight — safe to ignore
            logger.info("resume_agent_task: task %s already running, skipping", task_id)
        except (TaskExecutionLockError, CheckpointerUnavailableError) as exc:
            logger.error(
                "resume_agent_task: execution infrastructure unavailable for task %s: %s",
                task_id,
                exc,
            )
            task = db.scalar(select(AgentTask).where(AgentTask.id == task_id))
            if task and task.status == "running":
                task.status = "failed"
                db.add(task)
                db.add(
                    ExecutionLog(
                        task_id=task_id,
                        user_id=task.user_id,
                        level="error",
                        message="Agent resume failed because execution infrastructure was unavailable.",
                    )
                )
                db.commit()
        except Exception:
            logger.exception("resume_agent_task: unexpected failure for task %s", task_id)
            task = db.scalar(select(AgentTask).where(AgentTask.id == task_id))
            if task and task.status == "running":
                task.status = "failed"
                db.add(task)
                db.add(
                    ExecutionLog(
                        task_id=task_id,
                        user_id=task.user_id,
                        level="error",
                        message="Agent resume failed unexpectedly.",
                    )
                )
                db.commit()
    finally:
        try:
            resources.close()
        finally:
            db.close()
APPROVED_CHECKS: list[ApprovedCheck] = [
    "python_tests",
    "python_compile",
    "frontend_tests",
    "frontend_lint",
    "frontend_typecheck",
    "frontend_build",
]


@config_router.get("/config", response_model=AgentConfigurationResponse)
def read_agent_configuration(
    user: User = Depends(get_current_user),
) -> AgentConfigurationResponse:
    del user
    settings = get_settings()
    return AgentConfigurationResponse(
        max_iterations=settings.agent_max_iterations,
        max_tool_calls=settings.agent_max_tool_calls,
        tool_timeout_seconds=settings.agent_tool_timeout_seconds,
        max_input_chars=settings.agent_max_input_chars,
        max_output_chars=settings.agent_max_output_chars,
        max_file_bytes=settings.agent_max_file_bytes,
        max_files=settings.agent_max_files,
        workspace_scope="private-per-user-project",
        embedding_model=settings.gemini_embedding_model,
        vector_storage="postgresql-bytea-exact-cosine",
        rag_chunk_chars=settings.agent_rag_chunk_chars,
        rag_top_k=settings.agent_rag_top_k,
        rag_max_chunks=settings.agent_rag_max_chunks,
        approved_checks=APPROVED_CHECKS,
    )


def require_gemini_provider() -> Iterator[DecisionProvider]:
    try:
        provider = get_decision_provider()
    except GeminiConfigurationError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Gemini API is not configured.",
        ) from None
    try:
        yield provider
    finally:
        close = getattr(provider, "close", None)
        if callable(close):
            close()


def require_embedding_provider() -> Iterator[EmbeddingProvider]:
    try:
        embeddings = get_embedding_provider()
    except EmbeddingConfigurationError:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Gemini embeddings are not configured.",
        ) from None
    try:
        yield embeddings
    finally:
        close = getattr(embeddings, "close", None)
        if callable(close):
            close()


def get_owned_task(db: Session, task_id: str, user_id: str) -> AgentTask:
    task = db.scalar(
        select(AgentTask).where(
            AgentTask.id == task_id,
            AgentTask.user_id == user_id,
        )
    )
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found.")
    return task


def get_task_project(db: Session, task: AgentTask, user_id: str) -> Project:
    project = db.scalar(
        select(Project).where(
            Project.id == task.project_id,
            Project.user_id == user_id,
        )
    )
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
    return project


def _task_response(task: AgentTask) -> AgentTaskResponse:
    input_data = task.input_data if isinstance(task.input_data, dict) else {}
    plan = redact_data(input_data.get("plan"))
    safe_result = redact_data(task.result_data)
    objective = input_data.get("objective")
    if not isinstance(objective, str) or not objective.strip():
        objective = task.description or task.title
    return AgentTaskResponse(
        id=task.id,
        project_id=task.project_id,
        status=task.status,
        objective=redact_text(objective),
        plan=plan if isinstance(plan, dict) else None,
        result_data=safe_result if isinstance(safe_result, dict) else None,
        created_at=task.created_at,
        updated_at=task.updated_at,
    )


@router.post("", response_model=AgentTaskResponse, status_code=status.HTTP_201_CREATED)
def create_agent_task(
    payload: AgentTaskCreate,
    db: Session = Depends(get_db),
    identity: AuthenticatedIdentity = Depends(require_csrf),
) -> AgentTaskResponse:
    project = db.scalar(
        select(Project).where(
            Project.id == str(payload.project_id),
            Project.user_id == identity.user.id,
        )
    )
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
    settings = get_settings()
    objective = redact_text(payload.objective)[: settings.agent_max_input_chars]
    task = AgentTask(
        project_id=project.id,
        user_id=identity.user.id,
        title=objective[:255],
        description=objective,
        status="queued",
        input_data={
            "objective": objective,
            "approved_checks": list(payload.approved_checks),
        },
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    return _task_response(task)


@router.get("", response_model=list[AgentTaskResponse])
def list_agent_tasks(
    project_id: UUID | None = None,
    limit: int = Query(default=100, ge=1, le=200),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[AgentTaskResponse]:
    statement = select(AgentTask).where(AgentTask.user_id == user.id)
    if project_id is not None:
        owned_project = db.scalar(
            select(Project.id).where(
                Project.id == str(project_id),
                Project.user_id == user.id,
            )
        )
        if owned_project is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Project not found.",
            )
        statement = statement.where(AgentTask.project_id == str(project_id))
    tasks = db.scalars(
        statement.order_by(AgentTask.updated_at.desc(), AgentTask.id).limit(limit)
    ).all()
    return [_task_response(task) for task in tasks]


@router.post("/{task_id}/start", response_model=AgentTaskResponse)
def start_agent_task(
    task_id: UUID,
    db: Session = Depends(get_db),
    identity: AuthenticatedIdentity = Depends(require_csrf),
    provider: DecisionProvider = Depends(require_gemini_provider),
    embeddings: EmbeddingProvider = Depends(require_embedding_provider),
) -> AgentTaskResponse:
    task = get_owned_task(db, str(task_id), identity.user.id)
    if task.status not in {"queued", "running"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Task is not ready to start.",
        )
    project = get_task_project(db, task, identity.user.id)
    settings = get_settings()
    try:
        result = Agent(
            db=db,
            task=task,
            project=project,
            user=identity.user,
            settings=settings,
            provider=provider,
            embeddings=embeddings,
        ).run()
    except TaskAlreadyRunningError:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This task is already running.",
        ) from None
    except (TaskExecutionLockError, CheckpointerUnavailableError):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Agent execution is temporarily unavailable.",
        ) from None
    return _task_response(result)


@router.get("/{task_id}", response_model=AgentTaskResponse)
def read_agent_task(
    task_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> AgentTaskResponse:
    return _task_response(get_owned_task(db, str(task_id), user.id))


@router.get("/{task_id}/steps", response_model=list[AgentStepResponse])
def list_agent_steps(
    task_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[AgentStepResponse]:
    task = get_owned_task(db, str(task_id), user.id)
    steps = db.scalars(
        select(AgentStep)
        .where(
            AgentStep.task_id == task.id,
            AgentStep.user_id == user.id,
        )
        .order_by(AgentStep.sequence)
    ).all()
    return [
        AgentStepResponse(
            id=step.id,
            sequence=step.sequence,
            step_type=step.step_type,
            status=step.status,
            input_data=redact_data(step.input_data) if step.input_data else None,
            output_data=redact_data(step.output_data) if step.output_data else None,
            started_at=step.started_at,
            completed_at=step.completed_at,
        )
        for step in steps
    ]


@router.get("/{task_id}/logs", response_model=list[ExecutionLogResponse])
def list_agent_logs(
    task_id: UUID,
    limit: int = 100,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[ExecutionLogResponse]:
    task = get_owned_task(db, str(task_id), user.id)
    if limit < 1 or limit > 200:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid limit.")
    logs = db.scalars(
        select(ExecutionLog)
        .where(
            ExecutionLog.task_id == task.id,
            ExecutionLog.user_id == user.id,
        )
        .order_by(ExecutionLog.created_at, ExecutionLog.id)
        .limit(limit)
    ).all()
    return [
        ExecutionLogResponse(
            id=log.id,
            level=log.level,
            message=redact_text(log.message),
            created_at=log.created_at,
        )
        for log in logs
    ]


@router.get("/{task_id}/report", response_model=TaskReportResponse)
def read_agent_report(
    task_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> TaskReportResponse:
    task = get_owned_task(db, str(task_id), user.id)
    report = db.scalar(
        select(TaskReport).where(
            TaskReport.task_id == task.id,
            TaskReport.user_id == user.id,
        )
    )
    if report is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found.")
    safe_data = redact_data(report.report_data)
    return TaskReportResponse(
        id=report.id,
        summary=redact_text(report.summary),
        report_data=safe_data if isinstance(safe_data, dict) else None,
        created_at=report.created_at,
        updated_at=report.updated_at,
    )


@router.get("/{task_id}/changes", response_model=list[CodeChangeResponse])
def list_agent_changes(
    task_id: UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[CodeChangeResponse]:
    task = get_owned_task(db, str(task_id), user.id)
    changes = db.scalars(
        select(CodeChange)
        .where(
            CodeChange.task_id == task.id,
            CodeChange.user_id == user.id,
        )
        .order_by(CodeChange.created_at, CodeChange.id)
    ).all()
    return [
        CodeChangeResponse(
            id=change.id,
            file_path=change.file_path,
            diff=redact_text(change.diff),
            status=change.status,
            created_at=change.created_at,
        )
        for change in changes
    ]


def _owned_change(
    db: Session,
    task: AgentTask,
    change_id: UUID,
    user_id: str,
) -> CodeChange:
    change = db.scalar(
        select(CodeChange).where(
            CodeChange.id == str(change_id),
            CodeChange.task_id == task.id,
            CodeChange.user_id == user_id,
        )
    )
    if change is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Change not found.")
    return change


@router.post(
    "/{task_id}/changes/{change_id}/approve",
    response_model=CodeChangeApprovalResponse,
)
def approve_agent_change(
    task_id: UUID,
    change_id: UUID,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    identity: AuthenticatedIdentity = Depends(require_csrf),
) -> CodeChangeApprovalResponse:
    """
    Approve a proposed file change.
    Uses SELECT … FOR UPDATE to prevent double-approval (duplicate click safety).
    After successful apply, resumes the agent execution in the background.
    Status flow: awaiting_approval -> (applying) -> running -> completed|failed
    """
    # Atomic lock: only one request can process this change at a time
    change = db.execute(
        select(CodeChange)
        .where(
            CodeChange.id == str(change_id),
            CodeChange.task_id == str(task_id),
            CodeChange.user_id == identity.user.id,
            CodeChange.status == "proposed",
        )
        .with_for_update()
    ).scalar_one_or_none()
    if change is None:
        # Not found OR already handled (duplicate click) -> idempotent 409
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Change is not awaiting approval or has been handled already.",
        )
    task = get_owned_task(db, str(task_id), identity.user.id)
    if task.status != "awaiting_approval":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Task is not awaiting approval.",
        )
    if change.proposed_content is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Change has no content.")
    project = get_task_project(db, task, identity.user.id)

    # Mark as "applying" before writing disk so a crash leaves an auditable state
    change.status = "applying"
    db.add(change)
    db.commit()

    settings = get_settings()
    workspace = ProjectWorkspace(
        settings.agent_workspace_root,
        identity.user.id,
        project.id,
        max_file_bytes=settings.agent_max_file_bytes,
        max_files=settings.agent_max_files,
    )
    try:
        _, previous_content = workspace.read_editable(change.file_path)
        backup_path = workspace.apply_approved_content(
            change.file_path,
            change.proposed_content,
            change.expected_sha256,
            change.id,
        )
    except WorkspaceConflict:
        change.status = "conflict"
        task.status = "queued"
        db.add_all([change, task])
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="File changed since the proposal; request a fresh proposal.",
        ) from None
    except WorkspaceError:
        change.status = "failed"
        task.status = "queued"
        db.add_all([change, task])
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Approved file change could not be applied safely.",
        ) from None

    # Successful application — advance status to running and kick background resume
    change.status = "applied"
    task.status = "running"
    db.add_all(
        [
            change,
            task,
            ProjectFileVersion(
                project_id=project.id,
                task_id=task.id,
                user_id=identity.user.id,
                change_id=change.id,
                file_path=change.file_path,
                previous_content=previous_content,
                content=change.proposed_content,
            ),
            ExecutionLog(
                task_id=task.id,
                user_id=identity.user.id,
                level="info",
                message=redact_text(f"User approved and applied change to {change.file_path}."),
            ),
        ]
    )
    db.commit()

    # Resume agent execution in background (defined above, fully async-safe)
    background.add_task(resume_agent_task, str(task.id), "approved")

    return CodeChangeApprovalResponse(
        id=change.id,
        status=change.status,
        backup_path=backup_path,
    )


@router.post(
    "/{task_id}/changes/{change_id}/reject",
    response_model=CodeChangeApprovalResponse,
)
def reject_agent_change(
    task_id: UUID,
    change_id: UUID,
    background: BackgroundTasks,
    db: Session = Depends(get_db),
    identity: AuthenticatedIdentity = Depends(require_csrf),
) -> CodeChangeApprovalResponse:
    task = get_owned_task(db, str(task_id), identity.user.id)
    change = _owned_change(db, task, change_id, identity.user.id)
    if task.status != "awaiting_approval" or change.status != "proposed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Change is not awaiting approval.",
        )
    change.status = "rejected"
    task.status = "running"
    db.add_all(
        [
            change,
            task,
            ExecutionLog(
                task_id=task.id,
                user_id=identity.user.id,
                level="warning",
                message=redact_text(f"User rejected change to {change.file_path}."),
            ),
        ]
    )
    db.commit()
    background.add_task(resume_agent_task, str(task.id), "rejected")
    return CodeChangeApprovalResponse(id=change.id, status=change.status)


__all__ = ["router", "require_gemini_provider"]
