import unittest

from app.config import parse_api_keys


class TestConfig(unittest.TestCase):
    def test_parse_comma_separated_keys_and_dedup(self):
        env = {
            "GEMINI_API_KEYS": " key_a , key_b, key_c , key_a ",
        }
        self.assertEqual(parse_api_keys(env), ["key_a", "key_b", "key_c"])

    def test_parse_numbered_keys(self):
        env = {
            "GEMINI_API_KEY_1": "k1",
            "GEMINI_API_KEY_2": "k2",
            "GEMINI_API_KEY_3": "k3",
        }
        self.assertEqual(parse_api_keys(env), ["k1", "k2", "k3"])

    def test_parse_combined_priority_and_fallback(self):
        env = {
            "GEMINI_API_KEYS": "k1,k2",
            "GEMINI_API_KEY_3": "k3",
            "GEMINI_API_KEY": "k2",
        }
        self.assertEqual(parse_api_keys(env), ["k1", "k2", "k3"])


if __name__ == "__main__":
    unittest.main()
