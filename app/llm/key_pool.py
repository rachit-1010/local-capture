from __future__ import annotations

import threading
import time
from dataclasses import dataclass
from typing import Any, Callable


@dataclass
class KeySlot:
    index: int  # 1-based slot identifier for observability
    api_key: str
    cooldown_until: float = 0.0
    request_count: int = 0
    success_count: int = 0
    error_count: int = 0
    last_error: str | None = None

    def is_healthy(self, now: float) -> bool:
        return now >= self.cooldown_until

    def cooldown_remaining(self, now: float) -> float:
        return max(0.0, self.cooldown_until - now)


class APIKeyPool:
    """
    Thread-safe round-robin API key pool with automatic cooldown & failover.

    Each request advances the rotation cursor so traffic spreads evenly across all
    configured keys. If a key hits a 429 / quota / auth error, it is put into cooldown
    and subsequent attempts (including failover retries within the same request)
    automatically prefer healthy keys.
    """

    def __init__(
        self,
        api_keys: list[str] | tuple[str, ...],
        *,
        default_cooldown_seconds: float = 60.0,
        auth_cooldown_seconds: float = 300.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        cleaned = [k.strip() for k in api_keys if k and k.strip()]
        if not cleaned:
            raise ValueError("APIKeyPool requires at least one non-empty API key.")

        self._slots: list[KeySlot] = [
            KeySlot(index=i + 1, api_key=key) for i, key in enumerate(cleaned)
        ]
        self._cursor: int = 0
        self._lock = threading.Lock()
        self._clock = clock
        self.default_cooldown_seconds = max(1.0, float(default_cooldown_seconds))
        self.auth_cooldown_seconds = max(1.0, float(auth_cooldown_seconds))

    def __len__(self) -> int:
        return len(self._slots)

    def get_attempt_order(self) -> list[KeySlot]:
        """
        Return keys to try for a single request, advancing the round-robin cursor.

        Healthy keys come first in round-robin order starting from the current cursor.
        Any cooled-down keys are appended at the end (soonest-expiring first) so that
        if all keys are in cooldown we still attempt the best fallback rather than
        hard-failing prematurely.
        """
        with self._lock:
            now = self._clock()
            count = len(self._slots)
            start = self._cursor
            self._cursor = (self._cursor + 1) % count

            rotated = [self._slots[(start + offset) % count] for offset in range(count)]
            healthy = [slot for slot in rotated if slot.is_healthy(now)]
            cooling = sorted(
                (slot for slot in rotated if not slot.is_healthy(now)),
                key=lambda s: s.cooldown_until,
            )
            return healthy + cooling

    def record_attempt(self, slot_index: int) -> None:
        with self._lock:
            slot = self._slots[slot_index - 1]
            slot.request_count += 1

    def record_success(self, slot_index: int) -> None:
        with self._lock:
            slot = self._slots[slot_index - 1]
            slot.success_count += 1
            slot.cooldown_until = 0.0
            slot.last_error = None

    def mark_rate_limited(
        self,
        slot_index: int,
        reason: str,
        cooldown_seconds: float | None = None,
    ) -> None:
        duration = (
            self.default_cooldown_seconds
            if cooldown_seconds is None
            else max(1.0, float(cooldown_seconds))
        )
        with self._lock:
            now = self._clock()
            slot = self._slots[slot_index - 1]
            slot.error_count += 1
            slot.last_error = reason[:200]
            slot.cooldown_until = max(slot.cooldown_until, now + duration)

    def mark_auth_error(self, slot_index: int, reason: str) -> None:
        self.mark_rate_limited(
            slot_index,
            reason,
            cooldown_seconds=self.auth_cooldown_seconds,
        )

    def record_transient_error(self, slot_index: int, reason: str) -> None:
        with self._lock:
            slot = self._slots[slot_index - 1]
            slot.error_count += 1
            slot.last_error = reason[:200]

    def stats(self) -> dict[str, Any]:
        """Return sanitized pool metrics without leaking API key material."""
        with self._lock:
            now = self._clock()
            slots_info = [
                {
                    "slot": slot.index,
                    "healthy": slot.is_healthy(now),
                    "cooldown_remaining_s": round(slot.cooldown_remaining(now), 1),
                    "requests": slot.request_count,
                    "successes": slot.success_count,
                    "errors": slot.error_count,
                }
                for slot in self._slots
            ]
            healthy_count = sum(1 for item in slots_info if item["healthy"])
            return {
                "keys_configured": len(self._slots),
                "keys_healthy": healthy_count,
                "next_slot": self._cursor + 1,
                "slots": slots_info,
            }
