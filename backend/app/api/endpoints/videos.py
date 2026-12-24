import logging
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.api.deps import get_current_user, get_db
from app.core.config import settings
from app.core.rate_limit import enforce_rate_limit
from app.models.chat import Chat
from app.models.document import Document, ProcessingJob
from app.models.enums import DocumentStatus, JobStatus
from app.services.video_worker import process_video_async
from app.services.youtube_utils import (
    canonical_youtube_url,
    parse_youtube_url,
    validate_preferred_language,
)

logger = logging.getLogger(__name__)
router = APIRouter()


class VideoIngestRequest(BaseModel):
    url: str = Field(..., min_length=1, max_length=2048)
    include_visuals: bool = False
    preferred_language: str = Field(default="en", max_length=16)


@router.post("/chats/{chat_id}/videos", status_code=status.HTTP_201_CREATED)
@router.post("/chats/{chat_id}/videos/", status_code=status.HTTP_201_CREATED, include_in_schema=False)
async def ingest_video(
    chat_id: uuid.UUID,
    body: VideoIngestRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Validate and queue a public YouTube video URL for transcript indexing."""
    user_id = current_user.id

    # 1. Validate chat ownership
    chat_res = await db.execute(
        select(Chat).where(Chat.id == chat_id, Chat.user_id == user_id)
    )
    if not chat_res.scalar_one_or_none():
        raise HTTPException(status_code=404, detail="Chat not found or access denied")

    # 2. Strict URL + SSRF allowlist validation
    try:
        video_id = parse_youtube_url(body.url)
        preferred_lang = validate_preferred_language(body.preferred_language)
    except ValueError as val_err:
        raise HTTPException(status_code=400, detail=str(val_err))

    canon_url = canonical_youtube_url(video_id)

    # 3. Duplicate guard within chat_id
    dup_res = await db.execute(
        select(Document).where(
            Document.chat_id == chat_id,
            Document.user_id == user_id,
            Document.external_id == video_id,
            Document.status.in_(
                [DocumentStatus.UPLOADING, DocumentStatus.PROCESSING, DocumentStatus.READY]
            ),
        )
    )
    existing = dup_res.scalars().first()
    if existing:
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": "This video has already been added to this chat.",
                "document_id": str(existing.id),
            },
        )

    # 4. Atomic Redis per-user hourly rate limit (with DB-backed fallback if Redis unset/down)
    # Check video_ingest (10/hr) BEFORE video_visual (3/hr) so users already over the total cap
    # do not burn a visual-analysis slot.
    max_per_hour = int(getattr(settings, "MAX_VIDEOS_PER_HOUR_PER_USER", 10))
    rl_result = await enforce_rate_limit(
        user_id=user_id,
        bucket="video_ingest",
        limit=max_per_hour,
        window_seconds=3600,
        detail=f"Rate limit reached ({max_per_hour} videos per hour). Please try again later.",
    )
    if rl_result.backend != "redis":
        one_hour_ago = datetime.now(timezone.utc) - timedelta(hours=1)
        count_res = await db.execute(
            select(func.count(Document.id)).where(
                Document.user_id == user_id,
                Document.source_type == "youtube",
                Document.created_at >= one_hour_ago,
            )
        )
        recent_count = int(count_res.scalar() or 0)
        if recent_count >= max_per_hour:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail=f"Rate limit reached ({max_per_hour} videos per hour). Please try again later.",
                headers={"Retry-After": "3600"},
            )

    if body.include_visuals:
        max_visual = int(getattr(settings, "MAX_VISUAL_VIDEOS_PER_HOUR_PER_USER", 3))
        vis_rl = await enforce_rate_limit(
            user_id=user_id,
            bucket="video_visual",
            limit=max_visual,
            window_seconds=3600,
            detail=f"Visual video analysis limit reached ({max_visual} per hour). Please try again later.",
        )
        if vis_rl.backend != "redis":
            one_hour_ago = datetime.now(timezone.utc) - timedelta(hours=1)
            vis_count_res = await db.execute(
                select(func.count(Document.id)).where(
                    Document.user_id == user_id,
                    Document.source_type == "youtube",
                    Document.extraction_method == "gemini_video",
                    Document.created_at >= one_hour_ago,
                )
            )
            if int(vis_count_res.scalar() or 0) >= max_visual:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail=f"Visual video analysis limit reached ({max_visual} per hour). Please try again later.",
                    headers={"Retry-After": "3600"},
                )

    # 5. Create Document + ProcessingJob rows (race-safe via partial unique index)
    document_uuid = uuid.uuid4()
    placeholder_title = f"YouTube Video ({video_id})"
    new_document = Document(
        id=document_uuid,
        chat_id=chat_id,
        user_id=user_id,
        filename=placeholder_title,
        original_filename=placeholder_title,
        source_type="youtube",
        source_url=canon_url,
        external_id=video_id,
        file_type="youtube",
        mime_type="video/youtube",
        file_size=0,
        storage_path=canon_url,
        status=DocumentStatus.UPLOADING,
    )
    new_job = ProcessingJob(
        document_id=document_uuid,
        status=JobStatus.QUEUED,
        progress=0,
        current_step="Queued",
    )
    db.add(new_document)
    db.add(new_job)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        dup_after = await db.execute(
            select(Document.id).where(
                Document.chat_id == chat_id,
                Document.user_id == user_id,
                Document.external_id == video_id,
                Document.status.in_(
                    [DocumentStatus.UPLOADING, DocumentStatus.PROCESSING, DocumentStatus.READY]
                ),
            )
        )
        existing_id = dup_after.scalar_one_or_none()
        if existing_id is None:
            raise
        return JSONResponse(
            status_code=status.HTTP_409_CONFLICT,
            content={
                "detail": "This video has already been added to this chat.",
                "document_id": str(existing_id),
            },
        )

    background_tasks.add_task(
        process_video_async,
        str(document_uuid),
        preferred_lang,
        bool(body.include_visuals),
    )

    return {
        "document_id": str(document_uuid),
        "job_id": str(new_job.id),
        "title": "Fetching video metadata...",
        "source_type": "youtube",
        "source_url": canon_url,
        "external_id": video_id,
        "status": "QUEUED",
    }
