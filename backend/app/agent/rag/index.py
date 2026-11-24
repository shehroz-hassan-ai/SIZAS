import hashlib
import logging
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.agent.rag.chunking import CodeChunk, chunk_source
from app.agent.rag.embeddings import (
    EmbeddingError,
    EmbeddingProvider,
    cosine_similarity,
    decode_embedding,
    encode_embedding,
)
from app.agent.workspace import ProjectWorkspace, WorkspaceError
from app.core.config import Settings
from app.models import ProjectCodeChunk

logger = logging.getLogger(__name__)
EMBEDDING_BATCH_SIZE = 32
EXCLUDED_DIRECTORIES = {
    ".cache",
    ".git",
    ".idea",
    ".mypy_cache",
    ".next",
    ".pytest_cache",
    ".ruff_cache",
    ".sizas-backups",
    ".tox",
    ".venv",
    "__pycache__",
    "build",
    "coverage",
    "dist",
    "node_modules",
    "out",
    "target",
    "venv",
}
EXCLUDED_FILENAMES = {
    ".coverage",
    "package-lock.json",
    "pnpm-lock.yaml",
    "poetry.lock",
    "yarn.lock",
}
GENERATED_FILE = re.compile(r"(?i)(?:\.min\.(?:js|css)$|\.generated\.[^.]+$|\.map$)")


class RAGIndexError(RuntimeError):
    pass


@dataclass(frozen=True)
class RetrievedChunk:
    file_path: str
    line_start: int
    line_end: int
    symbol: str | None
    similarity: float
    content: str

    def as_prompt_data(self) -> dict[str, object]:
        return {
            "file_path": self.file_path,
            "line_start": self.line_start,
            "line_end": self.line_end,
            "symbol": self.symbol,
            "similarity": round(self.similarity, 6),
            "content": self.content,
        }


@dataclass(frozen=True)
class ProjectRAGIndexResult:
    files_seen: int
    files_indexed: int
    files_unchanged: int
    files_skipped: int
    chunks_indexed: int
    chunks_removed: int
    embedding_model: str
    vector_storage: str = "postgresql-bytea-exact-cosine"


class ProjectRAG:
    def __init__(
        self,
        *,
        db: Session,
        workspace: ProjectWorkspace,
        user_id: str,
        project_id: str,
        settings: Settings,
        embeddings: EmbeddingProvider,
    ) -> None:
        self.db = db
        self.workspace = workspace
        self.user_id = user_id
        self.project_id = project_id
        self.settings = settings
        self.embeddings = embeddings

    def index_workspace(self) -> ProjectRAGIndexResult:
        files, truncated = self.workspace.list_files()
        if truncated:
            raise RAGIndexError(
                "The project exceeds the configured file inspection limit; increase AGENT_MAX_FILES before indexing."
            )

        source_chunks: dict[str, tuple[str, list[CodeChunk]]] = {}
        files_skipped = 0
        for file_path in files:
            if not _is_indexable_path(file_path):
                files_skipped += 1
                continue
            try:
                source = self.workspace.read_text(file_path)
            except WorkspaceError:
                files_skipped += 1
                continue
            chunks = chunk_source(
                file_path,
                source,
                maximum_chars=self.settings.agent_rag_chunk_chars,
                overlap_chars=self.settings.agent_rag_chunk_overlap_chars,
            )
            if chunks:
                source_chunks[file_path] = (
                    hashlib.sha256(source.encode("utf-8")).hexdigest(),
                    chunks,
                )

        existing_rows = self.db.scalars(
            select(ProjectCodeChunk).where(
                ProjectCodeChunk.user_id == self.user_id,
                ProjectCodeChunk.project_id == self.project_id,
                ProjectCodeChunk.embedding_model == self.embeddings.model_id,
            )
        ).all()
        existing_by_path: dict[str, list[ProjectCodeChunk]] = {}
        for row in existing_rows:
            existing_by_path.setdefault(row.file_path, []).append(row)

        changed_paths: set[str] = set()
        unchanged_files = 0
        total_requested_chunks = 0
        for file_path, (content_hash, chunks) in source_chunks.items():
            total_requested_chunks += len(chunks)
            previous = existing_by_path.get(file_path, [])
            if (
                previous
                and len(previous) == len(chunks)
                and all(row.content_hash == content_hash for row in previous)
            ):
                unchanged_files += 1
            else:
                changed_paths.add(file_path)

        if total_requested_chunks > self.settings.agent_rag_max_chunks:
            raise RAGIndexError(
                "The project exceeds AGENT_RAG_MAX_CHUNKS; reduce project size or raise the configured limit."
            )

        embeddings_by_path: dict[str, list[tuple[CodeChunk, bytes]]] = {}
        pending: list[tuple[str, CodeChunk]] = []
        for file_path in sorted(changed_paths):
            _source_hash, chunks = source_chunks[file_path]
            for chunk in chunks:
                pending.append((file_path, chunk))

        for start in range(0, len(pending), EMBEDDING_BATCH_SIZE):
            batch = pending[start : start + EMBEDDING_BATCH_SIZE]
            documents = [
                f"title: {file_path} | text: {chunk.content}"
                for file_path, chunk in batch
            ]
            vectors = self.embeddings.embed_documents(documents)
            if len(vectors) != len(batch):
                raise EmbeddingError("Embedding provider returned an incomplete batch.")
            for (file_path, chunk), vector in zip(
                batch,
                vectors,
                strict=True,
            ):
                encoded = encode_embedding(vector)
                embeddings_by_path.setdefault(file_path, []).append(
                    (chunk, encoded)
                )

        current_paths = set(source_chunks)
        stale_paths = set(existing_by_path) - current_paths
        removed_count = sum(len(existing_by_path[path]) for path in stale_paths)
        removed_count += sum(
            len(existing_by_path[path]) for path in changed_paths if path in existing_by_path
        )
        if len(embeddings_by_path) != len(changed_paths):
            raise RAGIndexError("Project embeddings could not be prepared completely.")

        with self.db.begin_nested():
            self.db.execute(
                delete(ProjectCodeChunk).where(
                    ProjectCodeChunk.user_id == self.user_id,
                    ProjectCodeChunk.project_id == self.project_id,
                    ProjectCodeChunk.embedding_model != self.embeddings.model_id,
                )
            )
            delete_paths = stale_paths | changed_paths
            if delete_paths:
                self.db.execute(
                    delete(ProjectCodeChunk).where(
                        ProjectCodeChunk.user_id == self.user_id,
                        ProjectCodeChunk.project_id == self.project_id,
                        ProjectCodeChunk.file_path.in_(sorted(delete_paths)),
                    )
                )
            for file_path in sorted(changed_paths):
                source_hash = source_chunks[file_path][0]
                for chunk_index, (chunk, encoded) in enumerate(
                    embeddings_by_path[file_path]
                ):
                    self.db.add(
                        ProjectCodeChunk(
                            user_id=self.user_id,
                            project_id=self.project_id,
                            embedding_model=self.embeddings.model_id,
                            file_path=file_path,
                            path_key=hashlib.sha256(
                                file_path.casefold().encode("utf-8")
                            ).hexdigest(),
                            chunk_index=chunk_index,
                            content_hash=source_hash,
                            content=chunk.content,
                            embedding=encoded,
                            chunk_metadata={
                                "line_start": chunk.line_start,
                                "line_end": chunk.line_end,
                                "symbol": chunk.symbol,
                                "extension": PurePosixPath(file_path).suffix.lower(),
                            },
                        )
                    )
            self.db.flush()

        chunks_indexed = self.db.scalar(
            select(func.count(ProjectCodeChunk.id)).where(
                ProjectCodeChunk.user_id == self.user_id,
                ProjectCodeChunk.project_id == self.project_id,
                ProjectCodeChunk.embedding_model == self.embeddings.model_id,
            )
        ) or 0
        logger.info(
            "Project retrieval index updated.",
            extra={
                "project_id": self.project_id,
                "files_indexed": len(changed_paths),
                "chunks_indexed": chunks_indexed,
                "chunks_removed": removed_count,
            },
        )
        return ProjectRAGIndexResult(
            files_seen=len(files),
            files_indexed=len(changed_paths),
            files_unchanged=unchanged_files,
            files_skipped=files_skipped,
            chunks_indexed=chunks_indexed,
            chunks_removed=removed_count,
            embedding_model=self.embeddings.model_id,
        )

    def retrieve(self, query: str) -> list[RetrievedChunk]:
        candidates = self.db.scalars(
            select(ProjectCodeChunk).where(
                ProjectCodeChunk.user_id == self.user_id,
                ProjectCodeChunk.project_id == self.project_id,
                ProjectCodeChunk.embedding_model == self.embeddings.model_id,
            )
        ).all()
        if not candidates:
            return []

        query_vector = self.embeddings.embed_query(
            f"Code retrieval query: {query}"
        )
        ranked: list[RetrievedChunk] = []
        for candidate in candidates:
            metadata = candidate.chunk_metadata
            start = metadata.get("line_start")
            end = metadata.get("line_end")
            if not isinstance(start, int) or not isinstance(end, int):
                continue
            ranked.append(
                RetrievedChunk(
                    file_path=candidate.file_path,
                    line_start=start,
                    line_end=end,
                    symbol=(
                        metadata["symbol"]
                        if isinstance(metadata.get("symbol"), str)
                        else None
                    ),
                    similarity=cosine_similarity(
                        query_vector,
                        decode_embedding(candidate.embedding),
                    ),
                    content=candidate.content,
                )
            )
        ranked.sort(key=lambda result: (-result.similarity, result.file_path, result.line_start))
        return ranked[: self.settings.agent_rag_top_k]


def _is_indexable_path(file_path: str) -> bool:
    path = PurePosixPath(file_path)
    if any(part.casefold() in EXCLUDED_DIRECTORIES for part in path.parts):
        return False
    if path.name.casefold() in EXCLUDED_FILENAMES or GENERATED_FILE.search(path.name):
        return False
    return True
