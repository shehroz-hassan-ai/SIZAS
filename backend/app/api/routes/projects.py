from collections.abc import Iterator
import json
from pathlib import Path
import re
import tempfile
from typing import BinaryIO
from urllib.parse import quote
import zipfile

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi import Query
from fastapi.responses import StreamingResponse
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.agent.agent import get_embedding_provider
from app.agent.rag.embeddings import (
    EmbeddingConfigurationError,
    EmbeddingError,
    EmbeddingProvider,
)
from app.agent.rag.index import ProjectRAG, RAGIndexError
from app.agent.redaction import redact_text
from app.agent.workspace import (
    ProjectWorkspace,
    WorkspaceConflict,
    WorkspaceError,
    WorkspaceLimitError,
)
from app.api.dependencies.auth import AuthenticatedIdentity, get_current_user, require_csrf
from app.core.config import get_settings
from app.db.session import get_db
from app.models import Project, ProjectFileVersion, User
from app.schemas.projects import (
    ProjectCreate,
    ProjectCreateFromFiles,
    ProjectFileVersionResponse,
    ProjectFilesUpload,
    ProjectIndexResponse,
    ProjectResponse,
    ProjectUpdate,
    ProjectWorkspaceFileResponse,
    ProjectWorkspaceImportResponse,
    ProjectWorkspaceResponse,
)

router = APIRouter(prefix="/projects", tags=["projects"])
ARCHIVE_CONTENT_TYPES = {"application/zip", "application/x-zip-compressed"}
ARCHIVE_SKIPPED_DIRECTORIES = {
    ".cache",
    ".mypy_cache",
    ".ruff_cache",
    ".tox",
    ".virtualenv",
    "cache",
    "temp",
    "tmp",
    "virtualenv",
}
ARCHIVE_SENSITIVE_PATH = re.compile(
    r"(?i)(^\.env|api[_-]?keys?|passwords?|tokens?|credentials|secrets?|"
    r"\.pem$|\.key$|\.p12$|\.pfx$)"
)
ARCHIVE_TEMPORARY_FILE = re.compile(r"(?i)(?:\.tmp$|\.temp$|\.swp$|~$|\.bak$|^\.sizas-)")


def _excluded_from_archive(relative_path: str) -> bool:
    parts = Path(relative_path).parts
    if any(part.casefold() in ARCHIVE_SKIPPED_DIRECTORIES for part in parts):
        return True
    if any(ARCHIVE_SENSITIVE_PATH.search(part) for part in parts):
        return True
    return bool(ARCHIVE_TEMPORARY_FILE.search(parts[-1]))


def _build_project_archive(
    workspace: ProjectWorkspace,
    *,
    max_archive_bytes: int,
    max_uncompressed_bytes: int,
) -> BinaryIO:
    files, truncated = workspace.list_files()
    if truncated:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Project contains too many files to export safely.",
        )

    archive_file = tempfile.SpooledTemporaryFile(
        max_size=min(max_archive_bytes, 1_000_000),
        mode="w+b",
    )
    complete = False
    try:
        try:
            with zipfile.ZipFile(
                archive_file,
                mode="w",
                compression=zipfile.ZIP_DEFLATED,
                compresslevel=6,
            ) as archive:
                total_uncompressed_bytes = 0
                for relative_path in files:
                    if _excluded_from_archive(relative_path):
                        continue
                    try:
                        content = workspace.read_text(relative_path)
                    except WorkspaceError as exc:
                        if str(exc) == "This file type is not supported for text inspection.":
                            continue
                        if "size limit" in str(exc):
                            raise HTTPException(
                                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                                detail="A project file exceeds the export size limit.",
                            ) from None
                        raise HTTPException(
                            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                            detail="A project file could not be exported safely.",
                        ) from None

                    file_bytes = redact_text(content).encode("utf-8")
                    total_uncompressed_bytes += len(file_bytes)
                    if total_uncompressed_bytes > max_uncompressed_bytes:
                        raise HTTPException(
                            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            detail="Project archive exceeds the expanded size limit.",
                        )
                    archive.writestr(relative_path, file_bytes)
                    if archive_file.tell() > max_archive_bytes:
                        raise HTTPException(
                            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                            detail="Project archive exceeds the download size limit.",
                        )
        except (OSError, zipfile.BadZipFile) as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Project archive could not be created safely.",
            ) from exc

        if archive_file.tell() > max_archive_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="Project archive exceeds the download size limit.",
            )
        archive_file.seek(0)
        complete = True
        return archive_file
    finally:
        if not complete:
            archive_file.close()


def _archive_chunks(archive_file: BinaryIO) -> Iterator[bytes]:
    try:
        while True:
            chunk = archive_file.read(64 * 1024)
            if not chunk:
                break
            yield chunk
    finally:
        archive_file.close()


def _read_workspace_file(
    workspace: ProjectWorkspace,
    relative_path: str,
) -> tuple[Path, str]:
    try:
        path, content = workspace.read_editable(relative_path)
    except WorkspaceError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from None
    if content is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found.")
    return path, content


async def _read_json_upload(request: Request, maximum_bytes: int) -> bytes:
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > maximum_bytes:
                raise HTTPException(
                    status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    detail="Project file upload exceeds the request size limit.",
                )
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid content length.",
            ) from None
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > maximum_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="Project file upload exceeds the request size limit.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _parse_upload_payload(
    payload: bytes,
    *,
    create_project: bool,
) -> ProjectFilesUpload | ProjectCreateFromFiles:
    try:
        model = ProjectCreateFromFiles if create_project else ProjectFilesUpload
        return model.model_validate_json(payload)
    except ValidationError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Project file upload payload is invalid.",
        ) from None


def _uploaded_files(
    payload: ProjectFilesUpload | ProjectCreateFromFiles,
) -> list[tuple[str, str]]:
    return [(file.path, file.content) for file in payload.files]


def _import_project_files(
    workspace: ProjectWorkspace,
    files: list[tuple[str, str]],
    *,
    max_total_bytes: int,
) -> dict[str, int]:
    try:
        return workspace.import_text_files(files, max_total_bytes=max_total_bytes)
    except WorkspaceConflict as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from None
    except WorkspaceLimitError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=str(exc),
        ) from None
    except WorkspaceError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from None


def _create_project_record(db: Session, user_id: str, payload: ProjectCreate) -> Project:
    project = Project(
        user_id=user_id,
        name=payload.name,
        description=payload.description,
    )
    db.add(project)
    db.flush()
    return project


def _remove_failed_project_workspace(workspace: ProjectWorkspace) -> None:
    try:
        workspace.remove_workspace()
    except WorkspaceError as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Failed project workspace could not be cleaned up safely.",
        ) from exc


async def _read_archive_body(request: Request, maximum_bytes: int) -> bytes:
    content_length = request.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > maximum_bytes:
                raise HTTPException(
                    status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    detail="Project archive exceeds the upload limit.",
                )
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Invalid content length.",
            ) from None
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        total += len(chunk)
        if total > maximum_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail="Project archive exceeds the upload limit.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _project_workspace(project: Project, user_id: str) -> ProjectWorkspace:
    settings = get_settings()
    return ProjectWorkspace(
        settings.agent_workspace_root,
        user_id,
        project.id,
        max_file_bytes=settings.agent_max_file_bytes,
        max_files=settings.agent_max_files,
    )


def require_project_embeddings() -> Iterator[EmbeddingProvider]:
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


def get_owned_project(db: Session, project_id: str, user_id: str) -> Project:
    project = db.scalar(
        select(Project).where(Project.id == project_id, Project.user_id == user_id)
    )
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found.")
    return project


@router.post("", response_model=ProjectResponse, status_code=status.HTTP_201_CREATED)
def create_project(
    payload: ProjectCreate,
    db: Session = Depends(get_db),
    identity: AuthenticatedIdentity = Depends(require_csrf),
) -> Project:
    project = _create_project_record(db, identity.user.id, payload)
    db.commit()
    db.refresh(project)
    return project


@router.post(
    "/from-files",
    response_model=ProjectResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_project_from_files(
    request: Request,
    db: Session = Depends(get_db),
    identity: AuthenticatedIdentity = Depends(require_csrf),
) -> Project:
    settings = get_settings()
    body = await _read_json_upload(request, settings.agent_max_archive_bytes)
    payload = _parse_upload_payload(body, create_project=True)
    if not isinstance(payload, ProjectCreateFromFiles):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid project upload.")
    project = _create_project_record(db, identity.user.id, payload)
    workspace = _project_workspace(project, identity.user.id)
    if workspace.path.exists() or workspace.path.is_symlink():
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Project workspace already exists.",
        )
    try:
        _import_project_files(
            workspace,
            _uploaded_files(payload),
            max_total_bytes=settings.agent_max_archive_bytes,
        )
        db.commit()
        db.refresh(project)
    except HTTPException:
        db.rollback()
        _remove_failed_project_workspace(workspace)
        raise
    except SQLAlchemyError:
        db.rollback()
        _remove_failed_project_workspace(workspace)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Project could not be created from the uploaded files.",
        ) from None
    return project


@router.get("", response_model=list[ProjectResponse])
def list_projects(
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[Project]:
    return list(
        db.scalars(
            select(Project)
            .where(Project.user_id == user.id)
            .order_by(Project.created_at.desc(), Project.id)
        )
    )


@router.get("/{project_id}", response_model=ProjectResponse)
def read_project(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Project:
    return get_owned_project(db, project_id, user.id)


@router.patch("/{project_id}", response_model=ProjectResponse)
def update_project(
    project_id: str,
    payload: ProjectUpdate,
    db: Session = Depends(get_db),
    identity: AuthenticatedIdentity = Depends(require_csrf),
) -> Project:
    project = get_owned_project(db, project_id, identity.user.id)
    updates = payload.model_dump(exclude_unset=True)
    if "name" in updates and updates["name"] is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Project name cannot be null.",
        )
    for field, value in updates.items():
        setattr(project, field, value)
    db.commit()
    db.refresh(project)
    return project


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_project(
    project_id: str,
    db: Session = Depends(get_db),
    identity: AuthenticatedIdentity = Depends(require_csrf),
) -> Response:
    project = get_owned_project(db, project_id, identity.user.id)
    db.delete(project)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get(
    "/{project_id}/history",
    response_model=list[ProjectFileVersionResponse],
)
def list_project_file_versions(
    project_id: str,
    limit: int = Query(default=50, ge=1, le=100),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> list[ProjectFileVersionResponse]:
    project = get_owned_project(db, project_id, user.id)
    versions = db.scalars(
        select(ProjectFileVersion)
        .where(
            ProjectFileVersion.project_id == project.id,
            ProjectFileVersion.user_id == user.id,
        )
        .order_by(ProjectFileVersion.created_at.desc(), ProjectFileVersion.id.desc())
        .limit(limit)
    ).all()
    return [
        ProjectFileVersionResponse(
            id=version.id,
            task_id=version.task_id,
            change_id=version.change_id,
            file_path=version.file_path,
            created_at=version.created_at,
        )
        for version in versions
    ]


@router.get(
    "/{project_id}/history/{version_id}",
    response_model=ProjectFileVersionResponse,
)
def read_project_file_version(
    project_id: str,
    version_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ProjectFileVersionResponse:
    project = get_owned_project(db, project_id, user.id)
    version = db.scalar(
        select(ProjectFileVersion).where(
            ProjectFileVersion.id == version_id,
            ProjectFileVersion.project_id == project.id,
            ProjectFileVersion.user_id == user.id,
        )
    )
    if version is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File version not found.")
    return ProjectFileVersionResponse(
        id=version.id,
        task_id=version.task_id,
        change_id=version.change_id,
        file_path=version.file_path,
        content=version.content,
        created_at=version.created_at,
    )


@router.get("/{project_id}/workspace", response_model=ProjectWorkspaceResponse)
def read_project_workspace(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ProjectWorkspaceResponse:
    project = get_owned_project(db, project_id, user.id)
    settings = get_settings()
    files, truncated = _project_workspace(project, user.id).list_files()
    return ProjectWorkspaceResponse(
        file_count=len(files),
        sample_files=files[:20],
        truncated=truncated,
        max_archive_bytes=settings.agent_max_archive_bytes,
        max_file_bytes=settings.agent_max_file_bytes,
    )


@router.put("/{project_id}/workspace/files")
async def add_project_workspace_files(
    project_id: str,
    request: Request,
    db: Session = Depends(get_db),
    identity: AuthenticatedIdentity = Depends(require_csrf),
) -> dict[str, int]:
    project = get_owned_project(db, project_id, identity.user.id)
    settings = get_settings()
    body = await _read_json_upload(request, settings.agent_max_archive_bytes)
    payload = _parse_upload_payload(body, create_project=False)
    if not isinstance(payload, ProjectFilesUpload):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid file upload.")
    return _import_project_files(
        _project_workspace(project, identity.user.id),
        _uploaded_files(payload),
        max_total_bytes=settings.agent_max_archive_bytes,
    )


@router.get(
    "/{project_id}/workspace/file",
    response_model=ProjectWorkspaceFileResponse,
)
def read_project_workspace_file(
    project_id: str,
    file_path: str = Query(alias="path", min_length=1, max_length=1024),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ProjectWorkspaceFileResponse:
    project = get_owned_project(db, project_id, user.id)
    workspace = _project_workspace(project, user.id)
    path, content = _read_workspace_file(workspace, file_path)
    return ProjectWorkspaceFileResponse(
        path=path.relative_to(workspace.path).as_posix(),
        content=content,
    )


@router.get("/{project_id}/workspace/file/download")
def download_project_workspace_file(
    project_id: str,
    file_path: str = Query(alias="path", min_length=1, max_length=1024),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Response:
    project = get_owned_project(db, project_id, user.id)
    path, content = _read_workspace_file(_project_workspace(project, user.id), file_path)
    return Response(
        content=content,
        media_type="text/plain; charset=utf-8",
        headers={
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(path.name, safe='')}"
        },
    )


@router.get("/{project_id}/workspace/archive")
def export_project_archive(
    project_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
) -> StreamingResponse:
    project = get_owned_project(db, project_id, user.id)
    settings = get_settings()
    archive_file = _build_project_archive(
        _project_workspace(project, user.id),
        max_archive_bytes=settings.agent_max_archive_bytes,
        max_uncompressed_bytes=settings.agent_max_archive_uncompressed_bytes,
    )
    return StreamingResponse(
        _archive_chunks(archive_file),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="project-{project.id}.zip"'
        },
    )


@router.post(
    "/{project_id}/index",
    response_model=ProjectIndexResponse,
)
def index_project_workspace(
    project_id: str,
    db: Session = Depends(get_db),
    identity: AuthenticatedIdentity = Depends(require_csrf),
    embeddings: EmbeddingProvider = Depends(require_project_embeddings),
) -> ProjectIndexResponse:
    project = get_owned_project(db, project_id, identity.user.id)
    settings = get_settings()
    try:
        result = ProjectRAG(
            db=db,
            workspace=_project_workspace(project, identity.user.id),
            user_id=identity.user.id,
            project_id=project.id,
            settings=settings,
            embeddings=embeddings,
        ).index_workspace()
        db.commit()
        return ProjectIndexResponse(
            files_seen=result.files_seen,
            files_indexed=result.files_indexed,
            files_unchanged=result.files_unchanged,
            files_skipped=result.files_skipped,
            chunks_indexed=result.chunks_indexed,
            chunks_removed=result.chunks_removed,
            embedding_model=result.embedding_model,
            vector_storage=result.vector_storage,
        )
    except EmbeddingError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Project embeddings could not be generated.",
        ) from None
    except (RAGIndexError, WorkspaceError) as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from None


@router.put(
    "/{project_id}/workspace/archive",
    response_model=ProjectWorkspaceImportResponse,
)
async def import_project_archive(
    project_id: str,
    request: Request,
    db: Session = Depends(get_db),
    identity: AuthenticatedIdentity = Depends(require_csrf),
) -> ProjectWorkspaceImportResponse:
    project = get_owned_project(db, project_id, identity.user.id)
    settings = get_settings()
    if request.headers.get("content-type", "").split(";", maxsplit=1)[0].lower() not in ARCHIVE_CONTENT_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Upload a ZIP archive using application/zip.",
        )
    archive_data = await _read_archive_body(request, settings.agent_max_archive_bytes)
    workspace = _project_workspace(project, identity.user.id)
    try:
        result = workspace.import_archive(
            archive_data,
            max_archive_bytes=settings.agent_max_archive_bytes,
            max_uncompressed_bytes=settings.agent_max_archive_uncompressed_bytes,
        )
    except WorkspaceConflict:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This project workspace already contains files.",
        ) from None
    except WorkspaceError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from None
    return ProjectWorkspaceImportResponse(**result)
