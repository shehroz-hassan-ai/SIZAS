from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, event, inspect, select, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import IntegrityError, OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session, configure_mappers, sessionmaker

from app.api.dependencies import auth as auth_dependencies
from app.core.config import Settings
from app.db import session as database
from app.db.base import Base
from app.main import app
from app.models import (
    AgentStep,
    AgentTask,
    AuthSession,
    CodeChange,
    ExecutionLog,
    OAuthTransaction,
    Project,
    TaskReport,
    ToolExecution,
    User,
)


def create_test_engine(database_url: str) -> Engine:
    engine = create_engine(database_url, connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def enable_sqlite_foreign_keys(connection, _record) -> None:
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    return engine


def test_postgres_url_requires_postgresql_and_uses_psycopg3() -> None:
    assert database.postgres_url("postgresql://dbuser:secret@localhost/sizas").drivername == (
        "postgresql+psycopg"
    )
    assert database.postgres_url(
        "postgresql+psycopg://dbuser@localhost/sizas"
    ).drivername == "postgresql+psycopg"

    with pytest.raises(database.DatabaseConfigurationError, match="DATABASE_URL"):
        database.postgres_url(None)
    with pytest.raises(database.DatabaseConfigurationError, match="Psycopg 3"):
        database.postgres_url("sqlite:///not-a-production-database.sqlite")


def test_postgres_url_preserves_special_characters_in_password() -> None:
    password = "p@ss#word/path:with?reserved&chars"
    url = URL.create(
        "postgresql",
        username="dbuser",
        password=password,
        host="aws-0-ap-southeast-1.pooler.supabase.com",
        port=5432,
        database="postgres",
    )

    normalized_url = database.postgres_url(url)
    rendered_url = normalized_url.render_as_string(hide_password=False)

    assert normalized_url.drivername == "postgresql+psycopg"
    assert normalized_url.password == password
    assert rendered_url.count("@") == 1
    assert database.postgres_url(rendered_url).password == password


def test_postgres_engine_uses_pooling_without_connecting() -> None:
    engine = database.create_database_engine(
        "postgresql://dbuser:secret@localhost/sizas",
        pool_size=3,
        max_overflow=7,
        pool_timeout=20,
        pool_recycle=900,
    )
    try:
        assert engine.dialect.name == "postgresql"
        assert engine.dialect.driver == "psycopg"
        assert engine.pool.size() == 3
        assert engine.pool._max_overflow == 7
        assert engine.pool._timeout == 20
        assert engine.pool._recycle == 900
        assert "secret" not in engine.url.render_as_string(hide_password=True)
    finally:
        engine.dispose()


def test_database_dependency_yields_and_closes_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_test_engine("sqlite://")
    factory = sessionmaker(bind=engine, class_=TrackingSession)
    monkeypatch.setattr(database, "get_session_factory", lambda: factory)

    dependency = database.get_db()
    session = next(dependency)
    assert session.scalar(text("SELECT 1")) == 1

    with pytest.raises(StopIteration):
        next(dependency)
    assert session.was_closed
    engine.dispose()


class TrackingSession(Session):
    was_closed = False

    def close(self) -> None:
        self.was_closed = True
        super().close()


def test_health_without_database_url_reports_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(database, "get_settings", lambda: Settings(database_url=None))
    database.get_session_factory.cache_clear()
    try:
        with TestClient(app) as client:
            response = client.get("/api/v1/health")
        assert response.status_code == 503
        assert response.json() == {
            "status": "unavailable",
            "detail": "Database is unavailable.",
        }
        assert "DATABASE_URL" not in response.text
        assert "password" not in response.text.lower()
    finally:
        database.get_session_factory.cache_clear()


def test_all_models_map_and_relationships_support_crud_and_json() -> None:
    configure_mappers()
    engine = create_test_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    with factory() as db:
        user = User(google_sub="google-sub-1", email="owner@example.com")
        project = Project(name="Repair workspace", user=user)
        task = AgentTask(
            project=project,
            user=user,
            title="Investigate startup failure",
            input_data={"branch": "main", "flags": ["safe"]},
        )
        step = AgentStep(
            task=task,
            sequence=1,
            step_type="analysis",
            input_data={"file": "app.py"},
        )
        db.add_all([user, project, task, step])
        db.flush()
        tool = ToolExecution(
            task=task,
            agent_step_id=step.id,
            tool_name="inspect",
            input_data={"path": "app.py"},
            output_data={"lines": 12},
        )
        db.add(tool)
        task.code_changes.append(
            CodeChange(
                user_id=user.id,
                file_path="app.py",
                diff="@@ -1 +1 @@",
            )
        )
        task.execution_logs.append(
            ExecutionLog(user_id=user.id, message="Task created.")
        )
        task.report = TaskReport(
            user_id=user.id,
            summary="The workspace is ready.",
            report_data={"checks": ["compile"]},
        )
        db.add_all(
            [
                user,
                project,
                task,
                step,
                tool,
                OAuthTransaction(
                    state_hash="a" * 64,
                    nonce="nonce",
                    code_verifier="verifier",
                    expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
                ),
            ]
        )
        db.commit()

        assert project.user.id == user.id
        assert user.projects[0].tasks[0].steps[0].tool_executions[0].output_data == {
            "lines": 12
        }
        assert task.code_changes[0].file_path == "app.py"
        assert task.execution_logs[0].message == "Task created."
        assert task.report.report_data == {"checks": ["compile"]}

        task.title = "Investigate and repair startup failure"
        db.commit()
        loaded_task = db.scalar(select(AgentTask).where(AgentTask.id == task.id))
        assert loaded_task is not None
        assert loaded_task.title == "Investigate and repair startup failure"

        db.delete(project)
        db.commit()
        assert db.scalar(select(Project)) is None
        assert db.scalar(select(AgentTask)) is None
        assert db.scalar(select(AgentStep)) is None
        assert db.scalar(select(ToolExecution)) is None
        assert db.scalar(select(CodeChange)) is None
        assert db.scalar(select(ExecutionLog)) is None
        assert db.scalar(select(TaskReport)) is None
    engine.dispose()


def test_database_constraints_reject_cross_user_project_task() -> None:
    engine = create_test_engine("sqlite://")
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)

    with factory() as db:
        owner = User(google_sub="owner-sub", email="owner@example.com")
        other_user = User(google_sub="other-sub", email="other@example.com")
        project = Project(name="Private project", user=owner)
        db.add_all([owner, other_user, project])
        db.commit()

        db.add(
            AgentTask(
                project_id=project.id,
                user_id=other_user.id,
                title="Cross-owner task",
            )
        )
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()
    engine.dispose()


def test_database_health_checks_connection_and_sanitizes_failure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    engine = create_test_engine("sqlite://")
    factory = sessionmaker(bind=engine)

    def successful_db() -> Iterator[Session]:
        with factory() as db:
            yield db

    app.dependency_overrides[database.get_db] = successful_db
    try:
        with TestClient(app) as client:
            healthy = client.get("/api/v1/health")
            assert healthy.status_code == 200
            assert healthy.json() == {"status": "ok", "database": "ok"}

            def unavailable_db() -> Iterator[Session]:
                with factory() as db:
                    yield db

            monkeypatch.setattr(Session, "execute", fail_database_query)
            app.dependency_overrides[database.get_db] = unavailable_db
            unavailable = client.get("/api/v1/health")
            assert unavailable.status_code == 503
            assert unavailable.json() == {
                "status": "unavailable",
                "database": "unavailable",
                "detail": "Database is unavailable.",
            }
            assert "password" not in unavailable.text.lower()
            assert "secret" not in unavailable.text.lower()
    finally:
        app.dependency_overrides.pop(database.get_db, None)
        engine.dispose()


def fail_database_query(self: Session, statement, *args, **kwargs):
    raise OperationalError(statement, {}, Exception("password=secret"))


def test_existing_auth_migration_upgrades_without_losing_user_data(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration_db = tmp_path / "migration.sqlite"
    url = f"sqlite:///{migration_db.as_posix()}"
    monkeypatch.setattr(database, "get_database_url", lambda: url)
    backend_dir = Path(__file__).resolve().parents[1]
    config = Config(str(backend_dir / "alembic.ini"))
    config.set_main_option("script_location", str(backend_dir / "migrations"))

    command.upgrade(config, "0001_auth_tables")
    with create_engine(url).begin() as connection:
        connection.execute(
            text(
                "INSERT INTO users (id, google_sub, email) "
                "VALUES ('preserved-user', 'google-preserved', 'kept@example.com')"
            )
        )
        expires_at = datetime.now(timezone.utc) + timedelta(minutes=5)
        connection.execute(
            text(
                "INSERT INTO auth_sessions "
                "(id, user_id, token_hash, csrf_token_hash, expires_at) "
                "VALUES ('preserved-session', 'preserved-user', :token_hash, :csrf_hash, :expires)"
            ),
            {
                "token_hash": "b" * 64,
                "csrf_hash": "c" * 64,
                "expires": expires_at,
            },
        )
        connection.execute(
            text(
                "INSERT INTO oauth_transactions "
                "(id, state_hash, nonce, code_verifier, expires_at) "
                "VALUES ('preserved-oauth', :state_hash, 'legacy-nonce', "
                "'legacy-verifier', :expires)"
            ),
            {"state_hash": "d" * 64, "expires": expires_at},
        )

    command.upgrade(config, "0002_project_agent_models")
    with create_engine(url).begin() as connection:
        connection.execute(
            text(
                "INSERT INTO projects (id, user_id, name) "
                "VALUES ('preserved-project', 'preserved-user', 'Preserved project')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO agent_tasks (id, project_id, user_id, title, status) "
                "VALUES ('preserved-task', 'preserved-project', 'preserved-user', "
                "'Preserved task', 'queued')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO code_changes (id, task_id, user_id, file_path, diff, status) "
                "VALUES ('preserved-change', 'preserved-task', 'preserved-user', "
                "'preserved.py', 'preserved diff', 'proposed')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO task_reports (id, task_id, user_id, summary) "
                "VALUES ('preserved-report', 'preserved-task', 'preserved-user', "
                "'Preserved report')"
            )
        )

    command.upgrade(config, "head")
    command.check(config)

    engine = create_engine(url)
    try:
        inspector = inspect(engine)
        tables = set(inspector.get_table_names())
        assert {
            "users",
            "auth_sessions",
            "oauth_transactions",
            "projects",
            "agent_tasks",
            "agent_steps",
            "tool_executions",
            "code_changes",
            "execution_logs",
            "reports",
            "project_code_chunks",
            "project_file_versions",
            "assistant_conversations",
            "assistant_messages",
            "alembic_version",
        } <= tables
        with engine.connect() as connection:
            preserved_user = connection.execute(
                text("SELECT google_sub, email FROM users WHERE id='preserved-user'")
            ).one()
            assert preserved_user == ("google-preserved", "kept@example.com")
            preserved_session = connection.execute(
                text("SELECT token_hash FROM auth_sessions WHERE id='preserved-session'")
            ).scalar_one()
            assert preserved_session == "b" * 64
            preserved_oauth = connection.execute(
                text(
                    "SELECT nonce, code_verifier, nonce_encrypted, code_verifier_encrypted "
                    "FROM oauth_transactions WHERE id='preserved-oauth'"
                )
            ).one()
            assert preserved_oauth == (
                "legacy-nonce",
                "legacy-verifier",
                None,
                None,
            )
            preserved_report = connection.execute(
                text("SELECT task_id, summary FROM reports WHERE id='preserved-report'")
            ).one()
            assert preserved_report == ("preserved-task", "Preserved report")
            preserved_change = connection.execute(
                text(
                    "SELECT proposed_content, expected_sha256 FROM code_changes "
                    "WHERE id='preserved-change'"
                )
            ).one()
            assert preserved_change == (None, None)
            role = connection.execute(
                text("SELECT role FROM users WHERE id='preserved-user'")
            ).scalar_one()
            assert role == "user"
            revision = connection.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            assert revision == "0009_assistant_conversations"
    finally:
        engine.dispose()
