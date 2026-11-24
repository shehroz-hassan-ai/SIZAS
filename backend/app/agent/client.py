import logging
import re
from typing import Any

from google import genai
from google.genai import errors, types

from app.agent.redaction import redact_text
from app.core.config import Settings

logger = logging.getLogger(__name__)


class GeminiConfigurationError(RuntimeError):
    pass


def create_gemini_client(settings: Settings) -> genai.Client:
    """Centralized client factory for Google GenAI with AI Studio & Vertex express support."""
    api_key = settings.gemini_api_key.strip()
    if not api_key:
        raise GeminiConfigurationError("Gemini API is not configured.")
    timeout_ms = settings.agent_tool_timeout_seconds * 1000
    kwargs: dict[str, Any] = {
        "api_key": api_key,
        "http_options": types.HttpOptions(timeout=timeout_ms),
    }
    if getattr(settings, "gemini_use_vertex", False):
        kwargs["vertexai"] = True
    return genai.Client(**kwargs)


def format_gemini_error(exc: Exception) -> str:
    """Format Gemini API errors into safe, specific, sanitized user-facing messages."""
    if isinstance(exc, errors.APIError):
        code = exc.code
        raw_message = str(exc.message or "")
        if code == 400:
            desc = "Invalid API key or request parameters"
        elif code in (401, 403):
            desc = "Authentication or permission error (verify API key / enabled APIs)"
        elif code == 404:
            if "model" in raw_message.lower():
                desc = "Configured Gemini model not found or no longer available"
            else:
                desc = "Requested Gemini resource not found"
        elif code == 429:
            desc = "Gemini quota or rate limit exceeded"
        elif code in (500, 502, 503, 504):
            desc = "Gemini service temporarily unavailable"
        else:
            desc = "Gemini API request failed"

        extra_hint = ""
        if "update your code to use" in raw_message:
            match = re.search(r"update your code to use\s+[\w/-]+", raw_message)
            if match:
                extra_hint = f" ({match.group(0)})"

        return f"{desc} (HTTP {code}){extra_hint}."
    return "Gemini request timed out or could not connect."
