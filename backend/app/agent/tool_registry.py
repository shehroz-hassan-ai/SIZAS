import ast
import difflib
import hashlib
import json
import logging
import os
import shutil
import subprocess
import sys
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal
from uuid import uuid4

from google.genai import types
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.agent.agent_state import AgentState
from app.agent.redaction import redact_data, redact_text
from app.agent.workspace import ProjectWorkspace, WorkspaceConflict, WorkspaceError
from app.core.config import Settings
from app.models import AgentTask, CodeChange, ToolExecution

logger = logging.getLogger(__name__)

ApprovedCheck = Literal[
    "python_tests",
    "python_compile",
    "frontend_tests",
    "frontend_lint",
    "frontend_typecheck",
    "frontend_build",
]

AUTOMATIC_SYNTAX_EXTENSIONS = frozenset(
    {".py", ".pyi", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".json"}
)
NON_PYTHON_SYNTAX_EXTENSIONS = AUTOMATIC_SYNTAX_EXTENSIONS - {".py", ".pyi"}


class ToolInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ToolOutput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class PlanTaskInput(ToolInput):
    title: str = Field(min_length=1, max_length=200)
    steps: list[str] = Field(min_length=1, max_length=8)


class ListFilesInput(ToolInput):
    limit: int = Field(default=100, ge=1, le=500)


class ReadFileInput(ToolInput):
    path: str = Field(min_length=1, max_length=1024)


class EmptyInput(ToolInput):
    pass


class RunCheckInput(ToolInput):
    check_id: ApprovedCheck


class ProposeChangeInput(ToolInput):
    path: str = Field(min_length=1, max_length=1024)
    content: str = Field(max_length=32000)
    rationale: str = Field(min_length=1, max_length=2000)


class VerifyInput(ToolInput):
    achieved: bool
    summary: str = Field(min_length=1, max_length=2000)
    evidence_ids: list[str] = Field(min_length=1, max_length=10)


class PlanTaskOutput(ToolOutput):
    title: str
    steps: list[str]
    saved: bool


class ListFilesOutput(ToolOutput):
    files: list[str]
    truncated: bool


class ReadFileOutput(ToolOutput):
    path: str
    content: str
    truncated: bool


class ProjectConfigOutput(ToolOutput):
    files: dict[str, str]
    errors: dict[str, str]


class PythonAnalysisOutput(ToolOutput):
    path: str
    syntax_valid: bool
    imports: list[str]
    syntax_error: str | None = None


class SourceSyntaxOutput(ToolOutput):
    path: str
    syntax_valid: bool
    syntax_error: str | None = None


class RunCheckOutput(ToolOutput):
    check_id: str
    passed: bool
    exit_code: int | None
    stdout: str
    stderr: str
    timed_out: bool
    approved: bool


class ProposeChangeOutput(ToolOutput):
    change_id: str
    path: str
    diff: str
    status: str
    requires_approval: bool


class VerifyOutput(ToolOutput):
    verified: bool
    summary: str
    accepted_evidence_ids: list[str]
    rejected_evidence_ids: list[str]
    pending_approval_ids: list[str]
    syntax_validation_failed_paths: list[str]


@dataclass(frozen=True)
class ToolContext:
    db: Session
    task: AgentTask
    state: AgentState
    workspace: ProjectWorkspace
    settings: Settings
    approved_checks: frozenset[str]


@dataclass(frozen=True)
class ToolResult:
    success: bool
    output: dict[str, object]
    error: str | None = None


ToolHandler = Callable[[ToolContext, ToolInput], Mapping[str, object]]


@dataclass(frozen=True)
class ToolDefinition:
    name: str
    description: str
    input_model: type[ToolInput]
    output_model: type[ToolOutput]
    handler: ToolHandler
    success_field: str | None = None

    def declaration(self) -> types.FunctionDeclaration:
        return types.FunctionDeclaration(
            name=self.name,
            description=self.description,
            parameters_json_schema=self.input_model.model_json_schema(),
        )


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, definition: ToolDefinition) -> None:
        if definition.name in self._tools:
            raise ValueError(f"Tool is already registered: {definition.name}")
        self._tools[definition.name] = definition

    def get(self, name: str) -> ToolDefinition | None:
        return self._tools.get(name)

    def declarations(self, *, planning_only: bool = False) -> list[types.FunctionDeclaration]:
        definitions = self._tools.values()
        if planning_only:
            definitions = (tool for tool in definitions if tool.name == "plan_task")
        return [tool.declaration() for tool in definitions]

    def execute(
        self,
        name: str,
        arguments: object,
        context: ToolContext,
    ) -> ToolResult:
        definition = self.get(name)
        if definition is None:
            return ToolResult(False, {"error": "Unknown tool."}, "unknown_tool")
        if not isinstance(arguments, dict):
            return ToolResult(False, {"error": "Tool arguments must be an object."}, "invalid_input")
        try:
            serialized_arguments = json.dumps(arguments, ensure_ascii=True)
        except (TypeError, ValueError):
            return ToolResult(False, {"error": "Tool arguments are not valid JSON."}, "invalid_input")
        if len(serialized_arguments) > context.settings.agent_max_input_chars:
            return ToolResult(False, {"error": "Tool input exceeds the configured limit."}, "input_too_large")
        try:
            parsed = definition.input_model.model_validate(arguments)
        except ValidationError:
            return ToolResult(
                False,
                {"error": "Tool arguments failed input validation."},
                "invalid_input",
            )
        try:
            raw_output = definition.handler(context, parsed)
            output = definition.output_model.model_validate(raw_output).model_dump(mode="json")
            output = redact_data(output)
            if not isinstance(output, dict):
                raise TypeError("Tool output schema must be an object.")
            success = (
                bool(output.get(definition.success_field))
                if definition.success_field
                else True
            )
            return ToolResult(success, output, None if success else "unsuccessful_result")
        except (WorkspaceError, WorkspaceConflict) as exc:
            logger.info(
                "Agent tool rejected an unsafe or stale workspace operation.",
                extra={"task_id": context.task.id, "tool_name": name},
            )
            return ToolResult(False, {"error": str(exc)}, "workspace_rejected")
        except PermissionError:
            logger.warning(
                "Agent tool permission denied.",
                extra={"task_id": context.task.id, "tool_name": name},
            )
            return ToolResult(False, {"error": "Tool permission denied."}, "permission_denied")
        except SQLAlchemyError as exc:
            context.db.rollback()
            logger.error(
                "Agent tool database operation failed.",
                extra={
                    "task_id": context.task.id,
                    "tool_name": name,
                    "error_type": type(exc).__name__,
                },
            )
            raise
        except (OSError, subprocess.SubprocessError) as exc:
            logger.warning(
                "Agent tool operation failed.",
                extra={
                    "task_id": context.task.id,
                    "tool_name": name,
                    "error_type": type(exc).__name__,
                },
            )
            return ToolResult(False, {"error": "Tool operation failed."}, "execution_error")
        except Exception as exc:
            logger.exception(
                "Unexpected agent tool failure.",
                extra={
                    "task_id": context.task.id,
                    "tool_name": name,
                    "error_type": type(exc).__name__,
                },
            )
            return ToolResult(False, {"error": "Unexpected tool failure."}, "internal_error")


def build_tool_registry() -> ToolRegistry:
    registry = ToolRegistry()
    registry.register(
        ToolDefinition(
            "plan_task",
            "Record a concise execution plan before using project tools. Include ordered actions.",
            PlanTaskInput,
            PlanTaskOutput,
            _plan_task,
        )
    )
    registry.register(
        ToolDefinition(
            "list_project_files",
            "List non-sensitive files inside the selected project workspace.",
            ListFilesInput,
            ListFilesOutput,
            _list_project_files,
        )
    )
    registry.register(
        ToolDefinition(
            "read_project_file",
            "Read a supported UTF-8 project text file. Secrets and sensitive files are blocked or redacted.",
            ReadFileInput,
            ReadFileOutput,
            _read_project_file,
        )
    )
    registry.register(
        ToolDefinition(
            "inspect_project_configuration",
            "Inspect recognized Python, Node, and TypeScript project configuration files.",
            EmptyInput,
            ProjectConfigOutput,
            _inspect_project_configuration,
        )
    )
    registry.register(
        ToolDefinition(
            "analyze_python_file",
            "Parse a Python file without executing it and report syntax validity and imports.",
            ReadFileInput,
            PythonAnalysisOutput,
            _analyze_python_file,
        )
    )
    registry.register(
        ToolDefinition(
            "validate_source_syntax",
            "Parse JavaScript, JSX, TypeScript, TSX, or JSON source without executing it.",
            ReadFileInput,
            SourceSyntaxOutput,
            _validate_source_syntax,
            success_field="syntax_valid",
        )
    )
    registry.register(
        ToolDefinition(
            "run_approved_check",
            "Run one fixed test or validation command only when the user explicitly approved it for this task.",
            RunCheckInput,
            RunCheckOutput,
            _run_approved_check,
            success_field="passed",
        )
    )
    registry.register(
        ToolDefinition(
            "propose_file_change",
            "Create an approval-required file-change proposal; this tool never writes to the project workspace.",
            ProposeChangeInput,
            ProposeChangeOutput,
            _propose_file_change,
        )
    )
    registry.register(
        ToolDefinition(
            "verify_objective",
            "Verify the objective against successful tool-execution IDs observed earlier in this task.",
            VerifyInput,
            VerifyOutput,
            _verify_objective,
            success_field="verified",
        )
    )
    return registry


def _plan_task(context: ToolContext, payload: ToolInput) -> Mapping[str, object]:
    assert isinstance(payload, PlanTaskInput)
    if context.state.plan is not None:
        raise WorkspaceError("An execution plan has already been recorded.")
    safe_plan = redact_data({"title": payload.title, "steps": payload.steps})
    if not isinstance(safe_plan, dict):
        raise WorkspaceError("Execution plan could not be sanitized.")
    context.state.plan = safe_plan
    context.task.input_data = {
        **(context.task.input_data or {}),
        "plan": context.state.plan,
    }
    return {**context.state.plan, "saved": True}


def _list_project_files(context: ToolContext, payload: ToolInput) -> Mapping[str, object]:
    assert isinstance(payload, ListFilesInput)
    files, truncated = context.workspace.list_files()
    limit = min(payload.limit, context.settings.agent_max_files)
    return {
        "files": files[:limit],
        "truncated": truncated or len(files) > limit,
    }


def _read_project_file(context: ToolContext, payload: ToolInput) -> Mapping[str, object]:
    assert isinstance(payload, ReadFileInput)
    content = context.workspace.read_text(payload.path)
    limit = context.settings.agent_max_output_chars
    return {
        "path": payload.path,
        "content": content[:limit],
        "truncated": len(content) > limit,
    }


def _inspect_project_configuration(
    context: ToolContext,
    payload: ToolInput,
) -> Mapping[str, object]:
    del payload
    inspected = context.workspace.inspect_config()
    files = inspected["files"]
    if isinstance(files, dict):
        remaining = context.settings.agent_max_output_chars
        bounded: dict[str, str] = {}
        for name, content in files.items():
            if remaining <= 0:
                break
            excerpt = content[:remaining]
            bounded[name] = excerpt
            remaining -= len(excerpt)
        inspected["files"] = bounded
    return inspected


def _analyze_python_file(context: ToolContext, payload: ToolInput) -> Mapping[str, object]:
    assert isinstance(payload, ReadFileInput)
    if Path(payload.path).suffix.lower() not in {".py", ".pyi"}:
        raise WorkspaceError("Python analysis only accepts .py or .pyi files.")
    content = context.workspace.read_text(payload.path)
    try:
        tree = ast.parse(content, filename=payload.path)
    except SyntaxError as exc:
        return {
            "path": payload.path,
            "syntax_valid": False,
            "imports": [],
            "syntax_error": f"Line {exc.lineno or 0}: {exc.msg}",
        }
    imports: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imports.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imports.add(node.module)
    return {
        "path": payload.path,
        "syntax_valid": True,
        "imports": sorted(imports)[:300],
        "syntax_error": None,
    }


def _validate_source_syntax(
    context: ToolContext,
    payload: ToolInput,
) -> Mapping[str, object]:
    assert isinstance(payload, ReadFileInput)
    extension = Path(payload.path).suffix.lower()
    if extension not in NON_PYTHON_SYNTAX_EXTENSIONS:
        raise WorkspaceError("This file type is not supported by source syntax validation.")
    content = context.workspace.read_text(payload.path)

    if extension == ".json":
        try:
            json.loads(content)
        except json.JSONDecodeError as exc:
            return {
                "path": payload.path,
                "syntax_valid": False,
                "syntax_error": f"Line {exc.lineno}: {exc.msg}",
            }
        return {
            "path": payload.path,
            "syntax_valid": True,
            "syntax_error": None,
        }

    node = shutil.which("node")
    if not node:
        return {
            "path": payload.path,
            "syntax_valid": False,
            "syntax_error": "Node.js is unavailable for syntax validation.",
        }

    if extension in {".js", ".mjs", ".cjs"}:
        command = [node, "--check"]
        if extension in {".js", ".mjs"}:
            command.append("--input-type=module")
        try:
            result = subprocess.run(
                command,
                input=content,
                capture_output=True,
                text=True,
                timeout=context.settings.agent_tool_timeout_seconds,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return {
                "path": payload.path,
                "syntax_valid": False,
                "syntax_error": "JavaScript syntax validation timed out.",
            }
        return {
            "path": payload.path,
            "syntax_valid": result.returncode == 0,
            "syntax_error": (
                None
                if result.returncode == 0
                else "JavaScript syntax is invalid."
            ),
        }

    typescript_path = (
        Path(__file__).resolve().parents[3]
        / "frontend"
        / "node_modules"
        / "typescript"
        / "lib"
        / "typescript.js"
    )
    if not typescript_path.is_file():
        return {
            "path": payload.path,
            "syntax_valid": False,
            "syntax_error": "The trusted TypeScript parser is unavailable.",
        }

    parser = (
        "const fs=require('node:fs');"
        "const ts=require(process.argv[1]);"
        "const fileName=process.argv[2];"
        "const ext=fileName.slice(fileName.lastIndexOf('.')).toLowerCase();"
        "const kind=ext==='.tsx'?ts.ScriptKind.TSX:"
        "ext==='.jsx'?ts.ScriptKind.JSX:ts.ScriptKind.TS;"
        "const source=ts.createSourceFile(fileName,fs.readFileSync(0,'utf8'),"
        "ts.ScriptTarget.Latest,true,kind);"
        "if(source.parseDiagnostics.length){"
        "const d=source.parseDiagnostics[0];"
        "const p=source.getLineAndCharacterOfPosition(d.start||0);"
        "process.stdout.write(JSON.stringify({line:p.line+1,"
        "message:ts.flattenDiagnosticMessageText(d.messageText,' ')}));"
        "process.exitCode=1;}"
    )
    try:
        result = subprocess.run(
            [node, "-e", parser, str(typescript_path), payload.path],
            input=content,
            capture_output=True,
            text=True,
            timeout=context.settings.agent_tool_timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {
            "path": payload.path,
            "syntax_valid": False,
            "syntax_error": "TypeScript syntax validation timed out.",
        }

    if result.returncode == 0:
        return {
            "path": payload.path,
            "syntax_valid": True,
            "syntax_error": None,
        }
    try:
        diagnostic = json.loads(result.stdout)
    except json.JSONDecodeError:
        error = "JavaScript or TypeScript syntax is invalid."
    else:
        error = (
            f"Line {diagnostic['line']}: {diagnostic['message']}"
            if isinstance(diagnostic, dict)
            and isinstance(diagnostic.get("line"), int)
            and isinstance(diagnostic.get("message"), str)
            else "JavaScript or TypeScript syntax is invalid."
        )
    return {
        "path": payload.path,
        "syntax_valid": False,
        "syntax_error": error,
    }


def _check_command(
    check_id: str,
    workspace: ProjectWorkspace,
) -> tuple[list[str] | str, Path, bool]:
    frontend = check_id.startswith("frontend_")
    cwd = workspace.safe_path("frontend") if frontend else workspace.path
    if frontend and (not cwd.is_dir() or not (cwd / "package.json").is_file()):
        raise WorkspaceError("This project has no frontend package.json.")
    if not frontend and not cwd.is_dir():
        raise WorkspaceError("Project workspace is unavailable.")

    python_args: dict[str, list[str]] = {
        "python_tests": ["-m", "pytest", "-q"],
        "python_compile": ["-m", "compileall", "-q", "."],
    }
    npm_args: dict[str, list[str]] = {
        "frontend_tests": ["test"],
        "frontend_lint": ["run", "lint"],
        "frontend_typecheck": ["exec", "--no", "--", "tsc", "--noEmit"],
        "frontend_build": ["run", "build"],
    }
    if check_id in python_args:
        return [sys.executable, *python_args[check_id]], cwd, False
    if check_id not in npm_args:
        raise WorkspaceError("Check is not in the approved command allowlist.")

    npm = shutil.which("npm.cmd") or shutil.which("npm")
    if not npm:
        raise WorkspaceError("npm is not installed or available on PATH.")
    if os.name == "nt" and Path(npm).suffix.lower() in {".cmd", ".bat"}:
        command = f'"{npm}" ' + subprocess.list2cmdline(npm_args[check_id])
        return command, cwd, True
    return [npm, *npm_args[check_id]], cwd, False


def _bounded_reader(stream, maximum: int, result: dict[str, object], key: str) -> None:
    chunks: list[bytes] = []
    size = 0
    truncated = False
    while True:
        chunk = stream.read(4096)
        if not chunk:
            break
        remaining = maximum - size
        if remaining > 0:
            keep = chunk[:remaining]
            chunks.append(keep)
            size += len(keep)
            if len(keep) < len(chunk):
                truncated = True
        else:
            truncated = True
    result[key] = b"".join(chunks).decode("utf-8", errors="replace")
    result[f"{key}_truncated"] = truncated


def _run_approved_check(context: ToolContext, payload: ToolInput) -> Mapping[str, object]:
    assert isinstance(payload, RunCheckInput)
    if payload.check_id not in context.approved_checks:
        return {
            "check_id": payload.check_id,
            "passed": False,
            "exit_code": None,
            "stdout": "",
            "stderr": "This check was not explicitly approved for the task.",
            "timed_out": False,
            "approved": False,
        }
    command, cwd, use_shell = _check_command(payload.check_id, context.workspace)
    safe_env_names = (
        "PATH",
        "PATHEXT",
        "SYSTEMROOT",
        "WINDIR",
        "TEMP",
        "TMP",
        "COMSPEC",
    )
    environment = {name: os.environ[name] for name in safe_env_names if name in os.environ}
    process = subprocess.Popen(
        command,
        cwd=cwd,
        env=environment,
        shell=use_shell,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
    )
    output: dict[str, object] = {}
    stdout_thread = threading.Thread(
        target=_bounded_reader,
        args=(
            process.stdout,
            max(0, (context.settings.agent_max_output_chars - 48) // 2),
            output,
            "stdout",
        ),
        daemon=True,
    )
    stderr_thread = threading.Thread(
        target=_bounded_reader,
        args=(
            process.stderr,
            max(0, (context.settings.agent_max_output_chars - 48) // 2),
            output,
            "stderr",
        ),
        daemon=True,
    )
    stdout_thread.start()
    stderr_thread.start()
    timed_out = False
    try:
        exit_code = process.wait(timeout=context.settings.agent_tool_timeout_seconds)
    except subprocess.TimeoutExpired:
        timed_out = True
        process.kill()
        exit_code = process.wait()
    stdout_thread.join(timeout=2)
    stderr_thread.join(timeout=2)
    if stdout_thread.is_alive() or stderr_thread.is_alive():
        raise WorkspaceError("Check output did not close after the process ended.")
    stdout = redact_text(str(output.get("stdout", "")))
    stderr = redact_text(str(output.get("stderr", "")))
    truncated = bool(output.get("stdout_truncated") or output.get("stderr_truncated"))
    if truncated:
        stderr = f"{stderr}\n[Output truncated at the configured limit.]".strip()
    return {
        "check_id": payload.check_id,
        "passed": exit_code == 0 and not timed_out,
        "exit_code": exit_code,
        "stdout": stdout,
        "stderr": stderr,
        "timed_out": timed_out,
        "approved": True,
    }


def _propose_file_change(context: ToolContext, payload: ToolInput) -> Mapping[str, object]:
    assert isinstance(payload, ProposeChangeInput)
    path, original = context.workspace.read_editable(payload.path)
    if len(payload.content.encode("utf-8")) > context.settings.agent_max_file_bytes:
        raise WorkspaceError("Proposed file exceeds the configured size limit.")
    original_hash = (
        hashlib.sha256(original.encode("utf-8")).hexdigest() if original is not None else None
    )
    original_lines = original.splitlines(keepends=True) if original is not None else []
    proposed_lines = payload.content.splitlines(keepends=True)
    diff = "".join(
        difflib.unified_diff(
            original_lines,
            proposed_lines,
            fromfile=payload.path if original is not None else "/dev/null",
            tofile=payload.path,
        )
    )
    if len(diff) > context.settings.agent_max_output_chars:
        raise WorkspaceError("Proposed diff exceeds the configured output limit.")
    change = CodeChange(
        task_id=context.task.id,
        user_id=context.task.user_id,
        file_path=path.relative_to(context.workspace.path).as_posix(),
        diff=diff,
        proposed_content=payload.content,
        expected_sha256=original_hash,
        status="proposed",
    )
    context.db.add(change)
    context.db.flush()
    return {
        "change_id": change.id,
        "path": change.file_path,
        "diff": diff,
        "status": change.status,
        "requires_approval": True,
    }


def _verify_objective(context: ToolContext, payload: ToolInput) -> Mapping[str, object]:
    assert isinstance(payload, VerifyInput)
    unique_ids = list(dict.fromkeys(payload.evidence_ids))
    records = context.db.scalars(
        select(ToolExecution).where(
            ToolExecution.id.in_(unique_ids),
            ToolExecution.task_id == context.task.id,
            ToolExecution.user_id == context.task.user_id,
            ToolExecution.status == "succeeded",
            ToolExecution.tool_name.in_(
                {
                    "analyze_python_file",
                    "validate_source_syntax",
                    "inspect_project_configuration",
                    "read_project_file",
                    "run_approved_check",
                }
            ),
        )
    ).all()
    accepted = {record.id for record in records}
    accepted_ids = [record_id for record_id in unique_ids if record_id in accepted]
    rejected_ids = [record_id for record_id in unique_ids if record_id not in accepted]
    pending_ids = list(
        context.db.scalars(
            select(CodeChange.id).where(
                CodeChange.task_id == context.task.id,
                CodeChange.user_id == context.task.user_id,
                CodeChange.status == "proposed",
            )
        )
    )
    applied_changes = context.db.scalars(
        select(CodeChange)
        .where(
            CodeChange.task_id == context.task.id,
            CodeChange.user_id == context.task.user_id,
            CodeChange.status == "applied",
        )
        .order_by(CodeChange.created_at.desc(), CodeChange.id.desc())
    ).all()
    latest_syntax_changes: dict[str, CodeChange] = {}
    for change in applied_changes:
        if Path(change.file_path).suffix.lower() in AUTOMATIC_SYNTAX_EXTENSIONS:
            latest_syntax_changes.setdefault(change.file_path, change)

    syntax_validation_failed_paths: list[str] = []
    for file_path, change in latest_syntax_changes.items():
        extension = Path(file_path).suffix.lower()
        syntax_tool = (
            "analyze_python_file"
            if extension in {".py", ".pyi"}
            else "validate_source_syntax"
        )
        validations = context.db.scalars(
            select(ToolExecution)
            .where(
                ToolExecution.task_id == context.task.id,
                ToolExecution.user_id == context.task.user_id,
                ToolExecution.tool_name == syntax_tool,
                ToolExecution.started_at >= change.created_at,
            )
            .order_by(ToolExecution.started_at.desc(), ToolExecution.id.desc())
        ).all()
        latest_validation = next(
            (
                execution
                for execution in validations
                if isinstance(execution.input_data, dict)
                and execution.input_data.get("automatic") is True
                and execution.input_data.get("path") == file_path
            ),
            None,
        )
        if (
            latest_validation is None
            or not isinstance(latest_validation.output_data, dict)
            or latest_validation.output_data.get("syntax_valid") is not True
        ):
            syntax_validation_failed_paths.append(file_path)

    verified = (
        payload.achieved
        and bool(accepted_ids)
        and not rejected_ids
        and not pending_ids
        and not syntax_validation_failed_paths
    )
    context.state.verification = {
        "verified": verified,
        "summary": payload.summary,
        "evidence_ids": accepted_ids,
    }
    return {
        "verified": verified,
        "summary": payload.summary,
        "accepted_evidence_ids": accepted_ids,
        "rejected_evidence_ids": rejected_ids,
        "pending_approval_ids": pending_ids,
        "syntax_validation_failed_paths": syntax_validation_failed_paths,
    }
