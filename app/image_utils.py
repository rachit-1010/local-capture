from __future__ import annotations

import io
from dataclasses import dataclass
from typing import Sequence

from PIL import Image, ImageFilter, ImageOps, UnidentifiedImageError

from app.geometry import (
    GeometryValidationError,
    compute_perspective_coeffs,
    parse_corners_json,
    target_dewarp_size,
)

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
    HEIF_ENABLED = True
except ImportError:
    HEIF_ENABLED = False


class ImageValidationError(ValueError):
    """Raised when an uploaded image or warp geometry cannot be accepted or decoded."""


@dataclass(frozen=True)
class ProcessedImage:
    data: bytes
    mime_type: str
    width: int
    height: int
    original_bytes: int
    processed_bytes: int
    dewarped: bool = False


def dewarp_screen_image(
    img: Image.Image,
    normalized_corners: Sequence[tuple[float, float]],
    *,
    max_dimension: int = 1600,
) -> Image.Image:
    """
    Rectify a 4-corner screen quadrilateral (TL, TR, BR, BL in normalized 0..1 coords)
    into a flat, upright rectangle and apply mild contrast + text sharpening.
    """
    width, height = img.size
    src_points = [(x * width, y * height) for x, y in normalized_corners]
    out_w, out_h = target_dewarp_size(src_points, max_dimension)
    dst_points = [
        (0.0, 0.0),
        (float(out_w), 0.0),
        (float(out_w), float(out_h)),
        (0.0, float(out_h)),
    ]

    try:
        coeffs = compute_perspective_coeffs(dst_points, src_points)
    except GeometryValidationError as exc:
        raise ImageValidationError(str(exc)) from exc

    warped = img.transform(
        (out_w, out_h),
        Image.Transform.PERSPECTIVE,
        coeffs,
        resample=Image.Resampling.BICUBIC,
    )

    # Gently recover contrast lost at steep LCD viewing angles & sharpen distant text
    warped = ImageOps.autocontrast(warped, cutoff=0.5)
    warped = warped.filter(ImageFilter.UnsharpMask(radius=1.2, percent=135, threshold=3))
    return warped


def process_uploaded_image(
    raw_bytes: bytes,
    *,
    max_bytes: int = 10 * 1024 * 1024,
    max_dimension: int = 1600,
    jpeg_quality: int = 90,
    corners: Sequence[tuple[float, float]] | None = None,
) -> ProcessedImage:
    """
    Normalize an iPhone/browser image for fast, reliable vision LLM inference:
      1. Enforce size limit before decoding.
      2. Auto-apply EXIF orientation so rotated phone shots are upright.
      3. Convert to RGB (flattening alpha onto white if needed).
      4. If 4 screen corners are supplied, perform perspective dewarp + gentle text
         sharpening into a flat monitor rectangle; otherwise cap longest edge cleanly.
      5. Re-encode to high-quality JPEG.
    """
    if not raw_bytes:
        raise ImageValidationError("Uploaded image is empty.")

    if len(raw_bytes) > max_bytes:
        limit_mb = max_bytes / (1024 * 1024)
        raise ImageValidationError(
            f"Image exceeds maximum allowed size of {limit_mb:.1f} MB."
        )

    dewarped = False
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img = ImageOps.exif_transpose(img)

            if img.mode in ("RGBA", "LA") or (
                img.mode == "P" and "transparency" in img.info
            ):
                rgba = img.convert("RGBA")
                background = Image.new("RGB", rgba.size, (255, 255, 255))
                background.paste(rgba, mask=rgba.split()[3])
                img = background
            elif img.mode != "RGB":
                img = img.convert("RGB")

            width, height = img.size
            if width <= 0 or height <= 0:
                raise ImageValidationError("Image has invalid dimensions.")

            if corners is not None:
                img = dewarp_screen_image(
                    img,
                    corners,
                    max_dimension=max_dimension,
                )
                width, height = img.size
                dewarped = True
            else:
                longest = max(width, height)
                if longest > max_dimension:
                    scale = max_dimension / float(longest)
                    new_size = (
                        max(1, int(round(width * scale))),
                        max(1, int(round(height * scale))),
                    )
                    img = img.resize(new_size, Image.Resampling.LANCZOS)
                    width, height = img.size

            out = io.BytesIO()
            img.save(
                out,
                format="JPEG",
                quality=max(50, min(95, jpeg_quality)),
                optimize=True,
            )
            processed_bytes = out.getvalue()

    except ImageValidationError:
        raise
    except (UnidentifiedImageError, OSError) as exc:
        raise ImageValidationError(f"Unsupported or corrupted image file: {exc}") from exc

    return ProcessedImage(
        data=processed_bytes,
        mime_type="image/jpeg",
        width=width,
        height=height,
        original_bytes=len(raw_bytes),
        processed_bytes=len(processed_bytes),
        dewarped=dewarped,
    )


__all__ = [
    "GeometryValidationError",
    "HEIF_ENABLED",
    "ImageValidationError",
    "ProcessedImage",
    "compute_perspective_coeffs",
    "dewarp_screen_image",
    "parse_corners_json",
    "process_uploaded_image",
    "target_dewarp_size",
]
