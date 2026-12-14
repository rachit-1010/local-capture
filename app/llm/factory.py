from __future__ import annotations

from app.config import Settings

from .base import LLMAdapter
from .gemini_adapter import GeminiMCQAdapter
from .key_pool import APIKeyPool


def create_llm_adapter(settings: Settings) -> LLMAdapter:
    """Instantiate the configured LLM adapter."""
    provider = settings.llm_provider.lower()

    if provider == "gemini":
        if not settings.gemini_api_keys:
            raise RuntimeError(
                "No Gemini API keys configured. Set GEMINI_API_KEYS (comma-separated) "
                "or GEMINI_API_KEY_1..3 in your environment."
            )
        pool = APIKeyPool(
            settings.gemini_api_keys,
            default_cooldown_seconds=settings.key_cooldown_seconds,
            auth_cooldown_seconds=settings.auth_error_cooldown_seconds,
        )
        return GeminiMCQAdapter(
            pool,
            model_name=settings.gemini_model,
            strong_model_name=settings.gemini_strong_model,
            max_output_tokens=settings.max_output_tokens,
            timeout_seconds=settings.llm_timeout_seconds,
        )

    raise ValueError(f"Unsupported LLM_PROVIDER: {settings.llm_provider!r}")
