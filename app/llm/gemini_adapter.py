from __future__ import annotations

import asyncio
import json
import logging
import re
import time
from typing import Any, Callable

from .base import (
    LLMAdapter,
    LLMAllKeysExhaustedError,
    MCQResult,
)
from .key_pool import APIKeyPool
from .prompts import MCQ_SYSTEM_PROMPT, MCQ_USER_INSTRUCTION

logger = logging.getLogger(__name__)


def _strip_code_fences(text: str) -> str:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*\n?", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\n?```\s*$", "", cleaned)
    return cleaned.strip()


def _extract_answer_field(raw_text: str) -> str:
    """Extract the answer string from JSON output, with tolerant fallbacks."""
    cleaned = _strip_code_fences(raw_text)
    if not cleaned:
        return "?"

    for candidate in (cleaned,):
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict) and "answer" in parsed:
                val = parsed["answer"]
                if isinstance(val, list):
                    return ",".join(str(item).strip() for item in val if str(item).strip())
                return str(val).strip()
        except json.JSONDecodeError:
            pass

    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if match:
        try:
            parsed = json.loads(match.group(0))
            if isinstance(parsed, dict) and "answer" in parsed:
                val = parsed["answer"]
                if isinstance(val, list):
                    return ",".join(str(item).strip() for item in val if str(item).strip())
                return str(val).strip()
        except json.JSONDecodeError:
            pass

    return cleaned


def normalize_mcq_answer(raw_text: str) -> str:
    """
    Normalize model output into clean option label(s) such as:
      "A", "A,B", "1", "1,3", or "?".
    """
    extracted = _extract_answer_field(raw_text).strip()
    if not extracted or extracted == "?":
        return "?"

    # Remove common filler prefixes ("Option A", "Answer: A, B", "Choices 1 and 3")
    cleaned = re.sub(
        r"^(?:answers?|options?|choices?)\s*[:\-]?\s*",
        "",
        extracted,
        flags=re.IGNORECASE,
    ).strip()

    # Replace separators ("and", "&", "/", ";", whitespace between labels) with commas
    cleaned = re.sub(r"\b(?:and|or)\b", ",", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"[;&/\n]+", ",", cleaned)

    raw_parts = [part.strip() for part in cleaned.split(",") if part.strip()]
    tokens: list[str] = []

    for part in raw_parts:
        # Remove wrapping parentheses/brackets/quotes and trailing punctuation like "A)" or "2."
        part = re.sub(r"^(?:option|choice)\s+", "", part, flags=re.IGNORECASE)
        part = part.strip(" ()[]\"'`.,:;-")

        # Handle space-separated labels like "A B" or "1 3"
        subparts = part.split()
        if len(subparts) > 1 and all(
            re.fullmatch(r"[A-Za-z]|\d{1,2}", sub.strip("().")) for sub in subparts
        ):
            for sub in subparts:
                tok = sub.strip("().").upper()
                if tok not in tokens:
                    tokens.append(tok)
            continue

        # Direct single letter (A-Z) or small option number (1-20)
        if re.fullmatch(r"[A-Za-z]", part):
            tok = part.upper()
            if tok not in tokens:
                tokens.append(tok)
        elif re.fullmatch(r"\d{1,2}", part):
            if part not in tokens:
                tokens.append(part)
        else:
            # Try grabbing leading label like "A) Some text" or "2. Some text"
            lead = re.match(r"^([A-Za-z]|\d{1,2})\s*[\)\.\:\-]\s+", part)
            if lead:
                tok = lead.group(1).upper()
                if tok not in tokens:
                    tokens.append(tok)

    if not tokens:
        return "?"

    # Keep consistent ordering: numeric sort if all digits, alphabetical if all letters
    if all(tok.isdigit() for tok in tokens):
        tokens.sort(key=int)
    elif all(tok.isalpha() for tok in tokens):
        tokens.sort()

    return ",".join(tokens)


def _classify_gemini_error(exc: Exception) -> tuple[str, int | None]:
    """Classify an exception from google-genai into ('rate_limit' | 'auth' | 'transient', status_code)."""
    code = getattr(exc, "code", None)
    if code is None:
        code = getattr(exc, "status_code", None)
    message = str(exc).lower()

    if code == 429 or "429" in message or "resource_exhausted" in message or "quota" in message or "rate limit" in message:
        return "rate_limit", code if isinstance(code, int) else 429
    if code in (401, 403) or "api_key_invalid" in message or "api key not valid" in message or "permission_denied" in message:
        return "auth", code if isinstance(code, int) else 403
    return "transient", code if isinstance(code, int) else None


def _default_client_factory(api_key: str) -> Any:
    from google import genai

    return genai.Client(api_key=api_key)


class GeminiMCQAdapter(LLMAdapter):
    """
    Gemini adapter using the modern `google-genai` SDK with isolated per-key clients
    and round-robin + automatic 429 failover rotation via `APIKeyPool`.
    """

    provider_name = "gemini"

    def __init__(
        self,
        key_pool: APIKeyPool,
        *,
        model_name: str = "gemini-3.5-flash-lite",
        max_output_tokens: int = 512,
        timeout_seconds: float = 30.0,
        client_factory: Callable[[str], Any] | None = None,
        payload_builder: Callable[[bytes, str], tuple[list[Any], Any]] | None = None,
    ) -> None:
        self.key_pool = key_pool
        self.model_name = model_name
        self.max_output_tokens = max_output_tokens
        self.timeout_seconds = timeout_seconds
        self._client_factory = client_factory or _default_client_factory
        self._payload_builder = payload_builder or self._build_request_payload
        self._clients: dict[int, Any] = {}

    def _get_client(self, slot_index: int, api_key: str) -> Any:
        client = self._clients.get(slot_index)
        if client is None:
            client = self._client_factory(api_key)
            self._clients[slot_index] = client
        return client

    def _build_request_payload(self, image_bytes: bytes, mime_type: str) -> tuple[list[Any], Any]:
        from google.genai import types

        contents = [
            MCQ_USER_INSTRUCTION,
            types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
        ]
        config = types.GenerateContentConfig(
            system_instruction=MCQ_SYSTEM_PROMPT,
            temperature=0.0,
            max_output_tokens=self.max_output_tokens,
            response_mime_type="application/json",
        )
        return contents, config

    async def solve_mcq(self, image_bytes: bytes, mime_type: str) -> MCQResult:
        attempt_slots = self.key_pool.get_attempt_order()
        errors: list[str] = []
        contents, config = self._payload_builder(image_bytes, mime_type)

        for slot in attempt_slots:
            self.key_pool.record_attempt(slot.index)
            started = time.perf_counter()
            try:
                client = self._get_client(slot.index, slot.api_key)
                response = await asyncio.wait_for(
                    client.aio.models.generate_content(
                        model=self.model_name,
                        contents=contents,
                        config=config,
                    ),
                    timeout=self.timeout_seconds,
                )
                latency_ms = int(round((time.perf_counter() - started) * 1000))
                raw_text = (getattr(response, "text", None) or "").strip()
                answer = normalize_mcq_answer(raw_text)

                self.key_pool.record_success(slot.index)
                logger.info(
                    "MCQ solved via %s (slot #%d) -> %s in %dms",
                    self.model_name,
                    slot.index,
                    answer,
                    latency_ms,
                )
                return MCQResult(
                    answer=answer,
                    model=self.model_name,
                    provider=self.provider_name,
                    key_slot=slot.index,
                    latency_ms=latency_ms,
                    raw_text=raw_text,
                )

            except Exception as exc:
                kind, status_code = _classify_gemini_error(exc)
                summary = f"slot #{slot.index} ({kind}{f' {status_code}' if status_code else ''}): {exc}"
                logger.warning("Gemini request failed on %s", summary)
                errors.append(summary)

                if kind == "rate_limit":
                    self.key_pool.mark_rate_limited(slot.index, str(exc))
                elif kind == "auth":
                    self.key_pool.mark_auth_error(slot.index, str(exc))
                else:
                    self.key_pool.record_transient_error(slot.index, str(exc))

        raise LLMAllKeysExhaustedError(
            f"All {len(attempt_slots)} API key(s) failed for {self.model_name}: "
            + " | ".join(errors)
        )

    def health_info(self) -> dict[str, Any]:
        return {
            "provider": self.provider_name,
            "model": self.model_name,
            **self.key_pool.stats(),
        }
