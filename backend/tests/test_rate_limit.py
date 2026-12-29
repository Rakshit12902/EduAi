import asyncio
import math
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from fastapi import HTTPException

from tests._env import bootstrap_test_env

bootstrap_test_env()

from app.api.endpoints import videos  # noqa: E402
from app.core import rate_limit  # noqa: E402
from app.core.text_utils import scrub_credentials  # noqa: E402


class _FakeSlidingWindowRedis:
    """In-memory Python emulation of rate_limit._SLIDING_WINDOW_LUA semantics."""

    def __init__(self):
        self.store = {}  # key -> list[(score_ms, member)]
        self.fail_next = False

    async def eval(self, _script, _numkeys, key, window_ms, limit, now_ms, nonce):
        if self.fail_next:
            raise ConnectionError("redis://user:supersecret@127.0.0.1:6379 down")
        cutoff = now_ms - window_ms
        entries = [(s, m) for (s, m) in self.store.get(key, []) if s > cutoff]
        if len(entries) >= limit:
            oldest_score = min(s for s, _ in entries)
            retry_ms = max(1, (oldest_score + window_ms) - now_ms)
            self.store[key] = entries
            return [0, math.ceil(retry_ms / 1000)]
        member = f"{now_ms}:{nonce}"
        self.assert_unique(entries, member)
        entries.append((now_ms, member))
        self.store[key] = entries
        return [1, 0]

    @staticmethod
    def assert_unique(entries, member):
        if any(m == member for _, m in entries):
            raise AssertionError(f"Duplicate sorted-set member {member}")


class RateLimitTests(unittest.TestCase):
    def setUp(self):
        rate_limit._redis_cooldown_until = 0.0

    def test_normalize_redis_url_and_scrub_credentials(self):
        self.assertEqual(
            rate_limit._normalize_redis_url("rediss://u:p@host:6379?ssl_cert_reqs=CERT_NONE&db=0"),
            "rediss://u:p@host:6379?ssl_cert_reqs=none&db=0",
        )
        self.assertEqual(
            scrub_credentials("error connecting to rediss://alice:s3cr3t@redis.internal:6379"),
            "error connecting to rediss://[REDACTED]@redis.internal:6379",
        )

    def test_sliding_window_same_ms_uniqueness_and_boundary_retry_after(self):
        fake = _FakeSlidingWindowRedis()
        uid = uuid.uuid4()

        with patch.object(rate_limit, "_get_redis_client", return_value=fake), patch.object(
            rate_limit.time, "time", return_value=1000.0
        ):
            r1 = asyncio.run(rate_limit.check_rate_limit(uid, "chat_msg", limit=2, window_seconds=60))
            r2 = asyncio.run(rate_limit.check_rate_limit(uid, "chat_msg", limit=2, window_seconds=60))
            self.assertTrue(r1.allowed and r2.allowed)
            self.assertEqual(len(fake.store[f"rl:chat_msg:{uid}"]), 2)

        with patch.object(rate_limit, "_get_redis_client", return_value=fake), patch.object(
            rate_limit.time, "time", return_value=1001.0
        ):
            r3 = asyncio.run(rate_limit.check_rate_limit(uid, "chat_msg", limit=2, window_seconds=60))
            self.assertFalse(r3.allowed)
            self.assertEqual(r3.retry_after, 59)

    def test_cooldown_circuit_breaker_on_redis_failure(self):
        fake = _FakeSlidingWindowRedis()
        fake.fail_next = True
        uid = uuid.uuid4()

        with patch.object(rate_limit, "_get_redis_client", return_value=fake):
            r1 = asyncio.run(rate_limit.check_rate_limit(uid, "chat_msg", limit=2, window_seconds=60))
            self.assertTrue(r1.allowed)
            self.assertEqual(r1.backend, "fail_open")

            fake.fail_next = False
            with patch.object(fake, "eval", wraps=fake.eval) as spy_eval:
                r2 = asyncio.run(rate_limit.check_rate_limit(uid, "chat_msg", limit=2, window_seconds=60))
                self.assertEqual(r2.backend, "fail_open")
                spy_eval.assert_not_called()

    def test_videos_checks_video_ingest_before_video_visual(self):
        order = []

        async def fake_enforce(**kwargs):
            order.append(kwargs["bucket"])
            if kwargs["bucket"] == "video_ingest":
                raise HTTPException(status_code=429, detail="ingest limit")
            return rate_limit.RateLimitResult(allowed=True, backend="redis")

        fake_db = SimpleNamespace(
            execute=AsyncMock(
                side_effect=[
                    SimpleNamespace(scalars=lambda: SimpleNamespace(first=lambda: SimpleNamespace(id=uuid.uuid4()))),
                    SimpleNamespace(scalars=lambda: SimpleNamespace(first=lambda: None)),
                ]
            )
        )
        req = videos.VideoIngestRequest(url="https://www.youtube.com/watch?v=dQw4w9WgXcQ", include_visuals=True)
        with patch.object(videos, "enforce_rate_limit", side_effect=fake_enforce):
            with self.assertRaises(HTTPException) as ctx:
                asyncio.run(
                    videos.ingest_video(
                        chat_id=uuid.uuid4(),
                        body=req,
                        background_tasks=SimpleNamespace(add_task=lambda *a, **k: None),
                        db=fake_db,
                        current_user=SimpleNamespace(id=uuid.uuid4()),
                    )
                )
        self.assertEqual(ctx.exception.status_code, 429)
        self.assertEqual(order, ["video_ingest"])


if __name__ == "__main__":
    unittest.main()
