import re
from typing import Optional
from urllib.parse import parse_qs, urlsplit

ALLOWED_YOUTUBE_HOSTS = frozenset({
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "youtu.be",
})

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
LANG_CODE_RE = re.compile(r"^[a-zA-Z]{2,3}(?:-[a-zA-Z0-9]{2,4})?$")
_CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]+")


def parse_youtube_url(raw_url: str) -> str:
    """
    Strictly validate a public YouTube URL and return its 11-character video_id.
    Blocks SSRF vectors (non-http(s), userinfo, non-80/443 ports, IP literals,
    unlisted hostnames), pure playlist URLs, and /live/ URLs.
    """
    if not raw_url or not isinstance(raw_url, str):
        raise ValueError("Please provide a valid YouTube URL.")

    candidate = raw_url.strip()
    if len(candidate) > 2048:
        raise ValueError("URL is too long.")

    parts = urlsplit(candidate)
    if parts.scheme.lower() not in ("http", "https"):
        raise ValueError("Only http and https YouTube URLs are supported.")

    if parts.username is not None or parts.password is not None:
        raise ValueError("Invalid YouTube URL.")

    try:
        port = parts.port
    except ValueError:
        raise ValueError("Invalid URL port.")
    if port is not None and port not in (80, 443):
        raise ValueError("Invalid URL port.")

    host = (parts.hostname or "").lower().rstrip(".")
    if host not in ALLOWED_YOUTUBE_HOSTS:
        raise ValueError("Only public YouTube links (youtube.com / youtu.be) are supported.")

    path = parts.path or ""
    lower_path = path.lower()
    if lower_path == "/playlist" or lower_path.startswith("/playlist/"):
        raise ValueError("Playlists are not supported. Paste a single video link instead.")
    if lower_path.startswith("/live/"):
        raise ValueError("Live streams are not supported.")

    video_id: Optional[str] = None
    if host == "youtu.be":
        segment = path.lstrip("/").split("/", 1)[0]
        video_id = segment
    else:
        qs = parse_qs(parts.query)
        if lower_path == "/watch":
            v_list = qs.get("v")
            if v_list:
                video_id = v_list[0]
            elif "list" in qs:
                raise ValueError("Playlists are not supported. Paste a single video link instead.")
        elif lower_path.startswith("/shorts/"):
            video_id = path[len("/shorts/") :].split("/", 1)[0]
        elif lower_path.startswith("/embed/"):
            video_id = path[len("/embed/") :].split("/", 1)[0]

    if not video_id or not VIDEO_ID_RE.fullmatch(video_id):
        raise ValueError("Could not extract a valid YouTube video ID from that URL.")

    return video_id


def canonical_youtube_url(video_id: str) -> str:
    """Reconstruct canonical YouTube watch URL strictly from a validated video_id."""
    if not video_id or not VIDEO_ID_RE.fullmatch(video_id):
        raise ValueError("Invalid YouTube video ID.")
    return f"https://www.youtube.com/watch?v={video_id}"


def format_timestamp(seconds: Optional[int]) -> Optional[str]:
    """Format integer seconds into MM:SS (or H:MM:SS when >= 1 hour)."""
    if seconds is None:
        return None
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def build_youtube_jump_url(
    video_id: Optional[str],
    start_seconds: Optional[int],
) -> Optional[str]:
    """
    Build a safe https://www.youtube.com/watch?v=ID&t=Xs link strictly from a validated
    video_id and non-negative integer timestamp (never passes raw stored URLs).
    """
    if not video_id or not VIDEO_ID_RE.fullmatch(str(video_id)):
        return None
    if start_seconds is None:
        return canonical_youtube_url(str(video_id))
    sec = max(0, int(start_seconds))
    return f"https://www.youtube.com/watch?v={video_id}&t={sec}s"


def sanitize_video_title(raw_title: Optional[str], fallback: str = "YouTube Video") -> str:
    """Strip control chars and prompt delimiters from untrusted oEmbed video titles."""
    text = _CTRL_CHARS_RE.sub(" ", str(raw_title or ""))
    for ch in ("[", "]", "|", "<", ">", '"', "`"):
        text = text.replace(ch, "")
    text = re.sub(r"\s+", " ", text).strip()
    if len(text) > 200:
        text = text[:200].rstrip()
    return text or fallback


def validate_preferred_language(raw_lang: Optional[str]) -> str:
    """Validate caption language code (e.g. 'en', 'hi', 'en-US'); defaults to 'en'."""
    if not raw_lang or not isinstance(raw_lang, str):
        return "en"
    cleaned = raw_lang.strip()
    if not cleaned:
        return "en"
    if not LANG_CODE_RE.fullmatch(cleaned):
        raise ValueError("Invalid preferred_language code.")
    return cleaned


def validate_proxy_url(raw_proxy: Optional[str]) -> Optional[str]:
    """Validate optional YOUTUBE_PROXY_URL env value (scheme, host, port) without ever logging it."""
    if not raw_proxy or not raw_proxy.strip():
        return None
    candidate = raw_proxy.strip()
    parts = urlsplit(candidate)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise ValueError("Invalid YOUTUBE_PROXY_URL configuration.")
    try:
        _ = parts.port
    except ValueError:
        raise ValueError("Invalid YOUTUBE_PROXY_URL configuration.") from None
    return candidate
