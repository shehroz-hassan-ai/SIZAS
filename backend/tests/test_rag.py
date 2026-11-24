from collections.abc import Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session, sessionmaker

from app.agent.rag.chunking import chunk_source
from app.agent.rag.embeddings import (
    EmbeddingError,
    MockEmbeddingProvider,
    cosine_similarity,
    decode_embedding,
    encode_embedding,
)
from app.agent.rag.index import ProjectRAG, RetrievedChunk
from app.agent.workspace import ProjectWorkspace
from app.core.config import Settings
from app.db.base import Base
from app.models import Project, ProjectCodeChunk, User


@pytest.fixture
def rag_environment(
    tmp_path: Path,
) -> Iterator[tuple[sessionmaker[Session], Path, User, Project]]:
    engine = create_engine(
        f"sqlite:///{(tmp_path / 'rag.sqlite').as_posix()}",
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
        user = User(google_sub=f"rag-{uuid4()}", email=f"rag-{uuid4()}@example.com")
        project = Project(name="Retrieval project", user=user)
        db.add_all([user, project])
        db.commit()
        db.refresh(user)
        db.refresh(project)
        workspace_root = tmp_path / "workspaces"
        project_path = workspace_root / user.id / project.id
        project_path.mkdir(parents=True)
        yield factory, workspace_root, user, project
    engine.dispose()


def test_chunking_respects_limits_and_reports_python_symbols() -> None:
    source = (
        "def first_function():\n"
        "    return 'a value that makes this block long enough to be divided'\n"
        "\n"
        "class SecondClass:\n"
        "    def method(self):\n"
        "        return 2\n"
    )
    chunks = chunk_source(
        "src/module.py",
        source,
        maximum_chars=54,
        overlap_chars=8,
    )

    assert len(chunks) > 1
    assert all(len(chunk.content) <= 54 for chunk in chunks)
    assert all(1 <= chunk.line_start <= chunk.line_end <= 6 for chunk in chunks)
    assert any(chunk.symbol == "first_function" for chunk in chunks)


def test_embedding_binary_encoding_and_cosine_validation() -> None:
    vector = MockEmbeddingProvider().embed_query("one code retrieval query")
    decoded = decode_embedding(encode_embedding(vector))

    assert decoded == pytest.approx(vector)
    assert cosine_similarity(vector, decoded) == pytest.approx(1.0)
    with pytest.raises(EmbeddingError, match="vector size"):
        decode_embedding(b"short")
    with pytest.raises(EmbeddingError, match="invalid vector"):
        encode_embedding([float("nan")] * len(vector))


def test_project_index_is_incremental_and_retrieval_is_owner_scoped(
    rag_environment: tuple[sessionmaker[Session], Path, User, Project],
) -> None:
    factory, workspace_root, user, project = rag_environment
    workspace_path = workspace_root / user.id / project.id
    (workspace_path / "main.py").write_text(
        "def repair_target():\n    return 'ready'\n",
        encoding="utf-8",
    )
    (workspace_path / "package-lock.json").write_text("ignored", encoding="utf-8")
    settings = Settings(
        database_url="postgresql+psycopg://localhost/sizas_test",
        agent_workspace_root=workspace_root,
    )
    embeddings = MockEmbeddingProvider()

    with factory() as db:
        rag = ProjectRAG(
            db=db,
            workspace=ProjectWorkspace(
                workspace_root,
                user.id,
                project.id,
                max_file_bytes=settings.agent_max_file_bytes,
                max_files=settings.agent_max_files,
            ),
            user_id=user.id,
            project_id=project.id,
            settings=settings,
            embeddings=embeddings,
        )
        first = rag.index_workspace()
        assert first.files_indexed == 1
        assert first.files_skipped >= 1
        assert first.vector_storage == "postgresql-bytea-exact-cosine"

        unchanged = rag.index_workspace()
        assert unchanged.files_unchanged == 1
        assert len(embeddings.document_batches) == 1

        contexts = rag.retrieve("repair target function")
        assert contexts
        assert isinstance(contexts[0], RetrievedChunk)
        assert contexts[0].file_path == "main.py"
        assert contexts[0].symbol == "repair_target"

        other_user = User(
            google_sub=f"other-rag-{uuid4()}",
            email=f"other-rag-{uuid4()}@example.com",
        )
        other_project = Project(name="Other retrieval project", user=other_user)
        db.add_all([other_user, other_project])
        db.commit()
        other_path = workspace_root / other_user.id / other_project.id
        other_path.mkdir(parents=True)
        (other_path / "private.py").write_text(
            "def private_function():\n    return 'isolated'\n",
            encoding="utf-8",
        )
        other_rag = ProjectRAG(
            db=db,
            workspace=ProjectWorkspace(
                workspace_root,
                other_user.id,
                other_project.id,
                max_file_bytes=settings.agent_max_file_bytes,
                max_files=settings.agent_max_files,
            ),
            user_id=other_user.id,
            project_id=other_project.id,
            settings=settings,
            embeddings=embeddings,
        )
        other_rag.index_workspace()

        owner_rows = db.scalars(
            select(ProjectCodeChunk).where(
                ProjectCodeChunk.user_id == user.id,
                ProjectCodeChunk.project_id == project.id,
            )
        ).all()
        assert owner_rows
        assert all(row.file_path == "main.py" for row in owner_rows)
        assert all(row.user_id == user.id for row in owner_rows)

        (workspace_path / "main.py").write_text(
            "def repair_target():\n    return 'updated'\n",
            encoding="utf-8",
        )
        updated = rag.index_workspace()
        assert updated.files_indexed == 1
        assert updated.chunks_removed == 1
