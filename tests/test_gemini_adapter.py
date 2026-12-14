import asyncio
import unittest
from types import SimpleNamespace

from app.llm.base import LLMAllKeysExhaustedError
from app.llm.gemini_adapter import (
    GeminiMCQAdapter,
    normalize_mcq_answer,
    parse_mcq_response,
)
from app.llm.key_pool import APIKeyPool


class FakeRateLimitError(Exception):
    def __init__(self, message: str = "429 RESOURCE_EXHAUSTED"):
        super().__init__(message)
        self.code = 429


class FakeAuthError(Exception):
    def __init__(self, message: str = "403 API_KEY_INVALID"):
        super().__init__(message)
        self.code = 403


class FakeModelsAPI:
    def __init__(self, handler):
        self._handler = handler

    async def generate_content(self, *, model, contents, config):
        return await self._handler(model=model, contents=contents, config=config)


class FakeGenAIClient:
    def __init__(self, handler):
        self.aio = SimpleNamespace(models=FakeModelsAPI(handler))


def stub_payload_builder(image_bytes: bytes, mime_type: str, temperature: float = 0.0):
    return [image_bytes, mime_type], {"temperature": temperature}


class TestAnswerNormalization(unittest.TestCase):
    def test_clean_json_outputs(self):
        self.assertEqual(normalize_mcq_answer('{"answer": "A"}'), "A")
        self.assertEqual(normalize_mcq_answer('{"answer": "a, b"}'), "A,B")
        self.assertEqual(normalize_mcq_answer('{"answer": "3, 1"}'), "1,3")
        self.assertEqual(normalize_mcq_answer('{"answer": ["c", "a"]}'), "A,C")
        self.assertEqual(normalize_mcq_answer('{"answer": "?"}'), "?")

    def test_noisy_and_fenced_outputs(self):
        self.assertEqual(normalize_mcq_answer('```json\n{"answer": "B)"}\n```'), "B")
        self.assertEqual(normalize_mcq_answer("Option C"), "C")
        self.assertEqual(normalize_mcq_answer("Options A and D"), "A,D")
        self.assertEqual(normalize_mcq_answer("B) Some option text"), "B")
        self.assertEqual(normalize_mcq_answer("2 4"), "2,4")
        self.assertEqual(normalize_mcq_answer(""), "?")

    def test_structured_cot_and_unreadable_guard(self):
        good = (
            '{"readable": true, "question_summary": "Sum of 2+2", '
            '"reasoning": "2+2 equals 4 which is B", "answer": "B"}'
        )
        ans, readable, summary, reasoning = parse_mcq_response(good)
        self.assertEqual(ans, "B")
        self.assertTrue(readable)
        self.assertEqual(summary, "Sum of 2+2")
        self.assertIn("equals 4", reasoning)

        # Even if model put a letter in answer, readable=false must force '?'
        blurry = (
            '{"readable": false, "question_summary": "", '
            '"reasoning": "Top question line is too blurry", "answer": "A"}'
        )
        ans2, readable2, _, reasoning2 = parse_mcq_response(blurry)
        self.assertEqual(ans2, "?")
        self.assertFalse(readable2)
        self.assertIn("blurry", reasoning2)


class TestGeminiMCQAdapter(unittest.TestCase):
    def test_rotates_keys_round_robin_across_requests(self):
        seen_keys: list[str] = []

        def factory(api_key: str):
            async def handler(**kwargs):
                seen_keys.append(api_key)
                return SimpleNamespace(text='{"answer": "B"}')

            return FakeGenAIClient(handler)

        pool = APIKeyPool(["key-1", "key-2", "key-3"])
        adapter = GeminiMCQAdapter(
            pool,
            model_name="gemini-3.5-flash-lite",
            client_factory=factory,
            payload_builder=stub_payload_builder,
        )

        async def run():
            results = []
            for _ in range(4):
                results.append(await adapter.solve_mcq(b"img", "image/jpeg"))
            return results

        results = asyncio.run(run())
        self.assertEqual(seen_keys, ["key-1", "key-2", "key-3", "key-1"])
        self.assertEqual([r.key_slot for r in results], [1, 2, 3, 1])
        self.assertTrue(all(r.answer == "B" for r in results))

    def test_automatic_failover_on_429_within_same_request(self):
        calls: list[str] = []

        def factory(api_key: str):
            async def handler(**kwargs):
                calls.append(api_key)
                if api_key == "key-1":
                    raise FakeRateLimitError()
                return SimpleNamespace(text='{"answer": "A,C"}')

            return FakeGenAIClient(handler)

        pool = APIKeyPool(["key-1", "key-2", "key-3"])
        adapter = GeminiMCQAdapter(
            pool,
            client_factory=factory,
            payload_builder=stub_payload_builder,
        )

        result = asyncio.run(adapter.solve_mcq(b"img", "image/jpeg"))
        self.assertEqual(calls, ["key-1", "key-2"])
        self.assertEqual(result.key_slot, 2)
        self.assertEqual(result.answer, "A,C")

        stats = pool.stats()
        self.assertFalse(stats["slots"][0]["healthy"])
        self.assertTrue(stats["slots"][1]["healthy"])

    def test_raises_when_all_keys_fail(self):
        def factory(api_key: str):
            async def handler(**kwargs):
                if api_key == "key-1":
                    raise FakeRateLimitError()
                raise FakeAuthError()

            return FakeGenAIClient(handler)

        pool = APIKeyPool(["key-1", "key-2"])
        adapter = GeminiMCQAdapter(
            pool,
            client_factory=factory,
            payload_builder=stub_payload_builder,
        )

        with self.assertRaises(LLMAllKeysExhaustedError):
            asyncio.run(adapter.solve_mcq(b"img", "image/jpeg"))

    def test_passes_temperature_without_changing_model(self):
        seen: list[tuple[str, float]] = []

        def factory(api_key: str):
            async def handler(*, model, contents, config):
                seen.append((model, config["temperature"]))
                return SimpleNamespace(
                    text='{"readable": true, "question_summary": "Q", "reasoning": "R", "answer": "C"}'
                )

            return FakeGenAIClient(handler)

        pool = APIKeyPool(["k1", "k2"])
        adapter = GeminiMCQAdapter(
            pool,
            model_name="gemini-3.5-flash-lite",
            client_factory=factory,
            payload_builder=stub_payload_builder,
        )

        r1 = asyncio.run(adapter.solve_mcq(b"img", "image/jpeg", temperature=0.1))
        r2 = asyncio.run(adapter.solve_mcq(b"img", "image/jpeg", temperature=0.8))
        self.assertEqual(
            seen,
            [("gemini-3.5-flash-lite", 0.1), ("gemini-3.5-flash-lite", 0.8)],
        )
        self.assertEqual((r1.key_slot, r2.key_slot), (1, 2))
        self.assertEqual(r2.model, "gemini-3.5-flash-lite")


if __name__ == "__main__":
    unittest.main()
