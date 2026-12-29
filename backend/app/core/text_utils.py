import re
from typing import Any

_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")
_CREDENTIAL_URL_RE = re.compile(r"://[^\s/@]+@")
_PROMPT_DELIMITERS = ("[", "]", "|", "<", ">", '"', "`")


def scrub_credentials(text: str) -> str:
    """Redact userinfo credentials from URLs before logging or returning error strings."""
    return _CREDENTIAL_URL_RE.sub("://[REDACTED]@", text or "")


def sanitize_untrusted_text(
    value: Any,
    max_len: int = 200,
    fallback: str = "",
) -> str:
    """Strip control characters and prompt-delimiter characters from untrusted metadata."""
    text = _CTRL_CHARS_RE.sub(" ", str(value or ""))
    for ch in _PROMPT_DELIMITERS:
        text = text.replace(ch, "")
    text = re.sub(r"\s+", " ", text).strip()
    if max_len > 0 and len(text) > max_len:
        text = text[:max_len].rstrip()
    return text or fallback
