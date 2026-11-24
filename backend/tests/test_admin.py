from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, delete, event, select
from sqlalchemy.orm import Session, sessionmaker

from app.api.dependencies import auth as auth_dependencies
from app.core.config import Settings
from app.db.base import Base
from app.db import session as database
from app.db.session import get_db
from app.main import app
from app.models import AdminAuditEvent, AgentTask, AuthSession, Project, User


@pytest.fixture
def admin_environment(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[sessionmaker[Session], dict[str, str]]]:
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'admin.sqlite').as_posix()}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def enable_sqlite_foreign_keys(connection, _record) -> None:
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    settings = Settings(
        database_url="postgresql+psycopg://localhost/sizas_test",
        frontend_origin="http://localhost:3000",
    )
    monkeypatch.setattr(auth_dependencies, "get_settings", lambda: settings)
    tokens = {"admin": "admin-session-token", "user": "user-session-token"}
    with factory() as db:
        users = {
            "admin": User(
                google_sub=f"admin-{uuid4()}",
                email="admin@example.com",
                role="admin",
            ),
            "user": User(
                google_sub=f"user-{uuid4()}",
                email="member@example.com",
            ),
        }
        db.add_all(users.values())
        db.flush()
        for key, user in users.items():
            db.add(
                AuthSession(
                    user_id=user.id,
                    token_hash=auth_dependencies.hash_token(tokens[key]),
                    csrf_token_hash=auth_dependencies.hash_token(f"{key}-csrf"),
                    expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                )
            )
        project = Project(name="Private project", user=users["user"])
        db.add(project)
        db.flush()
        for status in ("completed", "failed", "running", "awaiting_approval", "queued"):
            db.add(
                AgentTask(
                    project=project,
                    user=users["user"],
                    title=f"Private {status} objective",
                    status=status,
                )
            )
        db.commit()

    def override_get_db() -> Iterator[Session]:
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield factory, tokens
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


def test_admin_summary_requires_role_and_exposes_only_aggregate_data(
    admin_environment: tuple[sessionmaker[Session], dict[str, str]],
) -> None:
    _factory, tokens = admin_environment
    with TestClient(app) as anonymous, TestClient(app) as member, TestClient(app) as admin:
        member.cookies.set(auth_dependencies.session_cookie_name(), tokens["user"])
        admin.cookies.set(auth_dependencies.session_cookie_name(), tokens["admin"])

        assert anonymous.get("/api/v1/admin/summary").status_code == 401
        denied = member.get("/api/v1/admin/summary")
        assert denied.status_code == 403
        response = admin.get("/api/v1/admin/summary")

    assert response.status_code == 200
    assert response.json() == {
        "total_users": 2,
        "total_admins": 1,
        "total_projects": 1,
        "total_tasks": 5,
        "completed_tasks": 1,
        "failed_tasks": 1,
        "running_tasks": 1,
        "awaiting_approval_tasks": 1,
        "queued_tasks": 1,
    }
    assert "email" not in response.json()
    assert "Private" not in response.text


def test_admin_summary_queries_postgresql_when_configured(
    postgres_test_url: str,
) -> None:
    engine = database.create_database_engine(postgres_test_url)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    user_id = str(uuid4())
    token = f"postgres-admin-{uuid4()}"
    test_marker = f"admin-{uuid4()}"
    email = f"{test_marker}@example.invalid"
    with factory() as db:
        user = User(
            id=user_id,
            google_sub=f"postgres-admin-{uuid4()}",
            email=email,
            role="admin",
        )
        project = Project(name=f"{test_marker} project", user=user)
        task = AgentTask(
            project=project,
            user=user,
            title=f"{test_marker} task",
            status="queued",
        )
        db.add_all([user, project, task])
        db.flush()
        db.add(
            AuthSession(
                user_id=user.id,
                token_hash=auth_dependencies.hash_token(token),
                csrf_token_hash=auth_dependencies.hash_token(f"{token}-csrf"),
                expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            )
        )
        db.commit()

    def override_get_db() -> Iterator[Session]:
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as client:
            client.cookies.set(auth_dependencies.session_cookie_name(), token)
            response = client.get("/api/v1/admin/summary")
            users = client.get(f"/api/v1/admin/users?search={test_marker}")
            projects = client.get(f"/api/v1/admin/projects?search={test_marker}")
            tasks = client.get(f"/api/v1/admin/tasks?status=queued&search={test_marker}")
            health = client.get("/api/v1/admin/health")
            activity = client.get("/api/v1/admin/activity")
        assert response.status_code == 200
        summary = response.json()
        assert summary["total_admins"] >= 1
        assert summary["total_projects"] >= 1
        assert summary["total_tasks"] >= 1
        assert summary["queued_tasks"] >= 1
        assert users.status_code == 200 and users.json()["total"] == 1
        assert users.json()["items"][0]["email"] == email
        assert projects.status_code == 200 and projects.json()["total"] == 1
        assert projects.json()["items"][0]["current_activity"] == "queued"
        assert tasks.status_code == 200 and tasks.json()["total"] == 1
        assert tasks.json()["items"][0]["title"] == f"{test_marker} task"
        assert health.status_code == 200 and health.json()["database"] == "available"
        assert activity.status_code == 200
        assert any(
            item["event_type"] == "auth.login" and item["actor_email"] == email
            for item in activity.json()["items"]
        )
    finally:
        app.dependency_overrides.pop(get_db, None)
        with factory() as db:
            db.execute(
                delete(AdminAuditEvent).where(AdminAuditEvent.actor_user_id == user_id)
            )
            project_to_remove = db.get(Project, project.id)
            user_to_remove = db.get(User, user_id)
            if project_to_remove is not None:
                db.delete(project_to_remove)
            if user_to_remove is not None:
                db.delete(user_to_remove)
            db.commit()
        engine.dispose()


def test_admin_lists_are_paginated_private_and_role_protected(
    admin_environment: tuple[sessionmaker[Session], dict[str, str]],
) -> None:
    factory, tokens = admin_environment
    with factory() as db:
        member_id = db.scalar(select(User.id).where(User.email == "member@example.com"))
        project_id = db.scalar(select(Project.id))
        task_ids = list(db.scalars(select(AgentTask.id).order_by(AgentTask.status)))
    assert member_id is not None
    assert project_id is not None

    with TestClient(app) as anonymous, TestClient(app) as member, TestClient(app) as admin:
        member.cookies.set(auth_dependencies.session_cookie_name(), tokens["user"])
        admin.cookies.set(auth_dependencies.session_cookie_name(), tokens["admin"])

        assert anonymous.get("/api/v1/admin/users").status_code == 401
        assert member.get("/api/v1/admin/users").status_code == 403
        assert anonymous.get("/api/v1/admin/projects").status_code == 401
        assert member.get("/api/v1/admin/projects").status_code == 403
        assert anonymous.get("/api/v1/admin/tasks").status_code == 401
        assert member.get("/api/v1/admin/tasks").status_code == 403
        assert anonymous.get("/api/v1/admin/activity").status_code == 401
        assert member.get("/api/v1/admin/activity").status_code == 403
        assert anonymous.get("/api/v1/admin/health").status_code == 401
        assert member.get("/api/v1/admin/health").status_code == 403

        users = admin.get("/api/v1/admin/users?role=user&session_status=active&limit=1")
        user_detail = admin.get(f"/api/v1/admin/users/{member_id}")
        projects = admin.get("/api/v1/admin/projects?search=Private")
        tasks = admin.get("/api/v1/admin/tasks?status=awaiting_approval")
        health = admin.get("/api/v1/admin/health")
        admin.get("/api/v1/admin/summary")
        activity = admin.get("/api/v1/admin/activity")

    assert users.status_code == 200
    assert users.json()["total"] == 1
    assert len(users.json()["items"]) == 1
    assert users.json()["items"][0]["role"] == "user"
    assert users.json()["items"][0]["session_status"] == "active"
    assert users.json()["items"][0]["project_count"] == 1
    assert users.json()["items"][0]["total_tasks"] == 5
    assert "google_sub" not in users.text
    assert "token_hash" not in users.text
    assert "csrf_token_hash" not in users.text

    assert user_detail.status_code == 200
    assert user_detail.json()["email"] == "member@example.com"
    assert user_detail.json()["awaiting_approval_tasks"] == 1
    assert projects.status_code == 200
    assert projects.json()["total"] == 1
    assert projects.json()["items"][0]["owner_email"] == "member@example.com"
    assert projects.json()["items"][0]["task_count"] == 5
    assert projects.json()["items"][0]["current_activity"] == "running"
    assert "description" not in projects.json()["items"][0]
    assert tasks.status_code == 200
    assert tasks.json()["total"] == 1
    assert tasks.json()["items"][0]["id"] in task_ids
    assert tasks.json()["items"][0]["approval_status"] == "awaiting_approval"
    assert "input_data" not in tasks.json()["items"][0]
    assert "result_data" not in tasks.json()["items"][0]
    assert health.status_code == 200
    assert health.json()["api"] == "available"
    assert health.json()["database"] == "available"
    assert health.json()["total_users"] == 2
    assert activity.status_code == 200
    event_types = {event["event_type"] for event in activity.json()["items"]}
    assert "auth.login" in event_types
    assert "admin.summary.viewed" in event_types
    assert "admin-session-token" not in activity.text
    assert "user-session-token" not in activity.text


def test_admin_search_escapes_wildcards_and_rejects_invalid_filters(
    admin_environment: tuple[sessionmaker[Session], dict[str, str]],
) -> None:
    _factory, tokens = admin_environment
    with TestClient(app) as admin:
        admin.cookies.set(auth_dependencies.session_cookie_name(), tokens["admin"])
        no_match = admin.get("/api/v1/admin/users?search=%25")
        invalid_role = admin.get("/api/v1/admin/users?role=superadmin")
        invalid_status = admin.get("/api/v1/admin/tasks?status=paused")
        invalid_limit = admin.get("/api/v1/admin/projects?limit=101")

    assert no_match.status_code == 200
    assert no_match.json()["total"] == 0
    assert invalid_role.status_code == 422
    assert invalid_status.status_code == 422
    assert invalid_limit.status_code == 422
