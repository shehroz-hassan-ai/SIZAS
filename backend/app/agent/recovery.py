import logging
from datetime import datetime, timezone

from sqlalchemy import select

from app.agent.run_lock import TaskAlreadyRunningError, task_execution_lock
from app.db.session import get_session_factory
from app.models import AgentStep, AgentTask, ExecutionLog, TaskReport, ToolExecution

logger = logging.getLogger(__name__)

_INTERRUPTED_SUMMARY = (
    "Agent execution was interrupted by a backend restart before completion."
)


def recover_interrupted_agent_tasks() -> int:
    factory = get_session_factory()
    with factory() as db:
        task_ids = list(
            db.scalars(
                select(AgentTask.id).where(AgentTask.status == "running")
            )
        )

    recovered = 0
    for task_id in task_ids:
        with factory() as db:
            try:
                with task_execution_lock(db, task_id):
                    task = db.scalar(
                        select(AgentTask)
                        .where(AgentTask.id == task_id)
                        .with_for_update()
                    )
                    if task is None or task.status != "running":
                        continue

                    now = datetime.now(timezone.utc)
                    result_data = (
                        dict(task.result_data)
                        if isinstance(task.result_data, dict)
                        else {}
                    )
                    result_data.update(
                        {
                            "status": "failed",
                            "verified": False,
                            "interrupted": True,
                        }
                    )
                    task.status = "failed"
                    task.result_data = result_data
                    db.add(task)

                    steps = db.scalars(
                        select(AgentStep).where(
                            AgentStep.task_id == task.id,
                            AgentStep.user_id == task.user_id,
                            AgentStep.status == "running",
                        )
                    ).all()
                    for step in steps:
                        step.status = "failed"
                        step.output_data = {
                            **(
                                step.output_data
                                if isinstance(step.output_data, dict)
                                else {}
                            ),
                            "error": _INTERRUPTED_SUMMARY,
                        }
                        step.completed_at = now
                        db.add(step)

                    executions = db.scalars(
                        select(ToolExecution).where(
                            ToolExecution.task_id == task.id,
                            ToolExecution.user_id == task.user_id,
                            ToolExecution.status == "running",
                        )
                    ).all()
                    for execution in executions:
                        execution.status = "failed"
                        execution.error_message = _INTERRUPTED_SUMMARY
                        execution.output_data = {"error": _INTERRUPTED_SUMMARY}
                        execution.completed_at = now
                        db.add(execution)

                    report = db.scalar(
                        select(TaskReport).where(
                            TaskReport.task_id == task.id,
                            TaskReport.user_id == task.user_id,
                        )
                    )
                    if report is None:
                        report = TaskReport(
                            task_id=task.id,
                            user_id=task.user_id,
                            summary=_INTERRUPTED_SUMMARY,
                            report_data=result_data,
                        )
                    else:
                        report.summary = _INTERRUPTED_SUMMARY
                        report.report_data = result_data
                    db.add_all(
                        [
                            report,
                            ExecutionLog(
                                task_id=task.id,
                                user_id=task.user_id,
                                level="warning",
                                message=_INTERRUPTED_SUMMARY,
                            ),
                        ]
                    )
                    db.commit()
                    recovered += 1
            except TaskAlreadyRunningError:
                logger.info(
                    "Startup recovery skipped active agent task %s.",
                    task_id,
                )

    return recovered
