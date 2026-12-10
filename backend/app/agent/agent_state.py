import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path

from app.agent.redaction import redact_data


@dataclass
class AgentState:
    task_id: str
    user_id: str
    project_id: str
    workspace: Path
    objective: str
    approved_checks: frozenset[str]
    max_iterations: int
    max_tool_calls: int
    provider: str
    plan: dict[str, object] | None = None
    retrieved_context: list[dict[str, object]] = field(default_factory=list)
    iteration: int = 0
    tool_calls: int = 0
    step_sequence: int = 0
    history: list[dict[str, object]] = field(default_factory=list)
    successful_execution_ids: list[str] = field(default_factory=list)
    failed_action_counts: dict[str, int] = field(default_factory=dict)
    verification: dict[str, object] | None = None
    verification_evidence_ids: list[str] = field(default_factory=list)
    final_report: dict[str, object] | None = None

    def action_key(self, name: str, arguments: dict[str, object]) -> str:
        serialized = json.dumps(arguments, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(f"{name}:{serialized}".encode("utf-8")).hexdigest()

    def record_observation(self, observation: dict[str, object]) -> None:
        sanitized = redact_data(observation)
        if isinstance(sanitized, dict):
            self.history.append(sanitized)
        if len(self.history) > 20:
            del self.history[:-20]

    def record_failure(self, action_key: str) -> int:
        count = self.failed_action_counts.get(action_key, 0) + 1
        self.failed_action_counts[action_key] = count
        return count

    def prompt_data(self, maximum_chars: int) -> str:
        value = {
            "task_id": self.task_id,
            "project_id": self.project_id,
            "objective": self.objective,
            "plan": self.plan,
            "approved_checks": sorted(self.approved_checks),
            "iteration": self.iteration,
            "max_iterations": self.max_iterations,
            "tool_calls": self.tool_calls,
            "max_tool_calls": self.max_tool_calls,
            "recent_tool_observations": self.history[-10:],
            "retrieved_context": self.retrieved_context,
            "verification": self.verification,
            "verification_evidence_ids": self.verification_evidence_ids,
        }
        serialized = json.dumps(redact_data(value), ensure_ascii=True, default=str)
        return serialized[:maximum_chars]
