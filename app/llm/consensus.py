from __future__ import annotations

import asyncio
import logging
import time
from collections import Counter
from dataclasses import dataclass
from typing import Sequence

from .base import LLMAdapter, LLMError, MCQResult

logger = logging.getLogger(__name__)

DEFAULT_ROUND1_TEMPS: tuple[float, float, float] = (0.1, 0.5, 0.8)
DEFAULT_ROUND2_TEMPS: tuple[float, float, float] = (0.2, 0.6, 0.9)


@dataclass(frozen=True)
class VoteRecord:
    answer: str
    temperature: float
    round_num: int
    key_slot: int | None = None
    latency_ms: int = 0
    model: str = ""
    readable: bool = True
    question_summary: str = ""
    reasoning: str = ""
    error: str | None = None


@dataclass(frozen=True)
class ConsensusResult:
    answer: str
    converged: bool
    readable: bool
    winner_votes: int
    total_votes: int
    rounds: int
    votes: tuple[str, ...]
    tally: dict[str, int]
    reason_code: str
    model: str
    provider: str
    latency_ms: int
    question_summary: str = ""
    reasoning: str = ""


def _pick_representative(
    records: Sequence[VoteRecord], target_answer: str
) -> VoteRecord | None:
    """Pick the lowest-temperature successful vote matching target_answer (or any successful vote)."""
    matching = [r for r in records if r.error is None and r.answer == target_answer]
    if matching:
        return min(matching, key=lambda r: (r.temperature, r.round_num))
    successful = [r for r in records if r.error is None]
    if successful:
        return min(successful, key=lambda r: (r.temperature, r.round_num))
    return None


def evaluate_round1(records: Sequence[VoteRecord]) -> tuple[bool, str, int, str]:
    """
    Evaluate Round 1 (3 votes).
    Returns (decided, answer, winner_votes, reason_code).
    - If any answer (including '?') receives >= 2 votes, Round 1 decides immediately.
    - Otherwise decided=False -> caller should run Round 2.
    """
    valid = [r.answer for r in records if r.error is None]
    if not valid:
        return False, "?", 0, "round1_empty"

    counts = Counter(valid)
    top_ans, top_count = counts.most_common(1)[0]
    if top_count >= 2:
        if top_ans == "?":
            return True, "?", top_count, "round1_unreadable"
        return True, top_ans, top_count, "round1_consensus"

    return False, "?", 0, "round1_diverged"


def evaluate_round2(records: Sequence[VoteRecord]) -> tuple[str, bool, int, str]:
    """
    Evaluate combined Round 1 + Round 2 (6 votes).
    Returns (answer, converged, winner_votes, reason_code).
    - Requires a strictly unique leader with >= 3 votes (3-3 ties return '?').
    - If '?' leads with >= 3 votes or ties at 3-3, returns '?'.
    """
    valid = [r.answer for r in records if r.error is None]
    if not valid:
        return "?", False, 0, "round2_no_consensus"

    counts = Counter(valid)
    top_two = counts.most_common(2)
    top_ans, top_count = top_two[0]
    second_count = top_two[1][1] if len(top_two) > 1 else 0

    if top_count < 3:
        return "?", False, 0, "round2_no_consensus"

    if top_count == second_count:
        return "?", False, 0, "round2_tie"

    if top_ans == "?":
        return "?", False, top_count, "round2_unreadable"

    return top_ans, True, top_count, "round2_consensus"


class ConsensusSolver:
    """
    Two-round self-consistency consensus wrapper around any LLMAdapter:
      - Round 1: 3 parallel calls with varied temperatures; >= 2 matching wins
        (including early '?' stop when >= 2 return '?').
      - Round 2 (only if Round 1 had no 2-of-3 agreement): 3 more parallel calls;
        a strictly unique answer with >= 3 of 6 votes wins (3-3 ties return '?').
    """

    def __init__(
        self,
        adapter: LLMAdapter,
        *,
        round1_temps: Sequence[float] = DEFAULT_ROUND1_TEMPS,
        round2_temps: Sequence[float] = DEFAULT_ROUND2_TEMPS,
    ) -> None:
        if len(round1_temps) != 3 or len(round2_temps) != 3:
            raise ValueError("ConsensusSolver expects 3 temperatures per round.")
        self.adapter = adapter
        self.round1_temps = tuple(float(t) for t in round1_temps)
        self.round2_temps = tuple(float(t) for t in round2_temps)

    async def _run_round(
        self,
        image_bytes: bytes,
        mime_type: str,
        *,
        quality: str,
        temperatures: tuple[float, ...],
        round_num: int,
    ) -> tuple[list[VoteRecord], list[Exception]]:
        tasks = [
            self.adapter.solve_mcq(
                image_bytes,
                mime_type,
                quality=quality,
                temperature=temp,
            )
            for temp in temperatures
        ]
        raw_results = await asyncio.gather(*tasks, return_exceptions=True)

        records: list[VoteRecord] = []
        exceptions: list[Exception] = []
        for temp, outcome in zip(temperatures, raw_results):
            if isinstance(outcome, Exception):
                exceptions.append(outcome)
                records.append(
                    VoteRecord(
                        answer="ERR",
                        temperature=temp,
                        round_num=round_num,
                        readable=False,
                        error=str(outcome),
                    )
                )
            else:
                res: MCQResult = outcome
                records.append(
                    VoteRecord(
                        answer=res.answer,
                        temperature=temp,
                        round_num=round_num,
                        key_slot=res.key_slot,
                        latency_ms=res.latency_ms,
                        model=res.model,
                        readable=res.readable,
                        question_summary=res.question_summary,
                        reasoning=res.reasoning,
                    )
                )
        return records, exceptions

    def _build_result(
        self,
        *,
        records: list[VoteRecord],
        answer: str,
        converged: bool,
        winner_votes: int,
        rounds: int,
        reason_code: str,
        started: float,
    ) -> ConsensusResult:
        latency_ms = int(round((time.perf_counter() - started) * 1000))
        rep = _pick_representative(records, answer)
        valid_votes = [r.answer for r in records if r.error is None]
        tally = dict(Counter(valid_votes))
        vote_list = tuple(r.answer for r in records)

        model_name = rep.model if rep else str(self.adapter.health_info().get("model", ""))
        summary = rep.question_summary if rep else ""
        if converged and rep:
            reasoning = rep.reasoning
        elif reason_code == "round2_tie":
            reasoning = "Tie after 6 votes (3-3 split); returning ? to avoid guessing."
        elif reason_code == "round2_no_consensus":
            reasoning = "No option reached 3 of 6 votes; returning ? to avoid guessing."
        elif rep and rep.reasoning:
            reasoning = rep.reasoning
        else:
            reasoning = "Screen was not readable enough for consensus."

        logger.info(
            "Consensus (%s, %d round(s), %d/%d) -> %s | votes=%s in %dms",
            reason_code,
            rounds,
            winner_votes,
            len(records),
            answer,
            list(vote_list),
            latency_ms,
        )

        return ConsensusResult(
            answer=answer,
            converged=converged,
            readable=converged,
            winner_votes=winner_votes,
            total_votes=len(records),
            rounds=rounds,
            votes=vote_list,
            tally=tally,
            reason_code=reason_code,
            model=model_name,
            provider=self.adapter.provider_name,
            latency_ms=latency_ms,
            question_summary=summary,
            reasoning=reasoning,
        )

    async def solve(
        self,
        image_bytes: bytes,
        mime_type: str,
        *,
        quality: str = "fast",
    ) -> ConsensusResult:
        started = time.perf_counter()

        # Round 1: 3 parallel votes across rotated keys with varied temperatures
        r1_records, r1_errors = await self._run_round(
            image_bytes,
            mime_type,
            quality=quality,
            temperatures=self.round1_temps,
            round_num=1,
        )

        # If every single call failed with an upstream LLM error, propagate it
        if len(r1_errors) == len(r1_records):
            first_err = r1_errors[0]
            if isinstance(first_err, LLMError):
                raise first_err
            raise LLMError(str(first_err)) from first_err

        decided, ans1, win1, code1 = evaluate_round1(r1_records)
        if decided:
            return self._build_result(
                records=r1_records,
                answer=ans1,
                converged=(code1 == "round1_consensus"),
                winner_votes=win1,
                rounds=1,
                reason_code=code1,
                started=started,
            )

        # Round 2: 3 more parallel votes (total 6)
        r2_records, _ = await self._run_round(
            image_bytes,
            mime_type,
            quality=quality,
            temperatures=self.round2_temps,
            round_num=2,
        )
        all_records = r1_records + r2_records
        ans2, converged2, win2, code2 = evaluate_round2(all_records)
        return self._build_result(
            records=all_records,
            answer=ans2,
            converged=converged2,
            winner_votes=win2,
            rounds=2,
            reason_code=code2,
            started=started,
        )
