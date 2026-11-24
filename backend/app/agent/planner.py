import logging
import time
from dataclasses import dataclass
from typing import Protocol

import httpx
from google import genai
from google.genai import errors, types

from app.agent.agent_state import AgentState
from app.agent.client import (
    GeminiConfigurationError,
    create_gemini_client,
    format_gemini_error,
)
from app.agent.prompts import SYSTEM_PROMPT, build_user_prompt
from app.agent.redaction import redact_text
from app.core.config import Settings

logger = logging.getLogger(__name__)
TRANSIENT_STATUS_CODES = {408, 429, 500, 502, 503, 504}


class PlannerError(RuntimeError):
    pass


@dataclass(frozen=True)
class AgentDecision:
    tool_name: str | None = None
    arguments: dict[str, object] | None = None
    final_text: str | None = None


class DecisionProvider(Protocol):
    provider_name: str

    def decide(
        self,
        state: AgentState,
        declarations: list[types.FunctionDeclaration],
    ) -> AgentDecision: ...


class GeminiPlanner:
    provider_name = "gemini"

    def __init__(self, settings: Settings, client: object | None = None) -> None:
        self.model = settings.gemini_model
        self.timeout_ms = settings.agent_tool_timeout_seconds * 1000
        self.max_input_chars = settings.agent_max_input_chars
        self.client = client or create_gemini_client(settings)

    def decide(
        self,
        state: AgentState,
        declarations: list[types.FunctionDeclaration],
    ) -> AgentDecision:
        config = types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            tools=[types.Tool(function_declarations=declarations)],
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            temperature=0.2,
            max_output_tokens=1200,
        )
        contents = build_user_prompt(state.prompt_data(self.max_input_chars))
        for attempt in range(2):
            try:
                response = self.client.models.generate_content(
                    model=self.model,
                    contents=contents,
                    config=config,
                )
                calls = response.function_calls or []
                if calls:
                    call = calls[0]
                    arguments = call.args or {}
                    if not isinstance(arguments, dict):
                        raise PlannerError("Gemini returned invalid function arguments.")
                    return AgentDecision(
                        tool_name=call.name,
                        arguments=arguments,
                    )
                text = response.text
                if isinstance(text, str) and text.strip():
                    return AgentDecision(final_text=text[: self.max_input_chars])
                raise PlannerError("Gemini returned neither a tool call nor a response.")
            except errors.APIError as exc:
                if exc.code in TRANSIENT_STATUS_CODES and attempt == 0:
                    time.sleep(0.25)
                    continue
                raw_message = redact_text(str(exc.message or exc))
                logger.warning(
                    "Gemini API request failed: %s",
                    raw_message,
                    extra={"status_code": exc.code, "attempt": attempt + 1},
                )
                user_message = format_gemini_error(exc)
                raise PlannerError(user_message) from None
            except (httpx.TimeoutException, httpx.TransportError, TimeoutError):
                if attempt == 0:
                    time.sleep(0.25)
                    continue
                logger.warning("Gemini request timed out or failed at the transport layer.")
                raise PlannerError("Gemini request timed out or could not connect.") from None
        raise PlannerError("Gemini request failed after a transient retry.")

    def close(self) -> None:
        close = getattr(self.client, "close", None)
        if callable(close):
            close()


class MockPlanner:
    """Deterministic decision provider for tests; never selected by production routes."""

    provider_name = "mock"

    def __init__(self, decisions: list[AgentDecision]) -> None:
        self._decisions = list(decisions)
        self.calls = 0

    def decide(
        self,
        state: AgentState,
        declarations: list[types.FunctionDeclaration],
    ) -> AgentDecision:
        del state, declarations
        if not self._decisions:
            raise PlannerError("Mock decision script is exhausted.")
        self.calls += 1
        return self._decisions.pop(0)
