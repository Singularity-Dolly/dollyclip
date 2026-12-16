"""Unit tests for the selection-mode routing, taste brief, vision rescue and agent look tool."""

import asyncio
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from src import ai
from src.agent import tools
from src.config import Config, cap_worker_reasoning, set_config_override
from src.selection_direction import (
    PriorityMoment,
    SelectionDirection,
    build_selection_digest,
    format_selection_direction,
)
from src.vision_review import VisualCandidateEvidence, resolve_local_clip


# ---------------------------------------------------------------------------
# Selection mode routing
# ---------------------------------------------------------------------------


def _clean_roles(monkeypatch):
    for name in (
        "SELECTION_MODE", "TASTE_MODEL", "SELECTION_WORKER_MODEL", "SELECTION_WORKER_REASONING_MAX",
        "SELECTION_RERANK_REASONING", "CLIP_VISION_MODEL", "CLIP_VISION_REASONING", "FAST_LLM",
        "RERANK_LLM", "CLIP_EDGE_LLM", "CLIP_TASTE_FRAMES", "TASTE_REASONING",
    ):
        monkeypatch.delenv(name, raising=False)


def test_standard_mode_keeps_per_role_env(monkeypatch):
    _clean_roles(monkeypatch)
    monkeypatch.setenv("SELECTION_MODE", "standard")
    cfg = Config()
    assert cfg.taste_model is None
    assert cfg.selection_worker_model == "openrouter:qwen/qwen3.8-omni-flash"
    assert cfg.selection_rerank_model == cfg.rerank_llm or cfg.llm


def test_hybrid_routes_taste_to_astra_and_everything_else_to_qwen(monkeypatch):
    _clean_roles(monkeypatch)
    monkeypatch.setenv("SELECTION_MODE", "hybrid")
    cfg = Config()
    qwen = "openrouter:qwen/qwen3.8-omni-flash"
    astra = "openrouter:openai/gpt-6.3-astra"
    assert cfg.taste_model == astra
    assert cfg.fast_llm == qwen
    assert cfg.rerank_llm == qwen
    assert cfg.clip_edge_llm == qwen
    assert cfg.clip_vision_model == qwen
    assert cfg.selection_rerank_model == qwen


def test_astra_mode_only_adds_astra_for_brief_and_final_rerank(monkeypatch):
    _clean_roles(monkeypatch)
    monkeypatch.setenv("SELECTION_MODE", "astra")
    cfg = Config()
    qwen = "openrouter:qwen/qwen3.8-omni-flash"
    astra = "openrouter:openai/gpt-6.3-astra"
    assert cfg.taste_model == astra
    assert cfg.selection_rerank_model == astra
    # Window analysis, edges, visual reviews and structural planners stay fast.
    assert cfg.fast_llm == qwen
    assert cfg.rerank_llm == qwen
    assert cfg.clip_edge_llm == qwen
    assert cfg.clip_vision_model == qwen


def test_invalid_selection_mode_raises(monkeypatch):
    _clean_roles(monkeypatch)
    monkeypatch.setenv("SELECTION_MODE", "turbo")
    with pytest.raises(ValueError, match="SELECTION_MODE"):
        Config()


# ---------------------------------------------------------------------------
# Qwen thinking: medium is a ceiling, not a blanket setting
# ---------------------------------------------------------------------------


def test_cap_worker_reasoning_never_exceeds_medium():
    assert cap_worker_reasoning("none") == "none"
    assert cap_worker_reasoning("low") == "low"
    assert cap_worker_reasoning("medium") == "medium"
    assert cap_worker_reasoning("high") == "medium"
    assert cap_worker_reasoning("xhigh") == "medium"
    assert cap_worker_reasoning("high", "high") == "medium"
    assert cap_worker_reasoning("medium", "low") == "low"
    assert cap_worker_reasoning(None) == "medium"


def _openrouter_effort(cfg, model_name, reasoning_effort=None):
    model = ai._build_transcript_model(cfg, model_name, reasoning_effort=reasoning_effort)
    return model.settings["openrouter_reasoning"]["effort"]


def _cfg_with_key():
    cfg = Config()
    cfg.openrouter_api_key = "sk-or-test"
    return cfg


def test_qwen_effort_clamped_and_hot_paths_stay_fast():
    cfg = _cfg_with_key()
    qwen = "openrouter:qwen/qwen3.8-omni-flash"
    assert _openrouter_effort(cfg, qwen, "none") == "none"
    assert _openrouter_effort(cfg, qwen, "low") == "low"
    assert _openrouter_effort(cfg, qwen, "medium") == "medium"
    assert _openrouter_effort(cfg, qwen, "high") == "medium"
    # Non-qwen models are not touched by the worker clamp.
    assert _openrouter_effort(cfg, "openrouter:openai/gpt-6.3-astra", "high") == "high"


def test_qwen_rerank_agent_asks_for_medium_in_hybrid(monkeypatch):
    _clean_roles(monkeypatch)
    monkeypatch.setenv("SELECTION_MODE", "hybrid")
    cfg = _cfg_with_key()
    cfg.selection_rerank_reasoning = "medium"
    monkeypatch.setattr(ai, "get_config", lambda: cfg)
    monkeypatch.setattr(ai, "_rerank_agent", None)
    monkeypatch.setattr(ai, "_rerank_agent_signature", None)
    agent = ai.get_rerank_agent()
    assert agent.model.settings["openrouter_reasoning"]["effort"] == "medium"
    assert "qwen" in (agent.model.model_name or "")


def test_vision_raw_call_sends_capped_effort_only_for_qwen(monkeypatch):
    from src import vision_review as vr

    captured = {}

    class FakeResponse:
        status_code = 200

        def json(self):
            return {"choices": [{"message": {"content": "{}"}}]}

    class FakeClient:
        def __init__(self, timeout=None):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, headers=None, json=None):
            captured.update(json or {})
            return FakeResponse()

    cfg = SimpleNamespace(clip_vision_reasoning="low", selection_worker_reasoning_max="medium")
    monkeypatch.setattr(vr, "get_config", lambda: cfg)
    monkeypatch.setattr(vr.httpx, "AsyncClient", FakeClient)

    asyncio.run(vr._call_vision("openrouter:qwen/qwen3.8-omni-flash", "k", [{"role": "user", "content": "hi"}], 10))
    assert captured["reasoning"]["effort"] == "low"

    captured.clear()
    asyncio.run(vr._call_vision("openrouter:openai/gpt-6.3-astra", "k", [{"role": "user", "content": "hi"}], 10))
    assert "reasoning" not in captured


# ---------------------------------------------------------------------------
# Taste brief helpers and prompt injection
# ---------------------------------------------------------------------------


def _windows():
    return [
        {"start": 0, "end": 30, "transcript": "[00:00 - 00:30] We built a paint robot."},
        {"start": 25, "end": 60, "transcript": "[00:25 - 01:00] Then it hit the canvas perfectly."},
    ]


def test_digest_and_direction_formatter():
    digest = build_selection_digest("full transcript", _windows())
    assert "[00:00 - 00:30]" in digest
    assert "[00:25 - 01:00]" in digest

    direction = SelectionDirection(
        direction="Lead with the payoff shot of the robot landing paint.",
        taste_rules=["Favor visual action over talking-head setup.", "Skip sponsor reads."],
        priority_moments=[PriorityMoment(approx_time="00:42", why="Paint finally lands.")],
    )
    block = format_selection_direction(direction)
    assert "EDITORIAL DIRECTION" in block
    assert "Favor visual action" in block
    assert "[00:42]" in block
    assert format_selection_direction(None) is None


def test_transcript_prompt_includes_selection_direction():
    prompt = ai.build_transcript_analysis_prompt(
        transcript="[00:00 - 00:10] Some words here.",
        selection_direction="EDITORIAL DIRECTION from the taste director: lead with action.",
    )
    assert "EDITORIAL DIRECTION from the taste director" in prompt


def test_windows_analysis_receives_direction(monkeypatch):
    captured = {}

    class FakeAgent:
        async def run(self, prompt):
            captured["prompt"] = prompt
            return SimpleNamespace(output=SimpleNamespace(summary="", most_relevant_segments=[]))

    asyncio.run(
        ai._analyze_transcript_windows(
            FakeAgent(),
            [{"start": 0, "end": 30, "transcript": "[00:00 - 00:30] Some words here."}],
            None,
            selection_direction="EDITORIAL DIRECTION: prefer energetic moments.",
        )
    )
    assert "EDITORIAL DIRECTION: prefer energetic moments." in captured["prompt"]


def test_make_selection_direction_returns_none_without_taste_model(monkeypatch):
    cfg = _cfg_with_key()
    cfg.taste_model = None
    monkeypatch.setattr(ai, "get_config", lambda: cfg)
    assert asyncio.run(ai.make_selection_direction("transcript", _windows())) is None


# ---------------------------------------------------------------------------
# Short-source vision rescue
# ---------------------------------------------------------------------------

_SHORT_TRANSCRIPT = (
    "[00:00 - 00:06] We built a paint robot that missed the canvas twice.\n"
    "[00:06 - 00:12] On the third try it finally landed the perfect splash."
)


def _evidence(score: int = 56) -> VisualCandidateEvidence:
    return VisualCandidateEvidence(
        candidate=0,
        visual_score=score,
        on_screen="A small paint robot swings a brush over a canvas.",
        framing="The robot sits centered in a bright studio shot.",
        rationale="Clear visual payoff and motion.",
    )


def test_rescue_segment_is_sum_consistent_and_validates():
    lines = ai._parse_transcript_lines(_SHORT_TRANSCRIPT)
    spans = ai._parse_transcript_spans(_SHORT_TRANSCRIPT)
    retry_output = SimpleNamespace(
        most_relevant_segments=[SimpleNamespace(hook_title="Paint robot lands the shot")]
    )
    seg = ai._build_vision_rescue_segment((0, 12), lines, _evidence(56), retry_output)
    assert seg is not None
    assert seg.virality.hook_score == 14
    assert seg.virality.total_score == seg.virality.hook_score * 4 == 56
    assert seg.start_time == "00:00" and seg.end_time == "00:12"
    assert seg.hook_title == "Paint robot lands the shot"

    validated = ai._validate_segments([seg], lines, spans, "auto", short_speech_bounds=(0, 12))
    assert len(validated) == 1
    assert validated[0].virality.total_score == 56


def test_rescue_threshold_gate(monkeypatch):
    cfg = SimpleNamespace(clip_vision_rescue_min_score=40)
    monkeypatch.setattr(ai, "get_config", lambda: cfg)
    assert ai._rescue_score_passes(_evidence(40)) is True
    assert ai._rescue_score_passes(_evidence(39)) is False
    assert ai._rescue_score_passes(_evidence(8)) is False


def test_rescue_evidence_suffix_marks_slate_as_unusable(monkeypatch):
    # The suffix path the retry prompt uses must carry the visual score and on-screen text.
    block = ai.format_visual_evidence({0: _evidence(8)})
    assert "visual_score=8" in block
    assert "paint robot" in block.lower()


# ---------------------------------------------------------------------------
# Topic rerank visual suffix
# ---------------------------------------------------------------------------


class _FakeIndex:
    def range_seconds(self, first, last):
        return float(first * 10), float((last + 1) * 10)

    def text(self, first, last, skips):
        return "We built a paint robot and it landed the splash."


def _fake_candidate(first, last, title="Paint robot"):
    return SimpleNamespace(
        first=first, last=last, skips=(), relevance=80, why="On topic.", hook=15, engagement=15,
        value=15, shareability=15, subtotal=60, hook_type="statement", hook_title=title,
        retitle=False, duplicate=False, weak=False, reserve_only=False,
    )


def test_topic_rerank_prompt_includes_visual_suffix(monkeypatch):
    from src.workflows import topic
    from src.workflows.schemas import TopicRank, TopicRanking

    captured = {}

    async def fake_evidence(path, segments):
        captured["evidence_called_with"] = str(path)
        return "Visual evidence from frames: Candidate 0 visual_score=72."

    async def fake_run(agent, prompt, **kwargs):
        captured["prompt"] = prompt
        ranking = TopicRanking(
            analysis="Comparing two clips.",
            ranking=[
                TopicRank(candidate_id=0, on_topic=90, standalone=80, score=85, same_point_as=-1, title="", reason="Strong."),
                TopicRank(candidate_id=1, on_topic=80, standalone=70, score=70, same_point_as=-1, title="", reason="Good."),
            ],
        )
        return SimpleNamespace(output=ranking)

    monkeypatch.setattr(topic, "build_agent", lambda *a, **k: object())
    monkeypatch.setattr(topic, "run", fake_run)
    monkeypatch.setattr(topic.ai, "evidence_suffix_for_segments", fake_evidence)

    pi = SimpleNamespace(
        language_name="English",
        instructions=None,
        stats=None,
        index=_FakeIndex(),
        ctx=SimpleNamespace(performance_context=None, source_video_path="/tmp/video.mp4"),
    )
    result = asyncio.run(topic._rerank(pi, "paint robots", [_fake_candidate(0, 0), _fake_candidate(1, 1)]))
    assert result is not None and len(result) == 2
    assert "Visual evidence from frames: Candidate 0 visual_score=72." in captured["prompt"]
    assert captured["evidence_called_with"] == "/tmp/video.mp4"


def test_topic_rerank_skips_evidence_without_source_path(monkeypatch):
    from src.workflows import topic
    from src.workflows.schemas import TopicRank, TopicRanking

    called = {"evidence": False}

    async def fake_evidence(path, segments):
        called["evidence"] = True
        return "should not run"

    async def fake_run(agent, prompt, **kwargs):
        return SimpleNamespace(output=TopicRanking(
            analysis="Comparing.",
            ranking=[
                TopicRank(candidate_id=0, on_topic=90, standalone=80, score=85, same_point_as=-1, title="", reason="Strong."),
                TopicRank(candidate_id=1, on_topic=80, standalone=70, score=70, same_point_as=-1, title="", reason="Good."),
            ],
        ))

    monkeypatch.setattr(topic, "build_agent", lambda *a, **k: object())
    monkeypatch.setattr(topic, "run", fake_run)
    monkeypatch.setattr(topic.ai, "evidence_suffix_for_segments", fake_evidence)

    pi = SimpleNamespace(
        language_name="English", instructions=None, stats=None, index=_FakeIndex(),
        ctx=SimpleNamespace(performance_context=None, source_video_path=None),
    )
    asyncio.run(topic._rerank(pi, "paint robots", [_fake_candidate(0, 0), _fake_candidate(1, 1)]))
    assert called["evidence"] is False


# ---------------------------------------------------------------------------
# Agent look_at_clip tool
# ---------------------------------------------------------------------------


def _fake_ctx(task):
    api = SimpleNamespace(get=AsyncMock(return_value=task))
    return SimpleNamespace(api=api, user_id="u1", team_id=None, conversation_id="c1", run_id="r1", tz=None)


def test_look_at_clip_returns_visual_judgment(monkeypatch):
    task = {"id": "p1", "clips": [{
        "id": "clip-1", "file_path": "/tmp/clip-1.mp4", "duration": 14.0,
        "hook_title": "Paint robot lands it", "text": "We built a paint robot.",
    }]}
    monkeypatch.setattr(tools, "resolve_local_clip", lambda clip, work_dir: Path("/tmp/clip-1.mp4"))
    monkeypatch.setattr(tools, "review_window", AsyncMock(return_value=_evidence(64)))

    outcome = asyncio.run(tools.look_at_clip(_fake_ctx(task), {"project_id": "p1", "clip_id": "clip-1"}))
    assert outcome.ok is True
    assert outcome.content["visual_score"] == 64
    assert "paint robot" in outcome.content["on_screen"].lower()
    assert "look_at_clip" in [tool.name for tool in tools.TOOLS]


def test_look_at_clip_rejects_missing_and_unrendered_clips(monkeypatch):
    from src.agent.tools import ToolError

    monkeypatch.setattr(tools, "resolve_local_clip", lambda clip, work_dir: None)
    monkeypatch.setattr(tools, "review_window", AsyncMock(return_value=None))

    with pytest.raises(ToolError):
        asyncio.run(tools.look_at_clip(_fake_ctx({"clips": []}), {"project_id": "p1", "clip_id": "clip-1"}))

    unrendered = {"clips": [{"id": "clip-1", "file_path": "", "duration": 10.0}]}
    with pytest.raises(ToolError, match="rendered"):
        asyncio.run(tools.look_at_clip(_fake_ctx(unrendered), {"project_id": "p1", "clip_id": "clip-1"}))


def test_resolve_local_clip_handles_local_and_missing(tmp_path):
    clip_file = tmp_path / "clip.mp4"
    clip_file.write_bytes(b"fake")
    assert resolve_local_clip({"file_path": str(clip_file)}, tmp_path) == clip_file
    assert resolve_local_clip({"file_path": str(tmp_path / "missing.mp4")}, tmp_path) is None
    assert resolve_local_clip({"file_path": ""}, tmp_path) is None
