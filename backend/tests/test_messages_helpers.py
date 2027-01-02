import asyncio
import json
import unittest
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import jwt
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from tests._env import bootstrap_test_env

bootstrap_test_env()

from app.api.deps import verify_chat_ownership  # noqa: E402
from app.api.endpoints import chats, messages  # noqa: E402
from app.core import auth  # noqa: E402
from app.core.rag import RetrievedChunk  # noqa: E402
from app.models.enums import AnswerType  # noqa: E402


async def _async_iter(items):
    for item in items:
        yield item


class MessagesHelpersTests(unittest.TestCase):
    def test_resolve_model_and_groq_kwargs(self):
        self.assertEqual(messages.resolve_model("gemini-3.8-flash"), ("gemini", "gemini-3.8-flash"))
        self.assertEqual(messages.resolve_model("qwen/qwen3.6-27b"), ("groq", "qwen/qwen3.8-27b"))
        self.assertEqual(messages.resolve_model("unknown-model"), ("groq", messages.DEFAULT_GROQ_MODEL))

        oss_kw = messages._build_groq_kwargs("openai/gpt-oss-120b", [], 0.2, 512)
        self.assertEqual(oss_kw["extra_body"], {"reasoning_effort": "low"})
        qwen_kw = messages._build_groq_kwargs("qwen/qwen3.8-27b", [], 0.2, 512)
        self.assertEqual(qwen_kw["extra_body"], {"reasoning_effort": "none"})

    def test_build_gemini_contents_merges_and_drops_leading_model(self):
        sys_inst, contents = messages._build_gemini_contents([
            {"role": "system", "content": "Rule 1"},
            {"role": "assistant", "content": "drop leading"},
            {"role": "user", "content": "u1"},
            {"role": "user", "content": "u2"},
            {"role": "assistant", "content": "a1"},
        ])
        self.assertEqual(sys_inst, "Rule 1")
        self.assertEqual([c.role for c in contents], ["user", "model"])
        self.assertIn("u1\n\nu2", contents[0].parts[0].text)

    def test_parse_cited_indices_and_sanitize_excerpt(self):
        self.assertEqual(
            messages._parse_cited_indices(
                "See [S2], [S1; S3], \u3010S4\u3011, \uff3bS5, s2\uff3d, state[S4], and [S9].",
                max_index=5,
            ),
            [2, 1, 3, 4, 5],
        )
        self.assertEqual(
            messages._sanitize_excerpt("[Page 2 Visual Content:\nLine 1\nLine 2]"),
            "Line 1\nLine 2",
        )
        self.assertEqual(
            messages._sanitize_excerpt("[Page 2 Visual Content: Header]\nBody text"),
            "Body text",
        )

    def test_build_sources_cited_refusal_and_youtube_jump_url(self):
        doc_id = str(uuid.uuid4())
        chunks = [
            RetrievedChunk(
                id=str(uuid.uuid4()),
                score=0.82,
                payload={
                    "document_id": doc_id,
                    "source_type": "youtube",
                    "external_id": "dQw4w9WgXcQ",
                    "extraction_method": "yt_transcript",
                    "start_seconds": 65,
                    "end_seconds": 95,
                    "locator": "01:05",
                    "chunk_index": 2,
                    "text": "Explains eigenvalues.",
                },
            ),
            RetrievedChunk(
                id=str(uuid.uuid4()),
                score=0.50,
                payload={"document_id": doc_id, "chunk_index": 3, "text": "Unused chunk."},
            ),
        ]
        atype, sse, db_rows = messages._build_sources("Eigenvalues scale vectors [S1].", chunks, False)
        self.assertEqual(atype, AnswerType.document)
        self.assertEqual(len(sse), 1)
        self.assertEqual(sse[0]["jump_url"], "https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=65s")
        self.assertEqual(db_rows[0]["chunk_index"], 2)

        atype_ref, sse_ref, _ = messages._build_sources("This is not mentioned in the video.", chunks, True)
        self.assertEqual(atype_ref, AnswerType.general)
        self.assertEqual(sse_ref, [])

        # Fullwidth CJK brackets 【S2】 (even below STRONG_UNCITED_SCORE) & 0.62 uncited fallback
        atype_fw, sse_fw, _ = messages._build_sources("Detail here \u3010S2\u3011.", chunks, False)
        self.assertEqual(atype_fw, AnswerType.document)
        self.assertEqual(len(sse_fw), 1)
        self.assertEqual(sse_fw[0]["tag"], "S2")

        uncited_chunks = [
            RetrievedChunk(
                id=str(uuid.uuid4()),
                score=0.62,
                payload={"document_id": doc_id, "chunk_index": 4, "text": "Strong uncited match."},
            )
        ]
        atype_u, sse_u, _ = messages._build_sources("Strong factual answer without brackets.", uncited_chunks, False)
        self.assertEqual(atype_u, AnswerType.document)
        self.assertEqual(len(sse_u), 1)

        atype_ur, sse_ur, _ = messages._build_sources("This is not mentioned in the video.", uncited_chunks, False)
        self.assertEqual(atype_ur, AnswerType.general)
        self.assertEqual(sse_ur, [])

    def test_is_model_not_found_error(self):
        self.assertTrue(messages._is_model_not_found_error(RuntimeError("404 NOT_FOUND models/gemini-3.8-flash")))
        self.assertTrue(messages._is_model_not_found_error(SimpleNamespace(status_code=404)))
        self.assertFalse(messages._is_model_not_found_error(RuntimeError("Request req_404999 timed out")))

    def test_think_filter_handles_split_tags(self):
        tf = messages.ThinkFilter()
        out = tf.process("Hi <thi") + tf.process("nk>secret</th") + tf.process("ink> there") + tf.flush()
        self.assertEqual(out, "Hi  there")

    def test_stream_llm_with_fallback_on_empty_stream(self):
        chunk = SimpleNamespace(
            choices=[SimpleNamespace(delta=SimpleNamespace(content="Fallback ok"), finish_reason="stop")],
            usage=SimpleNamespace(total_tokens=42),
        )
        calls = []

        async def fake_open(provider, model_id, _msgs, _temp, _out):
            calls.append((provider, model_id))
            if len(calls) == 1:
                return _async_iter([])  # Empty stream triggers fallback.
            return _async_iter([chunk])

        async def fake_prepare(**kwargs):
            return ([], [{"role": "user", "content": "hi"}])

        outcome = messages._StreamOutcome()

        async def run():
            events = []
            async for ev in messages._stream_llm_with_fallback(
                chat_id="c1",
                query="hi",
                history=[],
                retrieved_chunks=[],
                user_lang="en",
                user_temp=0.2,
                user_max_tokens=512,
                attempts=[("groq", "openai/gpt-oss-120b", False), ("gemini", "gemini-3.8-flash", False)],
                outcome=outcome,
            ):
                events.append(ev)
            return events

        with patch.object(messages, "_open_provider_stream", side_effect=fake_open), patch.object(
            messages, "_prepare_provider_prompt", side_effect=fake_prepare
        ):
            events = asyncio.run(run())

        self.assertEqual(calls, [("groq", "openai/gpt-oss-120b"), ("gemini", "gemini-3.8-flash")])
        self.assertEqual(outcome.used_provider, "gemini")
        self.assertEqual(outcome.reported_total_tokens, 42)
        self.assertEqual(json.loads(events[0].removeprefix("data: ").strip())["text"], "Fallback ok")

    def test_verify_chat_ownership_and_auth_alg_none_rejected(self):
        fake_chat = SimpleNamespace(id=uuid.uuid4())
        db_ok = SimpleNamespace(
            execute=AsyncMock(return_value=SimpleNamespace(scalars=lambda: SimpleNamespace(first=lambda: fake_chat)))
        )
        self.assertIs(asyncio.run(verify_chat_ownership(db_ok, str(fake_chat.id), uuid.uuid4())), fake_chat)

        with self.assertRaises(HTTPException) as bad_uuid:
            asyncio.run(verify_chat_ownership(db_ok, "not-a-uuid", uuid.uuid4(), detail="Custom 404"))
        self.assertEqual(bad_uuid.exception.status_code, 404)
        self.assertEqual(bad_uuid.exception.detail, "Custom 404")

        unsigned = jwt.encode({"sub": "123"}, None, algorithm="none")
        creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=unsigned)
        with self.assertRaises(HTTPException) as auth_err:
            auth.verify_supabase_token(creds)
        self.assertEqual(auth_err.exception.status_code, 401)

        no_exp = jwt.encode({"sub": "123"}, auth.settings.SUPABASE_JWT_SECRET, algorithm="HS256")
        with self.assertRaises(HTTPException) as exp_err:
            auth.verify_supabase_token(HTTPAuthorizationCredentials(scheme="Bearer", credentials=no_exp))
        self.assertEqual(exp_err.exception.status_code, 401)

        with patch.object(auth.jwt, "get_unverified_header", return_value={"typ": "JWT"}):
            with self.assertRaises(HTTPException) as missing_alg_err:
                auth.verify_supabase_token(HTTPAuthorizationCredentials(scheme="Bearer", credentials="x.y.z"))
            self.assertEqual(missing_alg_err.exception.status_code, 401)

    def test_delete_chat_filters_qdrant_by_user_and_chat(self):
        user_id = uuid.uuid4()
        chat_id = uuid.uuid4()
        fake_chat = SimpleNamespace(id=chat_id, user_id=user_id)
        db = SimpleNamespace(
            execute=AsyncMock(return_value=SimpleNamespace(scalars=lambda: SimpleNamespace(first=lambda: fake_chat))),
            delete=AsyncMock(),
            commit=AsyncMock(),
        )
        fake_qdrant = SimpleNamespace(delete=AsyncMock())
        with patch.object(chats, "delete_s3_prefix"), patch.object(chats, "qdrant_client", fake_qdrant):
            asyncio.run(chats.delete_chat(chat_id, db=db, current_user=SimpleNamespace(id=user_id)))

        fake_qdrant.delete.assert_awaited_once()
        points_filter = fake_qdrant.delete.await_args.kwargs["points_selector"]
        kv = {c.key: c.match.value for c in points_filter.must}
        self.assertEqual(kv, {"user_id": str(user_id), "chat_id": str(chat_id)})


if __name__ == "__main__":
    unittest.main()
