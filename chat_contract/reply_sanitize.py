"""Sanitize model replies before they hit the transcript.

Role-label strip + answer recovery when the model dumps everything into
thinking / scratchpad and leaves the visible answer empty (common on
some open-weight and long-instruction hops).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from chat_contract.thinking import ParsedThinking, parse_assistant_thinking

# Lone role tokens some models echo at the start of turn 2+ (API template bleed).
_ROLE_LINE_RE = re.compile(
    r"^\s*(?:system|user|assistant|human|model|ai)\s*:?\s*$",
    re.IGNORECASE,
)

# Scratchpad / planning lines that must not be the user-facing answer.
_PLANNING_LINE_RE = re.compile(
    r"^\s*(?:"
    r"identity\s*[—\-]\s*as\s+is\.?"
    r"|priority\s+stack\s*[—\-]\s*as\s+is\.?"
    r"|where\s+to\s+add\s+it\??"
    r"|let\s+me\s+(?:write|think|reconsider|reconstruct|outline)\b.*"
    r"|best\s+response\s*:"
    r"|full\s+ruleset\s*:"
    r"|one\s+concern\s*:"
    r"|actually[,:]?\s+looking\s+(?:more\s+)?carefully"
    r"|i(?:'|’)?ll\s+(?:write|reconstruct|output)\b.*"
    r"|#{1,6}\s*thinking\b.*"
    r")\s*$",
    re.IGNORECASE,
)

_FENCE_RE = re.compile(r"```(?:[^\n`]*)\n([\s\S]*?)```", re.MULTILINE)

EMPTY_ANSWER_NOTICE = (
    "(no visible answer — model stayed in thinking; ask again for a paste-ready block)"
)

# Minimum size before we treat a recovered fence / remnant as a real answer.
_MIN_RECOVERED_CHARS = 40


@dataclass(frozen=True)
class FinalizedReply:
    thinking: str
    answer: str
    had_thinking: bool
    recovered_from_thinking: bool
    empty_notice: bool


def strip_leading_role_labels(text: str) -> str:
    """Remove leading lines that are only chat-role labels (e.g. ``user`` / ``assistant``).

    Stops at the first non-empty, non-role line. Preserves the rest of the reply.
    """
    if not text:
        return text
    lines = text.splitlines(keepends=True)
    if not lines:
        return text

    i = 0
    saw_role = False
    while i < len(lines):
        body = lines[i].rstrip("\r\n")
        if body.strip() == "":
            if saw_role:
                i += 1
                continue
            break
        if _ROLE_LINE_RE.match(body):
            saw_role = True
            i += 1
            continue
        break

    if not saw_role:
        return text
    return "".join(lines[i:]).lstrip("\n\r")


def strip_planning_preamble(text: str) -> str:
    """Drop leading scratchpad / outline lines; keep the first real content block."""
    if not text:
        return text
    lines = text.splitlines(keepends=True)
    i = 0
    while i < len(lines):
        body = lines[i].rstrip("\r\n")
        if body.strip() == "":
            i += 1
            continue
        if _PLANNING_LINE_RE.match(body):
            i += 1
            continue
        # "Full ruleset:" may be followed by the goods — drop the label line only.
        break
    return "".join(lines[i:]).lstrip("\n\r")


def extract_last_fenced_block(text: str) -> str:
    """Return the body of the last fenced ``` block, or empty string."""
    if not text:
        return ""
    matches = list(_FENCE_RE.finditer(text))
    if not matches:
        # Unclosed trailing fence (model cut off mid-paste).
        open_idx = text.rfind("```")
        if open_idx < 0:
            return ""
        after = text[open_idx + 3 :]
        if "\n" in after:
            _lang, _, body = after.partition("\n")
            body = body.strip()
            if len(body) >= _MIN_RECOVERED_CHARS:
                return body
        return ""
    body = matches[-1].group(1).strip()
    return body if len(body) >= _MIN_RECOVERED_CHARS else ""


def recover_answer_from_thinking(thinking: str) -> str:
    """Pull a usable answer out of thinking when the visible channel is empty."""
    if not (thinking or "").strip():
        return ""
    fenced = extract_last_fenced_block(thinking)
    if fenced:
        return fenced
    cleaned = strip_planning_preamble(thinking).strip()
    if len(cleaned) >= _MIN_RECOVERED_CHARS and _looks_like_document_artifact(cleaned):
        return cleaned
    return ""


def _looks_like_document_artifact(text: str) -> bool:
    """True when unfenced thinking looks like a finished doc, not CoT prose."""
    if not text:
        return False
    if re.match(r"^#\s+\S", text):
        return True
    if text.count("\n## ") >= 2:
        return True
    return False


def finalize_assistant_reply(raw: str, *, prefer_raw_when_no_thinking: bool = True) -> FinalizedReply:
    """Parse thinking, sanitize, and recover an answer if the model left it empty.

    When ``had_thinking`` and the answer channel is empty, never fall back to the
    raw completion (that re-injects think-tag soup). Prefer the last fenced block
    inside thinking; otherwise a cleaned remnant; otherwise a short empty notice.
    """
    parsed: ParsedThinking = parse_assistant_thinking(raw or "")
    thinking = (parsed.thinking or "").strip()
    had = bool(parsed.had_thinking)

    if had:
        answer = strip_leading_role_labels(parsed.answer or "")
    elif prefer_raw_when_no_thinking:
        answer = strip_leading_role_labels(parsed.answer or raw or "")
    else:
        answer = strip_leading_role_labels(parsed.answer or "")

    answer = strip_planning_preamble(answer).strip()

    recovered = False
    empty_notice = False
    if not answer and thinking:
        promoted = recover_answer_from_thinking(thinking)
        if promoted:
            answer = promoted
            recovered = True
        else:
            answer = EMPTY_ANSWER_NOTICE
            empty_notice = True

    return FinalizedReply(
        thinking=thinking,
        answer=answer,
        had_thinking=had or bool(thinking),
        recovered_from_thinking=recovered,
        empty_notice=empty_notice,
    )
