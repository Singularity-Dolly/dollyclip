"""Taste-and-direction brief for clip selection (hybrid and astra selection modes).

The taste model reads a transcript digest plus timestamped frames sampled across
the source, then tells the window analyser and reranker what to favor for this
source: editorial angle, taste rules, and moments to inspect first.
"""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Sequence

from pydantic import BaseModel, Field


class PriorityMoment(BaseModel):
    """One moment the taste director flagged for a closer look."""

    approx_time: str = Field(description="Approximate position in the source as MM:SS")
    why: str = Field(description="One short sentence on why this moment matters")


class SelectionDirection(BaseModel):
    """Editorial direction for selecting clips from one source video."""

    direction: str = Field(
        description="2-4 sentences setting the editorial angle and what makes a clip land on this source"
    )
    taste_rules: List[str] = Field(
        default_factory=list,
        description="3-6 short rules for hooks, payoffs, pacing or moments to favor and skip",
    )
    priority_moments: List[PriorityMoment] = Field(
        default_factory=list,
        description="Up to 8 approximate timestamps worth a closer look",
    )


SELECTION_DIRECTION_SYSTEM_PROMPT = """You are Dolly Clip's taste director. You are shown a digest of one source video's transcript and timestamped frames sampled across the video, plus any audience history and creator instructions supplied. Set the editorial direction for choosing short-form clips from this source.

Return:
- direction: 2-4 sentences on the angle and what makes a clip land for this creator and audience on this source. Refer to what the frames visibly show when it matters (setting, faces, action, graphics).
- taste_rules: 3-6 short rules on which hooks, payoffs, pacing or moments to favor and which to skip for this source.
- priority_moments: up to 8 approximate timestamps (MM:SS) worth a closer look, each with a one-sentence reason grounded in the digest or the frames.

Rules:
- Ground every claim in the digest, the supplied creator context, or what the frames actually show. Never invent quotes, events or numbers.
- Stay content-neutral about sensitive topics; judge craft and fit.
- Be specific to this source instead of giving generic advice.
- Return valid JSON only, matching the requested schema."""


def _format_ts(seconds: int | float) -> str:
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _excerpt(text: str, limit: int) -> str:
    collapsed = re.sub(r"\s+", " ", text or "").strip()
    if len(collapsed) <= limit:
        return collapsed
    cut = collapsed[:limit].rsplit(" ", 1)[0]
    return (cut or collapsed[:limit]).rstrip(",.") + "…"


def build_selection_digest(
    transcript: str,
    windows: Sequence[Dict[str, Any]],
    *,
    max_chars_per_window: int = 260,
) -> str:
    """Compact timestamped outline of the source the taste model reads."""
    if not windows:
        return _excerpt(transcript, max_chars_per_window * 2)
    first = int(windows[0].get("start") or 0)
    last = int(windows[-1].get("end") or 0)
    lines = [f"Source range: {_format_ts(first)} to {_format_ts(last)} ({len(windows)} window(s))."]
    for window in windows:
        start = int(window.get("start") or 0)
        end = int(window.get("end") or 0)
        excerpt = _excerpt(window.get("transcript") or "", max_chars_per_window)
        lines.append(f"[{_format_ts(start)} - {_format_ts(end)}] {excerpt}")
    return "\n".join(lines)


def format_selection_direction(direction: Optional[SelectionDirection]) -> Optional[str]:
    """Prompt block carrying the taste direction into analysis and rerank prompts."""
    if direction is None:
        return None
    direction_text = _excerpt(direction.direction, 700)
    lines = [
        "EDITORIAL DIRECTION from the taste director (let it steer which clips you pick and how you score them):",
        direction_text,
    ]
    rules = [rule.strip() for rule in (direction.taste_rules or []) if rule and rule.strip()][:6]
    if rules:
        lines.append("Taste rules:")
        lines.extend(f"- {_excerpt(rule, 180)}" for rule in rules)
    moments = [
        moment for moment in (direction.priority_moments or [])
        if moment and (moment.approx_time or "").strip() and (moment.why or "").strip()
    ][:8]
    if moments:
        lines.append("Priority moments to look at closely (approximate):")
        lines.extend(
            f"- [{_excerpt(moment.approx_time, 12)}] {_excerpt(moment.why, 180)}" for moment in moments
        )
    return "\n".join(lines)[:1800]
