from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.agent import recovery
from app.agent.run_lock import task_execution_lock
from app.core.config import Settings
from app.db.base import Base
from app.main import app
from app.models import (
    AgentStep,
    AgentTask,
    ExecutionLog,
    Project,
    TaskReport,
    ToolExecution,
    User,
)


def test_startup_recovers_orphaned_running_tasks_without_stopping_active_tasks(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'recovery.sqlite').as_posix()}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        user = User(
            google_sub=f"recovery-{uuid4()}",
            email=f"recovery-{uuid4()}@example.com",
        )
        project = Project(name="Recovery test project", user=user)
        orphaned = AgentTask(
            project=project,
            user=user,
            title="Orphaned task",
            status="running",
        )
        active = AgentTask(
            project=project,
            user=user,
            title="Active task",
            status="running",
        )
        db.add_all([user, project, orphaned, active])
        db.flush()
        running_step = AgentStep(
            task_id=orphaned.id,
            user_id=user.id,
            sequence=1,
            step_type="tool_call",
            status="running",
        )
        db.add(running_step)
        db.flush()
        db.add(
            ToolExecution(
                task_id=orphaned.id,
                user_id=user.id,
                agent_step_id=running_step.id,
                tool_name="analyze_python_file",
                status="running",
                started_at=datetime.now(timezone.utc),
            )
        )
        db.commit()
        orphaned_id = orphaned.id
        active_id = active.id

    monkeypatch.setattr(recovery, "get_session_factory", lambda: factory)
    monkeypatch.setattr(
        "app.main.get_settings",
        lambda: Settings(database_url="postgresql+psycopg://unused/test"),
    )
    monkeypatch.setattr("app.main.dispose_database_engine", lambda: None)

    with factory() as lock_db:
        with task_execution_lock(lock_db, active_id):
            with TestClient(app):
                pass

    with factory() as db:
        orphaned = db.get(AgentTask, orphaned_id)
        active = db.get(AgentTask, active_id)
        assert orphaned is not None and orphaned.status == "failed"
        assert orphaned.result_data == {
            "status": "failed",
            "verified": False,
            "interrupted": True,
        }
        assert active is not None and active.status == "running"

        report = db.scalar(
            select(TaskReport).where(TaskReport.task_id == orphaned_id)
        )
        assert report is not None
        assert report.report_data == orphaned.result_data
        log = db.scalar(
            select(ExecutionLog).where(ExecutionLog.task_id == orphaned_id)
        )
        assert log is not None and "backend restart" in log.message

        step = db.get(AgentStep, running_step.id)
        assert step is not None and step.status == "failed"
        execution = db.scalar(
            select(ToolExecution).where(ToolExecution.task_id == orphaned_id)
        )
        assert execution is not None and execution.status == "failed"

    engine.dispose()
