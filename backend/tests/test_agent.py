from __future__ import annotations

import shutil
from collections.abc import Iterator, Sequence
from contextlib import nullcontext
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from google.genai import types
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy import create_engine, event, inspect, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.agent.agent import Agent
from app.agent.agent_state import AgentState
from app.agent.execution_loop import AgentExecutionLoop
from app.agent.planner import (
    AgentDecision,
    GeminiConfigurationError,
    GeminiPlanner,
    MockPlanner,
)
from app.agent.rag.embeddings import (
    EmbeddingError,
    MockEmbeddingProvider,
)
from app.agent.rag.index import ProjectRAG
from app.agent.redaction import redact_text
from app.agent.tool_registry import (
    ToolContext,
    build_tool_registry,
)
from app.agent.workspace import ProjectWorkspace, WorkspaceError
from app.api.dependencies import auth as auth_dependencies
from app.api.routes import agent as agent_routes
from app.core.config import Settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import (
    AgentStep,
    AgentTask,
    AuthSession,
    CodeChange,
    ExecutionLog,
    Project,
    ProjectCodeChunk,
    ProjectFileVersion,
    TaskReport,
    ToolExecution,
    User,
)


@pytest.fixture
def agent_environment(tmp_path: Path) -> Iterator[tuple[sessionmaker[Session], Path]]:
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'agent-tests.sqlite').as_posix()}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def enable_sqlite_foreign_keys(connection, _record) -> None:
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    with factory() as db:
        user = User(google_sub=f"agent-{uuid4()}", email=f"agent-{uuid4()}@example.com")
        project = Project(name="Agent workspace", user=user)
        db.add_all([user, project])
        db.commit()
        db.refresh(user)
        db.refresh(project)

        task = AgentTask(
            project=project,
            user=user,
            title="Inspect source",
            description="Inspect the project source.",
            input_data={
                "objective": "Inspect the project source.",
                "approved_checks": [],
            },
        )
        db.add(task)
        db.commit()

        workspace_root = tmp_path / "workspaces"
        project_path = workspace_root / user.id / project.id
        project_path.mkdir(parents=True)
        (project_path / "main.py").write_text("value = 1\n", encoding="utf-8")
        yield factory, workspace_root
    engine.dispose()


def _records(factory: sessionmaker[Session]) -> tuple[User, Project, AgentTask]:
    with factory() as db:
        task = db.scalar(select(AgentTask))
        assert task is not None
        project = db.get(Project, task.project_id)
        user = db.get(User, task.user_id)
        assert project is not None and user is not None
        return user, project, task


def _settings(workspace_root: Path, **overrides: object) -> Settings:
    return Settings(
        database_url="postgresql+psycopg://localhost/sizas_test",
        agent_workspace_root=workspace_root,
        **overrides,
    )


def _run_agent(
    factory: sessionmaker[Session],
    workspace_root: Path,
    provider: MockPlanner,
    **setting_overrides: object,
) -> AgentTask:
    user, project, task = _records(factory)
    with factory() as db:
        persistent_task = db.get(AgentTask, task.id)
        persistent_project = db.get(Project, project.id)
        persistent_user = db.get(User, user.id)
        assert persistent_task is not None
        assert persistent_project is not None
        assert persistent_user is not None
        return Agent(
            db=db,
            task=persistent_task,
            project=persistent_project,
            user=persistent_user,
            settings=_settings(workspace_root, **setting_overrides),
            provider=provider,
        ).run()


def test_gemini_planner_uses_native_tool_call_and_disables_auto_execution() -> None:
    class FakeModels:
        config: types.GenerateContentConfig | None = None

        def generate_content(self, **kwargs: object) -> object:
            self.config = kwargs["config"]
            return SimpleNamespace(
                function_calls=[
                    SimpleNamespace(
                        name="list_project_files",
                        args={"limit": 10},
                    )
                ],
                text=None,
            )

    models = FakeModels()
    planner = GeminiPlanner(
        Settings(gemini_api_key="test-key"),
        client=SimpleNamespace(models=models),
    )
    decision = planner.decide(
        AgentState(
            task_id="task",
            user_id="user",
            project_id="project",
            workspace=Path("."),
            objective="Inspect files.",
            approved_checks=frozenset(),
            max_iterations=5,
            max_tool_calls=10,
            provider="gemini",
        ),
        [
            types.FunctionDeclaration(
                name="list_project_files",
                description="List files.",
                parameters_json_schema={"type": "object"},
            )
        ],
    )

    assert decision == AgentDecision(
        tool_name="list_project_files",
        arguments={"limit": 10},
    )
    assert models.config is not None
    assert models.config.automatic_function_calling.disable is True
    assert models.config.tools[0].function_declarations[0].name == "list_project_files"


def test_missing_gemini_credentials_are_a_configuration_error() -> None:
    for api_key in ("", "   "):
        with pytest.raises(GeminiConfigurationError, match="not configured"):
            GeminiPlanner(Settings(gemini_api_key=api_key))


def test_agent_redacts_credentials_from_text_outputs() -> None:
    assert redact_text("DATABASE_URL=postgresql://user:password@host/sizas") == (
        "DATABASE_URL=[REDACTED]"
    )
    assert redact_text("Authorization: Bearer private-token") == (
        "Authorization: Bearer [REDACTED]"
    )
    assert redact_text(
        "postgresql+psycopg://user:private-password@localhost:5432/sizas"
    ) == "[REDACTED DATABASE URI]"
    assert redact_text(
        "-----BEGIN PRIVATE KEY-----private-key-material-----END PRIVATE KEY-----"
    ) == "[REDACTED PRIVATE KEY]"
    assert "[REDACTED]" in redact_text("GOCSPX-client-secret-01234567890123456789")


def test_dynamic_selection_observes_results_and_replans_after_failure(
    agent_environment: tuple[sessionmaker[Session], Path],
) -> None:
    factory, workspace_root = agent_environment
    user, project, task = _records(factory)
    planner_calls: list[tuple[str | None, list[str]]] = []

    class ResponsivePlanner:
        provider_name = "mock"

        def decide(self, state: AgentState, declarations: list[types.FunctionDeclaration]):
            assert state.retrieved_context
            tool_names = [declaration.name for declaration in declarations]
            last = state.history[-1] if state.history else None
            observed_tool = last.get("tool_name") if last else None
            planner_calls.append((observed_tool, tool_names))
            if state.plan is None:
                return AgentDecision(
                    tool_name="plan_task",
                    arguments={"title": "Inspect and verify", "steps": ["Inspect source"]},
                )
            if not state.history:
                raise AssertionError("The plan result should be observed before selecting tools.")
            if observed_tool == "plan_task":
                return AgentDecision(
                    tool_name="read_project_file",
                    arguments={"path": "../outside.py"},
                )
            if last and last.get("success") is False:
                return AgentDecision(
                    tool_name="analyze_python_file",
                    arguments={"path": "main.py"},
                )
            if observed_tool == "analyze_python_file":
                return AgentDecision(
                    tool_name="verify_objective",
                    arguments={
                        "achieved": True,
                        "summary": "Python source was inspected.",
                        "evidence_ids": [
                            observation["execution_id"]
                            for observation in state.history
                            if observation.get("tool_name") == "analyze_python_file"
                        ],
                    },
                )
            raise AssertionError(f"Unexpected observed action: {observed_tool}")

    with factory() as db:
        persistent_user = db.get(User, user.id)
        persistent_project = db.get(Project, project.id)
        persistent_task = db.get(AgentTask, task.id)
        assert persistent_user and persistent_project and persistent_task
        result = Agent(
            db=db,
            task=persistent_task,
            project=persistent_project,
            user=persistent_user,
            settings=_settings(workspace_root),
            provider=ResponsivePlanner(),
        ).run()
        assert result.status == "completed"
        assert result.result_data["verified"] is True
        records = db.scalars(
            select(ToolExecution)
            .join(AgentStep, AgentStep.id == ToolExecution.agent_step_id)
            .where(ToolExecution.task_id == task.id)
            .order_by(AgentStep.sequence)
        ).all()
        assert [record.tool_name for record in records] == [
            "plan_task",
            "read_project_file",
            "analyze_python_file",
            "verify_objective",
        ]
        assert records[1].status == "failed"
        assert records[2].status == "succeeded"
        steps = db.scalars(
            select(AgentStep).where(AgentStep.task_id == task.id)
        ).all()
        assert len(steps) > len(records)
        assert [step.sequence for step in steps] == sorted(
            {step.sequence for step in steps}
        )
        assert {
            step.step_type for step in steps
        }.issuperset({"observation", "retrieval", "tool_selection", "tool_call", "replan"})
        assert len(planner_calls) == 4
        assert planner_calls[0][1] == ["plan_task"]
        assert "read_project_file" in planner_calls[1][1]


def test_agent_reports_retrieval_failure_and_continues_safely(
    agent_environment: tuple[sessionmaker[Session], Path],
) -> None:
    factory, workspace_root = agent_environment
    user, project, task = _records(factory)

    class UnavailableEmbeddings:
        model_id = "unavailable-test-embedding"
        calls = 0

        def embed_documents(
            self,
            _texts: Sequence[str],
        ) -> list[tuple[float, ...]]:
            self.calls += 1
            raise EmbeddingError("Embedding service unavailable.")

        def embed_query(self, _text: str) -> tuple[float, ...]:
            raise EmbeddingError("Embedding service unavailable.")

    class ResponsivePlanner:
        provider_name = "mock"

        def decide(self, state: AgentState, _declarations: list[types.FunctionDeclaration]):
            last = state.history[-1] if state.history else {}
            if state.plan is None:
                return AgentDecision(
                    tool_name="plan_task",
                    arguments={"title": "Inspect", "steps": ["Analyze source"]},
                )
            if last.get("tool_name") == "plan_task":
                return AgentDecision(
                    tool_name="analyze_python_file",
                    arguments={"path": "main.py"},
                )
            return AgentDecision(
                tool_name="verify_objective",
                arguments={
                    "achieved": True,
                    "summary": "The project source was analyzed.",
                    "evidence_ids": [
                        observation["execution_id"]
                        for observation in state.history
                        if observation.get("tool_name") == "analyze_python_file"
                    ],
                },
            )

    embeddings = UnavailableEmbeddings()
    with factory() as db:
        persistent_task = db.get(AgentTask, task.id)
        persistent_project = db.get(Project, project.id)
        persistent_user = db.get(User, user.id)
        assert persistent_task and persistent_project and persistent_user
        result = Agent(
            db=db,
            task=persistent_task,
            project=persistent_project,
            user=persistent_user,
            settings=_settings(workspace_root),
            provider=ResponsivePlanner(),
            embeddings=embeddings,
        ).run()
        assert result.status == "completed"
        assert result.result_data["retrieval"]["available"] is False
        retrieval_steps = db.scalars(
            select(AgentStep).where(
                AgentStep.task_id == result.id,
                AgentStep.step_type == "retrieval",
            )
        ).all()
        assert len(retrieval_steps) == 1
        assert retrieval_steps[0].status == "failed"
        assert embeddings.calls == 1


def test_repeated_failure_stops_and_persists_a_failure_report(
    agent_environment: tuple[sessionmaker[Session], Path],
) -> None:
    factory, workspace_root = agent_environment
    provider = MockPlanner(
        [
            AgentDecision(
                tool_name="plan_task",
                arguments={"title": "Read file", "steps": ["Read source"]},
            ),
            AgentDecision(
                tool_name="read_project_file",
                arguments={"path": "missing.py"},
            ),
            AgentDecision(
                tool_name="read_project_file",
                arguments={"path": "missing.py"},
            ),
        ]
    )

    result = _run_agent(factory, workspace_root, provider)
    assert result.status == "failed"
    assert provider.calls == 3
    with factory() as db:
        executions = db.scalars(
            select(ToolExecution).where(ToolExecution.task_id == result.id)
        ).all()
        assert [execution.status for execution in executions] == [
            "succeeded",
            "failed",
            "failed",
        ]
        report = db.scalar(
            select(TaskReport).where(
                TaskReport.task_id == result.id,
                TaskReport.user_id == result.user_id,
            )
        )
        assert report is not None
        assert report.report_data["verified"] is False


def test_iteration_and_tool_call_limits_stop_safely(
    agent_environment: tuple[sessionmaker[Session], Path],
) -> None:
    factory, workspace_root = agent_environment
    provider = MockPlanner(
        [
            AgentDecision(
                tool_name="plan_task",
                arguments={"title": "Inspect", "steps": ["Inspect source"]},
            ),
            AgentDecision(
                tool_name="list_project_files",
                arguments={"limit": 10},
            ),
        ]
    )
    result = _run_agent(
        factory,
        workspace_root,
        provider,
        agent_max_tool_calls=1,
    )
    assert result.status == "failed"
    assert provider.calls == 1
    assert result.result_data["tool_calls"] == 1


def test_iteration_limit_stops_before_requesting_another_decision(
    agent_environment: tuple[sessionmaker[Session], Path],
) -> None:
    factory, workspace_root = agent_environment
    provider = MockPlanner(
        [
            AgentDecision(
                tool_name="plan_task",
                arguments={"title": "Inspect", "steps": ["Inspect source"]},
            ),
            AgentDecision(
                tool_name="list_project_files",
                arguments={"limit": 10},
            ),
        ]
    )
    result = _run_agent(
        factory,
        workspace_root,
        provider,
        agent_max_iterations=1,
    )
    assert result.status == "failed"
    assert provider.calls == 1
    assert result.result_data["iterations"] == 1


def test_tool_registry_validates_and_restricts_workspace_paths(
    agent_environment: tuple[sessionmaker[Session], Path],
) -> None:
    factory, workspace_root = agent_environment
    user, _project, task = _records(factory)
    workspace = ProjectWorkspace(
        workspace_root,
        user.id,
        task.project_id,
        max_file_bytes=65536,
        max_files=500,
    )
    workspace.ensure()
    with factory() as db:
        persistent_task = db.get(AgentTask, task.id)
        assert persistent_task is not None
        context = ToolContext(
            db=db,
            task=persistent_task,
            state=AgentState(
                task_id=task.id,
                user_id=user.id,
                project_id=task.project_id,
                workspace=workspace.path,
                objective="Inspect files.",
                approved_checks=frozenset(),
                max_iterations=5,
                max_tool_calls=10,
                provider="mock",
            ),
            workspace=workspace,
            settings=_settings(workspace_root, agent_max_input_chars=1024),
            approved_checks=frozenset(),
        )
        registry = build_tool_registry()
        assert registry.get("read_project_file") is not None
        assert registry.get("arbitrary_shell") is None

        escaped = registry.execute(
            "read_project_file",
            {"path": "..\\outside.py"},
            context,
        )
        invalid = registry.execute(
            "read_project_file",
            {"path": "main.py", "extra": "not allowed"},
            context,
        )
        too_large = registry.execute(
            "read_project_file",
            {"path": "main.py", "padding": "x" * 2000},
            context,
        )
        assert not escaped.success
        assert escaped.error == "workspace_rejected"
        assert not invalid.success
        assert invalid.error == "invalid_input"
        assert not too_large.success
        assert too_large.error == "input_too_large"

        unapproved_check = registry.execute(
            "run_approved_check",
            {"check_id": "python_tests"},
            context,
        )
        assert not unapproved_check.success
        assert unapproved_check.output["approved"] is False

        secret_file = workspace.path / ".env"
        secret_file.write_text("DATABASE_URL=private\n", encoding="utf-8")
        with pytest.raises(WorkspaceError):
            workspace.read_text(".env")
        other_workspace = ProjectWorkspace(
            workspace_root,
            f"other-{user.id}",
            task.project_id,
            max_file_bytes=65536,
            max_files=500,
        )
        other_workspace.ensure()
        assert other_workspace.path != workspace.path
        with pytest.raises(WorkspaceError):
            other_workspace.read_text("main.py")


def test_proposed_changes_require_approval_and_use_backup(
    agent_environment: tuple[sessionmaker[Session], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory, workspace_root = agent_environment
    user, project, _task = _records(factory)
    settings = _settings(
        workspace_root,
        agent_max_iterations=3,
        agent_max_tool_calls=4,
    )
    session_tokens = {"owner": "agent-session"}
    csrf_tokens = {"owner": "agent-csrf"}
    with factory() as db:
        db.add(
            AuthSession(
                user_id=user.id,
                token_hash=auth_dependencies.hash_token(session_tokens["owner"]),
                csrf_token_hash=auth_dependencies.hash_token(csrf_tokens["owner"]),
                expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            )
        )
        db.commit()

    def override_get_db() -> Iterator[Session]:
        with factory() as db:
            yield db

    monkeypatch.setattr(agent_routes, "get_settings", lambda: settings)
    monkeypatch.setattr(agent_routes, "get_session_factory", lambda: factory)
    monkeypatch.setattr(auth_dependencies, "get_settings", lambda: settings)
    monkeypatch.setitem(app.dependency_overrides, get_db, override_get_db)
    checkpointer = InMemorySaver()
    monkeypatch.setattr(
        AgentExecutionLoop,
        "_checkpointer_context",
        lambda _loop: nullcontext(checkpointer),
    )
    with TestClient(app) as client:
        client.cookies.set(
            auth_dependencies.session_cookie_name(),
            session_tokens["owner"],
        )
        headers = {
            "Origin": settings.frontend_origin,
            "X-CSRF-Token": csrf_tokens["owner"],
        }
        created = client.post(
            "/api/v1/agent/tasks",
            json={
                "project_id": project.id,
                "objective": "Inspect and repair main.py.",
                "approved_checks": [],
            },
            headers=headers,
        )
        assert created.status_code == 201
        task_id = created.json()["id"]

        class ApprovalPlanner:
            provider_name = "mock"
            calls: int
            closed: bool
            declared_tools: list[tuple[bool, list[str]]]

            def __init__(self) -> None:
                self.calls = 0
                self.closed = False
                self.declared_tools = []

            def decide(self, state: AgentState, declarations: list[types.FunctionDeclaration]):
                self.calls += 1
                self.declared_tools.append(
                    (
                        state.plan is not None,
                        [
                            declaration.name
                            for declaration in declarations
                            if declaration.name is not None
                        ],
                    )
                )
                if state.plan is None:
                    return AgentDecision(
                        tool_name="plan_task",
                        arguments={"title": "Repair", "steps": ["Inspect and repair"]},
                    )
                if not state.history:
                    raise AssertionError("Plan observation is missing.")
                if state.history[-1].get("tool_name") == "plan_task":
                    return AgentDecision(
                        tool_name="analyze_python_file",
                        arguments={"path": "main.py"},
                    )
                if state.history[-1].get("tool_name") == "analyze_python_file":
                    last_input = state.history[-1].get("input")
                    if isinstance(last_input, dict) and last_input.get("automatic") is True:
                        return AgentDecision(
                            tool_name="verify_objective",
                            arguments={
                                "achieved": True,
                                "summary": "The approved source change passed syntax validation.",
                                "evidence_ids": [state.history[-1]["execution_id"]],
                            },
                        )
                    return AgentDecision(
                        tool_name="propose_file_change",
                        arguments={
                            "path": "main.py",
                            "content": "value = 2\n",
                            "rationale": "Update the inspected constant.",
                        },
                    )
                return AgentDecision(
                    tool_name="verify_objective",
                    arguments={
                        "achieved": True,
                        "summary": "The inspected source was repaired.",
                        "evidence_ids": [
                            observation["execution_id"]
                            for observation in state.history
                            if observation.get("tool_name") == "analyze_python_file"
                        ],
                    },
                )

            def close(self) -> None:
                self.closed = True

        class ClosableEmbeddingProvider(MockEmbeddingProvider):
            def __init__(self) -> None:
                super().__init__()
                self.closed = False

            def close(self) -> None:
                self.closed = True

        providers: list[ApprovalPlanner] = []
        embedding_providers: list[ClosableEmbeddingProvider] = []

        def provider_factory() -> ApprovalPlanner:
            provider = ApprovalPlanner()
            providers.append(provider)
            return provider

        def embedding_factory() -> ClosableEmbeddingProvider:
            embeddings = ClosableEmbeddingProvider()
            embedding_providers.append(embeddings)
            return embeddings

        monkeypatch.setattr(agent_routes, "get_decision_provider", provider_factory)
        monkeypatch.setattr(agent_routes, "get_embedding_provider", embedding_factory)
        started = client.post(f"/api/v1/agent/tasks/{task_id}/start", headers=headers)
        assert started.status_code == 200
        assert started.json()["status"] == "awaiting_approval"
        assert (workspace_root / user.id / project.id / "main.py").read_text(
            encoding="utf-8"
        ) == "value = 1\n"

        changes = client.get(f"/api/v1/agent/tasks/{task_id}/changes")
        assert changes.status_code == 200
        change_id = changes.json()[0]["id"]
        approved = client.post(
            f"/api/v1/agent/tasks/{task_id}/changes/{change_id}/approve",
            headers=headers,
        )
        assert approved.status_code == 200
        assert approved.json()["status"] == "applied"
        assert (workspace_root / user.id / project.id / "main.py").read_text(
            encoding="utf-8"
        ) == "value = 2\n"
        assert (workspace_root / user.id / project.id / approved.json()["backup_path"]).read_text(
            encoding="utf-8"
        ) == "value = 1\n"
        history = client.get(f"/api/v1/projects/{project.id}/history")
        assert history.status_code == 200
        assert len(history.json()) == 1
        version_id = history.json()[0]["id"]
        version = client.get(f"/api/v1/projects/{project.id}/history/{version_id}")
        assert version.status_code == 200
        assert version.json()["content"] == "value = 2\n"
        with factory() as db:
            snapshot = db.get(ProjectFileVersion, version_id)
            assert snapshot is not None
            assert snapshot.previous_content is not None
            assert snapshot.previous_content.replace("\r\n", "\n") == "value = 1\n"
            syntax_checks = [
                execution
                for execution in db.scalars(
                    select(ToolExecution).where(
                        ToolExecution.task_id == task_id,
                        ToolExecution.tool_name == "analyze_python_file",
                    )
                ).all()
                if isinstance(execution.input_data, dict)
                and execution.input_data.get("automatic") is True
            ]
            assert len(syntax_checks) == 1
            assert syntax_checks[0].status == "succeeded"
            assert syntax_checks[0].output_data == {
                "path": "main.py",
                "syntax_valid": True,
                "imports": [],
                "syntax_error": None,
            }

        resumed = client.get(f"/api/v1/agent/tasks/{task_id}")
        assert resumed.status_code == 200
        assert resumed.json()["status"] == "completed"
        assert resumed.json()["result_data"]["verified"] is True
        assert resumed.json()["result_data"]["iterations"] == 1
        duplicate = client.post(
            f"/api/v1/agent/tasks/{task_id}/changes/{change_id}/approve",
            headers=headers,
        )
        assert duplicate.status_code == 409
        assert (workspace_root / user.id / project.id / "main.py").read_text(
            encoding="utf-8"
        ) == "value = 2\n"
        assert len(providers) == 2
        assert all(provider.closed for provider in providers)
        assert len(embedding_providers) == 2
        assert all(embeddings.closed for embeddings in embedding_providers)
        assert all(
            "plan_task" not in declared_tools
            for provider in providers
            for has_plan, declared_tools in provider.declared_tools
            if has_plan
        )
        assert client.get(f"/api/v1/agent/tasks/{task_id}").status_code == 200
        assert client.get(f"/api/v1/agent/tasks/{task_id}/steps").status_code == 200
        assert client.get(f"/api/v1/agent/tasks/{task_id}/logs").status_code == 200
        report = client.get(f"/api/v1/agent/tasks/{task_id}/report")
        assert report.status_code == 200
        assert report.json()["report_data"]["verified"] is True

        settings.agent_max_iterations = 5
        rejected_task = client.post(
            "/api/v1/agent/tasks",
            json={
                "project_id": project.id,
                "objective": "Propose a second repair.",
                "approved_checks": [],
            },
            headers=headers,
        )
        assert rejected_task.status_code == 201
        rejected_task_id = rejected_task.json()["id"]
        pending = client.post(
            f"/api/v1/agent/tasks/{rejected_task_id}/start",
            headers=headers,
        )
        assert pending.status_code == 200
        assert pending.json()["status"] == "awaiting_approval"
        rejected_change_id = client.get(
            f"/api/v1/agent/tasks/{rejected_task_id}/changes"
        ).json()[0]["id"]
        rejected = client.post(
            f"/api/v1/agent/tasks/{rejected_task_id}/changes/{rejected_change_id}/reject",
            headers=headers,
        )
        assert rejected.status_code == 200
        assert rejected.json()["status"] == "rejected"
        assert client.get(
            f"/api/v1/agent/tasks/{rejected_task_id}"
        ).json()["status"] == "completed"
        assert (workspace_root / user.id / project.id / "main.py").read_text(
            encoding="utf-8"
        ) == "value = 2\n"

        other_user = User(google_sub=f"other-{uuid4()}", email=f"other-{uuid4()}@example.com")
        with factory() as db:
            db.add(other_user)
            db.flush()
            db.add(
                AuthSession(
                    user_id=other_user.id,
                    token_hash=auth_dependencies.hash_token("other-session"),
                    csrf_token_hash=auth_dependencies.hash_token("other-csrf"),
                    expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                )
            )
            db.commit()
        with TestClient(app) as other:
            other.cookies.set(
                auth_dependencies.session_cookie_name(),
                "other-session",
            )
            assert other.get(f"/api/v1/agent/tasks/{task_id}").status_code == 404
            assert other.get(f"/api/v1/agent/tasks/{task_id}/report").status_code == 404
            assert other.get(f"/api/v1/projects/{project.id}/history").status_code == 404
            assert other.get(
                f"/api/v1/projects/{project.id}/history/{version_id}"
            ).status_code == 404


def test_verification_rejects_invalid_post_approval_python_syntax(
    agent_environment: tuple[sessionmaker[Session], Path],
) -> None:
    factory, workspace_root = agent_environment
    user, project, task = _records(factory)
    settings = _settings(workspace_root)
    created_at = datetime.now(timezone.utc)

    with factory() as db:
        task = db.get(AgentTask, task.id)
        assert task is not None
        inspection_step = AgentStep(
            task_id=task.id,
            user_id=user.id,
            sequence=1,
            step_type="tool_call",
            status="succeeded",
        )
        syntax_step = AgentStep(
            task_id=task.id,
            user_id=user.id,
            sequence=2,
            step_type="tool_call",
            status="succeeded",
        )
        change = CodeChange(
            task_id=task.id,
            user_id=user.id,
            file_path="main.py",
            diff="invalid syntax",
            status="applied",
            created_at=created_at,
        )
        db.add_all([inspection_step, syntax_step, change])
        db.flush()
        evidence = ToolExecution(
            task_id=task.id,
            user_id=user.id,
            agent_step_id=inspection_step.id,
            tool_name="read_project_file",
            status="succeeded",
            input_data={"path": "main.py"},
            output_data={"path": "main.py", "content": "value = 1\n"},
        )
        syntax_validation = ToolExecution(
            task_id=task.id,
            user_id=user.id,
            agent_step_id=syntax_step.id,
            tool_name="analyze_python_file",
            status="succeeded",
            input_data={"path": "main.py", "automatic": True},
            output_data={
                "path": "main.py",
                "syntax_valid": False,
                "imports": [],
                "syntax_error": "Line 1: invalid syntax",
            },
            started_at=created_at + timedelta(seconds=1),
        )
        db.add_all([evidence, syntax_validation])
        db.flush()
        context = ToolContext(
            db=db,
            task=task,
            state=AgentState(
                task_id=task.id,
                user_id=user.id,
                project_id=project.id,
                workspace=workspace_root / user.id / project.id,
                objective="Verify the approved Python change.",
                approved_checks=frozenset(),
                max_iterations=5,
                max_tool_calls=10,
                provider="test",
            ),
            workspace=ProjectWorkspace(
                workspace_root,
                user.id,
                project.id,
                max_file_bytes=settings.agent_max_file_bytes,
                max_files=settings.agent_max_files,
            ),
            settings=settings,
            approved_checks=frozenset(),
        )
        result = build_tool_registry().execute(
            "verify_objective",
            {
                "achieved": True,
                "summary": "The project appears verified.",
                "evidence_ids": [evidence.id],
            },
            context,
        )

        assert result.success is False
        assert result.output["verified"] is False
        assert result.output["syntax_validation_failed_paths"] == ["main.py"]


def test_validate_non_python_syntax_without_executing_source(
    agent_environment: tuple[sessionmaker[Session], Path],
) -> None:
    if shutil.which("node") is None:
        pytest.skip("Node.js is required for JavaScript and TypeScript syntax checks.")
    typescript_path = (
        Path(__file__).resolve().parents[2]
        / "frontend"
        / "node_modules"
        / "typescript"
        / "lib"
        / "typescript.js"
    )
    if not typescript_path.is_file():
        pytest.skip("The trusted TypeScript parser is not installed.")

    factory, workspace_root = agent_environment
    user, project, task = _records(factory)
    project_path = workspace_root / user.id / project.id
    source_files = {
        "valid.js": "export const answer = 42;\n",
        "invalid.js": "const = ;\n",
        "valid.json": '{"answer": 42}\n',
        "invalid.json": '{"answer": }\n',
        "component.tsx": "const Component = () => <div />;\n",
        "invalid.tsx": "const Component = () => <div>;\n",
    }
    for file_path, content in source_files.items():
        (project_path / file_path).write_text(content, encoding="utf-8")

    settings = _settings(workspace_root)
    workspace = ProjectWorkspace(
        workspace_root,
        user.id,
        project.id,
        max_file_bytes=settings.agent_max_file_bytes,
        max_files=settings.agent_max_files,
    )
    syntax_check_started = datetime.now(timezone.utc)
    with factory() as db:
        task = db.get(AgentTask, task.id)
        assert task is not None
        applied_change = CodeChange(
            task_id=task.id,
            user_id=user.id,
            file_path="component.tsx",
            diff="valid JSX",
            status="applied",
            created_at=syntax_check_started - timedelta(seconds=1),
        )
        db.add(applied_change)
        db.flush()
        syntax_step = AgentStep(
            task_id=task.id,
            user_id=user.id,
            sequence=1,
            step_type="tool_call",
            status="succeeded",
        )
        db.add(syntax_step)
        db.flush()
        syntax_evidence = ToolExecution(
            task_id=task.id,
            user_id=user.id,
            agent_step_id=syntax_step.id,
            tool_name="validate_source_syntax",
            status="succeeded",
            input_data={"path": "component.tsx", "automatic": True},
            output_data={
                "path": "component.tsx",
                "syntax_valid": True,
                "syntax_error": None,
            },
            started_at=syntax_check_started,
        )
        db.add(syntax_evidence)
        db.commit()
        context = ToolContext(
            db=db,
            task=task,
            state=AgentState(
                task_id=task.id,
                user_id=user.id,
                project_id=project.id,
                workspace=workspace.path,
                objective="Validate source syntax.",
                approved_checks=frozenset(),
                max_iterations=5,
                max_tool_calls=10,
                provider="test",
            ),
            workspace=workspace,
            settings=settings,
            approved_checks=frozenset(),
        )
        registry = build_tool_registry()
        for file_path in ("valid.js", "valid.json", "component.tsx"):
            result = registry.execute(
                "validate_source_syntax",
                {"path": file_path},
                context,
            )
            assert result.success is True
            assert result.output["syntax_valid"] is True
        for file_path in ("invalid.js", "invalid.json", "invalid.tsx"):
            result = registry.execute(
                "validate_source_syntax",
                {"path": file_path},
                context,
            )
            assert result.success is False
            assert result.output["syntax_valid"] is False
            assert isinstance(result.output["syntax_error"], str)
        verified = registry.execute(
            "verify_objective",
            {
                "achieved": True,
                "summary": "The JSX change passed automatic syntax validation.",
                "evidence_ids": [syntax_evidence.id],
            },
            context,
        )
        assert verified.success is True
        assert verified.output["verified"] is True
        assert verified.output["accepted_evidence_ids"] == [syntax_evidence.id]


def test_agent_task_api_requires_gemini_configuration(
    agent_environment: tuple[sessionmaker[Session], Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory, workspace_root = agent_environment
    user, project, _task = _records(factory)
    settings = _settings(workspace_root, gemini_api_key="")

    def override_get_db() -> Iterator[Session]:
        with factory() as db:
            yield db

    monkeypatch.setattr(agent_routes, "get_settings", lambda: settings)
    monkeypatch.setattr(auth_dependencies, "get_settings", lambda: settings)
    monkeypatch.setattr(agent_routes, "get_decision_provider", lambda: GeminiPlanner(settings))
    monkeypatch.setitem(app.dependency_overrides, get_db, override_get_db)
    with TestClient(app) as client:
        token = "agent-auth"
        csrf = "agent-csrf"
        with factory() as db:
            db.add(
                AuthSession(
                    user_id=user.id,
                    token_hash=auth_dependencies.hash_token(token),
                    csrf_token_hash=auth_dependencies.hash_token(csrf),
                    expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                )
            )
            db.commit()
        client.cookies.set(auth_dependencies.session_cookie_name(), token)
        headers = {"Origin": settings.frontend_origin, "X-CSRF-Token": csrf}
        created = client.post(
            "/api/v1/agent/tasks",
            json={"project_id": project.id, "objective": "Inspect.", "approved_checks": []},
            headers=headers,
        )
        assert created.status_code == 201
        response = client.post(
            f"/api/v1/agent/tasks/{created.json()['id']}/start",
            headers=headers,
        )
        assert response.status_code == 503
        assert response.json()["detail"] == "Gemini API is not configured."


def test_postgresql_agent_records_are_transactional_when_database_is_available(
    postgres_test_url: str,
) -> None:
    from app.db.session import create_database_engine

    engine = create_database_engine(postgres_test_url)
    try:
        try:
            with engine.connect() as connection:
                assert connection.execute(text("SELECT 1")).scalar_one() == 1
        except SQLAlchemyError as exc:
            pytest.skip(f"Configured PostgreSQL is unavailable ({type(exc).__name__}).")

        connection = engine.connect()
        transaction = connection.begin()
        factory = sessionmaker(
            bind=connection,
            class_=Session,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        try:
            with factory() as db:
                user = User(
                    google_sub=f"agent-test-{uuid4()}",
                    email=f"agent-test-{uuid4()}@example.com",
                )
                project = Project(name="PostgreSQL agent test", user=user)
                task = AgentTask(
                    project=project,
                    user=user,
                    title="Transactional CRUD",
                    input_data={"objective": "Verify PostgreSQL persistence."},
                )
                db.add_all([user, project, task])
                db.flush()
                step = AgentStep(
                    task=task,
                    user_id=user.id,
                    sequence=1,
                    step_type="tool_call",
                    status="succeeded",
                )
                db.add(step)
                db.flush()
                execution = ToolExecution(
                    task=task,
                    user_id=user.id,
                    agent_step_id=step.id,
                    tool_name="analyze_python_file",
                    status="succeeded",
                    input_data={"path": "main.py"},
                    output_data={"syntax_valid": True},
                )
                change = CodeChange(
                    task=task,
                    user_id=user.id,
                    file_path="main.py",
                    diff="@@ -1 +1 @@",
                    proposed_content="value = 2\n",
                    expected_sha256="a" * 64,
                )
                db.add_all([execution, change])
                task.execution_logs.append(
                    ExecutionLog(
                        user_id=user.id,
                        level="info",
                        message="PostgreSQL agent test.",
                    )
                )
                task.report = TaskReport(
                    user_id=user.id,
                    summary="PostgreSQL records were persisted.",
                    report_data={"verified": True},
                )
                db.commit()

                loaded = db.scalar(
                    select(CodeChange).where(
                        CodeChange.id == change.id,
                        CodeChange.user_id == user.id,
                    )
                )
                assert loaded is not None
                assert loaded.proposed_content == "value = 2\n"
                assert loaded.task.project.user.id == user.id
                assert loaded.task.steps[0].tool_executions[0].output_data == {
                    "syntax_valid": True
                }
                assert loaded.task.report.report_data == {"verified": True}
                assert loaded.task.execution_logs[0].message == "PostgreSQL agent test."

                health_factory = sessionmaker(bind=engine)

                def override_get_db() -> Iterator[Session]:
                    with health_factory() as health_session:
                        yield health_session

                app.dependency_overrides[get_db] = override_get_db
                try:
                    with TestClient(app) as client:
                        health = client.get("/api/v1/health")
                    assert health.status_code == 200
                    assert health.json() == {"status": "ok", "database": "ok"}
                finally:
                    app.dependency_overrides.pop(get_db, None)

                other = User(
                    google_sub=f"agent-test-{uuid4()}",
                    email=f"agent-test-{uuid4()}@example.com",
                )
                db.add(other)
                db.flush()
                db.add(
                    AgentTask(
                        project_id=project.id,
                        user_id=other.id,
                        title="Must violate ownership.",
                    )
                )
                with pytest.raises(IntegrityError):
                    db.flush()
                db.rollback()
        finally:
            transaction.rollback()
            connection.close()
    finally:
        engine.dispose()


def test_postgresql_langgraph_checkpoint_persists_approval_pause(
    tmp_path: Path,
    postgres_test_url: str,
) -> None:
    from langgraph.checkpoint.postgres import PostgresSaver
    from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
    import psycopg
    from psycopg.rows import dict_row

    from app.db.session import create_database_engine

    engine = create_database_engine(postgres_test_url)
    try:
        try:
            with engine.connect() as check:
                assert check.execute(text("SELECT 1")).scalar_one() == 1
                assert "project_code_chunks" in set(inspect(check).get_table_names())
        except SQLAlchemyError as exc:
            pytest.skip(f"Configured PostgreSQL is unavailable ({type(exc).__name__}).")

        connection = engine.connect()
        transaction = connection.begin()
        factory = sessionmaker(
            bind=connection,
            class_=Session,
            expire_on_commit=False,
            join_transaction_mode="create_savepoint",
        )
        task_id: str | None = None
        checkpoint_url = engine.url.set(drivername="postgresql").render_as_string(
            hide_password=False
        )
        try:
            with factory() as db:
                user = User(
                    google_sub=f"checkpoint-test-{uuid4()}",
                    email=f"checkpoint-test-{uuid4()}@example.com",
                )
                project = Project(name="LangGraph checkpoint test", user=user)
                task = AgentTask(
                    project=project,
                    user=user,
                    title="Persist an approval pause",
                    input_data={"objective": "Inspect main.py before proposing a change."},
                )
                db.add_all([user, project, task])
                db.flush()
                task_id = task.id
                project_path = tmp_path / user.id / project.id
                project_path.mkdir(parents=True)
                (project_path / "main.py").write_text(
                    "value = 1\n",
                    encoding="utf-8",
                )
                agent = Agent(
                    db=db,
                    task=task,
                    project=project,
                    user=user,
                    settings=_settings(tmp_path),
                    provider=MockPlanner(
                        [
                            AgentDecision(
                                tool_name="plan_task",
                                arguments={"title": "Inspect", "steps": ["Inspect source"]},
                            ),
                            AgentDecision(
                                tool_name="analyze_python_file",
                                arguments={"path": "main.py"},
                            ),
                            AgentDecision(
                                tool_name="propose_file_change",
                                arguments={
                                    "path": "main.py",
                                    "content": "value = 2\n",
                                    "rationale": "Propose a bounded test change.",
                                },
                            ),
                        ]
                    ),
                    embeddings=MockEmbeddingProvider(),
                )
                assert agent.run().status == "awaiting_approval"
                indexed_chunks = db.scalars(
                    select(ProjectCodeChunk).where(
                        ProjectCodeChunk.user_id == user.id,
                        ProjectCodeChunk.project_id == project.id,
                    )
                ).all()
                assert len(indexed_chunks) == 1
                assert indexed_chunks[0].file_path == "main.py"
                assert len(indexed_chunks[0].embedding) == 3072
                retrieval_step = db.scalar(
                    select(AgentStep).where(
                        AgentStep.task_id == task.id,
                        AgentStep.step_type == "retrieval",
                    )
                )
                assert retrieval_step is not None
                assert retrieval_step.output_data["contexts"][0]["file_path"] == "main.py"
                other_user = User(
                    google_sub=f"checkpoint-other-{uuid4()}",
                    email=f"checkpoint-other-{uuid4()}@example.com",
                )
                other_project = Project(
                    name="Other user's retrieval project",
                    user=other_user,
                )
                db.add_all([other_user, other_project])
                db.flush()
                other_path = tmp_path / other_user.id / other_project.id
                other_path.mkdir(parents=True)
                (other_path / "private.py").write_text(
                    "def private_function():\n    return 'isolated'\n",
                    encoding="utf-8",
                )
                test_embeddings = MockEmbeddingProvider()
                ProjectRAG(
                    db=db,
                    workspace=ProjectWorkspace(
                        tmp_path,
                        other_user.id,
                        other_project.id,
                        max_file_bytes=settings.agent_max_file_bytes,
                        max_files=settings.agent_max_files,
                    ),
                    user_id=other_user.id,
                    project_id=other_project.id,
                    settings=_settings(tmp_path),
                    embeddings=test_embeddings,
                ).index_workspace()
                scoped_results = ProjectRAG(
                    db=db,
                    workspace=ProjectWorkspace(
                        tmp_path,
                        user.id,
                        project.id,
                        max_file_bytes=settings.agent_max_file_bytes,
                        max_files=settings.agent_max_files,
                    ),
                    user_id=user.id,
                    project_id=project.id,
                    settings=_settings(tmp_path),
                    embeddings=test_embeddings,
                ).retrieve("private function")
                assert scoped_results
                assert all(result.file_path == "main.py" for result in scoped_results)

            assert task_id is not None
            with engine.connect() as check:
                checkpoint_count = check.execute(
                    text("SELECT count(*) FROM checkpoints WHERE thread_id = :task_id"),
                    {"task_id": task_id},
                ).scalar_one()
                assert checkpoint_count > 0

            with factory() as db:
                resumed_task = db.get(AgentTask, task_id)
                resumed_project = db.get(Project, project.id)
                resumed_user = db.get(User, user.id)
                proposed_change = db.scalar(
                    select(CodeChange).where(
                        CodeChange.task_id == task_id,
                        CodeChange.user_id == user.id,
                        CodeChange.status == "proposed",
                    )
                )
                assert resumed_task and resumed_project and resumed_user
                assert proposed_change and proposed_change.proposed_content is not None
                workspace = ProjectWorkspace(
                    tmp_path,
                    resumed_user.id,
                    resumed_project.id,
                    max_file_bytes=settings.agent_max_file_bytes,
                    max_files=settings.agent_max_files,
                )
                workspace.apply_approved_content(
                    proposed_change.file_path,
                    proposed_change.proposed_content,
                    proposed_change.expected_sha256,
                    proposed_change.id,
                )
                proposed_change.status = "applied"
                resumed_task.status = "running"
                db.add_all([proposed_change, resumed_task])
                db.commit()
                inspected_execution = db.scalar(
                    select(ToolExecution).where(
                        ToolExecution.task_id == task_id,
                        ToolExecution.tool_name == "analyze_python_file",
                        ToolExecution.status == "succeeded",
                    )
                )
                assert inspected_execution is not None
                resumed_agent = Agent(
                    db=db,
                    task=resumed_task,
                    project=resumed_project,
                    user=resumed_user,
                    settings=_settings(tmp_path),
                    provider=MockPlanner(
                        [
                            AgentDecision(
                                tool_name="verify_objective",
                                arguments={
                                    "achieved": True,
                                    "summary": "The approved source change was verified.",
                                    "evidence_ids": [inspected_execution.id],
                                },
                            )
                        ]
                    ),
                    embeddings=MockEmbeddingProvider(),
                )
                assert resumed_agent.run(resume_action="approved").status == "completed"
                assert resumed_task.result_data["verified"] is True

            with engine.connect() as check:
                assert check.execute(
                    text("SELECT count(*) FROM checkpoints WHERE thread_id = :task_id"),
                    {"task_id": task_id},
                ).scalar_one() == 0
        finally:
            if task_id is not None:
                try:
                    cleanup_connection = psycopg.connect(
                        checkpoint_url,
                        autocommit=True,
                        prepare_threshold=0,
                        row_factory=dict_row,
                    )
                    try:
                        saver = PostgresSaver(
                            cleanup_connection,
                            serde=JsonPlusSerializer(allowed_msgpack_modules=[]),
                        )
                        saver.setup()
                        saver.delete_thread(task_id)
                    finally:
                        cleanup_connection.close()
                except psycopg.Error:
                    pytest.fail("LangGraph checkpoint cleanup failed.")
            transaction.rollback()
            connection.close()
    finally:
        engine.dispose()
