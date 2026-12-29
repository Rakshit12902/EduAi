import logging
import uuid
from typing import AsyncGenerator, Union
from fastapi import Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from app.db.session import AsyncSessionLocal
from app.core.auth import verify_supabase_token
from app.models.chat import Chat
from app.models.user import UserProfile

logger = logging.getLogger(__name__)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    async with AsyncSessionLocal() as session:
        yield session


async def verify_chat_ownership(
    db: AsyncSession,
    chat_id: Union[str, uuid.UUID],
    user_id: uuid.UUID,
    detail: str = "Chat not found",
) -> Chat:
    """Validate chat_id format and return the Chat if owned by user_id, else raise HTTP 404."""
    if isinstance(chat_id, uuid.UUID):
        chat_uuid = chat_id
    else:
        try:
            chat_uuid = uuid.UUID(str(chat_id))
        except (ValueError, TypeError):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)

    result = await db.execute(
        select(Chat).where(Chat.id == chat_uuid, Chat.user_id == user_id)
    )
    chat = result.scalars().first()
    if not chat:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=detail)
    return chat

async def get_current_user(
    db: AsyncSession = Depends(get_db),
    payload: dict = Depends(verify_supabase_token)
) -> UserProfile:
    user_id_str = payload.get("sub")
    if not user_id_str:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token missing subject (sub) claim",
        )
    
    try:
        user_uuid = uuid.UUID(str(user_id_str))
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid user ID format in token",
        )

    result = await db.execute(select(UserProfile).where(UserProfile.id == user_uuid))
    user = result.scalars().first()
    
    if not user:
        # Auto-create UserProfile if it does not exist yet in the database
        email = payload.get("email") or f"{user_id_str}@example.com"
        user_meta = payload.get("user_metadata", {}) or {}
        full_name = user_meta.get("full_name") or user_meta.get("name") or email.split("@")[0]
        avatar_url = user_meta.get("avatar_url") or user_meta.get("picture")

        # Check if a profile already exists for this email (e.g. Supabase user ID changed upon recreation)
        email_result = await db.execute(select(UserProfile).where(UserProfile.email == email))
        existing_by_email = email_result.scalars().first()
        
        if existing_by_email:
            existing_by_email.id = user_uuid
            if full_name:
                existing_by_email.full_name = full_name
            if avatar_url:
                existing_by_email.avatar_url = avatar_url
            user = existing_by_email
        else:
            user = UserProfile(
                id=user_uuid,
                email=email,
                full_name=full_name,
                avatar_url=avatar_url
            )
            db.add(user)

        try:
            await db.commit()
            await db.refresh(user)
        except Exception as e:
            await db.rollback()
            # Re-fetch in case of concurrent insert (race condition on first login)
            result = await db.execute(select(UserProfile).where(UserProfile.id == user_uuid))
            user = result.scalars().first()
            if not user:
                logger.error("Failed to auto-create user profile: %s", e, exc_info=True)
                raise HTTPException(status_code=500, detail="Failed to initialize user profile")

    return user
