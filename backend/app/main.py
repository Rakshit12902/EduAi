import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import func
from sqlalchemy.future import select

from app.api.api import api_router
from app.core.config import settings
from app.core.qdrant import init_qdrant
from app.core.rag import init_models
from app.core.rate_limit import close_redis_client
from app.db.session import AsyncSessionLocal
from app.models.document import Document, ProcessingJob
from app.models.enums import DocumentStatus, JobStatus

logger = logging.getLogger(__name__)

STALE_JOB_MINUTES = 10
STALE_JOB_ERROR = "Server restarted during processing — please retry."


async def recover_stale_jobs(stale_minutes: int = STALE_JOB_MINUTES) -> int:
    """
    Mark QUEUED/RUNNING ProcessingJob rows older than stale_minutes (and their
    corresponding Document rows) as FAILED so interrupted BackgroundTasks never hang.
    """
    cutoff = datetime.now(timezone.utc) - timedelta(minutes=stale_minutes)
    now = datetime.now(timezone.utc)
    recovered = 0
    try:
        async with AsyncSessionLocal() as db:
            result = await db.execute(
                select(ProcessingJob).where(
                    ProcessingJob.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
                    func.coalesce(ProcessingJob.started_at, ProcessingJob.created_at) < cutoff,
                )
            )
            stale_jobs = result.scalars().all()
            doc_ids = [job.document_id for job in stale_jobs if job.document_id is not None]
            for job in stale_jobs:
                job.status = JobStatus.FAILED
                job.current_step = "Failed"
                job.error_message = STALE_JOB_ERROR
                job.completed_at = now
                db.add(job)
                recovered += 1

            if doc_ids:
                doc_result = await db.execute(
                    select(Document).where(Document.id.in_(doc_ids))
                )
                for doc in doc_result.scalars().all():
                    if doc.status not in (
                        DocumentStatus.READY,
                        DocumentStatus.DELETED,
                        DocumentStatus.FAILED,
                    ):
                        doc.status = DocumentStatus.FAILED
                        doc.error_message = STALE_JOB_ERROR
                        doc.processing_completed_at = now
                        db.add(doc)

            # Also mark orphaned UPLOADING/PROCESSING docs with no job row older than cutoff.
            orphan_result = await db.execute(
                select(Document).where(
                    Document.status.in_([DocumentStatus.UPLOADING, DocumentStatus.PROCESSING]),
                    func.coalesce(Document.processing_started_at, Document.created_at) < cutoff,
                    ~Document.id.in_(select(ProcessingJob.document_id)),
                )
            )
            for orphan in orphan_result.scalars().all():
                orphan.status = DocumentStatus.FAILED
                orphan.error_message = STALE_JOB_ERROR
                orphan.processing_completed_at = now
                db.add(orphan)
                recovered += 1

            if recovered > 0:
                await db.commit()
                logger.warning("Recovered %d stale processing job(s)/doc(s) on startup.", recovered)
    except Exception as exc:
        logger.error("Failed to recover stale jobs on startup: %s", exc)
    return recovered


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Startup
    await init_qdrant()
    await recover_stale_jobs()
    # Run startup initialization in executor to avoid blocking async loop
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, init_models)
    yield
    # Shutdown
    await close_redis_client()


app = FastAPI(
    title=settings.PROJECT_NAME,
    description="RAG-Based AI Teaching Assistant Backend",
    version=settings.VERSION,
    lifespan=lifespan,
)

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.BACKEND_CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix=settings.API_V1_STR)


@app.get("/")
def read_root():
    return {
        "message": "Welcome to the EduAI Backend API. Visit /docs for the interactive documentation."
    }


@app.get("/health")
def health_check():
    return {"status": "ok", "message": "EduAI backend is running"}
