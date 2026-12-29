from typing import Any, Optional

from app.core.config import settings

_gemini_client_cache: Optional[Any] = None
_gemini_client_key: Optional[str] = None

_TRANSIENT_GEMINI_TOKENS = (
    "429",
    "500",
    "502",
    "503",
    "504",
    "unavailable",
    "resource_exhausted",
    "temporarily unavailable",
    "high demand",
    "timeout",
    "timed out",
    "quota",
)


def get_gemini_client(
    api_key: Optional[str] = None,
    *,
    required: bool = True,
    error_message: str = "GEMINI_API_KEY is not configured.",
) -> Optional[Any]:
    """Return a lazily cached google-genai Client for the active GEMINI_API_KEY."""
    global _gemini_client_cache, _gemini_client_key
    resolved_key = settings.GEMINI_API_KEY if api_key is None else api_key
    if not resolved_key:
        if required:
            raise RuntimeError(error_message)
        return None
    if _gemini_client_cache is None or _gemini_client_key != resolved_key:
        from google import genai

        _gemini_client_cache = genai.Client(api_key=resolved_key)
        _gemini_client_key = resolved_key
    return _gemini_client_cache


def is_transient_gemini_error(exc: Exception) -> bool:
    """Detect temporary Gemini API errors (429/5xx/quota/timeout) suitable for retry or fallback."""
    msg = str(exc).lower()
    return any(token in msg for token in _TRANSIENT_GEMINI_TOKENS)
