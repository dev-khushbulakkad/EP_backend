"""Application configuration loaded from environment variables."""

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")

_DEV_SECRET_PLACEHOLDERS = {
    "examplify-dev-secret-change-me",
    "change-this-to-a-strong-random-secret",
}


def _is_production_env() -> bool:
    """Detect production runtime from standard environment flags."""
    env_name = (os.getenv("APP_ENV") or os.getenv("FLASK_ENV") or "").strip().lower()
    return env_name == "production" or bool(
        os.getenv("RENDER") or os.getenv("RAILWAY_ENVIRONMENT")
    )


class Config:
    """Central configuration for the ExamPlify Flask backend."""

    IS_PRODUCTION = _is_production_env()

    _raw_secret = os.getenv("SECRET_KEY", "").strip()
    if IS_PRODUCTION:
        SECRET_KEY = "" if _raw_secret in _DEV_SECRET_PLACEHOLDERS else _raw_secret
    else:
        SECRET_KEY = _raw_secret or "examplify-dev-secret-change-me"

    DATABASE_URL = os.getenv("DATABASE_URL", "postgresql://localhost:5432/examplify")
    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
    GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.6-flash")

    FRONTEND_ORIGIN = os.getenv("FRONTEND_ORIGIN", "http://localhost:5173")
    FLASK_HOST = os.getenv("FLASK_HOST", "127.0.0.1")
    FLASK_PORT = int(os.getenv("FLASK_PORT", "5050"))
    FLASK_DEBUG = (
        os.getenv("FLASK_DEBUG", "false" if IS_PRODUCTION else "true").lower() == "true"
    )

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = os.getenv(
        "SESSION_COOKIE_SAMESITE", "None" if IS_PRODUCTION else "Lax"
    )
    SESSION_COOKIE_SECURE = (
        os.getenv("SESSION_COOKIE_SECURE", "true" if IS_PRODUCTION else "false").lower()
        == "true"
    )
    MAX_CONTENT_LENGTH = 25 * 1024 * 1024  # 25 MB max PDF upload
