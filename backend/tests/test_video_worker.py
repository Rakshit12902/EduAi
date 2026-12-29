import asyncio
import json
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from tests._env import bootstrap_test_env

bootstrap_test_env()

from youtube_transcript_api._errors import IpBlocked, NoTranscriptFound, VideoUnavailable, VideoUnplayable  # noqa: E402

from app.services import video_worker  # noqa: E402
from app.services.youtube_utils import (  # noqa: E402
    build_youtube_jump_url,
    canonical_youtube_url,
    parse_youtube_url,
    validate_preferred_language,
    validate_proxy_url,
)


class _FakeStreamResp:
    def __init__(self, status_code: int, body: bytes):
        self.status_code = status_code
        self._body = body

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def iter_bytes(self):
        yield self._body


class _FakeHttpxClient:
    def __init__(self, responses):
        self._responses = list(responses)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def stream(self, _method, _url, **kwargs):
        return self._responses.pop(0)


class VideoWorkerTests(unittest.TestCase):
    def test_youtube_url_validation_and_ssrf_blocks(self):
        self.assertEqual(parse_youtube_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        self.assertEqual(parse_youtube_url("https://youtu.be/dQw4w9WgXcQ?t=42"), "dQw4w9WgXcQ")
        self.assertEqual(parse_youtube_url("https://m.youtube.com/shorts/dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        self.assertEqual(canonical_youtube_url("dQw4w9WgXcQ"), "https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        self.assertEqual(build_youtube_jump_url("dQw4w9WgXcQ", 95), "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=95s")
        self.assertIsNone(build_youtube_jump_url("bad-id", 10))
        self.assertEqual(validate_preferred_language("hi-IN"), "hi-IN")
        self.assertEqual(validate_preferred_language(""), "en")
        with self.assertRaises(ValueError):
            validate_preferred_language("en;rm -rf /")
        for bad in (
            "http://127.0.0.1/watch?v=dQw4w9WgXcQ",
            "https://user:pass@youtube.com/watch?v=dQw4w9WgXcQ",
            "https://youtube.com:8080/watch?v=dQw4w9WgXcQ",
            "https://youtube.com/playlist?list=PL123",
            "https://youtube.com/live/dQw4w9WgXcQ",
            "ftp://youtube.com/watch?v=dQw4w9WgXcQ",
        ):
            with self.subTest(url=bad):
                with self.assertRaises(ValueError):
                    parse_youtube_url(bad)
        self.assertIsNone(validate_proxy_url(""))
        with self.assertRaises(ValueError):
            validate_proxy_url("socks5://127.0.0.1:1080")

    def test_parse_timestamped_notes_and_html_sanitization(self):
        raw = (
            "**[00:10]** Intro to vector<int> <script>alert(1)</script>\n"
            "continuation line\n"
            "1. [01:20 - 02:00] Map<String, List<Integer>> <b>demo</b>\n"
        )
        notes = video_worker._parse_timestamped_notes(raw, max_duration=180)
        self.assertEqual(len(notes), 2)
        self.assertEqual(notes[0]["start"], 10.0)
        self.assertIn("vector<int>", notes[0]["text"])
        self.assertNotIn("<script>", notes[0]["text"])
        self.assertIn("continuation line", notes[0]["text"])
        self.assertEqual(notes[1]["start"], 80.0)
        self.assertIn("Map<String, List<Integer>>", notes[1]["text"])
        self.assertNotIn("<b>", notes[1]["text"])

    def test_chunk_transcript_snippets_hindi_and_90min_lecture(self):
        hindi_snips = [{"text": "नमस्ते छात्र आज हम विज्ञान पढ़ेंगे", "start": i * 3.0, "duration": 3.0} for i in range(40)]
        hindi_chunks = video_worker.chunk_transcript_snippets(hindi_snips)
        self.assertTrue(hindi_chunks)
        self.assertLessEqual(max(len(c["text"]) for c in hindi_chunks), video_worker.WINDOW_NON_ASCII_HARD_MAX_CHARS)

        long_snips = [{"text": "lecture sentence words", "start": float(i), "duration": 1.0} for i in range(5400)]
        long_chunks = video_worker.chunk_transcript_snippets(long_snips)
        self.assertGreater(len(long_chunks), 50)
        self.assertEqual(long_chunks[0]["locator"], "00:00")
        self.assertEqual(long_chunks[-1]["end_seconds"], 5400)

        with self.assertRaises(ValueError):
            video_worker.chunk_transcript_snippets(
                [{"text": "x", "start": 0.0, "duration": 1.0}] * (video_worker.MAX_TRANSCRIPT_SNIPPETS + 1)
            )

    def test_fetch_watch_duration_and_live_scoped_json(self):
        html_doc = (
            'sidebar {"isLive": true, "lengthSeconds": "99999"} '
            'var ytInitialPlayerResponse = {"videoDetails":{"lengthSeconds":"420","isLive":false},'
            '"liveBroadcastDetails":{"isLiveNow":false}};'
        ).encode()
        with patch.object(video_worker.httpx, "Client", return_value=_FakeHttpxClient([_FakeStreamResp(200, html_doc)])):
            dur, is_live = video_worker._fetch_watch_duration_and_live("dQw4w9WgXcQ")
        self.assertEqual(dur, 420)
        self.assertFalse(is_live)

        live_html = b'{"videoDetails":{"lengthSeconds":"0","isLive":false},"liveBroadcastDetails":{"isLiveNow":true}}'
        with patch.object(video_worker.httpx, "Client", return_value=_FakeHttpxClient([_FakeStreamResp(200, live_html)])):
            _, is_live2 = video_worker._fetch_watch_duration_and_live("dQw4w9WgXcQ")
        self.assertTrue(is_live2)

    def test_supadata_tier0_happy_nocaptions_and_fallback(self):
        ok_body = json.dumps({
            "lang": "en",
            "content": [{"text": "Hello &amp; welcome", "offset": 1000, "duration": 2000}],
        }).encode()
        with patch.object(video_worker.settings, "SUPADATA_API_KEY", "sd_test"), patch.object(
            video_worker.httpx, "Client", return_value=_FakeHttpxClient([_FakeStreamResp(200, ok_body)])
        ):
            res = video_worker._fetch_transcript_with_supadata("dQw4w9WgXcQ", "en")
        self.assertEqual(res, ([{"text": "Hello & welcome", "start": 1.0, "duration": 2.0}], "en"))

        with patch.object(video_worker.settings, "SUPADATA_API_KEY", "sd_test"), patch.object(
            video_worker.httpx,
            "Client",
            return_value=_FakeHttpxClient([_FakeStreamResp(404, b""), _FakeStreamResp(206, b"")]),
        ):
            with self.assertRaises(video_worker._NoCaptionsError):
                video_worker._fetch_transcript_with_supadata("dQw4w9WgXcQ", "hi")

        with patch.object(video_worker.settings, "SUPADATA_API_KEY", "sd_test"), patch.object(
            video_worker.httpx, "Client", return_value=_FakeHttpxClient([_FakeStreamResp(500, b"boom")])
        ):
            self.assertIsNone(video_worker._fetch_transcript_with_supadata("dQw4w9WgXcQ", "en"))

    def test_extract_transcript_tiered_proxy_retry_and_secret_chain_isolation(self):
        with patch.object(video_worker, "_fetch_transcript_with_supadata", return_value=None), patch.object(
            video_worker, "_fetch_transcript_with_api", side_effect=IpBlocked("dQw4w9WgXcQ")
        ), patch.object(video_worker.settings, "YOUTUBE_PROXY_URL", ""):
            with self.assertRaises(video_worker._TranscriptBlockedError):
                video_worker._extract_transcript_tiered("dQw4w9WgXcQ", "en")

        calls = []

        def fake_api(video_id, preferred_language, proxy_url=None):
            calls.append(proxy_url)
            if proxy_url is None:
                raise VideoUnplayable(video_id, "blocked", [])
            raise RuntimeError("proxy failed http://secretuser:secretpass@proxy.local:8080")

        with patch.object(video_worker, "_fetch_transcript_with_supadata", return_value=None), patch.object(
            video_worker, "_fetch_transcript_with_api", side_effect=fake_api
        ), patch.object(video_worker.settings, "YOUTUBE_PROXY_URL", "http://secretuser:secretpass@proxy.local:8080"):
            with self.assertRaises(RuntimeError) as ctx:
                video_worker._extract_transcript_tiered("dQw4w9WgXcQ", "en")

        self.assertEqual(len(calls), 2)
        self.assertIsNone(calls[0])
        self.assertIsNone(ctx.exception.__cause__)
        self.assertTrue(ctx.exception.__suppress_context__)
        self.assertNotIn("secretpass", str(ctx.exception))

        with patch.object(video_worker, "_fetch_transcript_with_supadata", return_value=None), patch.object(
            video_worker, "_fetch_transcript_with_api", side_effect=NoTranscriptFound("dQw4w9WgXcQ", ["en"], [])
        ):
            with self.assertRaises(video_worker._NoCaptionsError):
                video_worker._extract_transcript_tiered("dQw4w9WgXcQ", "en")

    def test_video_unavailable_tier2_retry_and_no_tier3_escalation(self):
        # Without proxy: raises ValueError (NOT _TranscriptBlockedError) so dead/private videos skip Tier 3.
        with patch.object(video_worker, "_fetch_transcript_with_supadata", return_value=None), patch.object(
            video_worker, "_fetch_transcript_with_api", side_effect=VideoUnavailable("dQw4w9WgXcQ")
        ), patch.object(video_worker.settings, "YOUTUBE_PROXY_URL", ""):
            with self.assertRaises(ValueError) as ctx:
                video_worker._extract_transcript_tiered("dQw4w9WgXcQ", "en")
            self.assertNotIsInstance(ctx.exception, video_worker._TranscriptBlockedError)
            self.assertIn("unavailable or private", str(ctx.exception))

        # With proxy: retries Tier 2 proxy and returns yt_proxy on success.
        calls = []

        def fake_api(video_id, preferred_language, proxy_url=None):
            calls.append(proxy_url)
            if proxy_url is None:
                raise VideoUnavailable(video_id)
            return [{"text": "ok", "start": 0.0, "duration": 2.0}], "en"

        with patch.object(video_worker, "_fetch_transcript_with_supadata", return_value=None), patch.object(
            video_worker, "_fetch_transcript_with_api", side_effect=fake_api
        ), patch.object(video_worker.settings, "YOUTUBE_PROXY_URL", "http://u:p@proxy.local:8080"):
            snips, method, lang = video_worker._extract_transcript_tiered("dQw4w9WgXcQ", "en")
        self.assertEqual(calls, [None, "http://u:p@proxy.local:8080"])
        self.assertEqual((method, lang, len(snips)), ("yt_proxy", "en", 1))

    def test_is_model_unavailable_error_rejects_non_model_errors(self):
        for non_model in (
            RuntimeError("Error 400: parameter foo is not supported"),
            RuntimeError("Error 500: upstream route not found"),
            RuntimeError("Video file not found on server"),
        ):
            with self.subTest(err=str(non_model)):
                self.assertFalse(video_worker._is_model_unavailable_error(non_model))
        self.assertTrue(video_worker._is_model_unavailable_error(RuntimeError("404 NOT_FOUND models/gemini-3.8-flash")))
        self.assertTrue(video_worker._is_model_unavailable_error(SimpleNamespace(status_code=404)))

    def test_implicit_tier3_fallback_respects_video_visual_quota(self):
        class FakeLoop:
            async def run_in_executor(self, _exec, fn, *args):
                return fn(*args)

        for reason in (
            video_worker._TranscriptBlockedError("YouTube temporarily blocked transcript access."),
            video_worker._NoCaptionsError("No captions were found for this video."),
        ):
            with self.subTest(reason=type(reason).__name__):
                with patch.object(video_worker, "_enforce_implicit_visual_quota", new=AsyncMock(return_value=False)), patch.object(
                    video_worker, "_extract_with_gemini_video"
                ) as mock_gem:
                    with self.assertRaises(ValueError) as ctx:
                        asyncio.run(
                            video_worker._run_tier3_gemini_fallback(
                                None,
                                "job-1",
                                "dQw4w9WgXcQ",
                                "en",
                                FakeLoop(),
                                progress=45,
                                step_label="Analyzing video with AI",
                                fallback_reason=reason,
                                user_id="00000000-0000-0000-0000-000000000001",
                            )
                        )
                self.assertEqual(str(ctx.exception), "Too many AI video requests. Please try again later.")
                mock_gem.assert_not_called()

    def test_extract_with_gemini_video_model_fallback_and_duration_guard(self):
        with self.assertRaises(ValueError):
            video_worker._extract_with_gemini_video("dQw4w9WgXcQ", "en", None)
        with self.assertRaises(ValueError):
            video_worker._extract_with_gemini_video("dQw4w9WgXcQ", "en", 1900)

        seen_models = []

        def fake_gen(model, contents, config):
            seen_models.append(model)
            if len(seen_models) <= 2:
                raise RuntimeError("503 UNAVAILABLE")
            if len(seen_models) == 3:
                raise RuntimeError("404 NOT_FOUND models/gemini-3.8-flash")
            return SimpleNamespace(text="[00:05] Summary point")

        fake_client = SimpleNamespace(models=SimpleNamespace(generate_content=fake_gen))
        with patch.object(video_worker, "_get_gemini_client", return_value=fake_client), patch.object(
            video_worker.time, "sleep"
        ):
            snippets, method, lang = video_worker._extract_with_gemini_video("dQw4w9WgXcQ", "en", 300)

        self.assertEqual(method, "gemini_video")
        self.assertEqual(lang, "en")
        self.assertEqual(snippets[0]["text"], "Summary point")
        self.assertEqual(
            seen_models,
            ["gemini-3.6-flash", "gemini-3.6-flash", "gemini-3.8-flash", "gemini-2.5-flash"],
        )

    def test_run_tier3_gemini_fallback_propagates_or_preserves_reason(self):
        class FakeLoop:
            async def run_in_executor(self, _exec, fn, *args):
                return fn(*args)

        with patch.object(video_worker, "update_job_status", new=AsyncMock()), patch.object(
            video_worker, "_fetch_watch_duration_and_live", return_value=(120, False)
        ), patch.object(
            video_worker, "_extract_with_gemini_video", side_effect=RuntimeError("unmapped secret")
        ):
            with self.assertRaises(ValueError) as ctx:
                asyncio.run(
                    video_worker._run_tier3_gemini_fallback(
                        None,
                        "job-1",
                        "dQw4w9WgXcQ",
                        "en",
                        FakeLoop(),
                        progress=45,
                        step_label="Analyzing video with AI",
                        fallback_reason=video_worker._TranscriptBlockedError(
                            "YouTube temporarily blocked transcript access from this server."
                        ),
                    )
                )
        self.assertIn("temporarily blocked", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
