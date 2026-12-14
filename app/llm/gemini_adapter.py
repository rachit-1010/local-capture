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


def _parse_json_object(raw_text: str) -> dict[str, Any] | None:
    cleaned = _strip_code_fences(raw_text)
    if not cleaned:
        return None

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass

    match = re.search(r"\{.*\}", cleaned, flags=re.DOTALL)
    if match:
        try:
            parsed = json.loads(match.group(0))
            if isinstance(parsed, dict):
                return parsed
        except json.JSONDecodeError:
            pass

    return None


def _extract_answer_field(raw_text: str) -> str:
    """Extract the answer string from JSON output, with tolerant fallbacks."""
    parsed = _parse_json_object(raw_text)
    if parsed is not None and "answer" in parsed:
        val = parsed["answer"]
        if isinstance(val, list):
            return ",".join(str(item).strip() for item in val if str(item).strip())
        return str(val).strip()

    cleaned = _strip_code_fences(raw_text)
    return cleaned or "?"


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
        part = re.sub(r"^(?:option|choice)\s+", "", part, flags=re.IGNORECASE)
        part = part.strip(" ()[]\"'`.,:;-")

        subparts = part.split()
        if len(subparts) > 1 and all(
            re.fullmatch(r"[A-Za-z]|\d{1,2}", sub.strip("().")) for sub in subparts
        ):
            for sub in subparts:
                tok = sub.strip("().").upper()
                if tok not in tokens:
                    tokens.append(tok)
            continue

        if re.fullmatch(r"[A-Za-z]", part):
            tok = part.upper()
            if tok not in tokens:
                tokens.append(tok)
        elif re.fullmatch(r"\d{1,2}", part):
            if part not in tokens:
                tokens.append(part)
        else:
            lead = re.match(r"^([A-Za-z]|\d{1,2})\s*[\)\.\:\-]\s+", part)
            if lead:
                tok = lead.group(1).upper()
                if tok not in tokens:
                    tokens.append(tok)

    if not tokens:
        return "?"

    if all(tok.isdigit() for tok in tokens):
        tokens.sort(key=int)
    elif all(tok.isalpha() for tok in tokens):
        tokens.sort()

    return ",".join(tokens)


def parse_mcq_response(raw_text: str) -> tuple[str, bool, str, str]:
    """
    Parse structured Gemini output into (answer, readable, question_summary, reasoning).
    Enforces answer == '?' whenever the model explicitly flags readable=false.
    """
    parsed = _parse_json_object(raw_text)
    if parsed is not None:
        raw_readable = parsed.get("readable", True)
        if isinstance(raw_readable, bool):
            readable = raw_readable
        elif isinstance(raw_readable, str):
            readable = raw_readable.strip().lower() not in ("false", "0", "no")
        else:
            readable = bool(raw_readable)

        summary = str(parsed.get("question_summary") or "").strip()
        reasoning = str(parsed.get("reasoning") or "").strip()
        if not readable:
            return "?", False, summary, reasoning

        answer = normalize_mcq_answer(raw_text)
        return answer, answer != "?", summary, reasoning

    answer = normalize_mcq_answer(raw_text)
    return answer, answer != "?", "", ""


def _classify_gemini_error(exc: Exception) -> tuple[str, int | None]:
    """Classify an exception from google-genai into ('rate_limit' | 'auth' | 'transient', status_code)."""
    code = getattr(exc, "code", None)
    if code is None:
        code = getattr(exc, "status_code", None)
    message = str(exc).lower()

    if (
        code == 429
        or "429" in message
        or "resource_exhausted" in message
        or "quota" in message
        or "rate limit" in message
    ):
        return "rate_limit", code if isinstance(code, int) else 429
    if (
        code in (401, 403)
        or "api_key_invalid" in message
        or "api key not valid" in message
        or "permission_denied" in message
    ):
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
        strong_model_name: str = "gemini-3.8-flash",
        max_output_tokens: int = 768,
        timeout_seconds: float = 35.0,
        client_factory: Callable[[str], Any] | None = None,
        payload_builder: Callable[[bytes, str, float], tuple[list[Any], Any]] | None = None,
    ) -> None:
        self.key_pool = key_pool
        self.model_name = model_name
        self.strong_model_name = strong_model_name or model_name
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

    def _select_model(self, quality: str) -> str:
        if (quality or "").strip().lower() == "strong":
            return self.strong_model_name
        return self.model_name

    def _build_request_payload(
        self, image_bytes: bytes, mime_type: str, temperature: float = 0.0
    ) -> tuple[list[Any], Any]:
        from google.genai import types

        contents = [
            MCQ_USER_INSTRUCTION,
            types.Part.from_bytes(data=image_bytes, mime_type=mime_type),
        ]
        config = types.GenerateContentConfig(
            system_instruction=MCQ_SYSTEM_PROMPT,
            temperature=float(temperature),
            max_output_tokens=self.max_output_tokens,
            response_mime_type="application/json",
        )
        return contents, config

    async def solve_mcq(
        self,
        image_bytes: bytes,
        mime_type: str,
        *,
        quality: str = "fast",
        temperature: float = 0.0,
    ) -> MCQResult:
        target_model = self._select_model(quality)
        attempt_slots = self.key_pool.get_attempt_order()
        errors: list[str] = []
        contents, config = self._payload_builder(image_bytes, mime_type, temperature)

        for slot in attempt_slots:
            self.key_pool.record_attempt(slot.index)
            started = time.perf_counter()
            try:
                client = self._get_client(slot.index, slot.api_key)
                response = await asyncio.wait_for(
                    client.aio.models.generate_content(
                        model=target_model,
                        contents=contents,
                        config=config,
                    ),
                    timeout=self.timeout_seconds,
                )
                latency_ms = int(round((time.perf_counter() - started) * 1000))
                raw_text = (getattr(response, "text", None) or "").strip()
                answer, readable, summary, reasoning = parse_mcq_response(raw_text)

                self.key_pool.record_success(slot.index)
                logger.info(
                    "MCQ solved via %s (slot #%d, readable=%s) -> %s in %dms",
                    target_model,
                    slot.index,
                    readable,
                    answer,
                    latency_ms,
                )
                return MCQResult(
                    answer=answer,
                    model=target_model,
                    provider=self.provider_name,
                    key_slot=slot.index,
                    latency_ms=latency_ms,
                    readable=readable,
                    question_summary=summary,
                    reasoning=reasoning,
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
            f"All {len(attempt_slots)} API key(s) failed for {target_model}: "
            + " | ".join(errors)
        )

    def health_info(self) -> dict[str, Any]:
        return {
            "provider": self.provider_name,
            "model": self.model_name,
            "strong_model": self.strong_model_name,
            **self.key_pool.stats(),
        }
