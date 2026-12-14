import json
import unittest

from app.geometry import (
    GeometryValidationError,
    compute_perspective_coeffs,
    parse_corners_json,
    target_dewarp_size,
)


def apply_homography(coeffs, x: float, y: float) -> tuple[float, float]:
    a, b, c, d, e, f, g, h = coeffs
    denom = g * x + h * y + 1.0
    return (a * x + b * y + c) / denom, (d * x + e * y + f) / denom


class TestGeometry(unittest.TestCase):
    def test_parse_valid_corners(self):
        raw = json.dumps([[0.15, 0.12], [0.85, 0.14], [0.95, 0.88], [0.05, 0.86]])
        pts = parse_corners_json(raw)
        self.assertEqual(len(pts), 4)
        self.assertAlmostEqual(pts[0][0], 0.15)
        self.assertAlmostEqual(pts[2][1], 0.88)

    def test_parse_empty_returns_none(self):
        self.assertIsNone(parse_corners_json(None))
        self.assertIsNone(parse_corners_json("   "))

    def test_parse_rejects_degenerate_and_invalid_corners(self):
        with self.assertRaises(GeometryValidationError):
            parse_corners_json("not-json")
        with self.assertRaises(GeometryValidationError):
            parse_corners_json(json.dumps([[0.1, 0.1], [0.2, 0.2]]))
        # Tiny/degenerate area
        with self.assertRaises(GeometryValidationError):
            parse_corners_json(
                json.dumps([[0.5, 0.5], [0.51, 0.5], [0.51, 0.51], [0.5, 0.51]])
            )
        # Out of bounds
        with self.assertRaises(GeometryValidationError):
            parse_corners_json(
                json.dumps([[-2.0, 0.0], [1.0, 0.0], [1.0, 1.0], [0.0, 1.0]])
            )

    def test_perspective_homography_maps_all_four_corners_accurately(self):
        # Typical upward-looking trapezoid from near the trackpad
        src = [(320.0, 180.0), (1600.0, 195.0), (1850.0, 960.0), (90.0, 940.0)]
        dst = [(0.0, 0.0), (1600.0, 0.0), (1600.0, 1000.0), (0.0, 1000.0)]

        coeffs = compute_perspective_coeffs(dst, src)
        self.assertEqual(len(coeffs), 8)

        for (dx, dy), (sx, sy) in zip(dst, src):
            mapped_x, mapped_y = apply_homography(coeffs, dx, dy)
            self.assertAlmostEqual(mapped_x, sx, places=5)
            self.assertAlmostEqual(mapped_y, sy, places=5)

    def test_target_dewarp_size_landscape_and_portrait(self):
        landscape_src = [(200.0, 100.0), (1400.0, 100.0), (1500.0, 600.0), (100.0, 600.0)]
        self.assertEqual(target_dewarp_size(landscape_src, 1600), (1600, 1000))

        portrait_src = [(200.0, 50.0), (600.0, 50.0), (620.0, 1000.0), (180.0, 1000.0)]
        w, h = target_dewarp_size(portrait_src, 1600)
        self.assertEqual(h, 1600)
        self.assertLess(w, h)


if __name__ == "__main__":
    unittest.main()
