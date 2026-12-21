"""Shared HTTP error logging and header sanitization helpers."""

import logging
from pathlib import Path
import re
from flask import jsonify


def server_error(
    logger: logging.Logger,
    context: str,
    exc: Exception,
    message: str = "An unexpected server error occurred. Please try again.",
):
    """Log full exception details server-side and return a safe generic 500 JSON response."""
    logger.exception("%s failed: %s", context, exc)
    return jsonify({"status": "error", "message": message}), 500


def sanitize_pdf_filename(raw_name: str | None, default: str = "Examplify_Output.pdf") -> str:
    """Sanitize user-provided filename for safe use in Content-Disposition headers."""
    candidate = Path((raw_name or "").replace("\r", "").replace("\n", "")).name.strip()
    cleaned = re.sub(r"[^A-Za-z0-9._-]", "_", candidate).strip("._")
    if not cleaned:
        cleaned = default
    if not cleaned.lower().endswith(".pdf"):
        cleaned = f"{cleaned}.pdf"
    return cleaned[:120]
