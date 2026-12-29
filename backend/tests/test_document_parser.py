import asyncio
import io
import os
import tempfile
import unittest
import uuid
import zipfile
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from tests._env import bootstrap_test_env

bootstrap_test_env()

from app.models.document import DocumentChunk  # noqa: E402
from app.services import document_parser, indexing_utils  # noqa: E402


class DocumentParserTests(unittest.TestCase):
    def test_chunk_units_preserves_page_number_and_locator(self):
        units = [
            {"page_number": 2, "text": "A " * 800},
            {"page_number": None, "text": "Plain text unit."},
        ]
        chunks = document_parser.chunk_units(units)
        self.assertGreater(len(chunks), 2)
        self.assertEqual(chunks[0]["page_number"], 2)
        self.assertEqual(chunks[0]["locator"], "Page 2")
        self.assertIsNone(chunks[-1]["page_number"])
        self.assertIsNone(chunks[-1]["locator"])
        self.assertTrue(all(len(str(c["text"])) <= document_parser.CHUNK_SIZE for c in chunks))

    def test_safe_pixmap_matrix_clamps_and_rejects_extreme_page_area(self):
        large_page = SimpleNamespace(rect=SimpleNamespace(width=10000, height=10000))
        large_mat = document_parser._safe_pixmap_matrix(large_page)
        self.assertIsNotNone(large_mat)
        self.assertAlmostEqual(large_mat.a, 0.2, places=6)
        extreme_page = SimpleNamespace(rect=SimpleNamespace(width=50000, height=50000))
        self.assertIsNone(document_parser._safe_pixmap_matrix(extreme_page))
        normal_page = SimpleNamespace(rect=SimpleNamespace(width=612, height=792))
        mat = document_parser._safe_pixmap_matrix(normal_page)
        self.assertIsNotNone(mat)
        self.assertLessEqual(mat.a, 1.5)

    def test_extract_text_from_docx_normal_and_xxe_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok_path = os.path.join(tmp, "ok.docx")
            with zipfile.ZipFile(ok_path, "w") as z:
                z.writestr(
                    "word/document.xml",
                    '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                    "<w:body><w:p><w:r><w:t>Hello DOCX</w:t></w:r></w:p></w:body></w:document>",
                )
            self.assertEqual(document_parser.extract_text_from_docx(ok_path), "Hello DOCX")

            bad_path = os.path.join(tmp, "xxe.docx")
            with zipfile.ZipFile(bad_path, "w") as z:
                z.writestr("word/document.xml", "<!DOCTYPE foo [<!ENTITY xxe 'bad'>]><r/>")
            with self.assertRaises(ValueError):
                document_parser.extract_text_from_docx(bad_path)

    def test_describe_image_multimodal_retries_transient_503(self):
        from PIL import Image

        buf = io.BytesIO()
        Image.new("RGB", (8, 8), color="white").save(buf, format="PNG")
        img_bytes = buf.getvalue()

        calls = {"n": 0}

        def fake_generate(**kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                raise RuntimeError("503 UNAVAILABLE")
            return SimpleNamespace(text="Extracted text")

        fake_client = SimpleNamespace(models=SimpleNamespace(generate_content=fake_generate))
        with patch.object(document_parser, "_get_gemini_client", return_value=fake_client), patch.object(
            document_parser.time, "sleep"
        ) as mock_sleep:
            out = document_parser.describe_image_multimodal(img_bytes)

        self.assertEqual(out, "Extracted text")
        self.assertEqual(calls["n"], 2)
        mock_sleep.assert_called_once()

    def test_describe_image_multimodal_guards_empty_and_no_key(self):
        self.assertEqual(document_parser.describe_image_multimodal(b""), "")
        with patch.object(document_parser, "_get_gemini_client", return_value=None):
            self.assertEqual(document_parser.describe_image_multimodal(b"abc"), "")

    def test_extract_pdf_units_smart_vision_gate_caps_and_dedup(self):
        # 20 low-text pages -> unique images, hard-capped at MAX_VISION_CALLS_PER_DOC (15).
        class FakePage:
            def __init__(self, idx):
                self.idx = idx
                self.rect = SimpleNamespace(width=600, height=800)

            def get_text(self, _mode):
                return "hi"

            def get_pixmap(self, matrix=None):
                return SimpleNamespace(tobytes=lambda _fmt: f"png-bytes-{self.idx}".encode())

            def get_images(self, full=True):
                return []

        class FakeDoc:
            def __init__(self):
                self.pages = [FakePage(i) for i in range(20)]
                self.closed = False

            def __len__(self):
                return len(self.pages)

            def __getitem__(self, idx):
                return self.pages[idx]

            def close(self):
                self.closed = True

        fake_doc = FakeDoc()
        with patch.object(document_parser.fitz, "open", return_value=fake_doc), patch.object(
            document_parser, "describe_image_multimodal", return_value="ocr text"
        ) as mock_ocr:
            units, total_pages = document_parser.extract_pdf_units_and_count("dummy.pdf")

        self.assertTrue(fake_doc.closed)
        self.assertEqual(total_pages, 20)
        self.assertEqual(mock_ocr.call_count, document_parser.MAX_VISION_CALLS_PER_DOC)
        self.assertEqual(len(units), 20)

    def test_upsert_chunks_batched_upserts_per_batch_and_calls_hook(self):
        chunks = [{"text": f"chunk {i}"} for i in range(5)]
        hook_calls = {"n": 0}
        fake_qdrant = SimpleNamespace(upsert=AsyncMock())

        async def fake_embed(texts):
            return [[0.5] * 4 for _ in texts]

        def build(idx, chunk_uuid, cdict):
            return (
                {"text": cdict["text"], "chunk_index": idx},
                DocumentChunk(
                    id=chunk_uuid,
                    document_id=uuid.uuid4(),
                    chat_id=uuid.uuid4(),
                    user_id=uuid.uuid4(),
                    chunk_index=idx,
                    text=cdict["text"],
                    char_count=len(cdict["text"]),
                    qdrant_point_id=chunk_uuid,
                ),
            )

        db_chunks = asyncio.run(
            indexing_utils.upsert_chunks_batched(
                chunks,
                build,
                embed_fn=fake_embed,
                batch_size=2,
                on_first_upsert=lambda: hook_calls.__setitem__("n", hook_calls["n"] + 1),
                qdrant=fake_qdrant,
            )
        )
        self.assertEqual(len(db_chunks), 5)
        self.assertEqual(fake_qdrant.upsert.await_count, 3)
        self.assertEqual(hook_calls["n"], 1)

    def test_mark_processing_failed_updates_doc_and_job(self):
        doc_uuid = uuid.uuid4()
        fake_doc = SimpleNamespace(status=None, error_message=None, processing_completed_at=None)
        fake_job = SimpleNamespace(status=None, current_step=None, error_message=None, completed_at=None)

        session = MagicMock()
        session.execute = AsyncMock(
            side_effect=[
                SimpleNamespace(scalars=lambda: SimpleNamespace(first=lambda: fake_doc)),
                SimpleNamespace(scalars=lambda: SimpleNamespace(first=lambda: fake_job)),
            ]
        )
        session.commit = AsyncMock()
        session.add = MagicMock()

        class FakeCM:
            async def __aenter__(self):
                return session

            async def __aexit__(self, *args):
                return False

        asyncio.run(indexing_utils.mark_processing_failed(doc_uuid, "safe msg", session_factory=FakeCM))
        self.assertEqual(fake_doc.status.value, "FAILED")
        self.assertEqual(fake_doc.error_message, "safe msg")
        self.assertEqual(fake_job.status.value, "FAILED")
        self.assertEqual(fake_job.current_step, "Failed")
        session.commit.assert_awaited_once()


if __name__ == "__main__":
    unittest.main()
