import logging
import re
import time
import uuid
from dataclasses import dataclass
from typing import Any, Optional

from fastapi import HTTPException, status

from app.core.config import settings
from app.core.text_utils import scrub_credentials as _scrub_credentials

logger = logging.getLogger(__name__)

ALLOWED_BUCKETS = frozenset({"chat_msg", "video_ingest", "video_visual", "doc_upload"})
REDIS_TIMEOUT_SECONDS = 2.0
REDIS_FAILURE_COOLDOWN_SECONDS = 30.0

# Atomic sliding-window log: strictly bounds memory to <= limit members per key,
# avoids 2x fixed-window boundary bursts, and computes exact Retry-After from the oldest entry.
# KEYS[1]: sorted-set key
# ARGV[1]: window_ms (integer)
# ARGV[2]: limit (integer)
# ARGV[3]: now_ms (integer)
# ARGV[4]: unique request nonce (prevents same-millisecond collisions)
_SLIDING_WINDOW_LUA = """
local window_ms = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
local now_ms = tonumber(ARGV[3])
local nonce = ARGV[4]
local cutoff = now_ms - window_ms

redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', cutoff)
local count = redis.call('ZCARD', KEYS[1])

if count >= limit then
  local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
  local retry_ms = window_ms
  if #oldest >= 2 then
    retry_ms = (tonumber(oldest[2]) + window_ms) - now_ms
    if retry_ms < 1 then retry_ms = 1 end
  end
  redis.call('PEXPIRE', KEYS[1], window_ms)
  return {0, math.ceil(retry_ms / 1000)}
end

local member = tostring(now_ms) .. ':' .. nonce
redis.call('ZADD', KEYS[1], now_ms, member)
redis.call('PEXPIRE', KEYS[1], window_ms)
return {1, 0}
"""

_redis_client: Optional[Any] = None
_redis_url_cache: Optional[str] = None
_redis_cooldown_until: float = 0.0


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    retry_after: int = 0
    backend: str = "disabled"  # "redis" | "disabled" | "fail_open"


_SSL_CERT_NONE_RE = re.compile(r"([?&]ssl_cert_reqs=)CERT_NONE(?=&|$)", re.IGNORECASE)


def _normalize_redis_url(raw_url: str) -> str:
    """Normalize uppercase ?ssl_cert_reqs=CERT_NONE to lowercase 'none' for redis==5.0.6."""
    return _SSL_CERT_NONE_RE.sub(r"\1none", raw_url)


def _get_redis_client() -> Optional[Any]:
    """Lazily initialize an async Redis client with short timeouts (never logs URL)."""
    global _redis_client, _redis_url_cache
    raw_url = (getattr(settings, "REDIS_URL", "") or "").strip()
    if not raw_url:
        return None
    norm_url = _normalize_redis_url(raw_url)
    if _redis_client is not None and _redis_url_cache == norm_url:
        return _redis_client
    try:
        import redis.asyncio as aioredis

        _redis_client = aioredis.from_url(
            norm_url,
            socket_connect_timeout=REDIS_TIMEOUT_SECONDS,
            socket_timeout=REDIS_TIMEOUT_SECONDS,
            decode_responses=True,
        )
        _redis_url_cache = norm_url
        return _redis_client
    except Exception as exc:
        logger.warning(
            "Redis rate limiter init failed (%s: %s); failing open.",
            type(exc).__name__,
            _scrub_credentials(str(exc)),
        )
        return None


async def close_redis_client() -> None:
    """Gracefully close the cached Redis client during application shutdown."""
    global _redis_client, _redis_url_cache
    client = _redis_client
    _redis_client = None
    _redis_url_cache = None
    if client is None:
        return
    try:
        if hasattr(client, "aclose"):
            await client.aclose()
        else:
            await client.close()
    except Exception as exc:
        logger.warning(
            "Error closing Redis client (%s: %s)",
            type(exc).__name__,
            _scrub_credentials(str(exc)),
        )


def _normalize_key(user_id: Any, bucket: str) -> Optional[str]:
    if bucket not in ALLOWED_BUCKETS:
        raise ValueError(f"Unsupported rate limit bucket: {bucket}")
    try:
        safe_uid = str(uuid.UUID(str(user_id)))
    except (ValueError, TypeError):
        logger.warning("Invalid user_id passed to rate limiter; skipping key.")
        return None
    return f"rl:{bucket}:{safe_uid}"


async def check_rate_limit(
    user_id: Any,
    bucket: str,
    limit: int,
    window_seconds: int,
) -> RateLimitResult:
    """
    Atomically check and record a per-user sliding-window rate limit in Redis.
    Fails open cleanly when REDIS_URL is unset or Redis is unreachable.
    """
    client = _get_redis_client()
    if client is None:
        return RateLimitResult(allowed=True, retry_after=0, backend="disabled")

    global _redis_cooldown_until
    now_mono = time.monotonic()
    if now_mono < _redis_cooldown_until:
        return RateLimitResult(allowed=True, retry_after=0, backend="fail_open")

    key = _normalize_key(user_id, bucket)
    if key is None:
        return RateLimitResult(allowed=True, retry_after=0, backend="fail_open")

    eff_limit = max(1, int(limit))
    eff_window_ms = max(1, int(window_seconds)) * 1000
    now_ms = int(time.time() * 1000)
    nonce = uuid.uuid4().hex

    try:
        res = await client.eval(
            _SLIDING_WINDOW_LUA,
            1,
            key,
            eff_window_ms,
            eff_limit,
            now_ms,
            nonce,
        )
        allowed = int(res[0]) == 1
        retry_after = max(1, int(res[1])) if not allowed else 0
        if not allowed:
            return RateLimitResult(allowed=False, retry_after=retry_after, backend="redis")
        return RateLimitResult(allowed=True, retry_after=0, backend="redis")
    except Exception as exc:
        err_msg = _scrub_credentials(str(exc))
        err_lower = err_msg.lower()
        is_dns_error = (
            "error -2" in err_lower
            or "name or service not known" in err_lower
            or "gaierror" in type(exc).__name__.lower()
        )
        cooldown = 300.0 if is_dns_error else REDIS_FAILURE_COOLDOWN_SECONDS
        _redis_cooldown_until = time.monotonic() + cooldown
        logger.warning(
            "Redis rate limit check failed for bucket=%s (%s: %s); failing open for %.0fs.",
            bucket,
            type(exc).__name__,
            err_msg,
            cooldown,
        )
        return RateLimitResult(allowed=True, retry_after=0, backend="fail_open")


async def enforce_rate_limit(
    user_id: Any,
    bucket: str,
    limit: int,
    window_seconds: int,
    detail: str,
) -> RateLimitResult:
    """Raise HTTP 429 with Retry-After when Redis rate limit is exceeded."""
    result = await check_rate_limit(
        user_id=user_id,
        bucket=bucket,
        limit=limit,
        window_seconds=window_seconds,
    )
    if not result.allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=detail,
            headers={"Retry-After": str(max(1, result.retry_after))},
        )
    return result
