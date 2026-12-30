"""Konfigurasi aplikasi untuk Multi-Agent AI Video Series Studio."""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, TypeVar

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
T = TypeVar("T")


def run_with_retry(
    fn: Callable[[], T],
    max_retries: int = 3,
    base_delay: float = 2.0,
) -> T:
    """Auto-retry dengan exponential backoff untuk mengatasi error sementara / 429 Rate Limit / 503."""
    last_exc: Optional[Exception] = None
    for attempt in range(max_retries):
        try:
            return fn()
        except Exception as exc:
            last_exc = exc
            msg = str(exc).lower()
            is_retryable = any(
                tok in msg
                for tok in (
                    "429",
                    "rate",
                    "quota",
                    "timeout",
                    "temporarily",
                    "unavailable",
                    "503",
                    "502",
                    "connection",
                    "resource_exhausted",
                )
            )
            if not is_retryable or attempt == max_retries - 1:
                raise
            time.sleep(base_delay * (2**attempt))
    if last_exc:
        raise last_exc
    raise RuntimeError("Retry gagal tanpa detail error.")


def _parse_bool(value: str | None, default: bool = True) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "y", "on"}


@dataclass
class AppConfig:
    """Konfigurasi runtime aplikasi yang dimuat dari `.env`."""

    base_dir: Path
    db_path: Path
    talent_bank_dir: Path
    projects_dir: Path
    mock_mode: bool = True
    gemini_api_key: str = ""
    gemini_text_model: str = "gemini-helium"
    gemini_image_model: str = "gemini-nano-banana-2.1"
    gemini_video_model: str = "gemini-omni-1.2-flash"
    gemini_tts_model: str = "gemini-3.8-flash-tts"
    elevenlabs_api_key: str = ""
    default_aspect_ratio: str = "16:9"
    producer_max_workers: int = 2
    director_use_llm: bool = False
    channel_watermark: str = ""
    bgm_dir: Path = BASE_DIR / "assets" / "bgm"
    ffmpeg_path: str = "ffmpeg"
    ffprobe_path: str = "ffprobe"

    @classmethod
    def load(cls, base_dir: Path | None = None) -> "AppConfig":
        root = (base_dir or BASE_DIR).resolve()
        env_file = root / ".env"
        if env_file.exists():
            load_dotenv(dotenv_path=env_file, override=True)
        else:
            load_dotenv(override=False)

        aspect = os.getenv("DEFAULT_ASPECT_RATIO", "16:9").strip()
        if aspect not in {"16:9", "9:16"}:
            aspect = "16:9"

        try:
            workers = max(1, min(6, int(os.getenv("PRODUCER_MAX_WORKERS", "2").strip())))
        except ValueError:
            workers = 2

        return cls(
            base_dir=root,
            db_path=root / "database.db",
            talent_bank_dir=root / "talent_bank",
            projects_dir=root / "projects",
            bgm_dir=root / "assets" / "bgm",
            mock_mode=_parse_bool(os.getenv("MOCK_MODE"), default=True),
            gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
            gemini_text_model=os.getenv("GEMINI_TEXT_MODEL", "gemini-helium").strip() or "gemini-helium",
            gemini_image_model=os.getenv("GEMINI_IMAGE_MODEL", "gemini-nano-banana-2.1").strip()
            or "gemini-nano-banana-2.1",
            gemini_video_model=os.getenv("GEMINI_VIDEO_MODEL", "gemini-omni-1.2-flash").strip()
            or "gemini-omni-1.2-flash",
            gemini_tts_model=os.getenv("GEMINI_TTS_MODEL", "gemini-3.8-flash-tts").strip()
            or "gemini-3.8-flash-tts",
            elevenlabs_api_key=os.getenv("ELEVENLABS_API_KEY", "").strip(),
            default_aspect_ratio=aspect,
            producer_max_workers=workers,
            director_use_llm=_parse_bool(os.getenv("DIRECTOR_USE_LLM"), default=False),
            channel_watermark=os.getenv("CHANNEL_WATERMARK", "").strip(),
            ffmpeg_path=os.getenv("FFMPEG_PATH", "ffmpeg").strip() or "ffmpeg",
            ffprobe_path=os.getenv("FFPROBE_PATH", "ffprobe").strip() or "ffprobe",
        )
