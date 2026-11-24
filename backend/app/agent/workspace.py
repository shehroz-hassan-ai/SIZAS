import hashlib
import io
import os
import re
import shutil
import stat
import tempfile
import zipfile
import zlib
from pathlib import Path, PurePosixPath, PureWindowsPath

from app.agent.redaction import redact_text
from app.core.config import Settings

SKIPPED_DIRECTORIES = {
    ".git",
    ".next",
    ".pytest_cache",
    ".sizas-backups",
    ".venv",
    "__pycache__",
    "build",
    "dist",
    "node_modules",
    "venv",
}
TEXT_EXTENSIONS = {
    ".bat",
    ".c",
    ".cfg",
    ".cpp",
    ".css",
    ".go",
    ".gradle",
    ".h",
    ".html",
    ".hpp",
    ".ini",
    ".java",
    ".js",
    ".jsx",
    ".json",
    ".md",
    ".ps1",
    ".py",
    ".pyi",
    ".rs",
    ".sh",
    ".sql",
    ".toml",
    ".ts",
    ".tsx",
    ".txt",
    ".xml",
    ".yaml",
    ".yml",
}
TEXT_FILENAMES = {"dockerfile", "license", "makefile", "readme"}
SECRET_FILENAMES = re.compile(
    r"(?i)(^\.env|\.pem$|\.key$|\.p12$|\.pfx$|credentials|secrets?)"
)
UPLOAD_SENSITIVE_FILENAMES = re.compile(
    r"(?i)(api[_-]?keys?|passwords?|tokens?|credentials|secrets?|"
    r"^\.env|\.pem$|\.key$|\.p12$|\.pfx$)"
)
UPLOAD_PATH_COMPONENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\Z")


class WorkspaceError(ValueError):
    pass


class WorkspaceConflict(RuntimeError):
    pass


class WorkspaceLimitError(WorkspaceError):
    pass


class ProjectWorkspace:
    def __init__(
        self,
        configured_root: Path,
        user_id: str,
        project_id: str,
        *,
        max_file_bytes: int,
        max_files: int,
    ) -> None:
        backend_root = Path(__file__).resolve().parents[2]
        root = configured_root if configured_root.is_absolute() else backend_root / configured_root
        self.root = root.resolve()
        self.user_id = self._validate_segment(user_id)
        self.project_id = self._validate_segment(project_id)
        self.path = self.root / self.user_id / self.project_id
        self.max_file_bytes = max_file_bytes
        self.max_files = max_files

    @staticmethod
    def _validate_segment(value: str) -> str:
        if not value or value in {".", ".."} or any(char in value for char in "\\/:"):
            raise WorkspaceError("Invalid workspace identity.")
        return value

    def ensure(self) -> Path:
        self.root.mkdir(parents=True, exist_ok=True)
        if self.root.is_symlink() or not self.root.is_dir():
            raise WorkspaceError("Workspace root is not a safe directory.")
        tenant = self.root / self.user_id
        project = tenant / self.project_id
        for directory in (tenant, project):
            if directory.is_symlink():
                raise WorkspaceError("Workspace contains a symbolic link.")
            directory.mkdir(exist_ok=True)
            if not directory.is_dir():
                raise WorkspaceError("Workspace path is not a directory.")
            if os.name != "nt":
                os.chmod(directory, 0o700)
        resolved = project.resolve(strict=True)
        if not resolved.is_relative_to(self.root):
            raise WorkspaceError("Workspace is outside the configured root.")
        self.path = resolved
        if os.name != "nt":
            os.chmod(self.path, 0o700)
        return self.path

    def _relative_parts(self, relative_path: str) -> tuple[str, ...]:
        if not isinstance(relative_path, str) or not relative_path or len(relative_path) > 1024:
            raise WorkspaceError("A valid relative file path is required.")
        windows_path = PureWindowsPath(relative_path)
        normalized = relative_path.replace("\\", "/")
        path = PurePosixPath(normalized)
        if (
            windows_path.is_absolute()
            or windows_path.drive
            or normalized.startswith("/")
            or any(part in {"", ".", ".."} for part in path.parts)
            or any(":" in part or part.endswith((" ", ".")) for part in path.parts)
        ):
            raise WorkspaceError("Path must remain inside the project workspace.")
        if any(part in SKIPPED_DIRECTORIES for part in path.parts):
            raise WorkspaceError("This workspace path is not accessible.")
        if any(SECRET_FILENAMES.search(part) for part in path.parts):
            raise WorkspaceError("Sensitive files cannot be accessed by agent tools.")
        return path.parts

    def safe_path(self, relative_path: str) -> Path:
        self.ensure()
        candidate = self.path.joinpath(*self._relative_parts(relative_path))
        resolved = candidate.resolve(strict=False)
        if not resolved.is_relative_to(self.path):
            raise WorkspaceError("Path must remain inside the project workspace.")
        current = candidate
        while current != self.path:
            if current.is_symlink():
                raise WorkspaceError("Symbolic links are not accessible by agent tools.")
            current = current.parent
        return candidate

    @staticmethod
    def _is_text_file(path: Path) -> bool:
        return path.suffix.lower() in TEXT_EXTENSIONS or path.name.lower() in TEXT_FILENAMES

    def list_files(self) -> tuple[list[str], bool]:
        root = self.ensure()
        results: list[str] = []
        truncated = False
        for current, directories, filenames in os.walk(root, topdown=True, followlinks=False):
            current_path = Path(current)
            directories[:] = sorted(
                name
                for name in directories
                if name not in SKIPPED_DIRECTORIES
                and not (current_path / name).is_symlink()
            )
            for filename in sorted(filenames):
                path = current_path / filename
                try:
                    relative = path.relative_to(root).as_posix()
                    self._relative_parts(relative)
                except WorkspaceError:
                    continue
                if path.is_symlink():
                    continue
                results.append(relative)
                if len(results) >= self.max_files:
                    truncated = True
                    return results, truncated
        return results, truncated

    def read_text(self, relative_path: str) -> str:
        path = self.safe_path(relative_path)
        if not self._is_text_file(path):
            raise WorkspaceError("This file type is not supported for text inspection.")
        if path.is_symlink() or not path.is_file():
            raise WorkspaceError("File does not exist or is not a regular file.")
        with path.open("rb") as source:
            contents = source.read(self.max_file_bytes + 1)
        if len(contents) > self.max_file_bytes:
            raise WorkspaceError("File exceeds the configured inspection size limit.")
        try:
            return redact_text(contents.decode("utf-8"))
        except UnicodeDecodeError as exc:
            raise WorkspaceError("File is not valid UTF-8 text.") from exc

    def inspect_config(self) -> dict[str, object]:
        names = {
            "package.json",
            "pyproject.toml",
            "pytest.ini",
            "requirements.txt",
            "requirements-dev.txt",
            "setup.cfg",
            "setup.py",
            "tsconfig.json",
        }
        files: dict[str, str] = {}
        errors: dict[str, str] = {}
        for relative in sorted(names):
            try:
                path = self.safe_path(relative)
                if path.is_file():
                    files[relative] = self.read_text(relative)
            except WorkspaceError as exc:
                if (self.path / relative).exists():
                    errors[relative] = str(exc)
        return {"files": files, "errors": errors}

    def import_archive(
        self,
        archive_data: bytes,
        *,
        max_archive_bytes: int,
        max_uncompressed_bytes: int,
    ) -> dict[str, int]:
        if not archive_data or len(archive_data) > max_archive_bytes:
            raise WorkspaceError("Project archive is empty or exceeds the upload limit.")
        root = self.ensure()
        if any(root.iterdir()):
            raise WorkspaceConflict("Project workspace already contains files.")

        try:
            archive = zipfile.ZipFile(io.BytesIO(archive_data))
        except zipfile.BadZipFile as exc:
            raise WorkspaceError("Upload a valid ZIP project archive.") from exc

        with archive:
            entries = archive.infolist()
            if len(entries) > self.max_files * 2:
                raise WorkspaceError("Project archive contains too many entries.")
            if sum(entry.file_size for entry in entries) > max_uncompressed_bytes:
                raise WorkspaceError("Project archive exceeds the expanded size limit.")

            accepted: list[tuple[zipfile.ZipInfo, str]] = []
            seen_paths: set[str] = set()
            skipped = 0
            for entry in entries:
                if entry.flag_bits & 0x1:
                    raise WorkspaceError("Encrypted project archives are not supported.")
                mode = (entry.external_attr >> 16) & 0xFFFF
                if stat.S_ISLNK(mode):
                    raise WorkspaceError("Symbolic links are not allowed in project archives.")
                if entry.is_dir():
                    continue
                raw_path = entry.filename
                normalized = raw_path.replace("\\", "/")
                parsed_path = PurePosixPath(normalized)
                windows_path = PureWindowsPath(raw_path)
                if (
                    not raw_path
                    or "\x00" in raw_path
                    or parsed_path.is_absolute()
                    or windows_path.is_absolute()
                    or windows_path.drive
                    or normalized.startswith("/")
                    or any(part in {"", ".", ".."} for part in parsed_path.parts)
                ):
                    raise WorkspaceError("Project archive contains an unsafe file path.")
                if any(
                    part.casefold() in {name.casefold() for name in SKIPPED_DIRECTORIES}
                    or SECRET_FILENAMES.search(part)
                    for part in parsed_path.parts
                ):
                    skipped += 1
                    continue
                try:
                    relative = "/".join(self._relative_parts(normalized))
                except WorkspaceError:
                    skipped += 1
                    continue
                if not self._is_text_file(Path(relative)):
                    skipped += 1
                    continue
                if entry.file_size > self.max_file_bytes:
                    skipped += 1
                    continue
                key = relative.casefold()
                if key in seen_paths:
                    raise WorkspaceError("Project archive contains duplicate file paths.")
                seen_paths.add(key)
                accepted.append((entry, relative))
                if len(accepted) > self.max_files:
                    raise WorkspaceError("Project archive contains too many project files.")
            if not accepted:
                raise WorkspaceError("Project archive contains no supported text files.")

            try:
                staging = Path(
                    tempfile.mkdtemp(prefix=".sizas-import-", dir=root.parent)
                )
            except OSError as exc:
                raise WorkspaceError("Temporary project workspace could not be created.") from exc
            if os.name != "nt":
                os.chmod(staging, 0o700)

            imported_bytes = 0
            try:
                for entry, relative in accepted:
                    target = staging.joinpath(*PurePosixPath(relative).parts)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    resolved = target.resolve(strict=False)
                    if not resolved.is_relative_to(staging):
                        raise WorkspaceError("Project archive contains an unsafe file path.")
                    contents = archive.read(entry)
                    if len(contents) != entry.file_size:
                        raise WorkspaceError("Project archive contains an incomplete file.")
                    with target.open("xb") as destination:
                        destination.write(contents)
                    imported_bytes += len(contents)

                if any(root.iterdir()):
                    raise WorkspaceConflict("Project workspace changed during archive import.")
                root.rmdir()
                try:
                    os.replace(staging, root)
                except OSError as exc:
                    if not root.exists():
                        root.mkdir()
                        if os.name != "nt":
                            os.chmod(root, 0o700)
                    raise WorkspaceError("Project archive could not be installed safely.") from exc
            except (WorkspaceError, WorkspaceConflict):
                if staging.exists():
                    try:
                        shutil.rmtree(staging)
                    except OSError as exc:
                        raise WorkspaceError(
                            "Temporary project files could not be cleaned up."
                        ) from exc
                raise
            except (
                OSError,
                RuntimeError,
                zipfile.BadZipFile,
                NotImplementedError,
                zlib.error,
            ) as exc:
                if staging.exists():
                    try:
                        shutil.rmtree(staging)
                    except OSError as cleanup_error:
                        raise WorkspaceError(
                            "Temporary project files could not be cleaned up."
                        ) from cleanup_error
                raise WorkspaceError("Project archive could not be processed safely.") from exc
            return {
                "files_imported": len(accepted),
                "files_skipped": skipped,
                "bytes_imported": imported_bytes,
            }

    def read_editable(self, relative_path: str) -> tuple[Path, str | None]:
        path = self.safe_path(relative_path)
        if not self._is_text_file(path):
            raise WorkspaceError("Only supported text files may be proposed for editing.")
        if path.is_symlink():
            raise WorkspaceError("Symbolic links cannot be modified.")
        if not path.exists():
            return path, None
        if not path.is_file():
            raise WorkspaceError("Only regular files may be modified.")
        if path.stat().st_size > self.max_file_bytes:
            raise WorkspaceError("File exceeds the configured change size limit.")
        with path.open("rb") as source:
            raw = source.read(self.max_file_bytes + 1)
        if len(raw) > self.max_file_bytes:
            raise WorkspaceError("File exceeds the configured change size limit.")
        try:
            return path, raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise WorkspaceError("Only UTF-8 text files may be modified.") from exc

    def import_text_files(
        self,
        files: list[tuple[str, str]],
        *,
        max_total_bytes: int,
    ) -> dict[str, int]:
        if not files:
            raise WorkspaceError("Add at least one supported text file.")
        if len(files) > self.max_files:
            raise WorkspaceLimitError("Upload contains too many files.")

        validated: list[tuple[str, bytes]] = []
        seen_paths: set[str] = set()
        imported_bytes = 0
        for relative_path, content in files:
            if not isinstance(relative_path, str) or "\\" in relative_path:
                raise WorkspaceError("File names must use safe relative paths.")
            path_parts = relative_path.split("/")
            if any(
                ".." in part or not UPLOAD_PATH_COMPONENT.fullmatch(part)
                for part in path_parts
            ):
                raise WorkspaceError("File name contains unsupported characters or path segments.")
            if any(UPLOAD_SENSITIVE_FILENAMES.search(part) for part in path_parts):
                raise WorkspaceError("Credential and environment files cannot be uploaded.")
            try:
                target = self.safe_path(relative_path)
            except WorkspaceError as exc:
                raise WorkspaceError("File path must remain inside the project workspace.") from exc
            if not self._is_text_file(target):
                raise WorkspaceError("File extension is not allowed for project uploads.")
            key = relative_path.casefold()
            if key in seen_paths:
                raise WorkspaceError("Upload contains duplicate file names.")
            seen_paths.add(key)
            if "\x00" in content:
                raise WorkspaceError("Uploaded files must contain UTF-8 text.")
            encoded = content.encode("utf-8")
            if len(encoded) > self.max_file_bytes:
                raise WorkspaceLimitError("A file exceeds the configured upload size limit.")
            imported_bytes += len(encoded)
            if imported_bytes > max_total_bytes:
                raise WorkspaceLimitError("Upload exceeds the configured total size limit.")
            validated.append((relative_path, encoded))

        root = self.ensure()
        current_files, truncated = self.list_files()
        if truncated or len(current_files) + len(validated) > self.max_files:
            raise WorkspaceLimitError("Project would exceed the configured file count limit.")

        targets = [(self.safe_path(relative), contents) for relative, contents in validated]
        if any(target.exists() or target.is_symlink() for target, _ in targets):
            raise WorkspaceConflict("A file with the same path already exists in this project.")

        written: list[Path] = []
        created_directories: list[Path] = []
        try:
            for target, contents in targets:
                missing: list[Path] = []
                parent = target.parent
                while parent != root and not parent.exists():
                    missing.append(parent)
                    parent = parent.parent
                for directory in reversed(missing):
                    if directory.is_symlink():
                        raise WorkspaceError("Symbolic links are not allowed in project paths.")
                    directory.mkdir(exist_ok=True)
                    created_directories.append(directory)
                if not target.parent.resolve(strict=True).is_relative_to(root):
                    raise WorkspaceError("File path must remain inside the project workspace.")
                descriptor = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
                written.append(target)
                with os.fdopen(descriptor, "wb") as destination:
                    destination.write(contents)
        except FileExistsError as exc:
            self._cleanup_import(written, created_directories)
            raise WorkspaceConflict(
                "A file with the same path already exists in this project."
            ) from exc
        except (OSError, WorkspaceError) as exc:
            self._cleanup_import(written, created_directories)
            if isinstance(exc, WorkspaceError):
                raise
            raise WorkspaceError("Project files could not be installed safely.") from exc
        return {"files_imported": len(validated), "bytes_imported": imported_bytes}

    @staticmethod
    def _cleanup_import(written: list[Path], directories: list[Path]) -> None:
        try:
            for path in reversed(written):
                path.unlink(missing_ok=True)
            for path in reversed(directories):
                path.rmdir()
        except OSError as exc:
            raise WorkspaceError("Partial project upload could not be cleaned up safely.") from exc

    def remove_workspace(self) -> None:
        if self.path.is_symlink():
            raise WorkspaceError("Workspace contains a symbolic link.")
        if not self.path.exists():
            return
        tenant = (self.root / self.user_id).resolve(strict=False)
        resolved = self.path.resolve(strict=True)
        if resolved.parent != tenant or not resolved.is_relative_to(self.root):
            raise WorkspaceError("Workspace is outside the configured root.")
        try:
            shutil.rmtree(resolved)
        except OSError as exc:
            raise WorkspaceError("Workspace files could not be removed safely.") from exc

    def apply_approved_content(
        self,
        relative_path: str,
        content: str,
        expected_sha256: str | None,
        change_id: str,
    ) -> str | None:
        if len(content.encode("utf-8")) > self.max_file_bytes:
            raise WorkspaceError("Proposed file exceeds the configured size limit.")
        path, current = self.read_editable(relative_path)
        current_hash = (
            hashlib.sha256(current.encode("utf-8")).hexdigest() if current is not None else None
        )
        if current_hash != expected_sha256:
            raise WorkspaceConflict("File changed after the proposal; create a new proposal.")
        parent = path.parent
        missing: list[Path] = []
        current_parent = parent
        while current_parent != self.path and not current_parent.exists():
            missing.append(current_parent)
            current_parent = current_parent.parent
        try:
            for directory in reversed(missing):
                if directory.is_symlink():
                    raise WorkspaceError("Symbolic links cannot be created in the workspace.")
                directory.mkdir(exist_ok=True)
        except OSError as exc:
            raise WorkspaceError("Workspace directory could not be created.") from exc
        if not parent.resolve().is_relative_to(self.path):
            raise WorkspaceError("File parent is outside the project workspace.")

        backup_path: str | None = None
        if current is not None:
            backup_dir = self.path / ".sizas-backups"
            if backup_dir.is_symlink():
                raise WorkspaceError("Backup directory is not safe.")
            try:
                backup_dir.mkdir(exist_ok=True)
                backup_file = backup_dir / f"{change_id}.bak"
                backup_file.write_bytes(current.encode("utf-8"))
            except OSError as exc:
                raise WorkspaceError("Original file backup could not be created.") from exc
            backup_path = backup_file.relative_to(self.path).as_posix()

        temp_path: str | None = None
        try:
            descriptor, temp_path = tempfile.mkstemp(prefix=".sizas-", dir=parent)
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as destination:
                destination.write(content)
                destination.flush()
                os.fsync(destination.fileno())
            if current is not None:
                os.chmod(temp_path, stat.S_IMODE(path.stat().st_mode))
            os.replace(temp_path, path)
        except OSError as exc:
            if temp_path and os.path.exists(temp_path):
                os.unlink(temp_path)
            raise WorkspaceError("Approved file change could not be applied.") from exc
        return backup_path
