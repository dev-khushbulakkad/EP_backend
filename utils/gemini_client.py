"""Unified Google Gemini client wrapper with optional per-module key overrides."""

import json
import os
import re
import time
from google import genai
from google.genai import errors as genai_errors

from config import Config


def get_gemini_api_key(key_env_var: str | None = None) -> str:
    """Resolve an optional module-specific Gemini key, falling back to GEMINI_API_KEY."""
    if key_env_var:
        override = os.getenv(key_env_var, "").strip()
        if override:
            return override
    primary = os.getenv("GEMINI_API_KEY", "").strip() or Config.GEMINI_API_KEY.strip()
    if not primary:
        raise ValueError(
            "Missing GEMINI_API_KEY. Please configure it in backend/.env."
        )
    return primary


def get_gemini_client(key_env_var: str | None = None) -> genai.Client:
    """Create a Google GenAI client using the resolved API key."""
    api_key = get_gemini_api_key(key_env_var)
    return genai.Client(api_key=api_key)


def strip_code_fences(text: str) -> str:
    """Remove leading/trailing markdown code fences such as ```html or ```json."""
    if not text:
        return ""
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:html|json)?\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s*```$", "", cleaned)
    return cleaned.strip()


def extract_response_text(response) -> str:
    """Safely extract text content from a google-genai GenerateContentResponse."""
    text = getattr(response, "text", None)
    if text:
        return text.strip()
    candidates = getattr(response, "candidates", None)
    if candidates:
        parts = getattr(candidates[0].content, "parts", None) or []
        collected = [getattr(p, "text", "") for p in parts if getattr(p, "text", "")]
        if collected:
            return "\n".join(collected).strip()
    return ""


DEFAULT_FALLBACK_MODELS = (
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
)


class GeminiTransientError(Exception):
    """Raised when Gemini remains temporarily unavailable after retries."""


def _is_transient_gemini_error(exc: Exception) -> bool:
    """Detect transient 429/503/high-demand errors worth retrying briefly."""
    code = getattr(exc, "code", None)
    if code in (429, 503):
        return True
    msg = str(exc).upper()
    return "503" in msg or "429" in msg or "UNAVAILABLE" in msg or "HIGH DEMAND" in msg


def _is_model_unavailable_error(exc: Exception) -> bool:
    """Detect 404/retired model errors where trying a fallback model can recover."""
    code = getattr(exc, "code", None)
    if code == 404:
        return True
    msg = str(exc).upper()
    return "404" in msg or "NOT_FOUND" in msg or "NO LONGER AVAILABLE" in msg


def _build_model_candidates(primary_model: str) -> list[str]:
    """Return ordered unique model candidates starting with primary_model."""
    env_fallbacks = os.getenv("GEMINI_FALLBACK_MODELS", "").strip()
    fallbacks = (
        [m.strip() for m in env_fallbacks.split(",") if m.strip()]
        if env_fallbacks
        else list(DEFAULT_FALLBACK_MODELS)
    )
    candidates: list[str] = []
    for candidate in [primary_model, *fallbacks]:
        if candidate and candidate not in candidates:
            candidates.append(candidate)
    return candidates


def generate_content(
    prompt: str,
    model: str | None = None,
    key_env_var: str | None = None,
    max_retries: int = 1,
) -> str:
    """Generate text content using Gemini with quick retry and automatic model fallback."""
    client = get_gemini_client(key_env_var)
    primary_model = model or Config.GEMINI_MODEL
    candidates = _build_model_candidates(primary_model)
    delays = (1, 2)

    last_exc: Exception | None = None
    saw_transient = False

    for candidate_model in candidates:
        for attempt in range(max_retries + 1):
            try:
                response = client.models.generate_content(
                    model=candidate_model,
                    contents=prompt,
                )
                return extract_response_text(response)
            except genai_errors.APIError as exc:
                last_exc = exc
                if _is_transient_gemini_error(exc):
                    saw_transient = True
                    if attempt < max_retries:
                        time.sleep(delays[min(attempt, len(delays) - 1)])
                        continue
                    break  # Move to next fallback model
                if _is_model_unavailable_error(exc):
                    break  # Move to next fallback model
                raise
            except Exception as exc:
                last_exc = exc
                if _is_transient_gemini_error(exc):
                    saw_transient = True
                    if attempt < max_retries:
                        time.sleep(delays[min(attempt, len(delays) - 1)])
                        continue
                    break  # Move to next fallback model
                if _is_model_unavailable_error(exc):
                    break  # Move to next fallback model
                raise

    if saw_transient:
        raise GeminiTransientError(
            "Gemini AI is currently experiencing high demand (503). Please try again in a few seconds."
        ) from last_exc
    raise GeminiTransientError(str(last_exc))


def parse_json_array(raw_text: str) -> list:
    """Parse a JSON array from Gemini output, recovering embedded arrays if wrapped."""
    cleaned = strip_code_fences(raw_text)
    if not cleaned:
        return []
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, list) else []
    except json.JSONDecodeError:
        match = re.search(r"\[.*\]", cleaned, re.DOTALL)
        if not match:
            return []
        try:
            parsed = json.loads(match.group())
            return parsed if isinstance(parsed, list) else []
        except json.JSONDecodeError:
            return []
