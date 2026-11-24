import logging

from sqlalchemy.orm import Session

from app.agent.execution_loop import AgentExecutionLoop
from app.agent.planner import DecisionProvider, GeminiConfigurationError, GeminiPlanner
from app.agent.rag.embeddings import (
    EmbeddingProvider,
    GeminiEmbeddingProvider,
    MockEmbeddingProvider,
)
from app.agent.tool_registry import build_tool_registry
from app.core.config import Settings, get_settings
from app.models import AgentTask, Project, User

logger = logging.getLogger(__name__)


def get_decision_provider() -> DecisionProvider:
    return GeminiPlanner(get_settings())


def get_embedding_provider() -> EmbeddingProvider:
    return GeminiEmbeddingProvider(get_settings())


class Agent:
    def __init__(
        self,
        *,
        db: Session,
        task: AgentTask,
        project: Project,
        user: User,
        settings: Settings,
        provider: DecisionProvider,
        embeddings: EmbeddingProvider | None = None,
    ) -> None:
        self.provider = provider
        self.embeddings = embeddings or (
            MockEmbeddingProvider()
            if provider.provider_name == "mock"
            else GeminiEmbeddingProvider(settings)
        )
        self.loop = AgentExecutionLoop(
            db=db,
            task=task,
            project=project,
            user=user,
            settings=settings,
            provider=provider,
            embeddings=self.embeddings,
            registry=build_tool_registry(),
        )

    def run(self, *, resume_action: str | None = None) -> AgentTask:
        logger.info(
            "Resuming SIZAS agent task." if resume_action else "Starting SIZAS agent task.",
            extra={
                "task_id": self.loop.task.id,
                "provider": self.provider.provider_name,
            },
        )
        return self.loop.run(resume_action=resume_action)


__all__ = [
    "Agent",
    "GeminiConfigurationError",
    "get_decision_provider",
    "get_embedding_provider",
]
