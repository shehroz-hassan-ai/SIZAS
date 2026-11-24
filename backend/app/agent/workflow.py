from typing import Protocol, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph


class AgentGraphState(TypedDict, total=False):
    task_id: str
    user_id: str
    project_id: str
    objective: str
    approved_checks: list[str]
    plan: dict[str, object] | None
    iteration: int
    tool_calls: int
    history: list[dict[str, object]]
    successful_execution_ids: list[str]
    failed_action_counts: dict[str, int]
    verification: dict[str, object] | None
    retrieved_context: list[dict[str, object]]
    retrieval_available: bool | None
    retrieval_error: str | None
    current_decision: dict[str, object] | None
    current_result: dict[str, object] | None
    final_status: str | None
    final_summary: str | None
    verified: bool
    route: str


class AgentWorkflowNodes(Protocol):
    def observe_project(self, state: AgentGraphState) -> AgentGraphState: ...

    def retrieve_context(self, state: AgentGraphState) -> AgentGraphState: ...

    def select_tool(self, state: AgentGraphState) -> AgentGraphState: ...

    def execute_tool(self, state: AgentGraphState) -> AgentGraphState: ...

    def evaluate_result(self, state: AgentGraphState) -> AgentGraphState: ...

    def await_approval(self, state: AgentGraphState) -> AgentGraphState: ...

    def replan(self, state: AgentGraphState) -> AgentGraphState: ...

    def complete(self, state: AgentGraphState) -> AgentGraphState: ...


def build_agent_workflow(
    nodes: AgentWorkflowNodes,
    *,
    checkpointer: BaseCheckpointSaver,
):
    workflow = StateGraph(AgentGraphState)
    workflow.add_node("observe_project", nodes.observe_project)
    workflow.add_node("retrieve_context", nodes.retrieve_context)
    workflow.add_node("select_tool", nodes.select_tool)
    workflow.add_node("execute_tool", nodes.execute_tool)
    workflow.add_node("evaluate_result", nodes.evaluate_result)
    workflow.add_node("await_approval", nodes.await_approval)
    workflow.add_node("replan", nodes.replan)
    workflow.add_node("complete", nodes.complete)
    workflow.add_edge(START, "observe_project")
    workflow.add_conditional_edges(
        "observe_project",
        lambda state: "complete" if state.get("final_status") else "retrieve_context",
        {"retrieve_context": "retrieve_context", "complete": "complete"},
    )
    workflow.add_edge("retrieve_context", "select_tool")
    workflow.add_conditional_edges(
        "select_tool",
        lambda state: "complete" if state.get("final_status") else "execute_tool",
        {"execute_tool": "execute_tool", "complete": "complete"},
    )
    workflow.add_edge("execute_tool", "evaluate_result")
    workflow.add_conditional_edges(
        "evaluate_result",
        lambda state: (
            "await_approval"
            if state.get("route") == "approval"
            else "complete"
            if state.get("route") in {"complete", "failed"}
            else "replan"
        ),
        {
            "replan": "replan",
            "await_approval": "await_approval",
            "complete": "complete",
        },
    )
    workflow.add_edge("await_approval", "replan")
    workflow.add_edge("replan", "observe_project")
    workflow.add_edge("complete", END)
    return workflow.compile(checkpointer=checkpointer)
