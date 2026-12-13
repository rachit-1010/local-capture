import unittest

from app.llm.key_pool import APIKeyPool


class FakeClock:
    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class TestAPIKeyPool(unittest.TestCase):
    def test_round_robin_across_three_keys(self):
        clock = FakeClock()
        pool = APIKeyPool(["k1", "k2", "k3"], clock=clock)

        first_slots = [pool.get_attempt_order()[0].index for _ in range(6)]
        self.assertEqual(first_slots, [1, 2, 3, 1, 2, 3])

    def test_rate_limited_key_is_deprioritized_until_cooldown_expires(self):
        clock = FakeClock()
        pool = APIKeyPool(
            ["k1", "k2", "k3"],
            default_cooldown_seconds=60.0,
            clock=clock,
        )

        # Put key #1 in cooldown
        pool.mark_rate_limited(1, "429 RESOURCE_EXHAUSTED")

        # Next attempts should prefer healthy keys (#2, #3) before cooled key #1
        order1 = [s.index for s in pool.get_attempt_order()]
        self.assertEqual(order1, [2, 3, 1])

        order2 = [s.index for s in pool.get_attempt_order()]
        self.assertEqual(order2, [2, 3, 1])

        order3 = [s.index for s in pool.get_attempt_order()]
        self.assertEqual(order3, [3, 2, 1])

        # Once cooldown passes, key #1 is healthy again
        clock.advance(61.0)
        stats = pool.stats()
        self.assertEqual(stats["keys_healthy"], 3)
        self.assertTrue(stats["slots"][0]["healthy"])

    def test_all_keys_in_cooldown_sorted_by_soonest_expiry(self):
        clock = FakeClock()
        pool = APIKeyPool(["k1", "k2", "k3"], clock=clock)

        pool.mark_rate_limited(1, "429", cooldown_seconds=90)
        pool.mark_rate_limited(2, "429", cooldown_seconds=20)
        pool.mark_rate_limited(3, "429", cooldown_seconds=50)

        order = [s.index for s in pool.get_attempt_order()]
        self.assertEqual(order, [2, 3, 1])

    def test_stats_never_leak_raw_api_keys(self):
        secret = "AIzaSySUPER_SECRET_KEY_VALUE"
        pool = APIKeyPool([secret])
        stats_text = str(pool.stats())
        self.assertNotIn(secret, stats_text)


if __name__ == "__main__":
    unittest.main()
