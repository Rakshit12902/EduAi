import re
from dataclasses import dataclass
from typing import Dict, List, Optional

_STALE_CITATION_RE = re.compile(
    r"(?<![A-Za-z0-9_])[\[\u3010\uff3b][sS]\d+(?:\s*[,;\u3001]\s*[sS]\d+)*[\]\u3011\uff3d]"
)


@dataclass(frozen=True)
class TokenBudget:
    provider: str
    system_max: int
    context_max: int
    history_max: int
    last_assistant_cap: int
    older_turn_cap: int
    max_older_messages: int
    default_output_tokens: int
    max_output_tokens: int
    total_ceiling: int


PROVIDER_BUDGETS: Dict[str, TokenBudget] = {
    "groq": TokenBudget(
        provider="groq",
        system_max=450,
        context_max=1400,
        history_max=750,
        last_assistant_cap=500,
        older_turn_cap=125,
        max_older_messages=3,
        default_output_tokens=1024,
        max_output_tokens=1536,
        total_ceiling=4100,
    ),
    "gemini": TokenBudget(
        provider="gemini",
        system_max=450,
        context_max=3500,
        history_max=1500,
        last_assistant_cap=900,
        older_turn_cap=250,
        max_older_messages=4,
        default_output_tokens=2048,
        max_output_tokens=2048,
        total_ceiling=7500,
    ),
    "nvidia": TokenBudget(
        provider="nvidia",
        system_max=450,
        context_max=2800,
        history_max=1200,
        last_assistant_cap=750,
        older_turn_cap=200,
        max_older_messages=4,
        default_output_tokens=1536,
        max_output_tokens=2048,
        total_ceiling=6500,
    ),
}


def get_budget(provider: str) -> TokenBudget:
    """Return the token budget configuration for a provider ('groq', 'gemini', or 'nvidia')."""
    key = (provider or "groq").lower()
    if key.startswith("gemini") or key == "google":
        return PROVIDER_BUDGETS["gemini"]
    if key == "nvidia":
        return PROVIDER_BUDGETS["nvidia"]
    return PROVIDER_BUDGETS["groq"]


def estimate_tokens(text: str) -> int:
    """
    Fast, conservative heuristic token estimator (no extra deps).
    ASCII prose is estimated at ~4 chars/token; non-ASCII scripts (e.g. Hindi/Devanagari,
    Arabic, CJK) are weighted at 1 token/char to avoid under-counting against TPM limits.
    """
    if not text:
        return 0
    if text.isascii():
        return max(1, (len(text) + 3) // 4)
    ascii_count = sum(1 for ch in text if ord(ch) < 128)
    non_ascii_count = len(text) - ascii_count
    return max(1, (ascii_count + 3) // 4 + non_ascii_count)


def estimate_messages_tokens(messages: List[Dict[str, str]]) -> int:
    """Estimate total prompt tokens across a list of chat messages."""
    return sum(estimate_tokens(m.get("content", "")) + 4 for m in messages)


def cap_output_tokens(
    requested: Optional[int],
    provider: str,
    model_id: str = "",
) -> int:
    """
    Respect UserSettings.max_tokens while keeping it safely inside provider bounds.
    Uses a higher floor (512) for gpt-oss reasoning models so hidden reasoning tokens
    cannot starve delta.content to empty.
    """
    budget = get_budget(provider)
    if requested is None or requested <= 0:
        return budget.default_output_tokens
    floor = 512 if (model_id or "").lower().startswith("openai/gpt-oss-") else 256
    return max(floor, min(int(requested), budget.max_output_tokens))


def strip_stale_citation_tags(text: str) -> str:
    """Remove prior-turn [S1]/[S2] markers so they cannot collide with new turn source tags."""
    if not text:
        return ""
    cleaned = _STALE_CITATION_RE.sub("", text)
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\s+([.,;:!?])", r"\1", cleaned)
    return cleaned.strip()


def truncate_to_tokens(text: str, max_tokens: int) -> str:
    """Truncate text cleanly at a word boundary so it fits within max_tokens."""
    if max_tokens <= 0 or not text:
        return ""
    text = text.strip()
    if estimate_tokens(text) <= max_tokens:
        return text

    suffix = "..."
    target_tokens = max(1, max_tokens - 1)
    if text.isascii():
        char_limit = max(1, target_tokens * 4)
    else:
        ratio = max(1.0, len(text) / max(1, estimate_tokens(text)))
        char_limit = max(1, int(target_tokens * ratio))

    clipped = text[:char_limit]
    while clipped and estimate_tokens(clipped + suffix) > max_tokens:
        cut = max(1, int(len(clipped) * 0.85))
        if cut >= len(clipped):
            clipped = clipped[:-1]
        else:
            clipped = clipped[:cut]

    last_space = clipped.rfind(" ")
    if last_space > int(len(clipped) * 0.7):
        clipped = clipped[:last_space]
    clipped = clipped.rstrip()
    return (clipped + suffix) if clipped else text[:1]


def trim_history(
    history: List[Dict[str, str]],
    budget: TokenBudget,
) -> List[Dict[str, str]]:
    """
    Trim conversation history to fit budget.history_max.
    Keeps the most recent assistant message fuller (budget.last_assistant_cap)
    so follow-ups stay grounded, strips stale [S#] markers from prior assistant turns,
    and trims older turns aggressively (budget.older_turn_cap, up to budget.max_older_messages).
    """
    valid: List[Dict[str, str]] = []
    for msg in history:
        role = (msg.get("role") or "").strip().lower()
        content = (msg.get("content") or "").strip()
        if role == "assistant":
            content = strip_stale_citation_tags(content)
        if role in ("user", "assistant") and content:
            valid.append({"role": role, "content": content})

    if not valid:
        return []

    last_assistant_idx: Optional[int] = None
    for idx in range(len(valid) - 1, -1, -1):
        if valid[idx]["role"] == "assistant":
            last_assistant_idx = idx
            break

    kept_reversed: List[Dict[str, str]] = []
    used_tokens = 0
    older_count = 0

    for idx in range(len(valid) - 1, -1, -1):
        msg = valid[idx]
        is_last_assistant = (idx == last_assistant_idx)

        if not is_last_assistant and older_count >= budget.max_older_messages:
            continue

        remaining = budget.history_max - used_tokens - 4
        if remaining <= 0:
            break

        per_msg_cap = budget.last_assistant_cap if is_last_assistant else budget.older_turn_cap
        allowed = min(per_msg_cap, remaining)
        if allowed < 16:
            break

        trimmed = truncate_to_tokens(msg["content"], allowed)
        if not trimmed:
            continue

        msg_tokens = estimate_tokens(trimmed) + 4
        if used_tokens + msg_tokens > budget.history_max:
            break

        kept_reversed.append({"role": msg["role"], "content": trimmed})
        used_tokens += msg_tokens
        if not is_last_assistant:
            older_count += 1

    kept_reversed.reverse()
    return kept_reversed
