import io
import unittest

try:
    from PIL import Image
    from app.image_utils import ImageValidationError, process_uploaded_image

    HAS_PIL = True
except ImportError:
    HAS_PIL = False


@unittest.skipUnless(HAS_PIL, "Pillow not installed in this environment")
class TestImageUtils(unittest.TestCase):
    def _make_png(self, size=(2400, 1200), mode="RGBA") -> bytes:
        img = Image.new(mode, size, color=(40, 120, 200, 255) if mode == "RGBA" else (40, 120, 200))
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

    def test_downscales_and_converts_rgba_to_jpeg(self):
        raw = self._make_png(size=(2400, 1200), mode="RGBA")
        processed = process_uploaded_image(raw, max_dimension=1600, jpeg_quality=85)

        self.assertEqual(processed.mime_type, "image/jpeg")
        self.assertEqual(processed.width, 1600)
        self.assertEqual(processed.height, 800)
        self.assertGreater(processed.processed_bytes, 0)

    def test_rejects_oversized_payload(self):
        raw = b"0" * 2048
        with self.assertRaises(ImageValidationError):
            process_uploaded_image(raw, max_bytes=1024)

    def test_rejects_corrupt_image(self):
        with self.assertRaises(ImageValidationError):
            process_uploaded_image(b"not an image")


if __name__ == "__main__":
    unittest.main()
