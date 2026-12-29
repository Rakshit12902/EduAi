import logging
import uuid
from typing import List

from fastapi import APIRouter, Depends, Query, status
from qdrant_client.http.models import FieldCondition, Filter, MatchValue
from sqlalchemy import desc
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select

from app.api.deps import get_current_user, get_db, verify_chat_ownership
from app.core.aws import delete_s3_prefix
from app.core.qdrant import COLLECTION_NAME, qdrant_client
from app.models.chat import Chat
from app.models.user import UserProfile
from app.schemas.chat import ChatCreate, ChatResponse, ChatUpdate

logger = logging.getLogger(__name__)
router = APIRouter()

@router.post("/", response_model=ChatResponse, status_code=status.HTTP_201_CREATED)
async def create_chat(
    chat_in: ChatCreate,
    db: AsyncSession = Depends(get_db),
    current_user: UserProfile = Depends(get_current_user)
):
    chat = Chat(
        user_id=current_user.id,
        title=chat_in.title,
        description=chat_in.description
    )
    db.add(chat)
    await db.commit()
    await db.refresh(chat)
    return chat

@router.get("/", response_model=List[ChatResponse])
async def read_chats(
    skip: int = Query(default=0, ge=0),
    limit: int = Query(default=20, ge=1, le=100),
    include_archived: bool = False,
    db: AsyncSession = Depends(get_db),
    current_user: UserProfile = Depends(get_current_user)
):
    query = select(Chat).where(Chat.user_id == current_user.id)
    if not include_archived:
        query = query.where(Chat.is_archived.is_(False))
    
    query = query.order_by(desc(Chat.last_message_at).nulls_last(), desc(Chat.created_at))
    query = query.offset(skip).limit(limit)
    
    result = await db.execute(query)
    chats = result.scalars().all()
    return chats

@router.patch("/{chat_id}", response_model=ChatResponse)
async def update_chat(
    chat_id: uuid.UUID,
    chat_in: ChatUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: UserProfile = Depends(get_current_user)
):
    chat = await verify_chat_ownership(db, chat_id, current_user.id)
    
    update_data = chat_in.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(chat, field, value)
        
    await db.commit()
    await db.refresh(chat)
    return chat

@router.get("/{chat_id}", response_model=ChatResponse)
async def read_chat(
    chat_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: UserProfile = Depends(get_current_user)
):
    chat = await verify_chat_ownership(db, chat_id, current_user.id)
    return chat

@router.delete("/{chat_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_chat(
    chat_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: UserProfile = Depends(get_current_user)
):
    chat = await verify_chat_ownership(db, chat_id, current_user.id)
        
    # Delete uploaded document files from S3
    try:
        delete_s3_prefix(f"{current_user.id}/{chat_id}")
    except Exception as e:
        logger.error("Error cleaning up S3 storage for chat %s: %s", chat_id, e)

    # Delete vector points from Qdrant
    try:
        await qdrant_client.delete(
            collection_name=COLLECTION_NAME,
            points_selector=Filter(
                must=[
                    FieldCondition(key="user_id", match=MatchValue(value=str(current_user.id))),
                    FieldCondition(key="chat_id", match=MatchValue(value=str(chat_id))),
                ]
            ),
        )
    except Exception as e:
        logger.error("Error cleaning up Qdrant vectors for chat %s: %s", chat_id, e)

    await db.delete(chat)
    await db.commit()
    return None
