from collections.abc import Iterator
from datetime import datetime, timedelta, timezone
from io import BytesIO
from zipfile import ZipFile

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker

from app.api.dependencies import auth as auth_dependencies
from app.api.routes import agent as agent_routes
from app.api.routes import auth as auth_routes, projects as project_routes
from app.agent.rag.embeddings import MockEmbeddingProvider
from app.core.config import Settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import AgentTask, AuthSession, Project, User


@pytest.fixture
def project_api_environment(
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[tuple[sessionmaker[Session], Settings, dict[str, str], dict[str, str]]]:
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'projects.sqlite').as_posix()}",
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
        agent_max_iterations=5,
    )
    monkeypatch.setattr(auth_dependencies, "get_settings", lambda: settings)
    monkeypatch.setattr(auth_routes, "get_settings", lambda: settings)
    monkeypatch.setattr(agent_routes, "get_settings", lambda: settings)

    session_tokens = {"owner": "owner-session-token", "other": "other-session-token"}
    csrf_tokens = {"owner": "owner-csrf-token", "other": "other-csrf-token"}
    with factory() as db:
        for key in ("owner", "other"):
            user = User(google_sub=f"{key}-google-sub", email=f"{key}@example.com")
            db.add(user)
            db.flush()
            db.add(
                AuthSession(
                    user_id=user.id,
                    token_hash=auth_dependencies.hash_token(session_tokens[key]),
                    csrf_token_hash=auth_dependencies.hash_token(csrf_tokens[key]),
                    expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
                )
            )
        db.commit()

    def override_get_db() -> Iterator[Session]:
        with factory() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield factory, settings, session_tokens, csrf_tokens
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()


def test_project_crud_is_scoped_to_authenticated_owner_and_requires_csrf(
    project_api_environment: tuple[
        sessionmaker[Session], Settings, dict[str, str], dict[str, str]
    ],
) -> None:
    _factory, settings, session_tokens, csrf_tokens = project_api_environment
    with TestClient(app) as owner, TestClient(app) as other:
        owner.cookies.set(auth_dependencies.session_cookie_name(), session_tokens["owner"])
        other.cookies.set(auth_dependencies.session_cookie_name(), session_tokens["other"])

        assert owner.get("/api/v1/projects").json() == []
        assert owner.post(
            "/api/v1/projects",
            json={"name": "Private"},
            headers={"Origin": settings.frontend_origin},
        ).status_code == 403

        forged_owner = owner.post(
            "/api/v1/projects",
            json={"name": "Private", "user_id": "other-user"},
            headers={
                "Origin": settings.frontend_origin,
                "X-CSRF-Token": csrf_tokens["owner"],
            },
        )
        assert forged_owner.status_code == 422

        created = owner.post(
            "/api/v1/projects",
            json={"name": "  SIZAS workspace  ", "description": "Owned by the session user"},
            headers={
                "Origin": settings.frontend_origin,
                "X-CSRF-Token": csrf_tokens["owner"],
            },
        )
        assert created.status_code == 201
        project = created.json()
        assert project["name"] == "SIZAS workspace"

        project_id = project["id"]
        assert len(owner.get("/api/v1/projects").json()) == 1
        assert owner.get(f"/api/v1/projects/{project_id}").json()["id"] == project_id
        assert other.get("/api/v1/projects").json() == []
        assert other.get(f"/api/v1/projects/{project_id}").status_code == 404
        assert other.patch(
            f"/api/v1/projects/{project_id}",
            json={"name": "Stolen"},
            headers={
                "Origin": settings.frontend_origin,
                "X-CSRF-Token": csrf_tokens["other"],
            },
        ).status_code == 404
        assert other.delete(
            f"/api/v1/projects/{project_id}",
            headers={
                "Origin": settings.frontend_origin,
                "X-CSRF-Token": csrf_tokens["other"],
            },
        ).status_code == 404

        updated = owner.patch(
            f"/api/v1/projects/{project_id}",
            json={"name": "Updated workspace"},
            headers={
                "Origin": settings.frontend_origin,
                "X-CSRF-Token": csrf_tokens["owner"],
            },
        )
        assert updated.status_code == 200
        assert updated.json()["name"] == "Updated workspace"
        deleted = owner.delete(
            f"/api/v1/projects/{project_id}",
            headers={
                "Origin": settings.frontend_origin,
                "X-CSRF-Token": csrf_tokens["owner"],
            },
        )
        assert deleted.status_code == 204
        assert owner.get(f"/api/v1/projects/{project_id}").status_code == 404


def test_project_file_inputs_create_and_extend_owner_workspaces(
    project_api_environment: tuple[
        sessionmaker[Session], Settings, dict[str, str], dict[str, str]
    ],
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory, base_settings, session_tokens, csrf_tokens = project_api_environment
    settings = Settings(
        database_url=base_settings.database_url,
        frontend_origin=base_settings.frontend_origin,
        agent_workspace_root=tmp_path,
        agent_max_files=4,
    )
    monkeypatch.setattr(project_routes, "get_settings", lambda: settings)
    with factory() as db:
        owner = db.scalar(select(User).where(User.email == "owner@example.com"))
        assert owner is not None
        owner_id = owner.id

    with TestClient(app) as owner_client, TestClient(app) as other_client:
        owner_client.cookies.set(
            auth_dependencies.session_cookie_name(),
            session_tokens["owner"],
        )
        other_client.cookies.set(
            auth_dependencies.session_cookie_name(),
            session_tokens["other"],
        )
        headers = {
            "Origin": settings.frontend_origin,
            "X-CSRF-Token": csrf_tokens["owner"],
        }

        uploaded = owner_client.post(
            "/api/v1/projects/from-files",
            json={
                "name": "Uploaded source",
                "description": "Created from several source files",
                "files": [
                    {"path": "src/main.py", "content": "print('main')\n"},
                    {"path": "README.md", "content": "# Source\n"},
                ],
            },
            headers=headers,
        )
        assert uploaded.status_code == 201
        project_id = uploaded.json()["id"]
        workspace = tmp_path / owner_id / project_id
        assert (workspace / "src" / "main.py").read_text(encoding="utf-8") == "print('main')\n"
        assert (workspace / "README.md").read_text(encoding="utf-8") == "# Source\n"

        pasted = owner_client.post(
            "/api/v1/projects/from-files",
            json={
                "name": "Pasted source",
                "files": [{"path": "snippet.py", "content": "print('pasted')\n"}],
            },
            headers=headers,
        )
        assert pasted.status_code == 201
        pasted_workspace = tmp_path / owner_id / pasted.json()["id"]
        assert (pasted_workspace / "snippet.py").read_text(encoding="utf-8") == "print('pasted')\n"

        added = owner_client.put(
            f"/api/v1/projects/{project_id}/workspace/files",
            json={"files": [{"path": "src/added.ts", "content": "export const answer = 42;\n"}]},
            headers=headers,
        )
        assert added.status_code == 200
        assert added.json()["files_imported"] == 1
        assert (workspace / "src" / "added.ts").read_text(encoding="utf-8") == "export const answer = 42;\n"

        invalid_path = owner_client.put(
            f"/api/v1/projects/{project_id}/workspace/files",
            json={"files": [{"path": "../outside.py", "content": "unsafe"}]},
            headers=headers,
        )
        invalid_extension = owner_client.put(
            f"/api/v1/projects/{project_id}/workspace/files",
            json={"files": [{"path": "payload.exe", "content": "not allowed"}]},
            headers=headers,
        )
        sensitive_file = owner_client.put(
            f"/api/v1/projects/{project_id}/workspace/files",
            json={"files": [{"path": ".env", "content": "PRIVATE=value"}]},
            headers=headers,
        )
        oversized = owner_client.put(
            f"/api/v1/projects/{project_id}/workspace/files",
            json={"files": [{"path": "too-large.py", "content": "x" * (settings.agent_max_file_bytes + 1)}]},
            headers=headers,
        )
        too_many = owner_client.put(
            f"/api/v1/projects/{project_id}/workspace/files",
            json={
                "files": [
                    {"path": "extra-one.py", "content": "x = 1\n"},
                    {"path": "extra-two.py", "content": "x = 2\n"},
                ]
            },
            headers=headers,
        )
        failed_create = owner_client.post(
            "/api/v1/projects/from-files",
            json={
                "name": "Rejected source",
                "files": [{"path": "../unsafe.py", "content": "unsafe"}],
            },
            headers=headers,
        )
        assert invalid_path.status_code == 400
        assert invalid_extension.status_code == 400
        assert sensitive_file.status_code == 400
        assert oversized.status_code == 413
        assert too_many.status_code == 413
        assert failed_create.status_code == 400
        assert len(owner_client.get("/api/v1/projects").json()) == 2
        assert other_client.put(
            f"/api/v1/projects/{project_id}/workspace/files",
            json={"files": [{"path": "stolen.py", "content": "no"}]},
            headers={
                "Origin": settings.frontend_origin,
                "X-CSRF-Token": csrf_tokens["other"],
            },
        ).status_code == 404


def test_dashboard_and_agent_task_lists_are_real_and_user_scoped(
    project_api_environment: tuple[
        sessionmaker[Session], Settings, dict[str, str], dict[str, str]
    ],
) -> None:
    factory, _settings, session_tokens, _csrf_tokens = project_api_environment
    with factory() as db:
        owner = db.scalar(select(User).where(User.email == "owner@example.com"))
        other = db.scalar(select(User).where(User.email == "other@example.com"))
        assert owner is not None and other is not None
        owned_project = Project(name="Owner project", user=owner)
        other_project = Project(name="Other project", user=other)
        db.add_all([owned_project, other_project])
        db.flush()
        db.add_all(
            [
                AgentTask(project=owned_project, user=owner, title="Completed", status="completed"),
                AgentTask(project=owned_project, user=owner, title="Failed", status="failed"),
                AgentTask(project=owned_project, user=owner, title="Running", status="running"),
                AgentTask(
                    project=owned_project,
                    user=owner,
                    title="Needs approval",
                    status="awaiting_approval",
                ),
                AgentTask(project=other_project, user=other, title="Private", status="completed"),
            ]
        )
        db.commit()
        owner_project_id = owned_project.id
        other_project_id = other_project.id

    with TestClient(app) as owner_client, TestClient(app) as other_client:
        owner_client.cookies.set(
            auth_dependencies.session_cookie_name(),
            session_tokens["owner"],
        )
        other_client.cookies.set(
            auth_dependencies.session_cookie_name(),
            session_tokens["other"],
        )
        summary = owner_client.get("/api/v1/dashboard/summary")
        assert summary.status_code == 200
        assert {
            key: value
            for key, value in summary.json().items()
            if key != "recent_tasks"
        } == {
            "total_projects": 1,
            "total_tasks": 4,
            "completed_tasks": 1,
            "failed_tasks": 1,
            "running_tasks": 1,
            "awaiting_approval_tasks": 1,
            "queued_tasks": 0,
        }
        assert {task["title"] for task in summary.json()["recent_tasks"]} == {
            "Completed",
            "Failed",
            "Running",
            "Needs approval",
        }

        owner_tasks = owner_client.get(
            f"/api/v1/agent/tasks?project_id={owner_project_id}"
        )
        assert owner_tasks.status_code == 200
        assert {task["objective"] for task in owner_tasks.json()} == {
            "Completed",
            "Failed",
            "Running",
            "Needs approval",
        }
        assert other_client.get(
            f"/api/v1/agent/tasks?project_id={owner_project_id}"
        ).status_code == 404
        other_summary = other_client.get("/api/v1/dashboard/summary")
        assert other_summary.status_code == 200
        assert other_summary.json()["total_projects"] == 1
        assert other_summary.json()["total_tasks"] == 1
        assert other_summary.json()["recent_tasks"][0]["project_id"] == other_project_id

        configuration = owner_client.get("/api/v1/agent/config")
        assert configuration.status_code == 200
        assert configuration.json()["max_iterations"] == 5
        assert "gemini_api_key" not in configuration.json()
    with TestClient(app) as anonymous:
        assert anonymous.get("/api/v1/dashboard/summary").status_code == 401


def test_project_workspace_import_is_bounded_and_owner_scoped(
    project_api_environment: tuple[
        sessionmaker[Session], Settings, dict[str, str], dict[str, str]
    ],
) -> None:
    _factory, settings, session_tokens, csrf_tokens = project_api_environment
    with TestClient(app) as owner, TestClient(app) as other:
        owner.cookies.set(auth_dependencies.session_cookie_name(), session_tokens["owner"])
        other.cookies.set(auth_dependencies.session_cookie_name(), session_tokens["other"])
        created = owner.post(
            "/api/v1/projects",
            json={"name": "Archive project"},
            headers={
                "Origin": settings.frontend_origin,
                "X-CSRF-Token": csrf_tokens["owner"],
            },
        )
        assert created.status_code == 201
        project_id = created.json()["id"]

        archive_buffer = BytesIO()
        with ZipFile(archive_buffer, "w") as archive:
            archive.writestr("src/main.py", "print('safe')\n")
            archive.writestr(".env", "DATABASE_URL=private\n")
            archive.writestr("node_modules/pkg/index.js", "ignored")
            archive.writestr("assets/logo.bin", b"\x00\x01")
        upload = owner.put(
            f"/api/v1/projects/{project_id}/workspace/archive",
            content=archive_buffer.getvalue(),
            headers={
                "Origin": settings.frontend_origin,
                "X-CSRF-Token": csrf_tokens["owner"],
                "Content-Type": "application/zip",
            },
        )
        assert upload.status_code == 200
        assert upload.json() == {
            "files_imported": 1,
            "files_skipped": 3,
            "bytes_imported": len("print('safe')\n".encode()),
        }
        workspace = owner.get(f"/api/v1/projects/{project_id}/workspace")
        assert workspace.status_code == 200
        assert workspace.json()["file_count"] == 1
        assert workspace.json()["sample_files"] == ["src/main.py"]
        assert other.get(f"/api/v1/projects/{project_id}/workspace").status_code == 404

        second_upload = owner.put(
            f"/api/v1/projects/{project_id}/workspace/archive",
            content=archive_buffer.getvalue(),
            headers={
                "Origin": settings.frontend_origin,
                "X-CSRF-Token": csrf_tokens["owner"],
                "Content-Type": "application/zip",
            },
        )
        assert second_upload.status_code == 409


def test_project_file_download_and_archive_are_safe_and_owner_scoped(
    project_api_environment: tuple[
        sessionmaker[Session], Settings, dict[str, str], dict[str, str]
    ],
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory, base_settings, session_tokens, csrf_tokens = project_api_environment
    settings = Settings(
        database_url=base_settings.database_url,
        frontend_origin=base_settings.frontend_origin,
        agent_workspace_root=tmp_path,
    )
    monkeypatch.setattr(project_routes, "get_settings", lambda: settings)
    with factory() as db:
        owner = db.scalar(select(User).where(User.email == "owner@example.com"))
        assert owner is not None
        owner_id = owner.id

    with TestClient(app) as owner_client, TestClient(app) as other_client:
        owner_client.cookies.set(
            auth_dependencies.session_cookie_name(),
            session_tokens["owner"],
        )
        other_client.cookies.set(
            auth_dependencies.session_cookie_name(),
            session_tokens["other"],
        )
        created = owner_client.post(
            "/api/v1/projects",
            json={"name": "Download project"},
            headers={
                "Origin": settings.frontend_origin,
                "X-CSRF-Token": csrf_tokens["owner"],
            },
        )
        assert created.status_code == 201
        project_id = created.json()["id"]

        project_path = tmp_path / owner_id / project_id
        (project_path / "src").mkdir(parents=True)
        (project_path / "src" / "updated.py").write_bytes(
            b"def updated():\n    return 2\n"
        )
        (project_path / "src" / "config.py").write_text(
            'API_KEY = "api-key-should-not-be-exported"\n',
            encoding="utf-8",
        )
        (project_path / ".env").write_text(
            "API_KEY=private-value\n",
            encoding="utf-8",
        )
        (project_path / "api_key.txt").write_text("private-key\n", encoding="utf-8")
        (project_path / "password.txt").write_text("private-password\n", encoding="utf-8")
        (project_path / "tokens.txt").write_text("private-token\n", encoding="utf-8")
        (project_path / "credentials.json").write_text("private-credentials\n", encoding="utf-8")
        for directory in (".cache", "node_modules", ".venv", ".git", "temp"):
            ignored = project_path / directory
            ignored.mkdir()
            (ignored / "temporary.txt").write_text("not for export\n", encoding="utf-8")
        (project_path / "updated.py.tmp").write_text("temporary\n", encoding="utf-8")
        (tmp_path / owner_id / "outside.py").write_text("outside project\n", encoding="utf-8")

        file_url = f"/api/v1/projects/{project_id}/workspace/file"
        download_url = f"/api/v1/projects/{project_id}/workspace/file/download"
        archive_url = f"/api/v1/projects/{project_id}/workspace/archive"
        viewed = owner_client.get(file_url, params={"path": "src/updated.py"})
        assert viewed.status_code == 200
        assert viewed.json() == {
            "path": "src/updated.py",
            "content": "def updated():\n    return 2\n",
        }

        downloaded = owner_client.get(download_url, params={"path": "src/updated.py"})
        assert downloaded.status_code == 200
        assert downloaded.content.decode("utf-8") == "def updated():\n    return 2\n"
        assert "attachment" in downloaded.headers["content-disposition"]
        assert "updated.py" in downloaded.headers["content-disposition"]

        traversal = owner_client.get(file_url, params={"path": "../outside.py"})
        assert traversal.status_code == 400
        traversal_download = owner_client.get(
            download_url,
            params={"path": "../outside.py"},
        )
        assert traversal_download.status_code == 400

        exported = owner_client.get(archive_url)
        assert exported.status_code == 200
        assert exported.headers["content-type"].startswith("application/zip")
        with ZipFile(BytesIO(exported.content)) as archive:
            names = set(archive.namelist())
            assert "src/updated.py" in names
            assert ".env" not in names
            assert "api_key.txt" not in names
            assert "password.txt" not in names
            assert "tokens.txt" not in names
            assert "credentials.json" not in names
            assert "src/config.py" in names
            assert b"api-key-should-not-be-exported" not in archive.read("src/config.py")
            assert not any(
                name.startswith((".cache/", "node_modules/", ".venv/", ".git/", "temp/"))
                for name in names
            )
            assert "updated.py.tmp" not in names

        for url in (file_url, download_url, archive_url):
            assert other_client.get(
                url,
                params={"path": "src/updated.py"} if url != archive_url else None,
            ).status_code == 404


def test_project_archive_rejects_traversal_and_invalid_archives(
    project_api_environment: tuple[
        sessionmaker[Session], Settings, dict[str, str], dict[str, str]
    ],
) -> None:
    _factory, settings, session_tokens, csrf_tokens = project_api_environment
    with TestClient(app) as client:
        client.cookies.set(auth_dependencies.session_cookie_name(), session_tokens["owner"])
        created = client.post(
            "/api/v1/projects",
            json={"name": "Unsafe archive project"},
            headers={
                "Origin": settings.frontend_origin,
                "X-CSRF-Token": csrf_tokens["owner"],
            },
        )
        project_id = created.json()["id"]
        archive_buffer = BytesIO()
        with ZipFile(archive_buffer, "w") as archive:
            archive.writestr("../outside.py", "unsafe")
        headers = {
            "Origin": settings.frontend_origin,
            "X-CSRF-Token": csrf_tokens["owner"],
            "Content-Type": "application/zip",
        }
        traversal = client.put(
            f"/api/v1/projects/{project_id}/workspace/archive",
            content=archive_buffer.getvalue(),
            headers=headers,
        )
        assert traversal.status_code == 422
        assert client.get(f"/api/v1/projects/{project_id}/workspace").json()["file_count"] == 0

        invalid = client.put(
            f"/api/v1/projects/{project_id}/workspace/archive",
            content=b"not a zip",
            headers=headers,
        )
        assert invalid.status_code == 422


def test_project_retrieval_index_is_incremental_and_owner_scoped(
    project_api_environment: tuple[
        sessionmaker[Session], Settings, dict[str, str], dict[str, str]
    ],
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    factory, base_settings, session_tokens, csrf_tokens = project_api_environment
    settings = Settings(
        database_url=base_settings.database_url,
        frontend_origin=base_settings.frontend_origin,
        agent_workspace_root=tmp_path,
    )
    monkeypatch.setattr(project_routes, "get_settings", lambda: settings)
    embeddings = MockEmbeddingProvider()
    monkeypatch.setattr(
        project_routes,
        "get_embedding_provider",
        lambda: embeddings,
    )
    with factory() as db:
        owner = db.scalar(select(User).where(User.email == "owner@example.com"))
        assert owner is not None
        owner_id = owner.id

    with TestClient(app) as owner_client, TestClient(app) as other_client:
        owner_client.cookies.set(
            auth_dependencies.session_cookie_name(),
            session_tokens["owner"],
        )
        other_client.cookies.set(
            auth_dependencies.session_cookie_name(),
            session_tokens["other"],
        )
        created = owner_client.post(
            "/api/v1/projects",
            json={"name": "Indexed project"},
            headers={
                "Origin": base_settings.frontend_origin,
                "X-CSRF-Token": csrf_tokens["owner"],
            },
        )
        assert created.status_code == 201
        project_id = created.json()["id"]
        workspace = tmp_path / owner_id / project_id
        workspace.mkdir(parents=True)
        (workspace / "main.py").write_text(
            "def repair_target():\n    return 'ready'\n",
            encoding="utf-8",
        )
        headers = {
            "Origin": base_settings.frontend_origin,
            "X-CSRF-Token": csrf_tokens["owner"],
        }

        first = owner_client.post(
            f"/api/v1/projects/{project_id}/index",
            headers=headers,
        )
        assert first.status_code == 200
        assert first.json()["files_indexed"] == 1
        assert first.json()["chunks_indexed"] == 1
        assert first.json()["vector_storage"] == "postgresql-bytea-exact-cosine"

        second = owner_client.post(
            f"/api/v1/projects/{project_id}/index",
            headers=headers,
        )
        assert second.status_code == 200
        assert second.json()["files_unchanged"] == 1
        assert len(embeddings.document_batches) == 1
        assert other_client.post(
            f"/api/v1/projects/{project_id}/index",
            headers={
                "Origin": base_settings.frontend_origin,
                "X-CSRF-Token": csrf_tokens["other"],
            },
        ).status_code == 404
