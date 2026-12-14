from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"


def load_env_file(env_path: Path) -> None:
    """Load key=value pairs from a .env file without overwriting existing env vars."""
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def parse_api_keys(environ: dict[str, str] | None = None) -> list[str]:
    """
    Collect Gemini API keys in priority order:
      1. GEMINI_API_KEYS (comma/newline/semicolon-separated)
      2. GEMINI_API_KEY_1, GEMINI_API_KEY_2, GEMINI_API_KEY_3, ...
      3. GEMINI_API_KEY / GOOGLE_API_KEY fallback
    Deduplicates while preserving order.
    """
    env = os.environ if environ is None else environ
    keys: list[str] = []

    raw_multi = env.get("GEMINI_API_KEYS", "")
    if raw_multi:
        normalized = raw_multi.replace("\n", ",").replace(";", ",")
        for part in normalized.split(","):
            cleaned = part.strip()
            if cleaned and cleaned not in keys:
                keys.append(cleaned)

    # Support numbered env vars (handy in Coolify UI): GEMINI_API_KEY_1..10
    for idx in range(1, 11):
        val = env.get(f"GEMINI_API_KEY_{idx}", "").strip()
        if val and val not in keys:
            keys.append(val)

    for single_var in ("GEMINI_API_KEY", "GOOGLE_API_KEY"):
        val = env.get(single_var, "").strip()
        if val and val not in keys:
            keys.append(val)

    return keys


@dataclass(frozen=True)
class Settings:
    llm_provider: str = "gemini"
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_strong_model: str = "gemini-3.8-flash"
    gemini_api_keys: tuple[str, ...] = field(default_factory=tuple)
    access_token: str = ""
    key_cooldown_seconds: float = 60.0
    auth_error_cooldown_seconds: float = 300.0
    max_image_bytes: int = 10 * 1024 * 1024  # 10 MB
    max_image_dimension: int = 1600
    jpeg_quality: int = 90
    max_output_tokens: int = 768
    llm_timeout_seconds: float = 35.0
    cors_origins: tuple[str, ...] = field(default_factory=tuple)

    @classmethod
    def from_env(cls, load_dotenv: bool = True) -> "Settings":
        if load_dotenv:
            load_env_file(BASE_DIR / ".env")

        keys = tuple(parse_api_keys())
        raw_cors = os.environ.get("CORS_ORIGINS", "").strip()
        cors_origins = tuple(
            origin.strip() for origin in raw_cors.split(",") if origin.strip()
        )

        return cls(
            llm_provider=os.environ.get("LLM_PROVIDER", "gemini").strip().lower(),
            gemini_model=os.environ.get("GEMINI_MODEL", "gemini-3.5-flash-lite").strip(),
            gemini_strong_model=os.environ.get(
                "GEMINI_STRONG_MODEL", "gemini-3.8-flash"
            ).strip(),
            gemini_api_keys=keys,
            access_token=os.environ.get("APP_ACCESS_TOKEN", "").strip(),
            key_cooldown_seconds=float(os.environ.get("KEY_COOLDOWN_SECONDS", "60")),
            auth_error_cooldown_seconds=float(
                os.environ.get("AUTH_ERROR_COOLDOWN_SECONDS", "300")
            ),
            max_image_bytes=int(
                os.environ.get("MAX_IMAGE_BYTES", str(10 * 1024 * 1024))
            ),
            max_image_dimension=int(os.environ.get("MAX_IMAGE_DIMENSION", "1600")),
            jpeg_quality=int(os.environ.get("JPEG_QUALITY", "90")),
            max_output_tokens=int(os.environ.get("MAX_OUTPUT_TOKENS", "768")),
            llm_timeout_seconds=float(os.environ.get("LLM_TIMEOUT_SECONDS", "35")),
            cors_origins=cors_origins,
        )
