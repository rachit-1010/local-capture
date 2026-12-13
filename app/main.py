from __future__ import annotations

import logging
import secrets
from typing import Any

from fastapi import Depends, FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from app.config import STATIC_DIR, Settings
from app.image_utils import ImageValidationError, process_uploaded_image
from app.llm import LLMAdapter, LLMAllKeysExhaustedError, LLMError, create_llm_adapter

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    adapter: LLMAdapter | None = None,
) -> FastAPI:
    cfg = settings or Settings.from_env()
    if not cfg.access_token:
        raise RuntimeError(
            "APP_ACCESS_TOKEN is required. Set a static passcode/token in your environment."
        )

    llm_adapter = adapter or create_llm_adapter(cfg)

    app = FastAPI(
        title="Local Capture Aid — Phone MCQ",
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.settings = cfg
    app.state.llm_adapter = llm_adapter

    if cfg.cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=list(cfg.cors_origins),
            allow_credentials=False,
            allow_methods=["GET", "POST"],
            allow_headers=["X-Access-Token", "Authorization", "Content-Type"],
        )

    @app.middleware("http")
    async def security_headers_middleware(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Permissions-Policy", "camera=(self)")
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    def verify_access_token(
        x_access_token: str | None = Header(default=None, alias="X-Access-Token"),
        authorization: str | None = Header(default=None, alias="Authorization"),
    ) -> None:
        candidate = (x_access_token or "").strip()
        if not candidate and authorization:
            parts = authorization.strip().split(" ", 1)
            if len(parts) == 2 and parts[0].lower() == "bearer":
                candidate = parts[1].strip()

        if not candidate or not secrets.compare_digest(candidate, cfg.access_token):
            raise HTTPException(status_code=401, detail="Invalid or missing passcode.")

    @app.get("/health")
    async def health() -> dict[str, Any]:
        info = llm_adapter.health_info()
        return {
            "status": "ok",
            "provider": info.get("provider"),
            "model": info.get("model"),
            "keys_configured": info.get("keys_configured"),
            "keys_healthy": info.get("keys_healthy"),
        }

    @app.get("/api/auth/verify", dependencies=[Depends(verify_access_token)])
    async def auth_verify() -> dict[str, Any]:
        info = llm_adapter.health_info()
        return {
            "authenticated": True,
            "provider": info.get("provider"),
            "model": info.get("model"),
            "keys_configured": info.get("keys_configured"),
            "keys_healthy": info.get("keys_healthy"),
        }

    @app.get("/api/status", dependencies=[Depends(verify_access_token)])
    async def api_status() -> dict[str, Any]:
        return llm_adapter.health_info()

    @app.post("/api/capture", dependencies=[Depends(verify_access_token)])
    async def capture_and_solve(file: UploadFile = File(...)) -> JSONResponse:
        if file.content_type and not (
            file.content_type.startswith("image/")
            or file.content_type == "application/octet-stream"
        ):
            raise HTTPException(
                status_code=400,
                detail="Invalid upload type. Please send an image file.",
            )

        raw_bytes = await file.read()
        try:
            processed = process_uploaded_image(
                raw_bytes,
                max_bytes=cfg.max_image_bytes,
                max_dimension=cfg.max_image_dimension,
                jpeg_quality=cfg.jpeg_quality,
            )
        except ImageValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        try:
            result = await llm_adapter.solve_mcq(processed.data, processed.mime_type)
        except LLMAllKeysExhaustedError as exc:
            logger.error("All LLM keys exhausted: %s", exc)
            raise HTTPException(
                status_code=503,
                detail="All API keys are temporarily unavailable or rate-limited. Try again shortly.",
            ) from exc
        except LLMError as exc:
            logger.error("LLM error: %s", exc)
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        return JSONResponse(
            content={
                "answer": result.answer,
                "model": result.model,
                "provider": result.provider,
                "key_slot": result.key_slot,
                "latency_ms": result.latency_ms,
                "image": {
                    "width": processed.width,
                    "height": processed.height,
                    "bytes": processed.processed_bytes,
                },
            }
        )

    @app.get("/")
    async def serve_index():
        index_path = STATIC_DIR / "index.html"
        if not index_path.is_file():
            raise HTTPException(status_code=404, detail="Frontend not found.")
        return FileResponse(index_path, headers={"Cache-Control": "no-store"})

    @app.get("/manifest.webmanifest")
    async def serve_manifest():
        manifest_path = STATIC_DIR / "manifest.webmanifest"
        if not manifest_path.is_file():
            raise HTTPException(status_code=404, detail="Manifest not found.")
        return FileResponse(
            manifest_path,
            media_type="application/manifest+json",
            headers={"Cache-Control": "no-cache"},
        )

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    return app


def main() -> None:
    import os
    import uvicorn

    port = int(os.environ.get("PORT", "8000"))
    host = os.environ.get("HOST", "0.0.0.0")
    uvicorn.run(
        "app.main:create_app",
        host=host,
        port=port,
        factory=True,
        workers=1,
    )


if __name__ == "__main__":
    main()
