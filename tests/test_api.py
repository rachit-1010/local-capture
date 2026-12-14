import io
import unittest

try:
    from fastapi.testclient import TestClient
    from PIL import Image

    from app.config import Settings
    from app.llm.base import LLMAdapter, MCQResult
    from app.main import create_app

    HAS_WEB_DEPS = True
except ImportError:
    HAS_WEB_DEPS = False


if HAS_WEB_DEPS:

    class FakeAdapter(LLMAdapter):
        provider_name = "fake"

        async def solve_mcq(
            self,
            image_bytes: bytes,
            mime_type: str,
            *,
            quality: str = "fast",
            temperature: float = 0.0,
        ) -> MCQResult:
            return MCQResult(
                answer="A,C",
                model="gemini-3.8-flash" if quality == "strong" else "gemini-3.5-flash-lite",
                provider="fake",
                key_slot=2,
                latency_ms=145,
                readable=True,
                question_summary="Sample question",
                reasoning="A and C are correct.",
            )

        def health_info(self):
            return {
                "provider": "fake",
                "model": "gemini-3.5-flash-lite",
                "strong_model": "gemini-3.8-flash",
                "keys_configured": 3,
                "keys_healthy": 3,
            }


@unittest.skipUnless(HAS_WEB_DEPS, "FastAPI/httpx/Pillow not installed in this environment")
class TestAPI(unittest.TestCase):
    def setUp(self):
        settings = Settings(
            access_token="secret-passcode",
            gemini_api_keys=("k1", "k2", "k3"),
        )
        self.app = create_app(settings=settings, adapter=FakeAdapter())
        self.client = TestClient(self.app)

    def _sample_jpeg(self) -> bytes:
        img = Image.new("RGB", (640, 480), color=(20, 20, 20))
        buf = io.BytesIO()
        img.save(buf, format="JPEG")
        return buf.getvalue()

    def test_health_is_public(self):
        res = self.client.get("/health")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["status"], "ok")
        self.assertEqual(body["keys_configured"], 3)

    def test_auth_rejects_missing_or_wrong_token(self):
        self.assertEqual(self.client.get("/api/auth/verify").status_code, 401)
        self.assertEqual(
            self.client.get(
                "/api/auth/verify", headers={"X-Access-Token": "wrong"}
            ).status_code,
            401,
        )

    def test_auth_and_capture_succeed_with_valid_token(self):
        headers = {"X-Access-Token": "secret-passcode"}
        self.assertEqual(
            self.client.get("/api/auth/verify", headers=headers).status_code, 200
        )

        res = self.client.post(
            "/api/capture",
            headers=headers,
            files={"file": ("shot.jpg", self._sample_jpeg(), "image/jpeg")},
            data={
                "quality": "strong",
                "corners": "[[0.1,0.1],[0.9,0.1],[0.95,0.9],[0.05,0.9]]",
            },
        )
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual(body["answer"], "A,C")
        self.assertTrue(body["converged"])
        self.assertEqual(body["consensus"]["winner_votes"], 3)
        self.assertEqual(body["consensus"]["total_votes"], 3)
        self.assertEqual(body["model"], "gemini-3.8-flash")
        self.assertTrue(body["dewarped"])

        last = self.client.get("/api/last-image", headers=headers)
        self.assertEqual(last.status_code, 200)
        self.assertEqual(last.headers.get("x-image-dewarped"), "1")


if __name__ == "__main__":
    unittest.main()
