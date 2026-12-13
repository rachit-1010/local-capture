from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image, ImageOps, UnidentifiedImageError

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
    HEIF_ENABLED = True
except ImportError:
    HEIF_ENABLED = False


class ImageValidationError(ValueError):
    """Raised when an uploaded image cannot be accepted or decoded."""


@dataclass(frozen=True)
class ProcessedImage:
    data: bytes
    mime_type: str
    width: int
    height: int
    original_bytes: int
    processed_bytes: int


def process_uploaded_image(
    raw_bytes: bytes,
    *,
    max_bytes: int = 10 * 1024 * 1024,
    max_dimension: int = 1600,
    jpeg_quality: int = 88,
) -> ProcessedImage:
    """
    Normalize an iPhone/browser image for fast, reliable vision LLM inference:
      1. Enforce size limit before decoding.
      2. Auto-apply EXIF orientation so rotated phone shots are upright.
      3. Convert to RGB (flattening alpha onto white if needed).
      4. Downscale only if longest edge exceeds max_dimension (preserving aspect ratio).
      5. Re-encode to clean JPEG.
    """
    if not raw_bytes:
        raise ImageValidationError("Uploaded image is empty.")

    if len(raw_bytes) > max_bytes:
        limit_mb = max_bytes / (1024 * 1024)
        raise ImageValidationError(
            f"Image exceeds maximum allowed size of {limit_mb:.1f} MB."
        )

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            # Correct iPhone camera EXIF rotation before reading dimensions
            img = ImageOps.exif_transpose(img)

            # Flatten transparency onto white background if present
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
    )
