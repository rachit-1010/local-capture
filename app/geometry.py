from __future__ import annotations

import json
import math
from typing import Sequence


class GeometryValidationError(ValueError):
    """Raised when screen warp corner geometry is invalid or degenerate."""


def parse_corners_json(raw: str | None) -> list[tuple[float, float]] | None:
    """
    Parse 4 normalized [x, y] corner coordinates (TL, TR, BR, BL) from a JSON string.
    Returns None when raw is empty.
    """
    if not raw or not raw.strip():
        return None
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise GeometryValidationError(f"Invalid corners JSON: {exc}") from exc

    if not isinstance(parsed, list) or len(parsed) != 4:
        raise GeometryValidationError("corners must be a JSON array of 4 [x, y] points.")

    points: list[tuple[float, float]] = []
    for item in parsed:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise GeometryValidationError("Each corner must be a [x, y] pair.")
        try:
            x = float(item[0])
            y = float(item[1])
        except (TypeError, ValueError) as exc:
            raise GeometryValidationError("Corner coordinates must be numeric.") from exc
        if not (math.isfinite(x) and math.isfinite(y)):
            raise GeometryValidationError("Corner coordinates must be finite numbers.")
        if not (-0.25 <= x <= 1.25 and -0.25 <= y <= 1.25):
            raise GeometryValidationError("Corner coordinates out of normalized range.")
        points.append((x, y))

    # Reject near-zero-area degenerate quads (shoelace area in normalized units)
    area = 0.0
    for i in range(4):
        x1, y1 = points[i]
        x2, y2 = points[(i + 1) % 4]
        area += x1 * y2 - x2 * y1
    if abs(area) * 0.5 < 0.005:
        raise GeometryValidationError("Selected screen corners cover too small an area.")

    return points


def _solve_linear_8x8(matrix: list[list[float]], rhs: list[float]) -> tuple[float, ...]:
    """Solve an 8x8 linear system using Gaussian elimination with partial pivoting."""
    n = 8
    aug = [row[:] + [rhs[i]] for i, row in enumerate(matrix)]

    for col in range(n):
        pivot_row = max(range(col, n), key=lambda r: abs(aug[r][col]))
        if abs(aug[pivot_row][col]) < 1e-10:
            raise GeometryValidationError("Corner geometry is collinear or singular.")
        if pivot_row != col:
            aug[col], aug[pivot_row] = aug[pivot_row], aug[col]

        pivot = aug[col][col]
        for j in range(col, n + 1):
            aug[col][j] /= pivot

        for r in range(n):
            if r == col:
                continue
            factor = aug[r][col]
            if factor != 0.0:
                for j in range(col, n + 1):
                    aug[r][j] -= factor * aug[col][j]

    return tuple(aug[i][n] for i in range(n))


def compute_perspective_coeffs(
    dst_points: Sequence[tuple[float, float]],
    src_points: Sequence[tuple[float, float]],
) -> tuple[float, ...]:
    """
    Compute the 8 coefficients (a, b, c, d, e, f, g, h) for Pillow's
    `Image.Transform.PERSPECTIVE` mapping destination (x, y) -> source (X, Y):
        X = (a*x + b*y + c) / (g*x + h*y + 1)
        Y = (d*x + e*y + f) / (g*x + h*y + 1)
    """
    if len(dst_points) != 4 or len(src_points) != 4:
        raise GeometryValidationError(
            "Exactly 4 corner points are required for perspective transform."
        )

    matrix: list[list[float]] = []
    rhs: list[float] = []
    for (x, y), (X, Y) in zip(dst_points, src_points):
        matrix.append([x, y, 1.0, 0.0, 0.0, 0.0, -X * x, -X * y])
        rhs.append(X)
        matrix.append([0.0, 0.0, 0.0, x, y, 1.0, -Y * x, -Y * y])
        rhs.append(Y)

    return _solve_linear_8x8(matrix, rhs)


def target_dewarp_size(
    src_points: Sequence[tuple[float, float]],
    max_dimension: int,
) -> tuple[int, int]:
    """
    Choose output rectangle size for a dewarped monitor screen.

    Steep upward phone angles severely squash vertical height, so landscape monitors
    are rectified to a clean 16:10 canvas rather than keeping the foreshortened height.
    Portrait frames rectify to 10:14.
    """
    tl, tr, br, bl = src_points
    avg_w = 0.5 * (
        math.hypot(tr[0] - tl[0], tr[1] - tl[1])
        + math.hypot(br[0] - bl[0], br[1] - bl[1])
    )
    avg_h = 0.5 * (
        math.hypot(bl[0] - tl[0], bl[1] - tl[1])
        + math.hypot(br[0] - tr[0], br[1] - tr[1])
    )

    if avg_h > avg_w * 1.2:
        out_h = max_dimension
        out_w = max(320, int(round(out_h * 0.72)))
        return out_w, out_h

    out_w = max_dimension
    out_h = max(320, int(round(out_w / 1.6)))
    return out_w, out_h
