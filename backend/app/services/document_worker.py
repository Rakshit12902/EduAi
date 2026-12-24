import asyncio
import logging
import os
import tempfile
import uuid
from datetime import datetime, timezone
from typing import List, Optional

from qdrant_client.http.models import FieldCondition, Filter, MatchValue, PointStruct
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.core.aws import download_file_from_s3
from app.core.config import settings
from app.core.qdrant import COLLECTION_NAME, qdrant_client
from app.db.session import AsyncSessionLocal
from app.models.document import Document, DocumentChunk, ProcessingJob
from app.models.enums import DocumentStatus, JobStatus
from app.services.document_parser import (
    chunk_units,
    extract_pdf_units_and_count,
    extract_text_from_docx,
    extract_text_from_image,
    extract_text_from_txt,
)

logger = logging.getLogger(__name__)

EMBEDDING_MODEL = "gemini-embedding-001"
EXPECTED_EMBEDDING_DIM = 3072
EMBED_MAX_RETRIES = 2
BATCH_SIZE = 50
GENERIC_DOC_ERROR = "Document processing failed. Please try again later."

_gemini_client_cache: Optional[object] = None
_gemini_client_key: Optional[str] = None


def _get_gemini_client():
    global _gemini_client_cache, _gemini_client_key
    if not settings.GEMINI_API_KEY:
        raise RuntimeError(
            "GEMINI_API_KEY is not configured; cannot generate document embeddings."
        )
    if _gemini_client_cache is None or _gemini_client_key != settings.GEMINI_API_KEY:
        from google import genai

        _gemini_client_cache = genai.Client(api_key=settings.GEMINI_API_KEY)
        _gemini_client_key = settings.GEMINI_API_KEY
    return _gemini_client_cache


def _is_transient_embed_error(exc: Exception) -> bool:
    msg = str(exc).lower()
    return any(
        tok in msg
        for tok in ("429", "503", "500", "502", "504", "timeout", "temporarily unavailable", "quota")
    )


def _to_safe_user_error(exc: Exception) -> str:
    """Return only allowlisted safe error messages to clients; full detail stays in server logs."""
    msg = str(exc).strip()
    allowlisted_prefixes = (
        "Unsupported file extension:",
        "No text could be extracted from document",
        "Could not extract text from image.",
        "Image exceeds maximum allowed size",
        "DOCX document exceeds maximum allowed",
        "DOCX contains disallowed XML declarations.",
    )
    if any(msg.startswith(prefix) for prefix in allowlisted_prefixes):
        return msg[:300]
    return GENERIC_DOC_ERROR


async def get_gemini_embeddings_batch_async(texts: List[str]) -> List[List[float]]:
    """
    Generate batch embeddings via Gemini API (NO task_type so vectors match existing Qdrant index).
    Retries briefly on transient 429/503/timeout errors and fails loudly instead of inserting zero-vectors.
    """
    if not texts:
        return []
    client = _get_gemini_client()
    loop = asyncio.get_running_loop()

    last_err: Optional[Exception] = None
    for attempt in range(EMBED_MAX_RETRIES + 1):
        try:
            response = await loop.run_in_executor(
                None,
                lambda: client.models.embed_content(
                    model=EMBEDDING_MODEL,
                    contents=texts,
                ),
            )
            embeddings = getattr(response, "embeddings", None) or []
            if len(embeddings) != len(texts):
                raise RuntimeError(
                    f"Gemini returned {len(embeddings)} embeddings for {len(texts)} chunks."
                )

            vectors: List[List[float]] = []
            for idx, emb in enumerate(embeddings):
                vec = list(emb.values) if getattr(emb, "values", None) else []
                if len(vec) != EXPECTED_EMBEDDING_DIM:
                    raise RuntimeError(
                        f"Embedding {idx} has dimension {len(vec)} (expected {EXPECTED_EMBEDDING_DIM})."
                    )
                vectors.append(vec)
            return vectors
        except Exception as exc:
            last_err = exc
            if attempt < EMBED_MAX_RETRIES and _is_transient_embed_error(exc):
                delay = 1.0 * (2**attempt)
                logger.warning(
                    "Transient embedding error (attempt %d/%d), retrying in %.1fs: %s",
                    attempt + 1,
                    EMBED_MAX_RETRIES + 1,
                    delay,
                    exc,
                )
                await asyncio.sleep(delay)
                continue
            raise

    raise RuntimeError(f"Embedding batch failed: {last_err}")


async def _cleanup_partial_qdrant_points(user_id: str, chat_id: str, document_id: str) -> None:
    """Best-effort cleanup of partially upserted Qdrant vectors when processing fails mid-document."""
    try:
        await qdrant_client.delete(
            collection_name=COLLECTION_NAME,
            points_selector=Filter(
                must=[
                    FieldCondition(key="user_id", match=MatchValue(value=user_id)),
                    FieldCondition(key="chat_id", match=MatchValue(value=chat_id)),
                    FieldCondition(key="document_id", match=MatchValue(value=document_id)),
                ]
            ),
        )
    except Exception as cleanup_err:
        logger.warning("Failed to clean up partial Qdrant points for doc %s: %s", document_id, cleanup_err)


async def update_job_status(
    db: AsyncSession,
    job_id,
    status: JobStatus,
    progress: int,
    step: str,
    error: str = None,
):
    result = await db.execute(select(ProcessingJob).where(ProcessingJob.id == job_id))
    job = result.scalars().first()
    if job:
        now = datetime.now(timezone.utc)
        job.status = status
        job.progress = progress
        job.current_step = step
        if status == JobStatus.RUNNING and job.started_at is None:
            job.started_at = now
        if status in (JobStatus.COMPLETED, JobStatus.FAILED):
            job.completed_at = now
        if error:
            job.error_message = error
        await db.commit()


async def process_document_async(document_id: str):
    """
    Fully asynchronous document processing pipeline.
    Runs inside a FastAPI BackgroundTask without blocking the main event loop.
    Upserts vectors to Qdrant per 50-chunk batch to keep memory bounded on 512 MB Render.
    """
    logger.info("Starting async document processing for doc: %s", document_id)
    try:
        doc_uuid = uuid.UUID(document_id)
    except (ValueError, TypeError):
        logger.error("Invalid document_id UUID: %s", document_id)
        return {"document_id": document_id, "status": "failed", "error": "Invalid document ID"}

    user_id_str: Optional[str] = None
    chat_id_str: Optional[str] = None
    upserted_any = False

    async with AsyncSessionLocal() as db:
        try:
            doc_result = await db.execute(select(Document).where(Document.id == doc_uuid))
            doc = doc_result.scalars().first()

            job_result = await db.execute(
                select(ProcessingJob).where(ProcessingJob.document_id == doc_uuid)
            )
            job = job_result.scalars().first()

            if not doc or not job:
                logger.error("Document or Job not found for doc: %s", document_id)
                return {"document_id": document_id, "status": "failed", "error": "Not found"}

            user_id_str = str(doc.user_id)
            chat_id_str = str(doc.chat_id)

            await update_job_status(db, job.id, JobStatus.RUNNING, 10, "Downloading from storage")
            doc.status = DocumentStatus.PROCESSING
            doc.processing_started_at = datetime.now(timezone.utc)
            await db.commit()

            loop = asyncio.get_running_loop()
            with tempfile.TemporaryDirectory() as tmpdirname:
                safe_name = os.path.basename(doc.filename or "document")
                local_path = os.path.join(tmpdirname, safe_name)

                await loop.run_in_executor(None, download_file_from_s3, doc.storage_path, local_path)

                await update_job_status(db, job.id, JobStatus.RUNNING, 30, "Extracting text")

                ext = safe_name.rsplit(".", 1)[-1].lower() if "." in safe_name else ""
                if ext == "pdf":
                    units, total_pages = await loop.run_in_executor(
                        None, extract_pdf_units_and_count, local_path
                    )
                    if total_pages > 0:
                        doc.total_pages = total_pages
                elif ext in ("txt", "md"):
                    text = await loop.run_in_executor(None, extract_text_from_txt, local_path)
                    units = [{"page_number": None, "text": text}] if text.strip() else []
                elif ext == "docx":
                    text = await loop.run_in_executor(None, extract_text_from_docx, local_path)
                    units = [{"page_number": None, "text": text}] if text.strip() else []
                elif ext in ("png", "jpg", "jpeg", "webp"):
                    text = await loop.run_in_executor(None, extract_text_from_image, local_path)
                    units = [{"page_number": None, "text": text}] if text.strip() else []
                else:
                    raise ValueError(f"Unsupported file extension: {ext}")

                await update_job_status(db, job.id, JobStatus.RUNNING, 60, "Chunking text")

                chunks = await loop.run_in_executor(None, chunk_units, units)
                doc.total_chunks = len(chunks)
                await db.commit()

                if not chunks:
                    raise ValueError("No text could be extracted from document")

                await update_job_status(
                    db, job.id, JobStatus.RUNNING, 80, "Generating & indexing embeddings"
                )

                db_chunks: List[DocumentChunk] = []
                total_chunks = len(chunks)

                for batch_start in range(0, total_chunks, BATCH_SIZE):
                    batch_chunk_dicts = chunks[batch_start : batch_start + BATCH_SIZE]
                    batch_texts = [str(c["text"]) for c in batch_chunk_dicts]
                    await asyncio.sleep(0)

                    batch_embs = await get_gemini_embeddings_batch_async(batch_texts)
                    batch_points: List[PointStruct] = []

                    for i, (chunk_dict, emb) in enumerate(zip(batch_chunk_dicts, batch_embs)):
                        global_i = batch_start + i
                        chunk_uuid = uuid.uuid4()
                        chunk_id = str(chunk_uuid)
                        chunk_text_data = str(chunk_dict["text"])
                        page_number = chunk_dict.get("page_number")
                        locator = chunk_dict.get("locator")

                        payload = {
                            "chunk_id": chunk_id,
                            "user_id": user_id_str,
                            "chat_id": chat_id_str,
                            "document_id": str(doc.id),
                            "source_type": "file",
                            "filename": doc.filename,
                            "chunk_index": global_i,
                            "page_number": page_number,
                            "locator": locator,
                            "chunk_text": chunk_text_data,
                            "text": chunk_text_data,
                        }

                        batch_points.append(
                            PointStruct(id=chunk_id, vector=list(emb), payload=payload)
                        )

                        db_chunks.append(
                            DocumentChunk(
                                id=chunk_uuid,
                                document_id=doc.id,
                                chat_id=doc.chat_id,
                                user_id=doc.user_id,
                                chunk_index=global_i,
                                page_number=page_number,
                                text=chunk_text_data,
                                char_count=len(chunk_text_data),
                                qdrant_point_id=chunk_uuid,
                            )
                        )

                    # Upsert each 50-chunk batch immediately so 3072-dim vectors are not buffered in RAM.
                    upserted_any = True
                    await qdrant_client.upsert(collection_name=COLLECTION_NAME, points=batch_points)
                    batch_points.clear()

                db.add_all(db_chunks)
                doc.status = DocumentStatus.READY
                doc.processing_completed_at = datetime.now(timezone.utc)
                await update_job_status(db, job.id, JobStatus.COMPLETED, 100, "Processing complete")

                return {"document_id": document_id, "status": "completed"}

        except Exception as e:
            logger.error("Failed to process document %s: %s", document_id, e, exc_info=True)
            safe_error = _to_safe_user_error(e)

            if upserted_any and user_id_str and chat_id_str:
                await _cleanup_partial_qdrant_points(user_id_str, chat_id_str, str(doc_uuid))

            # Use a fresh session so dropped DB connections never prevent marking FAILED.
            try:
                async with AsyncSessionLocal() as err_db:
                    now = datetime.now(timezone.utc)
                    doc_result = await err_db.execute(select(Document).where(Document.id == doc_uuid))
                    err_doc = doc_result.scalars().first()
                    if err_doc:
                        err_doc.status = DocumentStatus.FAILED
                        err_doc.error_message = safe_error
                        err_doc.processing_completed_at = now
                        err_db.add(err_doc)

                    job_result = await err_db.execute(
                        select(ProcessingJob).where(ProcessingJob.document_id == doc_uuid)
                    )
                    err_job = job_result.scalars().first()
                    if err_job:
                        err_job.status = JobStatus.FAILED
                        err_job.current_step = "Failed"
                        err_job.error_message = safe_error
                        err_job.completed_at = now
                        err_db.add(err_job)

                    await err_db.commit()
            except Exception as db_err:
                logger.error("Failed to record FAILED status for doc %s: %s", document_id, db_err)

            return {"document_id": document_id, "status": "failed", "error": safe_error}
