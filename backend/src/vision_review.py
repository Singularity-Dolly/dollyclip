"""Visual evidence for clip reranking.

The transcript-only pipeline never shows the model the picture, so selection can
miss clips that look great or pick talking heads over real footage. This module
samples a few frames inside each candidate window and asks a multimodal model to
judge what is on screen. The review is best-effort: every failure path returns
empty and the pipeline falls back to transcript-only reranking.
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import httpx
from pydantic import BaseModel, Field

from .config import cap_worker_reasoning, get_config

logger = logging.getLogger(__name__)

DEFAULT_VISION_MODEL = "openrouter:qwen/qwen3.8-omni-flash"

_VISION_SYSTEM = """You are a short-form video producer judging what a clip looks like, not what is said.
For each candidate you receive frames sampled across its window plus its spoken excerpt. Judge:
1. Visual hook: does the picture stop a scrolling viewer (motion, faces, action, product, strong composition)?
2. Framing: is the subject well framed for a vertical 9:16 crop (face centered, not cut off, not a frozen static frame)?
3. Picture quality: lighting, sharpness, scene variety. Penalize slates, static slides, broken or unavailable footage.
Return JSON only: {"evidence": [{"candidate": <index>, "visual_score": <0-100>, "on_screen": "<one sentence>", "framing": "<one sentence>", "rationale": "<one sentence>"}]} with exactly one entry per candidate index listed."""


class VisualCandidateEvidence(BaseModel):
    """One candidate's visual judgment from sampled frames."""

    candidate: int = Field(description="Zero-based candidate index this evidence is for")
    visual_score: int = Field(ge=0, le=100, description="Visual strength of the clip, 0-100")
    on_screen: str = Field(default="", description="One sentence: what is actually on screen")
    framing: str = Field(default="", description="One sentence: framing and visual quality")
    rationale: str = Field(default="", description="One sentence: why this visual score")


def parse_timestamp(text: str) -> Optional[float]:
    """Parse a transcript timestamp (MM:SS or HH:MM:SS) into seconds."""
    parts = text.strip().split(":")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    if len(nums) == 2:
        return float(nums[0] * 60 + nums[1])
    if len(nums) == 3:
        return float(nums[0] * 3600 + nums[1] * 60 + nums[2])
    return None


def _split_model(model_name: str) -> tuple[str, Optional[str]]:
    if ":" not in model_name:
        return model_name.strip().lower(), None
    provider, provider_model = model_name.split(":", 1)
    return provider.strip().lower(), provider_model.strip() or None


def extract_labeled_frames(
    video_path: Path, start_s: float, end_s: float, count: int, out_dir: Path, width: int = 640
) -> List[tuple[float, Path]]:
    """Sample ``count`` frames spread across [start_s, end_s] as timestamped JPEGs."""
    span = max(end_s - start_s, 0.5)
    frames: List[tuple[float, Path]] = []
    for index in range(count):
        at = start_s + span * (index + 0.5) / count
        out = out_dir / f"frame_{index:02d}.jpg"
        cmd = [
            "ffmpeg", "-nostdin", "-loglevel", "error", "-ss", f"{at:.2f}",
            "-i", str(video_path), "-frames:v", "1",
            "-vf", f"scale={width}:-2", "-q:v", "4", str(out), "-y",
        ]
        try:
            subprocess.run(cmd, check=True, capture_output=True, timeout=60)
        except Exception as error:
            logger.debug("Vision frame extraction failed at %.1fs (%s)", at, type(error).__name__)
            continue
        if out.exists():
            frames.append((at, out))
    return frames


def extract_window_frames(
    video_path: Path, start_s: float, end_s: float, count: int, out_dir: Path, width: int = 640
) -> List[Path]:
    """Sample ``count`` frames spread across [start_s, end_s] as JPEGs."""
    return [path for _at, path in extract_labeled_frames(video_path, start_s, end_s, count, out_dir, width)]


def _data_url(frame: Path) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(frame.read_bytes()).decode("ascii")


async def _call_vision(model_name: str, api_key: str, messages: List[Dict[str, Any]], timeout: float) -> Optional[str]:
    provider, provider_model = _split_model(model_name)
    if provider != "openrouter" or not provider_model:
        logger.info("Vision review skipped: unsupported provider for %s", provider)
        return None
    payload: Dict[str, Any] = {
        "model": provider_model,
        "messages": messages,
        "response_format": {"type": "json_object"},
        "temperature": 0.2,
    }
    if "qwen" in provider_model.lower():
        # Cap Qwen's thinking on the frame pass; it stays a fast, low-volume call.
        config = get_config()
        payload["reasoning"] = {
            "effort": cap_worker_reasoning(
                getattr(config, "clip_vision_reasoning", "low"),
                getattr(config, "selection_worker_reasoning_max", "medium"),
            )
        }
    async with httpx.AsyncClient(timeout=timeout) as client:
        response = await client.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}"},
            json=payload,
        )
    if response.status_code != 200:
        logger.warning("Vision review call failed (%s)", response.status_code)
        return None
    try:
        return response.json()["choices"][0]["message"]["content"]
    except Exception:
        logger.warning("Vision review response had no choices")
        return None


def _parse_batch(content: str, candidate: int) -> List[VisualCandidateEvidence]:
    data = json.loads(content)
    items = data.get("evidence") if isinstance(data, dict) else data
    if not isinstance(items, list):
        raise ValueError("vision batch missing evidence list")
    out: List[VisualCandidateEvidence] = []
    for position, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        item.setdefault("candidate", candidate if len(items) == 1 else position)
        out.append(VisualCandidateEvidence(**item))
    return out


async def review_window(
    video_path: Path,
    start_s: float,
    end_s: float,
    excerpt: str,
    *,
    candidate: int = 0,
    call_timeout: float = 90.0,
) -> Optional[VisualCandidateEvidence]:
    """Review one explicit window, or None when vision is unconfigured or unavailable."""
    config = get_config()
    if not getattr(config, "clip_vision_model", None) or not config.openrouter_api_key:
        return None
    evidence = await review_candidates(
        video_path,
        [(candidate, float(start_s), float(end_s), excerpt)],
        model_name=config.clip_vision_model,
        api_key=config.openrouter_api_key,
        frames_per_candidate=config.clip_vision_frames,
        call_timeout=call_timeout,
    )
    return evidence.get(candidate)


def resolve_local_clip(clip: Dict[str, Any], work_dir: Path) -> Optional[Path]:
    """Resolve a clip row's file_path to a local file, downloading s3:// references."""
    reference = str(clip.get("file_path") or "").strip()
    if not reference:
        return None
    if reference.startswith("s3://"):
        try:
            from .media_storage import MediaStorage

            storage = MediaStorage()
            target = work_dir / "clip.mp4"
            if storage.fetch(reference, target):
                return target
        except Exception as error:
            logger.warning("Could not fetch clip %s from storage (%s)", clip.get("id"), type(error).__name__)
            return None
        return None
    path = Path(reference)
    return path if path.is_file() else None


async def review_candidates(
    video_path: Path,
    windows: Sequence[tuple[int, float, float, str]],
    *,
    model_name: str,
    api_key: str,
    frames_per_candidate: int = 4,
    call_timeout: float = 90.0,
) -> Dict[int, VisualCandidateEvidence]:
    """Judge one multimodal pass per candidate window; collect whatever succeeds."""

    async def one(candidate: int, start_s: float, end_s: float, excerpt: str) -> Optional[VisualCandidateEvidence]:
        with tempfile.TemporaryDirectory(prefix="dollyclip-vision-") as tmp:
            frames = extract_window_frames(video_path, start_s, end_s, frames_per_candidate, Path(tmp))
            if not frames:
                return None
            text = (
                f"Candidate index {candidate}.\n"
                f"Window {start_s:.0f}s-{end_s:.0f}s. Spoken excerpt:\n{excerpt[:1200]}\n"
                f"The {len(frames)} images that follow are frames from inside this window."
            )
            messages = [
                {"role": "system", "content": _VISION_SYSTEM},
                {"role": "user", "content": [{"type": "text", "text": text}]
                + [{"type": "image_url", "image_url": {"url": _data_url(f)}} for f in frames]},
            ]
            content = await _call_vision(model_name, api_key, messages, call_timeout)
            if not content:
                return None
            batch = _parse_batch(content, candidate)
            return batch[0] if batch else None

    results = await asyncio.gather(
        *(one(*window) for window in windows), return_exceptions=True
    )
    evidence: Dict[int, VisualCandidateEvidence] = {}
    for window, result in zip(windows, results):
        if isinstance(result, VisualCandidateEvidence):
            evidence[result.candidate] = result
        elif isinstance(result, Exception):
            logger.warning("Vision review for candidate %d failed (%s)", window[0], type(result).__name__)
    return evidence


def format_visual_evidence(evidence: Dict[int, VisualCandidateEvidence]) -> str:
    """Rerank-prompt block carrying the visual judgments."""
    if not evidence:
        return ""
    lines = ["Visual evidence from frames sampled inside each clip window (weigh it alongside the transcript):"]
    for index in sorted(evidence):
        item = evidence[index]
        lines.append(
            f"Candidate {index}: visual_score={item.visual_score}; on screen: {item.on_screen}; "
            f"framing: {item.framing}; {item.rationale}"
        )
    return "\n".join(lines)


async def evidence_suffix_for_segments(video_path: Path, segments: Sequence[Any]) -> Optional[str]:
    """Build the rerank prompt suffix for parsed transcript segments, or None."""
    config = get_config()
    if not config.clip_vision_model or not config.openrouter_api_key:
        return None
    windows: List[tuple[int, float, float, str]] = []
    for index, segment in enumerate(segments[: config.clip_vision_max_candidates]):
        start = parse_timestamp(getattr(segment, "start_time", "") or "")
        end = parse_timestamp(getattr(segment, "end_time", "") or "")
        if start is None or end is None or end <= start:
            continue
        windows.append((index, start, end, getattr(segment, "text", "") or ""))
    if not windows:
        return None
    try:
        evidence = await review_candidates(
            video_path,
            windows,
            model_name=config.clip_vision_model,
            api_key=config.openrouter_api_key,
            frames_per_candidate=config.clip_vision_frames,
        )
    except Exception as error:
        logger.warning("Vision review pass failed (%s)", type(error).__name__)
        return None
    if not evidence:
        return None
    logger.info("Visual evidence collected for %d of %d candidates", len(evidence), len(windows))
    return format_visual_evidence(evidence)
