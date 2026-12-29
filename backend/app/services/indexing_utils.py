import asyncio
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from qdrant_client.http.models import FieldCondition, Filter, MatchValue, PointStruct
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.core.config import settings
from app.core.gemini_client import get_gemini_client, is_transient_gemini_error
from app.core.qdrant import COLLECTION_NAME, qdrant_client
from app.core.text_utils import scrub_credentials
from app.db.session import AsyncSessionLocal
from app.models.document import Document, DocumentChunk, ProcessingJob
from app.models.enums import DocumentStatus, JobStatus

logger = logging.getLogger(__name__)

EMBEDDING_MODEL = "gemini-embedding-001"
EXPECTED_EMBEDDING_DIM = 3072
EMBED_MAX_RETRIES = 2
BATCH_SIZE = 50


async def get_gemini_embeddings_batch_async(
    texts: List[str],
    client_getter: Optional[Callable[[], Any]] = None,
) -> List[List[float]]:
    """
    Generate batch embeddings via Gemini API (NO task_type so vectors match existing Qdrant index).
    Retries briefly on transient errors and fails loudly instead of inserting zero-vectors.
    """
    if not texts:
        return []

    if client_getter is not None:
        client = client_getter()
    else:
        client = get_gemini_client(
            api_key=getattr(settings, "GEMINI_API_KEY", ""),
            required=True,
            error_message="GEMINI_API_KEY is not configured; cannot generate document embeddings.",
        )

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
            if attempt < EMBED_MAX_RETRIES and is_transient_gemini_error(exc):
                delay = 1.0 * (2**attempt)
                logger.warning(
                    "Transient embedding error (attempt %d/%d), retrying in %.1fs: %s",
                    attempt + 1,
                    EMBED_MAX_RETRIES + 1,
                    delay,
                    scrub_credentials(str(exc)),
                )
                await asyncio.sleep(delay)
                continue
            raise

    raise RuntimeError(f"Embedding batch failed: {last_err}")


async def cleanup_partial_qdrant_points(user_id: str, chat_id: str, document_id: str) -> None:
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
        logger.warning(
            "Failed to clean up partial Qdrant points for doc %s: %s",
            document_id,
            cleanup_err,
        )


async def update_job_status(
    db: AsyncSession,
    job_id: Any,
    status: JobStatus,
    progress: int,
    step: str,
    error: Optional[str] = None,
) -> None:
    """Update a ProcessingJob row and commit progress to Postgres."""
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


async def upsert_chunks_batched(
    chunks: List[Dict[str, Any]],
    build_point_and_chunk: Callable[[int, uuid.UUID, Dict[str, Any]], Tuple[Dict[str, Any], DocumentChunk]],
    *,
    embed_fn: Callable[[List[str]], Any] = get_gemini_embeddings_batch_async,
    batch_size: int = BATCH_SIZE,
    on_first_upsert: Optional[Callable[[], None]] = None,
    qdrant: Any = None,
) -> List[DocumentChunk]:
    """
    Embed and upsert chunks to Qdrant in bounded batches so 3072-dim vectors never accumulate in RAM.
    Returns the matching DocumentChunk ORM objects ready to be added to Postgres.
    """
    client = qdrant if qdrant is not None else qdrant_client
    db_chunks: List[DocumentChunk] = []
    marked_upserted = False

    for batch_start in range(0, len(chunks), batch_size):
        batch_dicts = chunks[batch_start : batch_start + batch_size]
        batch_texts = [str(c["text"]) for c in batch_dicts]
        await asyncio.sleep(0)

        batch_embs = await embed_fn(batch_texts)
        batch_points: List[PointStruct] = []

        for i, (chunk_dict, emb) in enumerate(zip(batch_dicts, batch_embs)):
            global_i = batch_start + i
            chunk_uuid = uuid.uuid4()
            payload, db_chunk = build_point_and_chunk(global_i, chunk_uuid, chunk_dict)
            batch_points.append(
                PointStruct(id=str(chunk_uuid), vector=list(emb), payload=payload)
            )
            db_chunks.append(db_chunk)

        if not marked_upserted:
            marked_upserted = True
            if on_first_upsert is not None:
                on_first_upsert()

        await client.upsert(collection_name=COLLECTION_NAME, points=batch_points)
        batch_points.clear()

    return db_chunks


async def mark_processing_failed(
    doc_uuid: uuid.UUID,
    safe_error: str,
    *,
    log_label: str = "doc",
    session_factory: Any = None,
) -> None:
    """
    Mark Document and ProcessingJob FAILED using a fresh DB session so dropped
    connections during long extraction never leave jobs stuck in RUNNING.
    """
    factory = session_factory if session_factory is not None else AsyncSessionLocal
    try:
        async with factory() as err_db:
            now = datetime.now(timezone.utc)
            doc_res = await err_db.execute(select(Document).where(Document.id == doc_uuid))
            err_doc = doc_res.scalars().first()
            if err_doc:
                err_doc.status = DocumentStatus.FAILED
                err_doc.error_message = safe_error
                err_doc.processing_completed_at = now
                err_db.add(err_doc)

            job_res = await err_db.execute(
                select(ProcessingJob).where(ProcessingJob.document_id == doc_uuid)
            )
            err_job = job_res.scalars().first()
            if err_job:
                err_job.status = JobStatus.FAILED
                err_job.current_step = "Failed"
                err_job.error_message = safe_error
                err_job.completed_at = now
                err_db.add(err_job)

            await err_db.commit()
    except Exception as db_err:
        logger.error("Failed to record FAILED status for %s %s: %s", log_label, doc_uuid, db_err)
