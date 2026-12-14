from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any


class LLMError(RuntimeError):
    """Base exception for LLM adapter failures."""


class LLMRateLimitError(LLMError):
    """Raised when an API key hits rate limit or quota exhaustion."""


class LLMAuthError(LLMError):
    """Raised when an API key is invalid or unauthorized."""


class LLMAllKeysExhaustedError(LLMError):
    """Raised when every configured API key failed for a request."""


@dataclass(frozen=True)
class MCQResult:
    answer: str
    model: str
    provider: str
    key_slot: int
    latency_ms: int
    readable: bool = True
    question_summary: str = ""
    reasoning: str = ""
    raw_text: str = ""


class LLMAdapter(ABC):
    """Abstract adapter interface for vision-based MCQ solving."""

    provider_name: str = "base"

    @abstractmethod
    async def solve_mcq(
        self,
        image_bytes: bytes,
        mime_type: str,
        *,
        quality: str = "fast",
        temperature: float = 0.0,
    ) -> MCQResult:
        """Analyze an image containing an MCQ and return the normalized option label(s)."""

    @abstractmethod
    def health_info(self) -> dict[str, Any]:
        """Return safe diagnostic metadata (never expose raw API keys)."""
