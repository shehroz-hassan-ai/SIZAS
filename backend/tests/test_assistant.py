from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker

from app.agent.rag.embeddings import MockEmbeddingProvider
from app.agent.client import GeminiConfigurationError
from app.api.dependencies import auth as auth_dependencies
from app.api.routes import agent as agent_routes
from app.api.routes import assistant as assistant_routes
from app.core.config import Settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import (
    AgentTask,
    AssistantConversation,
    AuthSession,
    CodeChange,
    Project,
    User,
)


@pytest.fixture
def assistant_environment(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[TestClient, sessionmaker[Session], Settings, User, Project, str, str]]:
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'assistant.sqlite').as_posix()}",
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
        app_env="development",
        database_url=None,
        frontend_origin="http://localhost:3000",
        gemini_api_key="test-api-key",
        agent_workspace_root=tmp_path / "workspaces",
    )
    user_token = "assistant-session-token"
    csrf_token = "assistant-csrf-token"
    with factory() as db:
        user = User(
            google_sub=f"assistant-{uuid4()}",
            email="assistant@example.com",
            full_name="SIZAS Tester",
        )
        project = Project(name="Assistant project", description="A private Python service.", user=user)
        db.add_all([user, project])
        db.flush()
        db.add(
            AuthSession(
                user_id=user.id,
                token_hash=auth_dependencies.hash_token(user_token),
                csrf_token_hash=auth_dependencies.hash_token(csrf_token),
                expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            )
        )
        db.commit()
        db.refresh(user)
        db.refresh(project)

    monkeypatch.setattr("app.main.get_settings", lambda: Settings(database_url=None))
    monkeypatch.setattr(assistant_routes, "get_settings", lambda: settings)
    monkeypatch.setattr(agent_routes, "get_settings", lambda: settings)
    monkeypatch.setattr(auth_dependencies, "get_settings", lambda: settings)

    def override_get_db() -> Iterator[Session]:
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app) as client:
        client.cookies.set(auth_dependencies.session_cookie_name(), user_token)
        yield client, factory, settings, user, project, user_token, csrf_token
    app.dependency_overrides.clear()
    engine.dispose()


class FakeGeminiClient:
    def __init__(self, response: object) -> None:
        self.response = response
        self.calls: list[dict[str, object]] = []
        self.models = self
        self.closed = False

    def generate_content(self, **kwargs: object) -> object:
        self.calls.append(kwargs)
        return self.response

    def close(self) -> None:
        self.closed = True


def _csrf_headers(csrf_token: str) -> dict[str, str]:
    return {
        "Origin": "http://localhost:3000",
        "X-CSRF-Token": csrf_token,
    }


def test_assistant_persists_conversation_and_isolates_messages_by_user(
    assistant_environment: tuple[TestClient, sessionmaker[Session], Settings, User, Project, str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, factory, _settings, _user, _project, _token, csrf_token = assistant_environment
    fake_client = FakeGeminiClient(
        SimpleNamespace(text="Decorators wrap a function with reusable behavior.", function_calls=[])
    )
    monkeypatch.setattr(assistant_routes, "create_gemini_client", lambda _settings: fake_client)
    client_message_id = str(uuid4())

    created = client.post(
        "/api/v1/assistant/conversations",
        json={"project_id": None},
        headers=_csrf_headers(csrf_token),
    )
    conversation_id = created.json()["id"]
    sent = client.post(
        f"/api/v1/assistant/conversations/{conversation_id}/messages",
        json={
            "content": "Explain Python decorators",
            "client_message_id": client_message_id,
        },
        headers=_csrf_headers(csrf_token),
    )
    retried = client.post(
        f"/api/v1/assistant/conversations/{conversation_id}/messages",
        json={
            "content": "Explain Python decorators",
            "client_message_id": client_message_id,
        },
        headers=_csrf_headers(csrf_token),
    )

    assert created.status_code == 201
    assert sent.status_code == 200
    assert retried.json()["assistant_message"]["id"] == sent.json()["assistant_message"]["id"]
    assert len(fake_client.calls) == 1
    assert sent.json()["assistant_message"]["content"].startswith("Decorators wrap")
    assert sent.json()["agent_task"] is None
    messages = client.get(
        f"/api/v1/assistant/conversations/{conversation_id}/messages",
    )
    assert [message["role"] for message in messages.json()] == ["user", "assistant"]
    assert fake_client.closed

    with factory() as db:
        conversation = db.get(AssistantConversation, conversation_id)
        assert conversation is not None
        assert conversation.title == "Explain Python decorators"
        assert db.scalar(select(AgentTask)) is None

        other = User(
            google_sub=f"assistant-other-{uuid4()}",
            email="other@example.com",
        )
        other_token = "other-assistant-session"
        other_csrf = "other-assistant-csrf"
        db.add(other)
        db.flush()
        db.add(
            AuthSession(
                user_id=other.id,
                token_hash=auth_dependencies.hash_token(other_token),
                csrf_token_hash=auth_dependencies.hash_token(other_csrf),
                expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            )
        )
        db.commit()

    with TestClient(app) as other_client:
        other_client.cookies.set(auth_dependencies.session_cookie_name(), other_token)
        assert other_client.get(
            f"/api/v1/assistant/conversations/{conversation_id}/messages",
        ).status_code == 404
        denied_project = other_client.post(
            "/api/v1/assistant/conversations",
            json={"project_id": _project.id},
            headers=_csrf_headers(other_csrf),
        )
        assert denied_project.status_code == 404

    cleared = client.delete(
        f"/api/v1/assistant/conversations/{conversation_id}",
        headers=_csrf_headers(csrf_token),
    )
    assert cleared.status_code == 204
    assert client.get(
        f"/api/v1/assistant/conversations/{conversation_id}/messages",
    ).status_code == 404
    with factory() as db:
        assert db.scalar(select(AssistantConversation).where(
            AssistantConversation.id == conversation_id,
        )) is None


def test_project_chat_retrieves_private_source_and_queues_existing_copilot_task(
    assistant_environment: tuple[TestClient, sessionmaker[Session], Settings, User, Project, str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, factory, settings, user, project, _token, csrf_token = assistant_environment
    project_path = settings.agent_workspace_root / user.id / project.id
    project_path.mkdir(parents=True)
    (project_path / "main.py").write_text(
        "def calculate_total(items):\n    return sum(items)\n",
        encoding="utf-8",
    )
    fake_client = FakeGeminiClient(
        SimpleNamespace(
            text=None,
            function_calls=[
                SimpleNamespace(name="start_copilot_task", args={"objective": "Fix calculate_total"})
            ],
        )
    )
    monkeypatch.setattr(assistant_routes, "create_gemini_client", lambda _settings: fake_client)
    monkeypatch.setattr(
        assistant_routes,
        "get_embedding_provider",
        lambda: MockEmbeddingProvider(),
    )

    created = client.post(
        "/api/v1/assistant/conversations",
        json={"project_id": project.id},
        headers=_csrf_headers(csrf_token),
    )
    response = client.post(
        f"/api/v1/assistant/conversations/{created.json()['id']}/messages",
        json={
            "content": "Please debug and fix calculate_total in main.py",
            "client_message_id": str(uuid4()),
        },
        headers=_csrf_headers(csrf_token),
    )

    assert response.status_code == 200
    assert response.json()["agent_task"]["status"] == "queued"
    assert response.json()["assistant_message"]["message_metadata"]["agent_task_id"]
    system_instruction = fake_client.calls[0]["config"].system_instruction
    assert "main.py" in system_instruction
    assert "return sum(items)" in system_instruction
    assert response.json()["assistant_message"]["message_metadata"]["project_citations"]
    with factory() as db:
        task = db.scalar(select(AgentTask))
        assert task is not None
        assert task.status == "queued"
        assert task.description == "Please debug and fix calculate_total in main.py"
        assert db.scalar(select(CodeChange)) is None


def test_assistant_mutations_require_csrf(
    assistant_environment: tuple[TestClient, sessionmaker[Session], Settings, User, Project, str, str],
) -> None:
    client, _factory, _settings, _user, _project, _token, _csrf_token = assistant_environment

    response = client.post(
        "/api/v1/assistant/conversations",
        json={"project_id": None},
        headers={"Origin": "http://localhost:3000"},
    )

    assert response.status_code == 403
    assert response.json()["detail"] == "CSRF token is missing or invalid."


def test_assistant_surfaces_missing_gemini_configuration(
    assistant_environment: tuple[TestClient, sessionmaker[Session], Settings, User, Project, str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, _factory, _settings, _user, _project, _token, csrf_token = assistant_environment

    def missing_gemini(_settings: Settings) -> None:
        raise GeminiConfigurationError("Gemini is not configured.")

    monkeypatch.setattr(assistant_routes, "create_gemini_client", missing_gemini)
    conversation = client.post(
        "/api/v1/assistant/conversations",
        json={"project_id": None},
        headers=_csrf_headers(csrf_token),
    )
    response = client.post(
        f"/api/v1/assistant/conversations/{conversation.json()['id']}/messages",
        json={
            "content": "Explain a decorator",
            "client_message_id": str(uuid4()),
        },
        headers=_csrf_headers(csrf_token),
    )

    assert response.status_code == 503
    assert response.json()["detail"] == "Gemini API is not configured."
