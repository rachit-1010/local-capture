# Local Capture Aid — Phone MCQ

Single-device iPhone camera-to-answer web app built for fast MCQ solving via `gemini-3.5-flash-lite`, deployed on Coolify at `https://localcapture.rachitshah.dev`.

## Features
- **Same-phone capture & display:** Full-screen rear camera viewfinder (`getUserMedia`) with tap-anywhere capture and a huge, high-contrast option label overlay (`A`, `A,B`, `1`, `1,3`).
- **Unlabeled radio buttons default to letters:** Options without visible letters/numbers default to `A`, `B`, `C`, `D` in reading order.
- **iPhone-tuned capture pipeline:**
  - WYSIWYG framing matching `object-fit: cover` + persisted `1x–3x` zoom (hardware optical zoom when available, clean digital crop otherwise) and rear lens switcher.
  - Client-side resize (`<= 1600px`, JPEG 85%) for ~150–300 KB sub-second uploads.
  - Native iPhone camera fallback (`Photo` button) + server-side Pillow EXIF rotation & HEIC support (`pillow-heif`).
  - Screen Wake Lock (`navigator.wakeLock`) and optional `Dim` preview mode for tabletop use.
- **LLM Adapter Pattern + 3-Key Rotation:**
  - `app/llm/base.py` (`LLMAdapter`), `app/llm/key_pool.py` (`APIKeyPool`), `app/llm/gemini_adapter.py` (`GeminiMCQAdapter`).
  - Uses the modern `google-genai` SDK with isolated per-key clients (async-safe, zero global key state).
  - Round-robin rotation across all configured keys (`#1 → #2 → #3 → #1`) with automatic `429`/quota cooldown and immediate in-request failover.
- **Static passcode protection:** Verified via `X-Access-Token` using `secrets.compare_digest`. Supports entering once on the lock screen or opening `https://localcapture.rachitshah.dev/?token=YOUR_TOKEN` once.

## Environment Variables (Coolify)

Set these in Coolify (or in a local `.env` copied from `.env.example`):

| Variable | Required | Description |
| :--- | :---: | :--- |
| `APP_ACCESS_TOKEN` | Yes | Static passcode/token to unlock the phone UI & API |
| `GEMINI_API_KEYS` | Yes* | Comma-separated Gemini API keys (`key1,key2,key3`) |
| `GEMINI_API_KEY_1..3` | Alt* | Alternative individual variables instead of `GEMINI_API_KEYS` |
| `GEMINI_MODEL` | No | Default: `gemini-3.5-flash-lite` |
| `KEY_COOLDOWN_SECONDS` | No | Cooldown after `429`/quota error (default: `60`) |
| `PORT` | No | Listening port (default: `8000`) |

## Coolify Deployment Settings
- **Repository:** `https://github.com/rachit-1010/local-capture.git`
- **Build Pack:** Dockerfile (root `Dockerfile`)
- **Domain (FQDN):** `https://localcapture.rachitshah.dev`
- **Port Exposes:** `8000`
- **Healthcheck Path:** `/health`

## Local Development
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env
# Edit .env with your APP_ACCESS_TOKEN and GEMINI_API_KEYS
python -m app.main
```

## Running Tests
```bash
python3 -m unittest discover -s tests -v
```
