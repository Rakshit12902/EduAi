import asyncio
import json
import logging
import re
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload

from app.api.deps import get_current_user, get_db, verify_chat_ownership
from app.core.config import settings
from app.core.gemini_client import get_gemini_client
from app.core.rag import (
    build_prompt_with_chunks,
    embed_query,
    format_source_locator,
    groq_client,
    is_summary_intent,
    rerank_chunks,
    retrieve_chunks,
)
from app.core.rate_limit import enforce_rate_limit
from app.core.token_budget import (
    cap_output_tokens,
    estimate_messages_tokens,
    estimate_tokens,
    get_budget,
)
from app.db.session import AsyncSessionLocal
from app.models.chat import Chat
from app.models.document import Document
from app.models.enums import AnswerType, MessageRole
from app.models.message import Feedback, Message, MessageSource
from app.models.settings import UserSettings
from app.models.user import UserProfile
from app.schemas.message import MessageCreate, MessageResponse
from app.services.youtube_utils import (
    VIDEO_ID_RE,
    build_youtube_jump_url,
    canonical_youtube_url,
    format_timestamp,
)

logger = logging.getLogger(__name__)
router = APIRouter()

DEFAULT_GROQ_MODEL = "openai/gpt-oss-120b"
DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
GEMINI_FALLBACK_MODEL = "gemini-3.6-flash"
STREAM_CHUNK_TIMEOUT_SECONDS = 30.0
STRONG_UNCITED_SCORE = 0.58

# Single source of truth mapping UI/legacy model IDs -> (provider, api_model_id).
MODEL_CONFIG_MAP: Dict[str, Tuple[str, str]] = {
    # Gemini models (route directly to their real API model ID)
    "gemini-3.8-flash": ("gemini", "gemini-3.8-flash"),
    "gemini-3.6-flash": ("gemini", "gemini-3.6-flash"),
    # Active Groq models
    "openai/gpt-oss-120b": ("groq", "openai/gpt-oss-120b"),
    "openai/gpt-oss-20b": ("groq", "openai/gpt-oss-20b"),
    "qwen/qwen3.8-27b": ("groq", "qwen/qwen3.8-27b"),
    "qwen/qwen3.6-27b": ("groq", "qwen/qwen3.8-27b"),
    # Active NVIDIA Free Endpoint models
    "nvidia/nemotron-3.5-bolt-e4b": ("nvidia", "nvidia/nemotron-3.5-bolt-e4b"),
    "minimaxai/minimax-m3.1-flash": ("nvidia", "minimaxai/minimax-m3.1-flash"),
    # Short aliases
    "gpt-oss-120b": ("groq", "openai/gpt-oss-120b"),
    "gpt-oss-20b": ("groq", "openai/gpt-oss-20b"),
    "qwen3.8-27b": ("groq", "qwen/qwen3.8-27b"),
    # Legacy aliases
    "claude-sonnet-4.6": ("groq", "openai/gpt-oss-120b"),
    "claude-opus-4.6": ("groq", "openai/gpt-oss-120b"),
    "llama-3.3-70b-versatile": ("groq", "openai/gpt-oss-120b"),
    "llama-3.1-8b-instant": ("groq", "openai/gpt-oss-20b"),
    "deepseek-r1-distill-llama-70b": ("groq", "qwen/qwen3.8-27b"),
    "gemma2-9b-it": ("groq", "openai/gpt-oss-20b"),
    "gemma-2-9b-it": ("groq", "openai/gpt-oss-20b"),
}

# Avoid matching code/array indexing like state[S1]; support ASCII [S1] and CJK fullwidth 【S1】/［S1］.
_CITATION_GROUP_RE = re.compile(
    r"(?<![A-Za-z0-9_])[\[\u3010\uff3b]((?:[sS]\d+\s*[,;\u3001]\s*)*[sS]\d+)[\]\u3011\uff3d]"
)
_CITATION_NUM_RE = re.compile(r"[sS](\d+)")
_MODEL_NOT_FOUND_STATUS_RE = re.compile(r"\b404\b")
_REFUSAL_RE = re.compile(
    r"\b(?:cannot\s+find|could\s+not\s+find|do\s+not\s+know|don't\s+know|"
    r"no\s+information\s+(?:available|found|provided)|"
    r"not\s+(?:available|mentioned)\s+in\s+(?:the|this|your)\s+(?:uploaded|provided|doc(?:ument)?|pdf|file|video|notes?|context|source)|"
    r"(?:doc(?:ument)?|pdf|file|video|notes?)\s+does(?:n't|\s+not)\s+mention|"
    r"not\s+in\s+the\s+(?:uploaded|provided)|unable\s+to\s+find|"
    r"(?:doc(?:ument)?|pdf|file|video|notes?)\s+mein[^.\n]{0,40}\bnahi[n]?\s+(?:mili|mila|mile|hai|diya|diye|maujood))\b|"
    r"(?:दस्तावेज़|पीडीएफ|फ़ाइल|वीडियो)\s+में[^।\n]{0,40}(?:उपलब्ध\s+नहीं|नहीं\s+(?:मिली|मिला|है|दिया))",
    re.IGNORECASE,
)

def _get_gemini_client() -> Any:
    return get_gemini_client(api_key=settings.GEMINI_API_KEY, required=True)


class ThinkFilter:
    def __init__(self):
        self.in_think = False
        self.buffer = ""
        self.think_start_tag = "<think>"
        self.think_end_tag = "</think>"

    def process(self, chunk: str) -> str:
        self.buffer += chunk
        output = ""
        while self.buffer:
            if self.in_think:
                end_idx = self.buffer.find(self.think_end_tag)
                if end_idx != -1:
                    self.in_think = False
                    self.buffer = self.buffer[end_idx + len(self.think_end_tag) :]
                else:
                    potential_partial = False
                    for i in range(1, len(self.think_end_tag)):
                        if self.buffer.endswith(self.think_end_tag[:i]):
                            potential_partial = True
                            self.buffer = self.buffer[-i:]
                            break
                    if not potential_partial:
                        self.buffer = ""
                    break
            else:
                start_idx = self.buffer.find(self.think_start_tag)
                if start_idx != -1:
                    output += self.buffer[:start_idx]
                    self.in_think = True
                    self.buffer = self.buffer[start_idx + len(self.think_start_tag) :]
                else:
                    potential_partial = False
                    for i in range(1, len(self.think_start_tag)):
                        if self.buffer.endswith(self.think_start_tag[:i]):
                            potential_partial = True
                            output += self.buffer[:-i]
                            self.buffer = self.buffer[-i:]
                            break
                    if not potential_partial:
                        output += self.buffer
                        self.buffer = ""
                    break
        return output

    def flush(self) -> str:
        if self.in_think:
            return "\n\n*[The AI's reasoning process exceeded the token limit and was cut off. Try asking a simpler question.]*"
        return self.buffer


@dataclass
class _StreamOutcome:
    """Mutable result populated by _stream_llm_with_fallback once a provider succeeds."""

    full_response: str = ""
    reported_total_tokens: Optional[int] = None
    used_provider: str = "groq"
    used_model: str = DEFAULT_GROQ_MODEL
    used_prompt_chunks: List[Any] = field(default_factory=list)
    used_messages: List[Dict[str, str]] = field(default_factory=list)
    think_filter: ThinkFilter = field(default_factory=ThinkFilter)


def resolve_model(user_model: str) -> Tuple[str, str]:
    """Resolve a UI or legacy model ID to (provider, api_model_id)."""
    key = (user_model or "").strip()
    if key in MODEL_CONFIG_MAP:
        return MODEL_CONFIG_MAP[key]
    key_lower = key.lower()
    if key_lower in MODEL_CONFIG_MAP:
        return MODEL_CONFIG_MAP[key_lower]
    return ("groq", DEFAULT_GROQ_MODEL)


def _is_model_not_found_error(exc: Exception) -> bool:
    """
    Detect model-specific 404 / unsupported-model errors so Gemini falls back
    to gemini-3.6-flash without false-positives on request IDs or parameter errors.
    """
    status_code = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    if status_code == 404:
        return True
    msg = str(exc).lower()
    has_model_context = any(k in msg for k in ("model", "models/"))
    if _MODEL_NOT_FOUND_STATUS_RE.search(msg) and (has_model_context or "not_found" in msg):
        return True
    if "not_found" in msg and has_model_context:
        return True
    if has_model_context and any(
        phrase in msg
        for phrase in (
            "is not found",
            "model not found",
            "not supported for generatecontent",
            "unsupported model",
            "model not available",
        )
    ):
        return True
    return False


def _build_attempt_chain(primary_provider: str, primary_model: str) -> List[Tuple[str, str, bool]]:
    """
    Build ordered list of (provider, model_id, only_if_gemini_404).
    - Primary Gemini: requested model -> gemini-3.6-flash (only on 404/unsupported) -> Groq backup.
    - Primary Groq: requested model -> Gemini 3.8 Flash -> gemini-3.6-flash (only on 404/unsupported).
    """
    attempts: List[Tuple[str, str, bool]] = []
    if primary_provider == "gemini":
        if settings.GEMINI_API_KEY:
            attempts.append(("gemini", primary_model, False))
            if primary_model != GEMINI_FALLBACK_MODEL:
                attempts.append(("gemini", GEMINI_FALLBACK_MODEL, True))
        attempts.append(("groq", DEFAULT_GROQ_MODEL, False))
    elif primary_provider == "nvidia":
        if settings.NVIDIA_API_KEY:
            attempts.append(("nvidia", primary_model, False))
        if settings.GEMINI_API_KEY:
            attempts.append(("gemini", DEFAULT_GEMINI_MODEL, False))
            if DEFAULT_GEMINI_MODEL != GEMINI_FALLBACK_MODEL:
                attempts.append(("gemini", GEMINI_FALLBACK_MODEL, True))
        attempts.append(("groq", DEFAULT_GROQ_MODEL, False))
    else:
        attempts.append(("groq", primary_model, False))
        if settings.GEMINI_API_KEY:
            attempts.append(("gemini", DEFAULT_GEMINI_MODEL, False))
            if DEFAULT_GEMINI_MODEL != GEMINI_FALLBACK_MODEL:
                attempts.append(("gemini", GEMINI_FALLBACK_MODEL, True))
    return attempts


def _build_gemini_contents(messages: List[Dict[str, str]]) -> Tuple[Optional[str], List[Any]]:
    """
    Convert OpenAI-style messages into Gemini (system_instruction, List[types.Content]).
    Drops leading model turns and merges consecutive same-role turns for API validity.
    """
    # Deferred import avoids loading google-genai unless Gemini is invoked.
    from google.genai import types

    system_parts: List[str] = []
    turns: List[Tuple[str, str]] = []

    for msg in messages:
        role = (msg.get("role") or "").strip().lower()
        content = (msg.get("content") or "").strip()
        if not content:
            continue
        if role == "system":
            system_parts.append(content)
            continue
        gemini_role = "model" if role == "assistant" else "user"
        if not turns and gemini_role == "model":
            continue
        if turns and turns[-1][0] == gemini_role:
            prev_role, prev_text = turns[-1]
            turns[-1] = (prev_role, f"{prev_text}\n\n{content}")
        else:
            turns.append((gemini_role, content))

    system_instruction = "\n\n".join(system_parts) if system_parts else None
    contents = [
        types.Content(role=role, parts=[types.Part(text=text)])
        for role, text in turns
    ]
    return system_instruction, contents


def _extract_chunk_text(chunk: Any) -> str:
    """Safely extract text from either a Groq ChatCompletionChunk or Gemini GenerateContentResponse."""
    if chunk is None:
        return ""
    if hasattr(chunk, "choices"):
        choices = chunk.choices or []
        if choices and getattr(choices[0], "delta", None) is not None:
            return getattr(choices[0].delta, "content", None) or ""
        return ""

    try:
        return getattr(chunk, "text", None) or ""
    except ValueError:
        candidates = getattr(chunk, "candidates", None) or []
        if not candidates or not getattr(candidates[0], "content", None):
            return ""
        parts = getattr(candidates[0].content, "parts", None) or []
        texts = [
            p.text
            for p in parts
            if isinstance(getattr(p, "text", None), str) and not (getattr(p, "thought", False) is True)
        ]
        return "".join(texts)


def _extract_finish_reason(chunk: Any) -> Optional[str]:
    if chunk is None:
        return None
    if hasattr(chunk, "choices") and chunk.choices:
        return getattr(chunk.choices[0], "finish_reason", None)
    return None


def _extract_chunk_total_tokens(chunk: Any) -> Optional[int]:
    """Extract total token count reported on final streaming chunk, when provided."""
    if chunk is None:
        return None
    usage_meta = getattr(chunk, "usage_metadata", None)
    if usage_meta is not None:
        total = getattr(usage_meta, "total_token_count", None)
        if total:
            return int(total)
    usage = getattr(chunk, "usage", None)
    if usage is None:
        x_groq = getattr(chunk, "x_groq", None)
        usage = getattr(x_groq, "usage", None) if x_groq is not None else None
    if usage is not None:
        total = getattr(usage, "total_tokens", None)
        if total:
            return int(total)
    return None


def _build_groq_kwargs(
    model_id: str,
    messages: List[Dict[str, str]],
    temperature: float,
    max_tokens: int,
) -> Dict[str, Any]:
    """Build kwargs for groq AsyncCompletions.create with safe reasoning control."""
    kwargs: Dict[str, Any] = {
        "messages": messages,
        "model": model_id,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": True,
    }
    lower_id = model_id.lower()
    # gpt-oss-* returns 400 on "none" -> use "low".
    # qwen3* enables <think> reasoning by default -> explicitly disable with "none" for RAG.
    if lower_id.startswith("openai/gpt-oss-"):
        kwargs["extra_body"] = {"reasoning_effort": "low"}
    elif lower_id.startswith("qwen/qwen3"):
        kwargs["extra_body"] = {"reasoning_effort": "none"}
    return kwargs


def _parse_cited_indices(text: str, max_index: int) -> List[int]:
    """Parse unique 1-based [S1] / [S1, S2] / [S1; S2] citation indices in order of first appearance."""
    if not text or max_index <= 0:
        return []
    seen = set()
    ordered: List[int] = []
    for group in _CITATION_GROUP_RE.findall(text):
        for num_str in _CITATION_NUM_RE.findall(group):
            idx = int(num_str)
            if 1 <= idx <= max_index and idx not in seen:
                seen.add(idx)
                ordered.append(idx)
    return ordered


def _sanitize_excerpt(text: str, max_length: int = 400) -> str:
    if not text:
        return ""
    # Strip legacy bracketed parser headers:
    # 1) Whole header line "[Page 2 Visual Content: header]\nActual text"
    # 2) Single/multi-line wrapper "[Page 1 Visual Content: Hello world]" or "[Page 2:\nLine 1]"
    header_line_match = re.match(
        r"^\[(?:Page\s*\d+|Image\s*\d+|Uploaded\s*Image\s*Content)[^\n\]]*\]\s*\n(.*)$",
        text,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if header_line_match:
        cleaned = header_line_match.group(1)
    else:
        single_line_match = re.match(
            r"^\[(?:Page\s*\d+|Image\s*\d+|Uploaded\s*Image\s*Content)[^:\n\]]*:\s*(.*)$",
            text,
            flags=re.IGNORECASE | re.DOTALL,
        )
        if single_line_match:
            cleaned = single_line_match.group(1)
            stripped_r = cleaned.rstrip()
            if stripped_r.endswith("]") and stripped_r.count("]") > stripped_r.count("["):
                cleaned = stripped_r[:-1]
        else:
            cleaned = re.sub(
                r"^\[(?:Page\s*\d+|Image\s*\d+|Uploaded\s*Image\s*Content)[^\n\]]*\]\s*",
                "",
                text,
                flags=re.IGNORECASE,
            )
    cleaned = re.sub(
        r"#{1,6}\s*(?:Verbatim\s*Text\s*Extraction|Extracted\s*Text|Visual\s*Diagram\s*Description)[:\s]*\n*",
        "",
        cleaned,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"^---\s*Page\s*\d+\s*---\s*", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\(Logo:[^\)]*\)", "", cleaned, flags=re.IGNORECASE)
    cleaned = cleaned.strip()
    if len(cleaned) <= max_length:
        return cleaned
    truncated = cleaned[:max_length]
    last_space = truncated.rfind(" ")
    if last_space > int(max_length * 0.7):
        truncated = truncated[:last_space]
    return truncated.strip() + "..."


def _safe_uuid(value: Any) -> Optional[uuid.UUID]:
    if not value:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (ValueError, TypeError):
        return None


def _safe_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def _build_sources(
    full_response: str,
    prompt_chunks: List[Any],
    summary_mode: bool,
) -> Tuple[AnswerType, List[Dict[str, Any]], List[Dict[str, Any]]]:
    """
    Build SSE and DB source payloads from cited [S#] markers.
    - If valid [S#] markers appear in the answer, include ONLY those cited sources.
    - If none appear:
      * Summary queries with loaded doc chunks fall back to those sampled chunks
        unless the answer looks like a refusal / not-found response.
      * Specific Q&A falls back ONLY for chunks scoring >= STRONG_UNCITED_SCORE (0.75),
        logging uncited_max_score for Phase 1 calibration.
      * Otherwise return [] with AnswerType.general.
    """
    if not prompt_chunks:
        return AnswerType.general, [], []

    cited_indices = _parse_cited_indices(full_response, len(prompt_chunks))
    selected_pairs: List[Tuple[str, Any]] = []

    if cited_indices:
        selected_pairs = [(f"S{idx}", prompt_chunks[idx - 1]) for idx in cited_indices]
    elif summary_mode:
        if not _REFUSAL_RE.search(full_response or ""):
            selected_pairs = [(f"S{idx}", ch) for idx, ch in enumerate(prompt_chunks, start=1)]
    else:
        max_uncited = max(float(getattr(ch, "score", 0.0)) for ch in prompt_chunks)
        logger.info("rag_uncited_response chunks_in_prompt=%d uncited_max_score=%.4f", len(prompt_chunks), max_uncited)
        if not _REFUSAL_RE.search(full_response or ""):
            selected_pairs = [
                (f"S{idx}", ch)
                for idx, ch in enumerate(prompt_chunks, start=1)
                if float(getattr(ch, "score", 0.0)) >= STRONG_UNCITED_SCORE
            ]

    if not selected_pairs:
        return AnswerType.general, [], []

    sources_sse: List[Dict[str, Any]] = []
    sources_db: List[Dict[str, Any]] = []

    for tag, chunk in selected_pairs:
        payload = getattr(chunk, "payload", None) or {}
        raw_text = payload.get("text") or payload.get("chunk_text") or ""
        page_num, locator = format_source_locator(payload, raw_text)
        raw_score = float(getattr(chunk, "score", 0.0))
        retrieval_mode = getattr(chunk, "retrieval_mode", "vector")

        score_value: Optional[float]
        if retrieval_mode == "summary" and raw_score <= 0.0:
            score_value = None
        else:
            score_value = round(max(0.0, min(1.0, raw_score)), 4)

        cleaned_excerpt = _sanitize_excerpt(raw_text, max_length=400)
        doc_id_str = payload.get("document_id")
        doc_uuid = _safe_uuid(doc_id_str)
        chunk_uuid = _safe_uuid(payload.get("chunk_id") or getattr(chunk, "id", None))
        chunk_index = _safe_int(payload.get("chunk_index"))

        sse_item: Dict[str, Any] = {
            "tag": tag,
            "document_id": str(doc_id_str) if doc_id_str else None,
            "filename": payload.get("filename") or "Document",
            "source_type": payload.get("source_type") or "file",
            "page_number": page_num,
            "locator": locator,
            "excerpt": cleaned_excerpt,
            "relevance_score": score_value,
        }
        start_seconds = _safe_int(payload.get("start_seconds"))
        end_seconds = _safe_int(payload.get("end_seconds"))
        if start_seconds is not None:
            sse_item["start_seconds"] = max(0, start_seconds)
        if end_seconds is not None:
            sse_item["end_seconds"] = max(0, end_seconds)

        if sse_item["source_type"] == "youtube":
            vid = payload.get("external_id")
            if vid and VIDEO_ID_RE.fullmatch(str(vid)):
                sse_item["source_url"] = canonical_youtube_url(str(vid))
                sse_item["jump_url"] = build_youtube_jump_url(str(vid), sse_item.get("start_seconds"))
            if not sse_item["locator"] and sse_item.get("start_seconds") is not None:
                sse_item["locator"] = format_timestamp(sse_item["start_seconds"])
            if payload.get("extraction_method"):
                sse_item["extraction_method"] = str(payload["extraction_method"])

        sources_sse.append(sse_item)
        if doc_uuid is not None:
            sources_db.append(
                {
                    "document_id": doc_uuid,
                    "chunk_id": chunk_uuid,
                    "chunk_index": chunk_index,
                    "page_number": page_num,
                    "start_seconds": sse_item.get("start_seconds"),
                    "end_seconds": sse_item.get("end_seconds"),
                    "relevance_score": score_value,
                    "excerpt": cleaned_excerpt,
                }
            )

    return AnswerType.document, sources_sse, sources_db


@router.get("/", response_model=List[MessageResponse])
@router.get("", include_in_schema=False, response_model=List[MessageResponse])
async def get_messages(
    chat_id: str,
    db: AsyncSession = Depends(get_db),
    current_user: UserProfile = Depends(get_current_user),
):
    """Get chat history for a specific chat."""
    chat = await verify_chat_ownership(db, chat_id, current_user.id)
    chat_uuid = chat.id

    result = await db.execute(
        select(Message)
        .where(Message.chat_id == chat_uuid, Message.user_id == current_user.id)
        .options(
            selectinload(Message.sources).selectinload(MessageSource.document),
            selectinload(Message.feedback),
        )
        .order_by(Message.created_at.asc())
    )
    raw_messages = result.scalars().all()
    return [m for m in raw_messages if m.content and m.content.strip()]


async def _save_user_message(
    db_session_factory: Any,
    chat_id: Any,
    user_id: Any,
    query: str,
) -> None:
    """Persist the incoming user message before starting retrieval and streaming."""
    async with db_session_factory() as db:
        db.add(
            Message(
                chat_id=chat_id,
                user_id=user_id,
                role=MessageRole.user,
                content=query,
            )
        )
        await db.commit()


async def _retrieve_context(user_id: Any, chat_id: Any, query: str) -> List[Any]:
    """Embed and retrieve candidate Qdrant chunks, degrading gracefully on errors."""
    try:
        query_vector = await embed_query(query)
        return await retrieve_chunks(
            user_id=str(user_id),
            chat_id=str(chat_id),
            query_vector=query_vector,
            query=query,
            top_k=20,
        )
    except Exception as rag_err:
        logger.warning("RAG retrieval warning, falling back to general knowledge: %s", rag_err)
        return []


async def _load_user_preferences(
    db_session_factory: Any,
    user_id: Any,
    model_override: Optional[str],
) -> Tuple[str, float, str, Optional[int]]:
    """Load UserSettings and conditionally persist a validated model override in one session."""
    user_model = DEFAULT_GROQ_MODEL
    user_temp = 0.2
    user_lang = "en"
    user_max_tokens: Optional[int] = None
    override_candidate = (
        str(model_override).strip() if (model_override and str(model_override).strip()) else None
    )

    async with db_session_factory() as db:
        settings_res = await db.execute(
            select(UserSettings).where(UserSettings.user_id == user_id)
        )
        u_settings = settings_res.scalars().first()
        if u_settings:
            if u_settings.llm_model:
                user_model = u_settings.llm_model
            if u_settings.temperature is not None:
                user_temp = float(u_settings.temperature)
            if u_settings.max_tokens is not None:
                user_max_tokens = int(u_settings.max_tokens)
            if u_settings.language:
                user_lang = (
                    u_settings.language.value
                    if hasattr(u_settings.language, "value")
                    else str(u_settings.language)
                )

            if override_candidate:
                user_model = override_candidate
                if (
                    override_candidate in MODEL_CONFIG_MAP
                    or override_candidate.lower() in MODEL_CONFIG_MAP
                ) and u_settings.llm_model != override_candidate:
                    try:
                        u_settings.llm_model = override_candidate
                        await db.commit()
                    except Exception as set_err:
                        logger.warning("Could not persist user model selection: %s", set_err)
        elif override_candidate:
            user_model = override_candidate

    return user_model, user_temp, user_lang, user_max_tokens


async def _prepare_provider_prompt(
    query: str,
    history: List[Dict[str, str]],
    retrieved_chunks: List[Any],
    user_lang: str,
    provider_name: str,
    output_budget: int,
    prompt_cache: Dict[Tuple[str, int], Tuple[List[Any], List[Dict[str, str]]]],
) -> Tuple[List[Any], List[Dict[str, str]]]:
    """Build and cache token-budgeted prompt messages + included chunks per (provider, out_max)."""
    cache_key = (provider_name, output_budget)
    if cache_key in prompt_cache:
        return prompt_cache[cache_key]
    budget = get_budget(provider_name)
    selected_chunks = await rerank_chunks(
        query=query,
        chunks=retrieved_chunks,
        top_n=15,
        context_token_budget=budget.context_max,
    )
    prompt_messages, included_chunks = build_prompt_with_chunks(
        query=query,
        context_chunks=selected_chunks,
        history=history,
        language=user_lang,
        provider=provider_name,
        output_tokens=output_budget,
    )
    prompt_cache[cache_key] = (included_chunks, prompt_messages)
    return prompt_cache[cache_key]


async def _stream_nvidia_sse(
    model_id: str,
    messages: List[Dict[str, str]],
    temperature: float,
    max_tokens: int,
) -> AsyncGenerator[Any, None]:
    """Stream OpenAI-compatible SSE responses from NVIDIA Integrate API using httpx."""
    api_key = (settings.NVIDIA_API_KEY or "").strip()
    if not api_key:
        raise RuntimeError("NVIDIA_API_KEY is not configured.")
    base_url = (settings.NVIDIA_BASE_URL or "https://integrate.api.nvidia.com/v1").rstrip("/")
    url = f"{base_url}/chat/completions"
    payload = {
        "model": model_id,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
        "stream": True,
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    timeout = httpx.Timeout(connect=10.0, read=STREAM_CHUNK_TIMEOUT_SECONDS, write=10.0, pool=10.0)
    async with httpx.AsyncClient(timeout=timeout) as client:
        async with client.stream("POST", url, headers=headers, json=payload) as resp:
            if resp.status_code != 200:
                body = (await resp.aread()).decode("utf-8", errors="replace")[:300]
                raise RuntimeError(f"NVIDIA API HTTP {resp.status_code}: {body}")
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                raw = line[5:].strip()
                if raw == "[DONE]":
                    break
                try:
                    data = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                choices_raw = data.get("choices") or []
                text_delta = ""
                finish_reason = None
                if choices_raw and isinstance(choices_raw[0], dict):
                    delta = choices_raw[0].get("delta") or {}
                    if isinstance(delta.get("content"), str):
                        text_delta = delta["content"]
                    finish_reason = choices_raw[0].get("finish_reason")
                usage_raw = data.get("usage")
                usage_ns = None
                if isinstance(usage_raw, dict) and usage_raw.get("total_tokens"):
                    usage_ns = SimpleNamespace(total_tokens=int(usage_raw["total_tokens"]))
                yield SimpleNamespace(
                    choices=[SimpleNamespace(delta=SimpleNamespace(content=text_delta), finish_reason=finish_reason)],
                    usage=usage_ns,
                )


async def _open_provider_stream(
    provider: str,
    model_id: str,
    budgeted_messages: List[Dict[str, str]],
    user_temp: float,
    out_max: int,
) -> Any:
    """Open an async streaming completion on Gemini, NVIDIA, or Groq."""
    if provider == "gemini":
        # Deferred import avoids loading google-genai unless Gemini is invoked.
        from google.genai import types

        gemini_client = _get_gemini_client()
        sys_inst, contents = _build_gemini_contents(budgeted_messages)
        config = types.GenerateContentConfig(
            system_instruction=sys_inst,
            temperature=user_temp,
            max_output_tokens=out_max,
        )
        return gemini_client.aio.models.generate_content_stream(
            model=model_id,
            contents=contents,
            config=config,
        )

    if provider == "nvidia":
        return _stream_nvidia_sse(
            model_id=model_id,
            messages=budgeted_messages,
            temperature=user_temp,
            max_tokens=out_max,
        )

    groq_kwargs = _build_groq_kwargs(
        model_id=model_id,
        messages=budgeted_messages,
        temperature=user_temp,
        max_tokens=out_max,
    )
    return await groq_client.chat.completions.create(**groq_kwargs)


async def _stream_llm_with_fallback(
    chat_id: Any,
    query: str,
    history: List[Dict[str, str]],
    retrieved_chunks: List[Any],
    user_lang: str,
    user_temp: float,
    user_max_tokens: Optional[int],
    attempts: List[Tuple[str, str, bool]],
    outcome: _StreamOutcome,
) -> AsyncGenerator[str, None]:
    """
    Stream tokens with first-chunk-safe fallback across attempts, re-budgeting per provider.
    Raises RuntimeError if every candidate fails before producing visible output.
    """
    prompt_cache: Dict[Tuple[str, int], Tuple[List[Any], List[Dict[str, str]]]] = {}
    stream_succeeded = False
    last_error: Optional[Exception] = None
    gemini_not_found = False

    for attempt_idx, (provider, model_id, only_if_gemini_404) in enumerate(attempts):
        if only_if_gemini_404 and not gemini_not_found:
            continue

        out_max = cap_output_tokens(user_max_tokens, provider, model_id=model_id)
        prompt_chunks, budgeted_messages = await _prepare_provider_prompt(
            query=query,
            history=history,
            retrieved_chunks=retrieved_chunks,
            user_lang=user_lang,
            provider_name=provider,
            output_budget=out_max,
            prompt_cache=prompt_cache,
        )
        prompt_est = estimate_messages_tokens(budgeted_messages)
        emitted_any_token = False
        finish_reason: Optional[str] = None
        think_filter = ThinkFilter()
        full_response = ""
        reported_total_tokens: Optional[int] = None

        try:
            logger.info(
                "llm_attempt chat_id=%s provider=%s model=%s attempt=%d est_prompt_tokens=%d max_output=%d chunks=%d",
                chat_id,
                provider,
                model_id,
                attempt_idx + 1,
                prompt_est,
                out_max,
                len(prompt_chunks),
            )
            stream = await _open_provider_stream(
                provider, model_id, budgeted_messages, user_temp, out_max
            )
            stream_iter = stream.__aiter__()
            try:
                first_chunk = await asyncio.wait_for(
                    stream_iter.__anext__(), timeout=STREAM_CHUNK_TIMEOUT_SECONDS
                )
            except StopAsyncIteration:
                raise RuntimeError(f"Empty stream returned by {provider}/{model_id}")

            chunk = first_chunk
            while True:
                chunk_tokens = _extract_chunk_total_tokens(chunk)
                if chunk_tokens is not None:
                    reported_total_tokens = chunk_tokens
                fr = _extract_finish_reason(chunk)
                if fr:
                    finish_reason = fr

                content = _extract_chunk_text(chunk)
                if content:
                    filtered = think_filter.process(content)
                    if filtered:
                        emitted_any_token = True
                        full_response += filtered
                        yield f"data: {json.dumps({'type': 'token', 'text': filtered})}\n\n"

                try:
                    chunk = await asyncio.wait_for(
                        stream_iter.__anext__(), timeout=STREAM_CHUNK_TIMEOUT_SECONDS
                    )
                except StopAsyncIteration:
                    break

            if not emitted_any_token and not think_filter.in_think:
                if finish_reason == "length":
                    logger.warning(
                        "Provider %s/%s hit finish_reason=length with empty content (max_tokens=%d).",
                        provider,
                        model_id,
                        out_max,
                    )
                raise RuntimeError(f"Stream from {provider}/{model_id} produced zero visible tokens")

            outcome.full_response = full_response
            outcome.reported_total_tokens = reported_total_tokens
            outcome.used_provider = provider
            outcome.used_model = model_id
            outcome.used_prompt_chunks = prompt_chunks
            outcome.used_messages = budgeted_messages
            outcome.think_filter = think_filter
            stream_succeeded = True
            break

        except Exception as exc:
            last_error = exc
            if provider == "gemini" and _is_model_not_found_error(exc):
                gemini_not_found = True
            if emitted_any_token:
                raise
            logger.warning(
                "LLM attempt failed before first token (provider=%s model=%s): %s: %s. Trying fallback...",
                provider,
                model_id,
                type(exc).__name__,
                exc,
            )

    if not stream_succeeded:
        raise RuntimeError(
            f"All LLM providers failed. Last error: {type(last_error).__name__}: {last_error}"
        )


async def _persist_assistant_turn(
    db_session_factory: Any,
    chat_id: Any,
    user_id: Any,
    query: str,
    full_response: str,
    answer_type: AnswerType,
    total_tokens: int,
    response_time_ms: int,
    sources_db: List[Dict[str, Any]],
) -> None:
    """Persist assistant message, ownership-verified MessageSource rows, and chat title/timestamp."""
    async with db_session_factory() as db:
        assistant_message = Message(
            chat_id=chat_id,
            user_id=user_id,
            role=MessageRole.assistant,
            content=(
                full_response.strip()
                if full_response and full_response.strip()
                else "*(The model was unable to complete the response. Please try again.)*"
            ),
            answer_type=answer_type,
            tokens=total_tokens,
            response_time_ms=response_time_ms,
        )
        db.add(assistant_message)
        await db.commit()
        await db.refresh(assistant_message)

        if sources_db:
            candidate_doc_ids = list({src["document_id"] for src in sources_db})
            owned_docs_res = await db.execute(
                select(Document.id).where(
                    Document.id.in_(candidate_doc_ids),
                    Document.user_id == user_id,
                    Document.chat_id == chat_id,
                )
            )
            owned_doc_ids = set(owned_docs_res.scalars().all())
            for src in sources_db:
                if src["document_id"] not in owned_doc_ids:
                    continue
                db.add(
                    MessageSource(
                        message_id=assistant_message.id,
                        document_id=src["document_id"],
                        chunk_id=src["chunk_id"],
                        chunk_index=src["chunk_index"],
                        page_number=src["page_number"],
                        start_seconds=src["start_seconds"],
                        end_seconds=src["end_seconds"],
                        relevance_score=src["relevance_score"],
                        excerpt=src["excerpt"],
                    )
                )

        chat_result = await db.execute(
            select(Chat).where(Chat.id == chat_id, Chat.user_id == user_id)
        )
        chat_obj = chat_result.scalars().first()
        if chat_obj:
            chat_obj.last_message_at = datetime.now(timezone.utc)
            if chat_obj.title in ["New Chat", "New Study Session", "Untitled Chat", ""]:
                words = query.split()
                new_title = " ".join(words[:6])
                if len(words) > 6:
                    new_title += "..."
                chat_obj.title = new_title
            db.add(chat_obj)

        await db.commit()


async def generate_chat_stream(
    db_session_factory,
    chat_id: str,
    user_id: str,
    query: str,
    history: List[Dict[str, str]],
    model_override: Optional[str] = None,
):
    """Generator for StreamingResponse with per-provider budgeting and first-chunk-safe fallback."""
    start_time = time.perf_counter()

    # 1. Save user message to DB immediately, then run RAG + streaming
    try:
        await _save_user_message(db_session_factory, chat_id, user_id, query)

        # 2. RAG retrieval + provider routing + streaming
        summary_mode = is_summary_intent(query)
        retrieved_chunks = await _retrieve_context(user_id, chat_id, query)
        user_model, user_temp, user_lang, user_max_tokens = await _load_user_preferences(
            db_session_factory, user_id, model_override
        )
        primary_provider, primary_model = resolve_model(user_model)
        attempts = _build_attempt_chain(primary_provider, primary_model)

        outcome = _StreamOutcome(used_provider=primary_provider, used_model=primary_model)
        async for sse_event in _stream_llm_with_fallback(
            chat_id=chat_id,
            query=query,
            history=history,
            retrieved_chunks=retrieved_chunks,
            user_lang=user_lang,
            user_temp=user_temp,
            user_max_tokens=user_max_tokens,
            attempts=attempts,
            outcome=outcome,
        ):
            yield sse_event

        final_text = outcome.think_filter.flush()
        if final_text:
            outcome.full_response += final_text
            yield f"data: {json.dumps({'type': 'token', 'text': final_text})}\n\n"

        # 3. Build cited sources strictly from [S#] markers (with conservative fallback)
        answer_type, sources_sse, sources_db = _build_sources(
            full_response=outcome.full_response,
            prompt_chunks=outcome.used_prompt_chunks,
            summary_mode=summary_mode,
        )

        final_payload = json.dumps(
            {
                "type": "sources",
                "done": True,
                "answer_type": answer_type.value,
                "sources": sources_sse,
            }
        )
        yield f"data: {final_payload}\n\n"
        yield "data: [DONE]\n\n"

        # 4. Compute telemetry & persist assistant message + ownership-verified sources
        response_time_ms = int((time.perf_counter() - start_time) * 1000)
        if outcome.reported_total_tokens and outcome.reported_total_tokens > 0:
            total_tokens = outcome.reported_total_tokens
            token_source = "provider"
        else:
            total_tokens = (
                estimate_messages_tokens(outcome.used_messages)
                + estimate_tokens(outcome.full_response)
            )
            token_source = "estimated"

        logger.info(
            "llm_complete chat_id=%s provider=%s model=%s tokens=%d token_source=%s response_time_ms=%d answer_type=%s sources=%d",
            chat_id,
            outcome.used_provider,
            outcome.used_model,
            total_tokens,
            token_source,
            response_time_ms,
            answer_type.value,
            len(sources_db),
        )

        await _persist_assistant_turn(
            db_session_factory=db_session_factory,
            chat_id=chat_id,
            user_id=user_id,
            query=query,
            full_response=outcome.full_response,
            answer_type=answer_type,
            total_tokens=total_tokens,
            response_time_ms=response_time_ms,
            sources_db=sources_db,
        )

    except Exception as e:
        logger.error("Chat streaming generation error: %s", e, exc_info=True)
        safe_error_msg = "An error occurred while generating the response. Please try again."
        yield f"data: {json.dumps({'error': safe_error_msg})}\n\n"


@router.post("/")
@router.post("", include_in_schema=False)
async def stream_chat(
    chat_id: str,
    message_in: MessageCreate,
    db: AsyncSession = Depends(get_db),
    current_user: UserProfile = Depends(get_current_user),
):
    """Send a message to a chat and get a streaming response."""
    chat = await verify_chat_ownership(db, chat_id, current_user.id)
    chat_uuid = chat.id

    max_msgs = int(getattr(settings, "MAX_MESSAGES_PER_MINUTE_PER_USER", 10))
    await enforce_rate_limit(
        user_id=current_user.id,
        bucket="chat_msg",
        limit=max_msgs,
        window_seconds=60,
        detail=f"Too many messages ({max_msgs} per minute). Please slow down and try again.",
    )

    result = await db.execute(
        select(Message)
        .where(Message.chat_id == chat_uuid, Message.user_id == current_user.id)
        .order_by(Message.created_at.desc())
        .limit(6)
    )
    db_history = result.scalars().all()
    db_history.reverse()

    history = [{"role": msg.role.value, "content": msg.content} for msg in db_history]

    return StreamingResponse(
        generate_chat_stream(
            db_session_factory=AsyncSessionLocal,
            chat_id=chat_uuid,
            user_id=current_user.id,
            query=message_in.content,
            history=history,
            model_override=message_in.model,
        ),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


class FeedbackIn(BaseModel):
    rating: int  # 1 for up, -1 for down, 0 to clear
    comment: Optional[str] = Field(default=None, max_length=2000)


@router.post("/{message_id}/feedback")
async def submit_feedback(
    chat_id: str,
    message_id: str,
    feedback_in: FeedbackIn,
    db: AsyncSession = Depends(get_db),
    current_user: UserProfile = Depends(get_current_user),
):
    """Save or update thumbs up/down feedback for an assistant message."""
    chat_uuid = _safe_uuid(chat_id)
    msg_uuid = _safe_uuid(message_id)
    if chat_uuid is None or msg_uuid is None:
        raise HTTPException(status_code=404, detail="Message not found")

    await verify_chat_ownership(db, chat_uuid, current_user.id)

    msg_res = await db.execute(
        select(Message).where(
            Message.id == msg_uuid,
            Message.chat_id == chat_uuid,
            Message.user_id == current_user.id,
        )
    )
    msg = msg_res.scalars().first()
    if not msg:
        raise HTTPException(status_code=404, detail="Message not found")

    fb_res = await db.execute(
        select(Feedback).where(
            Feedback.message_id == msg_uuid, Feedback.user_id == current_user.id
        )
    )
    existing_fb = fb_res.scalars().first()

    if feedback_in.rating == 0:
        if existing_fb:
            await db.delete(existing_fb)
            await db.commit()
        return {"status": "cleared"}

    if existing_fb:
        existing_fb.rating = feedback_in.rating
        existing_fb.comment = feedback_in.comment
    else:
        new_fb = Feedback(
            message_id=msg.id,
            user_id=current_user.id,
            rating=feedback_in.rating,
            comment=feedback_in.comment,
        )
        db.add(new_fb)

    await db.commit()
    return {"status": "ok", "rating": feedback_in.rating}
