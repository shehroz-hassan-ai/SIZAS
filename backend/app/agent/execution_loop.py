import hashlib
import json
import logging
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

import psycopg
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.checkpoint.postgres import PostgresSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.types import Command, interrupt
from psycopg.rows import dict_row
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agent.agent_state import AgentState
from app.agent.planner import AgentDecision, DecisionProvider, PlannerError
from app.agent.rag.embeddings import EmbeddingError, EmbeddingProvider
from app.agent.rag.index import ProjectRAG, ProjectRAGIndexResult, RAGIndexError
from app.agent.redaction import redact_data, redact_text
from app.agent.run_lock import task_execution_lock
from app.agent.tool_registry import (
    AUTOMATIC_SYNTAX_EXTENSIONS,
    ToolContext,
    ToolRegistry,
    ToolResult,
    VERIFICATION_EVIDENCE_TOOLS,
)
from app.agent.workflow import AgentGraphState, build_agent_workflow
from app.agent.workspace import ProjectWorkspace, WorkspaceError
from app.core.config import Settings
from app.models import (
    AgentStep,
    AgentTask,
    CodeChange,
    ExecutionLog,
    Project,
    TaskReport,
    ToolExecution,
    User,
)

logger = logging.getLogger(__name__)


class CheckpointerUnavailableError(RuntimeError):
    pass


def _json_object(value: Any) -> dict[str, object]:
    if isinstance(value, dict):
        redacted = redact_data(value)
        if isinstance(redacted, dict):
            return redacted
    return {}


class AgentExecutionLoop:
    def __init__(
        self,
        *,
        db: Session,
        task: AgentTask,
        project: Project,
        user: User,
        settings: Settings,
        provider: DecisionProvider,
        embeddings: EmbeddingProvider,
        registry: ToolRegistry,
        checkpointer: BaseCheckpointSaver | None = None,
    ) -> None:
        self.db = db
        self.task = task
        self.project = project
        self.user = user
        self.settings = settings
        self.provider = provider
        self.embeddings = embeddings
        self.registry = registry
        self.checkpointer = checkpointer
        self.workspace = ProjectWorkspace(
            settings.agent_workspace_root,
            user.id,
            project.id,
            max_file_bytes=settings.agent_max_file_bytes,
            max_files=settings.agent_max_files,
        )
        task_input = _json_object(task.input_data)
        objective = task_input.get("objective", task.description or "")
        approved_checks = task_input.get("approved_checks", [])
        self.state = AgentState(
            task_id=task.id,
            user_id=user.id,
            project_id=project.id,
            workspace=self.workspace.path,
            objective=str(objective)[: settings.agent_max_input_chars],
            approved_checks=frozenset(
                item for item in approved_checks if isinstance(item, str)
            )
            if isinstance(approved_checks, list)
            else frozenset(),
            max_iterations=settings.agent_max_iterations,
            max_tool_calls=settings.agent_max_tool_calls,
            provider=provider.provider_name,
            plan=task_input.get("plan")
            if isinstance(task_input.get("plan"), dict)
            else None,
        )
        self.rag = ProjectRAG(
            db=db,
            workspace=self.workspace,
            user_id=user.id,
            project_id=project.id,
            settings=settings,
            embeddings=embeddings,
        )
        self._pending_decision: AgentDecision | None = None
        self._history_restored = False
        self._verification_required = False
        self._retrieval_available: bool | None = None
        self._retrieval_error: str | None = None
        self._rag_status: dict[str, object] = {
            "vector_storage": "postgresql-bytea-exact-cosine",
            "embedding_model": embeddings.model_id,
        }

    def _restore_history(self) -> None:
        executions = self.db.scalars(
            select(ToolExecution)
            .join(AgentStep, AgentStep.id == ToolExecution.agent_step_id)
            .where(
                ToolExecution.task_id == self.task.id,
                ToolExecution.user_id == self.user.id,
            )
            .order_by(AgentStep.sequence)
        ).all()
        for execution in executions:
            if execution.status == "running":
                now = datetime.now(timezone.utc)
                execution.status = "failed"
                execution.error_message = "Execution was interrupted before completion."
                execution.output_data = {"error": execution.error_message}
                execution.completed_at = now
                step = self.db.get(AgentStep, execution.agent_step_id)
                if step is not None:
                    step.status = "failed"
                    step.output_data = {
                        "execution_id": execution.id,
                        "success": False,
                        "error": execution.error_message,
                    }
                    step.completed_at = now
                    self.db.add(step)
                self.db.add(execution)
                self.db.commit()
            if execution.status == "succeeded":
                self.state.successful_execution_ids.append(execution.id)
            execution_input = _json_object(execution.input_data)
            action_hash = execution_input.get("action_hash")
            if execution.status == "failed" and isinstance(action_hash, str):
                self.state.failed_action_counts[action_hash] = (
                    self.state.failed_action_counts.get(action_hash, 0) + 1
                )
            self.state.record_observation(
                {
                    "execution_id": execution.id,
                    "tool_name": execution.tool_name,
                    "input": execution_input,
                    "success": execution.status == "succeeded",
                    "output": _json_object(execution.output_data),
                    "error": execution.error_message,
                }
            )

        changes = self.db.scalars(
            select(CodeChange)
            .where(
                CodeChange.task_id == self.task.id,
                CodeChange.user_id == self.user.id,
            )
            .order_by(CodeChange.created_at, CodeChange.id)
        ).all()
        for change in changes:
            self.state.record_observation(
                {
                    "change_id": change.id,
                    "file_path": change.file_path,
                    "status": change.status,
                    "diff": change.diff,
                }
            )

        steps = self.db.scalars(
            select(AgentStep).where(
                AgentStep.task_id == self.task.id,
                AgentStep.user_id == self.user.id,
            )
        ).all()
        self.state.step_sequence = max((step.sequence for step in steps), default=0)
        self.state.iteration = max(
            (
                int(step.input_data.get("iteration", 0))
                for step in steps
                if isinstance(step.input_data, dict)
                and isinstance(step.input_data.get("iteration", 0), int)
            ),
            default=0,
        )
        self.state.tool_calls = sum(
            1
            for execution in executions
            if not _json_object(execution.input_data).get("automatic")
        )
        latest_retrieval = max(
            (step for step in steps if step.step_type == "retrieval"),
            key=lambda step: step.sequence,
            default=None,
        )
        if latest_retrieval is not None and isinstance(latest_retrieval.output_data, dict):
            output = _json_object(latest_retrieval.output_data)
            contexts = output.get("contexts")
            if isinstance(contexts, list):
                self.state.retrieved_context = [
                    item for item in contexts if isinstance(item, dict)
                ]
            available = output.get("available")
            if isinstance(available, bool):
                self._retrieval_available = available
            error = output.get("error")
            if isinstance(error, str):
                self._retrieval_error = error
        self._history_restored = True

    def run(self, *, resume_action: str | None = None) -> AgentTask:
        with task_execution_lock(self.db, self.task.id):
            if not self._history_restored:
                self._restore_history()
            try:
                self.workspace.ensure()
            except WorkspaceError as exc:
                return self._finish("failed", str(exc), verified=False)

            self.task.status = "running"
            self.db.add(self.task)
            self.db.commit()
            self._log(
                "info",
                "Agent execution resumed."
                if resume_action
                else "Agent execution started.",
            )

            initial_state = self._workflow_state()
            checkpoint_context = self._checkpointer_context()
            with checkpoint_context as checkpointer:
                graph = build_agent_workflow(self, checkpointer=checkpointer)
                config = {
                    "configurable": {
                        "thread_id": self.task.id,
                        "checkpoint_ns": (
                            f"{self.user.id}:{self.project.id}:sizas-agent-v1"
                        ),
                    },
                    "recursion_limit": self.state.max_iterations * 8 + 10,
                }
                graph_result = graph.invoke(
                    Command(resume=resume_action)
                    if resume_action is not None
                    else initial_state,
                    config,
                )
                if isinstance(graph_result, dict) and graph_result.get("__interrupt__"):
                    self.task.status = "awaiting_approval"
                    self.db.add(self.task)
                    self.db.commit()
                    self._log(
                        "warning",
                        "Agent execution paused for file-change approval.",
                    )
                if self.task.status in {"completed", "failed"}:
                    checkpointer.delete_thread(self.task.id)
            return self.task

    @contextmanager
    def _checkpointer_context(self) -> Iterator[BaseCheckpointSaver]:
        if self.checkpointer is not None:
            yield self.checkpointer
            return
        serde = JsonPlusSerializer(allowed_msgpack_modules=[])
        bind = self.db.get_bind()
        if bind.dialect.name != "postgresql":
            yield InMemorySaver(serde=serde)
            return

        engine = getattr(bind, "engine", bind)
        url = engine.url.set(drivername="postgresql").render_as_string(
            hide_password=False
        )
        connection: psycopg.Connection[dict[str, object]] | None = None
        try:
            connection = psycopg.connect(
                url,
                autocommit=True,
                prepare_threshold=0,
                row_factory=dict_row,
            )
            saver = PostgresSaver(connection, serde=serde)
            saver.setup()
        except psycopg.Error as exc:
            logger.error(
                "LangGraph PostgreSQL checkpointer operation failed.",
                extra={
                    "task_id": self.task.id,
                    "error_type": type(exc).__name__,
                },
            )
            if connection is not None:
                connection.close()
            raise CheckpointerUnavailableError(
                "The PostgreSQL agent checkpointer is unavailable."
            ) from None
        try:
            yield saver
        finally:
            connection.close()

    def _workflow_state(self) -> AgentGraphState:
        return {
            "task_id": self.task.id,
            "user_id": self.user.id,
            "project_id": self.project.id,
            "objective": self.state.objective,
            "approved_checks": sorted(self.state.approved_checks),
            "plan": self.state.plan,
            "iteration": self.state.iteration,
            "tool_calls": self.state.tool_calls,
            "history": list(self.state.history),
            "successful_execution_ids": list(self.state.successful_execution_ids),
            "failed_action_counts": dict(self.state.failed_action_counts),
            "verification": self.state.verification,
            "retrieved_context": list(self.state.retrieved_context),
            "retrieval_available": self._retrieval_available,
            "retrieval_error": self._retrieval_error,
            "current_decision": None,
            "current_result": None,
            "final_status": None,
            "final_summary": None,
            "verified": False,
            "route": "replan",
        }

    def _sync_state(self, graph_state: AgentGraphState) -> None:
        plan = graph_state.get("plan")
        if isinstance(plan, dict):
            self.state.plan = plan
        self.state.iteration = int(graph_state.get("iteration", self.state.iteration))
        self.state.tool_calls = int(graph_state.get("tool_calls", self.state.tool_calls))
        history = graph_state.get("history")
        if isinstance(history, list):
            self.state.history = [
                item for item in history if isinstance(item, dict)
            ][-20:]
        successful = graph_state.get("successful_execution_ids")
        if isinstance(successful, list):
            self.state.successful_execution_ids = [
                item for item in successful if isinstance(item, str)
            ]
        failures = graph_state.get("failed_action_counts")
        if isinstance(failures, dict):
            self.state.failed_action_counts = {
                key: value
                for key, value in failures.items()
                if isinstance(key, str) and isinstance(value, int)
            }
        verification = graph_state.get("verification")
        if isinstance(verification, dict):
            self.state.verification = verification
        contexts = graph_state.get("retrieved_context")
        if isinstance(contexts, list):
            self.state.retrieved_context = [
                item for item in contexts if isinstance(item, dict)
            ]
        available = graph_state.get("retrieval_available")
        if isinstance(available, bool) or available is None:
            self._retrieval_available = available
        retrieval_error = graph_state.get("retrieval_error")
        self._retrieval_error = (
            retrieval_error if isinstance(retrieval_error, str) else None
        )

    def observe_project(self, graph_state: AgentGraphState) -> AgentGraphState:
        self._sync_state(graph_state)
        if self.state.iteration >= self.state.max_iterations:
            return {
                "final_status": "failed",
                "final_summary": "The reasoning iteration limit was reached before verification.",
                "verified": False,
            }
        if self.state.tool_calls >= self.state.max_tool_calls:
            evidence_ids = self._verification_evidence_ids()
            if not evidence_ids:
                return {
                    "final_status": "failed",
                    "final_summary": "The tool-call limit was reached before verification.",
                    "verified": False,
                }
            self._verification_required = True
            self.state.verification_evidence_ids = evidence_ids
            return {"final_status": None}
        try:
            files, truncated = self.workspace.list_files()
            self._record_step(
                "observation",
                {"workspace_scope": "selected-user-project"},
                {
                    "file_count": len(files),
                    "sample_files": files[:20],
                    "truncated": truncated,
                },
            )
        except WorkspaceError as exc:
            return {
                "final_status": "failed",
                "final_summary": str(exc),
                "verified": False,
            }
        return {"final_status": None}

    def _verification_evidence_ids(self) -> list[str]:
        return list(
            self.db.scalars(
                select(ToolExecution.id)
                .where(
                    ToolExecution.task_id == self.task.id,
                    ToolExecution.user_id == self.user.id,
                    ToolExecution.status == "succeeded",
                    ToolExecution.tool_name.in_(VERIFICATION_EVIDENCE_TOOLS),
                )
                .order_by(ToolExecution.completed_at.desc(), ToolExecution.id.desc())
                .limit(10)
            )
        )

    def retrieve_context(self, graph_state: AgentGraphState) -> AgentGraphState:
        self._sync_state(graph_state)
        if self._verification_required:
            return {
                "retrieved_context": self.state.retrieved_context,
                "retrieval_available": self._retrieval_available,
                "retrieval_error": self._retrieval_error,
            }
        if self._retrieval_available is False:
            return {
                "retrieved_context": [],
                "retrieval_available": False,
                "retrieval_error": self._retrieval_error,
            }
        try:
            index_result: ProjectRAGIndexResult = self.rag.index_workspace()
            contexts = self.rag.retrieve(self._retrieval_query())
            per_context_limit = max(
                1,
                min(
                    2048,
                    self.settings.agent_max_output_chars // max(1, len(contexts)),
                ),
            )
            safe_contexts = []
            for context in contexts:
                data = context.as_prompt_data()
                data["content"] = context.content[:per_context_limit]
                safe_contexts.append(data)
            self._retrieval_available = True
            self._retrieval_error = None
            self._rag_status = {
                "available": True,
                "embedding_model": index_result.embedding_model,
                "vector_storage": index_result.vector_storage,
                "files_indexed": index_result.files_indexed,
                "files_unchanged": index_result.files_unchanged,
                "chunks_indexed": index_result.chunks_indexed,
                "chunks_removed": index_result.chunks_removed,
                "files_skipped": index_result.files_skipped,
            }
            self.state.retrieved_context = safe_contexts
            self._record_step(
                "retrieval",
                {"query": self._retrieval_query()},
                {
                    **self._rag_status,
                    "available": True,
                    "contexts": safe_contexts,
                },
            )
            return {
                "retrieved_context": safe_contexts,
                "retrieval_available": True,
                "retrieval_error": None,
            }
        except (EmbeddingError, RAGIndexError, WorkspaceError) as exc:
            self._retrieval_available = False
            self._retrieval_error = redact_text(str(exc))[:500]
            self._rag_status = {
                "available": False,
                "embedding_model": self.embeddings.model_id,
                "vector_storage": "postgresql-bytea-exact-cosine",
                "error": self._retrieval_error,
            }
            self.state.retrieved_context = []
            logger.warning(
                "Project retrieval is unavailable for this task.",
                extra={"task_id": self.task.id, "error_type": type(exc).__name__},
            )
            self._record_step(
                "retrieval",
                {"query": self._retrieval_query()},
                {
                    "available": False,
                    "error": self._retrieval_error,
                    "embedding_model": self.embeddings.model_id,
                    "vector_storage": "postgresql-bytea-exact-cosine",
                },
                status="failed",
            )
            return {
                "retrieved_context": [],
                "retrieval_available": False,
                "retrieval_error": self._retrieval_error,
            }

    def select_tool(self, graph_state: AgentGraphState) -> AgentGraphState:
        self._sync_state(graph_state)
        self.state.iteration += 1
        planning_only = self.state.plan is None
        declarations = self.registry.declarations(planning_only=planning_only)
        if not planning_only:
            declarations = [
                declaration
                for declaration in declarations
                if declaration.name != "plan_task"
            ]
        if self._verification_required:
            declarations = [
                declaration
                for declaration in declarations
                if declaration.name == "verify_objective"
            ]
            if not declarations:
                return {
                    "iteration": self.state.iteration,
                    "current_decision": None,
                    "final_status": "failed",
                    "final_summary": "The verification tool is unavailable.",
                    "verified": False,
                }
        try:
            decision = self.provider.decide(
                self.state,
                declarations,
            )
        except PlannerError as exc:
            self._record_reasoning_error(str(exc))
            return {
                "iteration": self.state.iteration,
                "current_decision": None,
                "final_status": "failed",
                "final_summary": str(exc),
                "verified": False,
            }
        except Exception:
            logger.exception(
                "Unexpected agent planner failure.",
                extra={"task_id": self.task.id},
            )
            self._record_reasoning_error("Agent planning failed unexpectedly.")
            return {
                "iteration": self.state.iteration,
                "current_decision": None,
                "final_status": "failed",
                "final_summary": "Agent planning failed unexpectedly.",
                "verified": False,
            }

        if decision.tool_name is None:
            self._record_final_text(decision)
            return {
                "iteration": self.state.iteration,
                "current_decision": None,
                "final_status": "failed",
                "final_summary": "The agent returned text without verified evidence.",
                "verified": False,
            }

        if self._verification_required and decision.tool_name != "verify_objective":
            self._record_reasoning_error(
                "The tool-call budget is exhausted; only objective verification is allowed."
            )
            return {
                "iteration": self.state.iteration,
                "current_decision": None,
                "final_status": "failed",
                "final_summary": "The agent could not verify the objective within the tool-call budget.",
                "verified": False,
            }

        self._pending_decision = decision
        safe_arguments = self._persisted_input(
            decision.tool_name,
            decision.arguments or {},
        )
        safe_decision: dict[str, object] = {
            "tool_name": decision.tool_name,
            "arguments": safe_arguments,
        }
        self._record_step(
            "tool_selection",
            {"iteration": self.state.iteration},
            safe_decision,
        )
        return {
            "iteration": self.state.iteration,
            "current_decision": safe_decision,
            "final_status": None,
            "final_summary": None,
        }

    def execute_tool(self, graph_state: AgentGraphState) -> AgentGraphState:
        self._sync_state(graph_state)
        decision_data = graph_state.get("current_decision")
        if not isinstance(decision_data, dict):
            return {
                "current_result": {
                    "success": False,
                    "error": "Tool selection was not available.",
                },
                "route": "replan",
            }

        tool_name = decision_data.get("tool_name")
        if not isinstance(tool_name, str):
            return {
                "current_result": {
                    "success": False,
                    "error": "Selected tool name is invalid.",
                },
                "route": "replan",
            }

        interrupted_selection = self._pending_decision is None
        if interrupted_selection:
            arguments = _json_object(decision_data.get("arguments"))
            decision = AgentDecision(tool_name=tool_name, arguments=arguments)
            error = "Tool selection was interrupted; the action will be reconsidered safely."
        else:
            decision = self._pending_decision
            arguments = decision.arguments or {}
            error = None

        planning_only = self.state.plan is None
        if planning_only and tool_name != "plan_task":
            error = "A plan is required before project tools can run."
        elif not planning_only and tool_name == "plan_task":
            error = "A task plan has already been recorded."

        try:
            result = self._execute(decision, error=error)
        finally:
            self._pending_decision = None
        result_data = {
            "success": result.success,
            "tool_name": tool_name,
            "output": result.output,
            "error": result.error,
        }
        return {
            "plan": self.state.plan,
            "tool_calls": self.state.tool_calls,
            "history": list(self.state.history),
            "successful_execution_ids": list(self.state.successful_execution_ids),
            "failed_action_counts": dict(self.state.failed_action_counts),
            "verification": self.state.verification,
            "current_result": result_data,
            "route": "failed"
            if result.output.get("stopped") is True
            else "replan",
        }

    def evaluate_result(self, graph_state: AgentGraphState) -> AgentGraphState:
        self._sync_state(graph_state)
        result = graph_state.get("current_result")
        result = result if isinstance(result, dict) else {}
        output = result.get("output")
        output = output if isinstance(output, dict) else {}
        if output.get("requires_approval") is True:
            return {
                "route": "approval",
            }
        if output.get("verified") is True:
            return {
                "route": "complete",
                "final_status": "completed",
                "final_summary": str(output.get("summary", "Objective verified.")),
                "verified": True,
            }
        if self._verification_required:
            return {
                "route": "failed",
                "final_status": "failed",
                "final_summary": (
                    "The tool-call budget was exhausted and objective verification did not pass."
                ),
                "verified": False,
            }
        if output.get("stopped") is True or graph_state.get("route") == "failed":
            return {
                "route": "failed",
                "final_status": "failed",
                "final_summary": (
                    "The same unsuccessful action was attempted repeatedly; "
                    "execution stopped safely."
                ),
                "verified": False,
            }
        return {"route": "replan"}

    def await_approval(self, graph_state: AgentGraphState) -> AgentGraphState:
        self._sync_state(graph_state)
        result = graph_state.get("current_result")
        result = result if isinstance(result, dict) else {}
        output = result.get("output")
        output = output if isinstance(output, dict) else {}
        change_id = output.get("change_id")
        if not isinstance(change_id, str):
            raise RuntimeError("The approval pause has no associated code change.")

        decision = interrupt(
            {
                "task_id": self.task.id,
                "change_id": change_id,
                "file_path": output.get("path"),
            }
        )
        if not isinstance(decision, str) or decision not in {"approved", "rejected"}:
            raise RuntimeError("The code-change approval decision is invalid.")

        change = self.db.scalar(
            select(CodeChange).where(
                CodeChange.id == change_id,
                CodeChange.task_id == self.task.id,
                CodeChange.user_id == self.user.id,
            )
        )
        expected_status = "applied" if decision == "approved" else "rejected"
        if change is None or change.status != expected_status:
            raise RuntimeError("The code-change status does not match the decision.")

        self.state.record_observation(
            {
                "change_id": change.id,
                "file_path": change.file_path,
                "status": change.status,
                "approval_decision": decision,
                "diff": change.diff,
            }
        )
        extension = Path(change.file_path).suffix.lower()
        if decision == "approved" and extension in AUTOMATIC_SYNTAX_EXTENSIONS:
            self._execute(
                AgentDecision(
                    tool_name=(
                        "analyze_python_file"
                        if extension in {".py", ".pyi"}
                        else "validate_source_syntax"
                    ),
                    arguments={"path": change.file_path},
                ),
                automatic=True,
            )
        if decision == "approved":
            self.state.iteration = 0
        self.task.status = "running"
        self.db.add(self.task)
        self.db.commit()
        self._log(
            "info",
            f"Agent resumed after the change was {decision}.",
        )
        return {
            "iteration": self.state.iteration,
            "history": list(self.state.history),
            "route": "replan",
        }

    def replan(self, graph_state: AgentGraphState) -> AgentGraphState:
        self._sync_state(graph_state)
        result = graph_state.get("current_result")
        current_result = result if isinstance(result, dict) else {}
        output = current_result.get("output")
        self._record_step(
            "replan",
            {
                "iteration": self.state.iteration,
                "after_tool": current_result.get("tool_name", "unknown"),
            },
            {
                "success": current_result.get("success") is True,
                "observed_result": _json_object(output),
                "next": "observe project and ask Gemini for a new decision",
            },
        )
        return {
            "current_decision": None,
            "current_result": None,
            "route": "replan",
        }

    def complete(self, graph_state: AgentGraphState) -> AgentGraphState:
        self._sync_state(graph_state)
        status = graph_state.get("final_status")
        if status == "awaiting_approval":
            self.task.status = "awaiting_approval"
            self.db.add(self.task)
            self.db.commit()
            self._log("warning", "Agent execution paused for file-change approval.")
        elif status in {"completed", "failed"}:
            summary = graph_state.get("final_summary")
            verified = graph_state.get("verified") is True
            self._finish(
                status,
                summary if isinstance(summary, str) else "Agent execution stopped.",
                verified=verified,
            )
        return {}

    def _execute(
        self,
        decision: AgentDecision,
        *,
        error: str | None = None,
        automatic: bool = False,
    ) -> ToolResult:
        name = decision.tool_name or "unknown"
        arguments = decision.arguments or {}
        action_hash = self.state.action_key(name, arguments)
        started = datetime.now(timezone.utc)
        self.state.step_sequence += 1
        step = AgentStep(
            task_id=self.task.id,
            user_id=self.user.id,
            sequence=self.state.step_sequence,
            step_type="tool_call",
            status="running",
            input_data={
                "iteration": self.state.iteration,
                "tool_name": name,
                "arguments": self._persisted_input(name, arguments),
            },
            started_at=started,
        )
        self.db.add(step)
        self.db.flush()
        execution_input = self._persisted_input(name, arguments)
        execution_input["action_hash"] = action_hash
        if automatic:
            execution_input["automatic"] = True
        execution = ToolExecution(
            task_id=self.task.id,
            user_id=self.user.id,
            agent_step_id=step.id,
            tool_name=name[:128],
            status="running",
            input_data=execution_input,
            started_at=started,
        )
        self.db.add(execution)
        self.db.commit()

        if error is not None:
            result = ToolResult(False, {"error": error}, "invalid_sequence")
        else:
            context = ToolContext(
                db=self.db,
                task=self.task,
                state=self.state,
                workspace=self.workspace,
                settings=self.settings,
                approved_checks=self.state.approved_checks,
            )
            result = self.registry.execute(name, arguments, context)

        ended = datetime.now(timezone.utc)
        execution.status = "succeeded" if result.success else "failed"
        execution.output_data = result.output
        execution.error_message = result.error
        execution.completed_at = ended
        step.status = execution.status
        step.output_data = {
            "execution_id": execution.id,
            "success": result.success,
            "output": result.output,
            "error": result.error,
        }
        step.completed_at = ended
        self.db.add_all([execution, step])
        self.db.commit()
        if not automatic:
            self.state.tool_calls += 1
        if result.success:
            self.state.successful_execution_ids.append(execution.id)
        else:
            count = self.state.record_failure(action_hash)
            logger.warning(
                "Agent tool call failed.",
                extra={
                    "task_id": self.task.id,
                    "tool_name": name,
                    "error_code": result.error,
                    "repeat_count": count,
                },
            )
        self.state.record_observation(
            {
                "execution_id": execution.id,
                "tool_name": name,
                "input": execution_input,
                "success": result.success,
                "output": result.output,
                "error": result.error,
            }
        )
        self._log(
            "info" if result.success else "warning",
            f"Tool {name} {'completed' if result.success else 'failed'} ({execution.id}).",
        )

        if (
            not result.success
            and self.state.failed_action_counts.get(action_hash, 0) >= 2
        ):
            return ToolResult(
                False,
                {
                    "stopped": True,
                    "error": (
                        "The same unsuccessful action was attempted repeatedly; "
                        "execution stopped safely."
                    ),
                },
                "repeated_failure",
            )
        return result

    def _record_step(
        self,
        step_type: str,
        input_data: dict[str, object],
        output_data: dict[str, object],
        *,
        status: str = "succeeded",
    ) -> None:
        now = datetime.now(timezone.utc)
        self.state.step_sequence += 1
        self.db.add(
            AgentStep(
                task_id=self.task.id,
                user_id=self.user.id,
                sequence=self.state.step_sequence,
                step_type=step_type,
                status=status,
                input_data=_json_object(input_data),
                output_data=_json_object(output_data),
                started_at=now,
                completed_at=now,
            )
        )
        self.db.commit()

    def _record_reasoning_error(self, message: str) -> None:
        self._record_step(
            "tool_selection",
            {"iteration": self.state.iteration},
            {"error": redact_text(message)},
            status="failed",
        )

    def _record_final_text(self, decision: AgentDecision) -> None:
        self._record_step(
            "tool_selection",
            {"iteration": self.state.iteration},
            {
                "error": "The agent returned text instead of a native tool call.",
                "text": redact_text(decision.final_text or "")[
                    : self.settings.agent_max_output_chars
                ],
            },
            status="failed",
        )

    def _retrieval_query(self) -> str:
        parts = [self.state.objective]
        if self.state.plan is not None:
            parts.append(json.dumps(self.state.plan, ensure_ascii=True, default=str))
        for observation in self.state.history[-2:]:
            output = observation.get("output")
            if output is not None:
                parts.append(json.dumps(output, ensure_ascii=True, default=str))
        return redact_text("\n".join(parts))[: self.settings.agent_max_input_chars]

    @staticmethod
    def _persisted_input(name: str, arguments: dict[str, object]) -> dict[str, object]:
        if name == "propose_file_change":
            safe_arguments = {
                key: value for key, value in arguments.items() if key != "content"
            }
            content = arguments.get("content")
            if isinstance(content, str):
                safe_arguments["content_sha256"] = hashlib.sha256(
                    content.encode("utf-8")
                ).hexdigest()
            redacted = redact_data(safe_arguments)
        else:
            redacted = redact_data(arguments)
        return redacted if isinstance(redacted, dict) else {}

    def _log(self, level: str, message: str) -> None:
        self.db.add(
            ExecutionLog(
                task_id=self.task.id,
                user_id=self.user.id,
                level=level,
                message=redact_text(message),
            )
        )
        self.db.commit()

    def _finish(self, status: str, summary: str, *, verified: bool) -> AgentTask:
        summary = redact_text(summary)[: self.settings.agent_max_output_chars]
        self.task.status = status
        report_data: dict[str, object] = {
            "provider": self.state.provider,
            "verified": verified,
            "plan": self.state.plan,
            "iterations": self.state.iteration,
            "tool_calls": self.state.tool_calls,
            "evidence_ids": self.state.successful_execution_ids,
            "retrieval": self._rag_status,
            "status": status,
        }
        self.task.result_data = report_data
        report = self.db.scalar(
            select(TaskReport).where(
                TaskReport.task_id == self.task.id,
                TaskReport.user_id == self.user.id,
            )
        )
        if report is None:
            report = TaskReport(
                task_id=self.task.id,
                user_id=self.user.id,
                summary=summary,
                report_data=report_data,
            )
            self.db.add(report)
        else:
            report.summary = summary
            report.report_data = report_data
        self.db.add(self.task)
        self.db.commit()
        self.state.final_report = report_data
        self._log("info" if status == "completed" else "warning", summary)
        return self.task
