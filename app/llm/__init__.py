"""LLM adapter package with multi-key rotation and failover."""

from .base import (
    LLMAdapter,
    LLMAllKeysExhaustedError,
    LLMAuthError,
    LLMError,
    LLMRateLimitError,
    MCQResult,
)
from .factory import create_llm_adapter
from .gemini_adapter import GeminiMCQAdapter, normalize_mcq_answer, parse_mcq_response
from .key_pool import APIKeyPool, KeySlot

__all__ = [
    "APIKeyPool",
    "GeminiMCQAdapter",
    "KeySlot",
    "LLMAdapter",
    "LLMAllKeysExhaustedError",
    "LLMAuthError",
    "LLMError",
    "LLMRateLimitError",
    "MCQResult",
    "create_llm_adapter",
    "normalize_mcq_answer",
    "parse_mcq_response",
]
