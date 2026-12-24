from typing import List, Optional
from pydantic import BaseModel, ConfigDict, Field
from uuid import UUID
from datetime import datetime
from app.models.enums import MessageRole, AnswerType

class MessageSourceSchema(BaseModel):
    id: UUID
    message_id: UUID
    document_id: UUID
    filename: Optional[str] = None
    source_type: Optional[str] = "file"
    source_url: Optional[str] = None
    page_number: Optional[int] = None
    start_seconds: Optional[int] = None
    end_seconds: Optional[int] = None
    locator: Optional[str] = None
    jump_url: Optional[str] = None
    extraction_method: Optional[str] = None
    chunk_id: Optional[UUID] = None
    chunk_index: Optional[int] = None
    relevance_score: Optional[float] = None
    excerpt: Optional[str] = None
    
    model_config = ConfigDict(from_attributes=True)

class MessageBase(BaseModel):
    role: MessageRole
    content: str = Field(default="", max_length=32000)

class MessageCreate(BaseModel):
    role: MessageRole
    content: str = Field(..., min_length=1, max_length=32000)
    model: Optional[str] = None

class MessageResponse(MessageBase):
    id: UUID
    chat_id: UUID
    answer_type: Optional[AnswerType] = None
    tokens: Optional[int] = None
    response_time_ms: Optional[int] = None
    created_at: datetime
    feedback_rating: Optional[int] = None
    sources: List[MessageSourceSchema] = []
    
    model_config = ConfigDict(from_attributes=True)
