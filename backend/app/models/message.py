import uuid
from typing import Optional
from sqlalchemy import Column, String, DateTime, ForeignKey, Text, Integer, Numeric, Enum
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from sqlalchemy.sql import func
from app.models.base import Base
from app.models.enums import MessageRole, AnswerType

class Message(Base):
    __tablename__ = "messages"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    chat_id = Column(UUID(as_uuid=True), ForeignKey("chats.id", ondelete="CASCADE"), nullable=False, index=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("user_profiles.id", ondelete="CASCADE"), nullable=False)
    role = Column(Enum(MessageRole), nullable=False)
    content = Column(Text, nullable=False)
    answer_type = Column(Enum(AnswerType), nullable=True)
    tokens = Column(Integer, nullable=True)
    response_time_ms = Column(Integer, nullable=True)
    created_at = Column(DateTime(timezone=True), default=func.now(), nullable=False)

    # Relationships
    chat = relationship("Chat", back_populates="messages")
    user = relationship("UserProfile", back_populates="messages")
    sources = relationship("MessageSource", back_populates="message", cascade="all, delete-orphan")
    feedback = relationship("Feedback", back_populates="message", uselist=False, cascade="all, delete-orphan")

    @property
    def feedback_rating(self) -> Optional[int]:
        if self.feedback:
            return self.feedback.rating
        return None


class MessageSource(Base):
    __tablename__ = "message_sources"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    message_id = Column(UUID(as_uuid=True), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False, index=True)
    document_id = Column(UUID(as_uuid=True), ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True)
    page_number = Column(Integer, nullable=True)
    start_seconds = Column(Integer, nullable=True)
    end_seconds = Column(Integer, nullable=True)
    chunk_id = Column(UUID(as_uuid=True), nullable=True)
    chunk_index = Column(Integer, nullable=True)
    relevance_score = Column(Numeric(5, 4), nullable=True)
    excerpt = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=func.now(), nullable=False)

    # Relationships
    message = relationship("Message", back_populates="sources")
    document = relationship("Document") # one-way relationship

    @property
    def filename(self) -> Optional[str]:
        if self.document:
            return self.document.filename
        return None

    @property
    def source_type(self) -> str:
        if self.document and getattr(self.document, "source_type", None):
            return self.document.source_type
        return "file"

    @property
    def source_url(self) -> Optional[str]:
        if self.document and getattr(self.document, "source_type", None) == "youtube":
            from app.services.youtube_utils import VIDEO_ID_RE, canonical_youtube_url

            ext_id = getattr(self.document, "external_id", None)
            if ext_id and VIDEO_ID_RE.fullmatch(str(ext_id)):
                return canonical_youtube_url(str(ext_id))
        return None

    @property
    def locator(self) -> Optional[str]:
        if self.start_seconds is not None:
            from app.services.youtube_utils import format_timestamp

            return format_timestamp(self.start_seconds)
        if self.page_number is not None:
            return f"Page {self.page_number}"
        return None

    @property
    def extraction_method(self) -> Optional[str]:
        if self.document:
            return getattr(self.document, "extraction_method", None)
        return None

    @property
    def jump_url(self) -> Optional[str]:
        if self.document and getattr(self.document, "source_type", None) == "youtube":
            from app.services.youtube_utils import build_youtube_jump_url

            return build_youtube_jump_url(
                getattr(self.document, "external_id", None),
                self.start_seconds,
            )
        return None


class Feedback(Base):
    __tablename__ = "feedback"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    message_id = Column(UUID(as_uuid=True), ForeignKey("messages.id", ondelete="CASCADE"), nullable=False, unique=True)
    user_id = Column(UUID(as_uuid=True), ForeignKey("user_profiles.id", ondelete="CASCADE"), nullable=False, index=True)
    rating = Column(Integer, nullable=False)
    comment = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=func.now(), nullable=False)

    # Relationships
    message = relationship("Message", back_populates="feedback")
    user = relationship("UserProfile") # one-way relationship
