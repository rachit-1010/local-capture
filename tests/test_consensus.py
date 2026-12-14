import asyncio
import unittest

from app.llm.base import LLMAdapter, LLMAllKeysExhaustedError, MCQResult
from app.llm.consensus import (
    ConsensusSolver,
    VoteRecord,
    evaluate_round2,
)


class ScriptedAdapter(LLMAdapter):
    provider_name = "scripted"

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls: list[dict] = []

    async def solve_mcq(
        self,
        image_bytes: bytes,
        mime_type: str,
        *,
        quality: str = "fast",
        temperature: float = 0.0,
    ) -> MCQResult:
        idx = len(self.calls)
        self.calls.append({"quality": quality, "temperature": temperature})
        item = self._responses[idx]
        if isinstance(item, Exception):
            raise item
        return MCQResult(
            answer=item,
            model="gemini-3.5-flash-lite",
            provider=self.provider_name,
            key_slot=(idx % 3) + 1,
            latency_ms=100,
            readable=(item != "?"),
            question_summary=f"Summary for {item}",
            reasoning=f"Reason for {item} at t={temperature}",
        )

    def health_info(self):
        return {"provider": self.provider_name, "model": "gemini-3.5-flash-lite"}


class TestConsensusSolver(unittest.TestCase):
    def test_round1_unanimous_stops_after_three_calls_with_varied_temps(self):
        adapter = ScriptedAdapter(["B", "B", "B", "A", "A", "A"])
        solver = ConsensusSolver(adapter)

        res = asyncio.run(solver.solve(b"img", "image/jpeg"))
        self.assertEqual(res.answer, "B")
        self.assertTrue(res.converged)
        self.assertEqual(res.rounds, 1)
        self.assertEqual(res.winner_votes, 3)
        self.assertEqual(res.total_votes, 3)
        self.assertEqual(len(adapter.calls), 3)
        self.assertEqual(
            [c["temperature"] for c in adapter.calls],
            [0.1, 0.5, 0.8],
        )
        # Picks lowest-temperature reasoning
        self.assertIn("t=0.1", res.reasoning)

    def test_round1_two_of_three_converges(self):
        adapter = ScriptedAdapter(["A", "C", "A"])
        solver = ConsensusSolver(adapter)

        res = asyncio.run(solver.solve(b"img", "image/jpeg"))
        self.assertEqual(res.answer, "A")
        self.assertTrue(res.converged)
        self.assertEqual(res.rounds, 1)
        self.assertEqual(res.winner_votes, 2)
        self.assertEqual(res.total_votes, 3)

    def test_round1_early_unreadable_two_of_three_returns_question_mark(self):
        adapter = ScriptedAdapter(["?", "B", "?", "B", "B", "B"])
        solver = ConsensusSolver(adapter)

        res = asyncio.run(solver.solve(b"img", "image/jpeg"))
        self.assertEqual(res.answer, "?")
        self.assertFalse(res.converged)
        self.assertEqual(res.rounds, 1)
        self.assertEqual(res.reason_code, "round1_unreadable")
        self.assertEqual(len(adapter.calls), 3)

    def test_round2_three_of_six_converges(self):
        adapter = ScriptedAdapter(["A", "B", "C", "B", "B", "D"])
        solver = ConsensusSolver(adapter)

        res = asyncio.run(solver.solve(b"img", "image/jpeg"))
        self.assertEqual(res.answer, "B")
        self.assertTrue(res.converged)
        self.assertEqual(res.rounds, 2)
        self.assertEqual(res.winner_votes, 3)
        self.assertEqual(res.total_votes, 6)
        self.assertEqual(len(adapter.calls), 6)
        self.assertEqual(
            [c["temperature"] for c in adapter.calls],
            [0.1, 0.5, 0.8, 0.2, 0.6, 0.9],
        )

    def test_round2_no_convergence_returns_question_mark(self):
        adapter = ScriptedAdapter(["A", "B", "C", "A", "B", "D"])
        solver = ConsensusSolver(adapter)

        res = asyncio.run(solver.solve(b"img", "image/jpeg"))
        self.assertEqual(res.answer, "?")
        self.assertFalse(res.converged)
        self.assertEqual(res.rounds, 2)
        self.assertEqual(res.winner_votes, 0)
        self.assertEqual(res.reason_code, "round2_no_consensus")

    def test_round2_unreadable_majority_returns_question_mark(self):
        adapter = ScriptedAdapter(["A", "B", "?", "?", "?", "?"])
        solver = ConsensusSolver(adapter)

        res = asyncio.run(solver.solve(b"img", "image/jpeg"))
        self.assertEqual(res.answer, "?")
        self.assertFalse(res.converged)
        self.assertEqual(res.reason_code, "round2_unreadable")

    def test_round2_three_three_tie_returns_question_mark(self):
        tie_ab = [
            VoteRecord(answer=ans, temperature=0.5, round_num=1)
            for ans in ("A", "A", "A", "B", "B", "B")
        ]
        ans, converged, win_votes, code = evaluate_round2(tie_ab)
        self.assertEqual(ans, "?")
        self.assertFalse(converged)
        self.assertEqual(win_votes, 0)
        self.assertEqual(code, "round2_tie")

        tie_a_unknown = [
            VoteRecord(answer=ans, temperature=0.5, round_num=1)
            for ans in ("A", "A", "A", "?", "?", "?")
        ]
        ans2, converged2, _, code2 = evaluate_round2(tie_a_unknown)
        self.assertEqual(ans2, "?")
        self.assertFalse(converged2)
        self.assertEqual(code2, "round2_tie")

    def test_partial_error_still_allows_two_of_three_convergence(self):
        adapter = ScriptedAdapter([RuntimeError("timeout"), "C", "C"])
        solver = ConsensusSolver(adapter)

        res = asyncio.run(solver.solve(b"img", "image/jpeg"))
        self.assertEqual(res.answer, "C")
        self.assertTrue(res.converged)
        self.assertEqual(res.winner_votes, 2)

    def test_all_round1_errors_propagates_llm_error(self):
        err = LLMAllKeysExhaustedError("all keys rate limited")
        adapter = ScriptedAdapter([err, err, err])
        solver = ConsensusSolver(adapter)

        with self.assertRaises(LLMAllKeysExhaustedError):
            asyncio.run(solver.solve(b"img", "image/jpeg"))


if __name__ == "__main__":
    unittest.main()
