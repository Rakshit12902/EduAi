import asyncio
import logging
import os
import tempfile
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy.future import select

from app.core.aws import download_file_from_s3
from app.core.config import settings
from app.core.gemini_client import get_gemini_client, is_transient_gemini_error
from app.core.qdrant import qdrant_client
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
from app.services.indexing_utils import (
    BATCH_SIZE,
    EMBEDDING_MODEL,
    EXPECTED_EMBEDDING_DIM,
    cleanup_partial_qdrant_points as _cleanup_partial_qdrant_points,
    get_gemini_embeddings_batch_async,
    mark_processing_failed,
    update_job_status,
    upsert_chunks_batched,
)

logger = logging.getLogger(__name__)

GENERIC_DOC_ERROR = "Document processing failed. Please try again later."
_is_transient_embed_error = is_transient_gemini_error

_ALLOWLISTED_DOC_ERROR_PREFIXES = (
    "Unsupported file extension:",
    "No text could be extracted from document",
    "Could not extract text from image.",
    "Image exceeds maximum allowed size",
    "DOCX document exceeds maximum allowed",
    "DOCX contains disallowed XML declarations.",
)


def _get_gemini_client():
    return get_gemini_client(
        api_key=getattr(settings, "GEMINI_API_KEY", ""),
        required=True,
        error_message="GEMINI_API_KEY is not configured; cannot generate document embeddings.",
    )


def _to_safe_user_error(exc: Exception) -> str:
    """Return only allowlisted safe error messages to clients; full detail stays in server logs."""
    msg = str(exc).strip()
    if any(msg.startswith(prefix) for prefix in _ALLOWLISTED_DOC_ERROR_PREFIXES):
        return msg[:300]
    return GENERIC_DOC_ERROR


async def _extract_document_units(
    loop: asyncio.AbstractEventLoop,
    local_path: str,
    safe_name: str,
    doc: Document,
) -> List[Dict[str, Optional[object]]]:
    """Dispatch file extraction by extension and record total_pages for PDFs."""
    ext = safe_name.rsplit(".", 1)[-1].lower() if "." in safe_name else ""
    if ext == "pdf":
        units, total_pages = await loop.run_in_executor(
            None, extract_pdf_units_and_count, local_path
        )
        if total_pages > 0:
            doc.total_pages = total_pages
        return units
    if ext in ("txt", "md"):
        text = await loop.run_in_executor(None, extract_text_from_txt, local_path)
        return [{"page_number": None, "text": text}] if text.strip() else []
    if ext == "docx":
        text = await loop.run_in_executor(None, extract_text_from_docx, local_path)
        return [{"page_number": None, "text": text}] if text.strip() else []
    if ext in ("png", "jpg", "jpeg", "webp"):
        text = await loop.run_in_executor(None, extract_text_from_image, local_path)
        return [{"page_number": None, "text": text}] if text.strip() else []
    raise ValueError(f"Unsupported file extension: {ext}")


def _build_document_point_and_chunk(
    doc: Document,
    user_id_str: str,
    chat_id_str: str,
    global_i: int,
    chunk_uuid: uuid.UUID,
    chunk_dict: Dict[str, Any],
) -> Tuple[Dict[str, Any], DocumentChunk]:
    """Build Qdrant payload and matching DocumentChunk row for a file chunk."""
    chunk_text_data = str(chunk_dict["text"])
    page_number = chunk_dict.get("page_number")
    locator = chunk_dict.get("locator")
    payload = {
        "chunk_id": str(chunk_uuid),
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
    db_chunk = DocumentChunk(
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
    return payload, db_chunk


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

    def _mark_upserted() -> None:
        nonlocal upserted_any
        upserted_any = True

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
                units = await _extract_document_units(loop, local_path, safe_name, doc)

                await update_job_status(db, job.id, JobStatus.RUNNING, 60, "Chunking text")
                chunks = await loop.run_in_executor(None, chunk_units, units)
                doc.total_chunks = len(chunks)
                await db.commit()

                if not chunks:
                    raise ValueError("No text could be extracted from document")

                await update_job_status(
                    db, job.id, JobStatus.RUNNING, 80, "Generating & indexing embeddings"
                )
                db_chunks = await upsert_chunks_batched(
                    chunks,
                    lambda idx, cid, cdict: _build_document_point_and_chunk(
                        doc, user_id_str, chat_id_str, idx, cid, cdict
                    ),
                    embed_fn=get_gemini_embeddings_batch_async,
                    batch_size=BATCH_SIZE,
                    on_first_upsert=_mark_upserted,
                    qdrant=qdrant_client,
                )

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

            await mark_processing_failed(
                doc_uuid,
                safe_error,
                log_label="doc",
                session_factory=AsyncSessionLocal,
            )
            return {"document_id": document_id, "status": "failed", "error": safe_error}


__all__ = [
    "BATCH_SIZE",
    "EMBEDDING_MODEL",
    "EXPECTED_EMBEDDING_DIM",
    "GENERIC_DOC_ERROR",
    "_cleanup_partial_qdrant_points",
    "_get_gemini_client",
    "_is_transient_embed_error",
    "_to_safe_user_error",
    "get_gemini_embeddings_batch_async",
    "process_document_async",
    "update_job_status",
]
