"""
Phase 0 read-only probe for checking whether YouTube transcripts can be fetched
from the current host/IP (e.g. Render shell). Prints NO secrets or proxy URLs.

Usage:
    python scripts/probe_youtube_transcript.py https://www.youtube.com/watch?v=VIDEO_ID
    python scripts/probe_youtube_transcript.py VIDEO_ID --try-proxy
"""

import argparse
import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

import requests
from requests.adapters import HTTPAdapter
from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api._errors import (
    IpBlocked,
    NoTranscriptFound,
    PoTokenRequired,
    RequestBlocked,
    TranscriptsDisabled,
    VideoUnavailable,
)
from youtube_transcript_api.proxies import GenericProxyConfig

from app.services.youtube_utils import VIDEO_ID_RE, parse_youtube_url, validate_proxy_url


def _resolve_video_id(target: str) -> str:
    cleaned = target.strip()
    if VIDEO_ID_RE.fullmatch(cleaned):
        return cleaned
    return parse_youtube_url(cleaned)


class _TimeoutHTTPAdapter(HTTPAdapter):
    def send(self, request, **kwargs):
        if kwargs.get("timeout") is None:
            kwargs["timeout"] = 15.0
        return super().send(request, **kwargs)


def _probe_once(video_id: str, proxy_url: str = "") -> int:
    proxy_cfg = None
    label = "direct"
    if proxy_url:
        try:
            validated = validate_proxy_url(proxy_url)
        except ValueError:
            print("[proxy] ERROR invalid YOUTUBE_PROXY_URL configuration")
            return 1
        if validated:
            proxy_cfg = GenericProxyConfig(http_url=validated, https_url=validated)
            label = "proxy"

    session = requests.Session()
    adapter = _TimeoutHTTPAdapter()
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    try:
        api = YouTubeTranscriptApi(proxy_config=proxy_cfg, http_client=session)
        t_list = api.list(video_id)
        available = [t.language_code for t in t_list]
        first = next(iter(t_list), None)
        if first is None:
            print(f"[{label}] NO_CAPTIONS video_id={video_id}")
            return 2
        fetched = first.fetch()
        count = sum(1 for _ in fetched)
        print(
            f"[{label}] OK video_id={video_id} lang={first.language_code} "
            f"generated={first.is_generated} snippets={count} available={available}"
        )
        return 0
    except (IpBlocked, RequestBlocked, PoTokenRequired) as exc:
        print(f"[{label}] BLOCKED video_id={video_id} error={type(exc).__name__}")
        return 3
    except (TranscriptsDisabled, NoTranscriptFound) as exc:
        print(f"[{label}] NO_CAPTIONS video_id={video_id} error={type(exc).__name__}")
        return 2
    except VideoUnavailable as exc:
        print(f"[{label}] UNAVAILABLE video_id={video_id} error={type(exc).__name__}")
        return 4
    except Exception as exc:
        # Never print raw error strings in case proxy credentials appear in URL errors.
        print(f"[{label}] ERROR video_id={video_id} error={type(exc).__name__}")
        return 1
    finally:
        session.close()


def main() -> int:
    parser = argparse.ArgumentParser(description="Probe YouTube transcript access from this IP.")
    parser.add_argument("target", help="Public YouTube URL or 11-character video ID")
    parser.add_argument(
        "--try-proxy",
        action="store_true",
        help="Retry using YOUTUBE_PROXY_URL from environment if direct probe is blocked",
    )
    args = parser.parse_args()

    try:
        video_id = _resolve_video_id(args.target)
    except ValueError as exc:
        print(f"INVALID_INPUT: {exc}")
        return 1

    code = _probe_once(video_id, proxy_url="")
    if code == 3 and args.try_proxy:
        env_proxy = (os.getenv("YOUTUBE_PROXY_URL") or "").strip()
        if not env_proxy:
            print("[proxy] SKIPPED YOUTUBE_PROXY_URL is not set in environment")
            return code
        return _probe_once(video_id, proxy_url=env_proxy)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
