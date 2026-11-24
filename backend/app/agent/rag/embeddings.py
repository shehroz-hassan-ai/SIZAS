import hashlib
import logging
import math
import re
import struct
import time
from collections.abc import Sequence
from typing import Protocol

import httpx
from google import genai
from google.genai import errors, types

from app.agent.client import create_gemini_client, format_gemini_error
from app.agent.redaction import redact_text
from app.core.config import Settings

logger = logging.getLogger(__name__)
EMBEDDING_DIMENSIONS = 768
TRANSIENT_STATUS_CODES = {408, 429, 500, 502, 503, 504}


class EmbeddingConfigurationError(RuntimeError):
    pass


class EmbeddingError(RuntimeError):
    pass


class EmbeddingProvider(Protocol):
    model_id: str

    def embed_documents(self, texts: Sequence[str]) -> list[tuple[float, ...]]: ...

    def embed_query(self, text: str) -> tuple[float, ...]: ...


class GeminiEmbeddingProvider:
    def __init__(self, settings: Settings, client: object | None = None) -> None:
        api_key = settings.gemini_api_key.strip()
        if not api_key:
            raise EmbeddingConfigurationError("Gemini embedding API is not configured.")
        self.model_id = f"{settings.gemini_embedding_model}:dimensions-{EMBEDDING_DIMENSIONS}"
        self.model_name = settings.gemini_embedding_model
        self.timeout_ms = settings.agent_tool_timeout_seconds * 1000
        self.client = client or create_gemini_client(settings)

    def embed_documents(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        return self._embed(texts, "RETRIEVAL_DOCUMENT")

    def embed_query(self, text: str) -> tuple[float, ...]:
        vectors = self._embed([text], "RETRIEVAL_QUERY")
        if len(vectors) != 1:
            raise EmbeddingError("Gemini returned an invalid query embedding.")
        return vectors[0]

    def _embed(
        self,
        texts: Sequence[str],
        task_type: str,
    ) -> list[tuple[float, ...]]:
        if not texts:
            return []
        config_kwargs: dict[str, object] = {
            "task_type": task_type,
            "output_dimensionality": EMBEDDING_DIMENSIONS,
        }
        if getattr(self.client, "vertexai", False):
            config_kwargs["auto_truncate"] = True
        config = types.EmbedContentConfig(**config_kwargs)
        for attempt in range(2):
            try:
                response = self.client.models.embed_content(
                    model=self.model_name,
                    contents=list(texts),
                    config=config,
                )
                embeddings = response.embeddings or []
                vectors: list[tuple[float, ...]] = []
                for embedding in embeddings:
                    values = embedding.values or []
                    vector = tuple(float(value) for value in values)
                    _validate_vector(vector)
                    vectors.append(vector)
                if len(vectors) != len(texts):
                    raise EmbeddingError("Gemini returned an incomplete embedding response.")
                return vectors
            except errors.APIError as exc:
                if exc.code in TRANSIENT_STATUS_CODES and attempt == 0:
                    time.sleep(0.25)
                    continue
                raw_message = redact_text(str(exc.message or exc))
                logger.warning(
                    "Gemini embedding request failed: %s",
                    raw_message,
                    extra={"status_code": exc.code, "attempt": attempt + 1},
                )
                user_message = format_gemini_error(exc)
                raise EmbeddingError(user_message) from None
            except (httpx.TimeoutException, httpx.TransportError, TimeoutError):
                if attempt == 0:
                    time.sleep(0.25)
                    continue
                logger.warning("Gemini embedding request timed out or failed.")
                raise EmbeddingError(
                    "Gemini embedding request timed out or could not connect."
                ) from None
        raise EmbeddingError("Gemini embedding request failed after a transient retry.")

    def close(self) -> None:
        close = getattr(self.client, "close", None)
        if callable(close):
            close()


class MockEmbeddingProvider:
    model_id = "mock-hash-embedding-v1"

    def __init__(self) -> None:
        self.document_batches: list[tuple[str, ...]] = []
        self.query_texts: list[str] = []

    def embed_documents(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        batch = tuple(texts)
        self.document_batches.append(batch)
        return [_hash_embedding(text) for text in batch]

    def embed_query(self, text: str) -> tuple[float, ...]:
        self.query_texts.append(text)
        return _hash_embedding(text)


def encode_embedding(values: Sequence[float]) -> bytes:
    vector = tuple(float(value) for value in values)
    _validate_vector(vector)
    return struct.pack(f"<{EMBEDDING_DIMENSIONS}f", *vector)


def decode_embedding(encoded: bytes) -> tuple[float, ...]:
    expected_size = EMBEDDING_DIMENSIONS * 4
    if len(encoded) != expected_size:
        raise EmbeddingError("Stored embedding has an invalid vector size.")
    return struct.unpack(f"<{EMBEDDING_DIMENSIONS}f", encoded)


def cosine_similarity(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != EMBEDDING_DIMENSIONS or len(right) != EMBEDDING_DIMENSIONS:
        raise EmbeddingError("Embedding dimensions do not match.")
    dot = math.fsum(a * b for a, b in zip(left, right, strict=True))
    left_norm = math.fsum(value * value for value in left)
    right_norm = math.fsum(value * value for value in right)
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return dot / math.sqrt(left_norm * right_norm)


def _validate_vector(vector: Sequence[float]) -> None:
    if len(vector) != EMBEDDING_DIMENSIONS or any(
        not math.isfinite(value) for value in vector
    ):
        raise EmbeddingError("Embedding response has an invalid vector.")


def _hash_embedding(text: str) -> tuple[float, ...]:
    values = [0.0] * EMBEDDING_DIMENSIONS
    tokens = re.findall(r"[a-zA-Z0-9_]+", text.casefold())
    for token in tokens:
        digest = hashlib.sha256(token.encode("utf-8")).digest()
        index = int.from_bytes(digest[:4], "little") % EMBEDDING_DIMENSIONS
        values[index] += 1.0 if digest[4] & 1 else -1.0
    if not tokens:
        values[0] = 1.0
    return tuple(values)
