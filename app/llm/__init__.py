"""LLM adapter package with multi-key rotation and failover."""

from .base import (
    LLMAdapter,
    LLMAllKeysExhaustedError,
    LLMAuthError,
    LLMError,
    LLMRateLimitError,
    MCQResult,
)
from .consensus import (
    ConsensusResult,
    ConsensusSolver,
    VoteRecord,
    evaluate_round1,
    evaluate_round2,
)
from .factory import create_llm_adapter
from .gemini_adapter import GeminiMCQAdapter, normalize_mcq_answer, parse_mcq_response
from .key_pool import APIKeyPool, KeySlot

__all__ = [
    "APIKeyPool",
    "ConsensusResult",
    "ConsensusSolver",
    "GeminiMCQAdapter",
    "KeySlot",
    "LLMAdapter",
    "LLMAllKeysExhaustedError",
    "LLMAuthError",
    "LLMError",
    "LLMRateLimitError",
    "MCQResult",
    "VoteRecord",
    "create_llm_adapter",
    "evaluate_round1",
    "evaluate_round2",
    "normalize_mcq_answer",
    "parse_mcq_response",
]
