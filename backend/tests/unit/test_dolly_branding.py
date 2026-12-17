"""Unit tests for Dolly Clip watermark + "Edited by Dolly" end screen."""

import hashlib
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from src.media.branding import (
    _ui_font_path,
    _wordmark_font_path,
    apply_dolly_branding,
    brand_filtergraph,
    build_endcard_ass,
    build_wordmark_ass,
    end_card_layout,
)
from src.media.ffmpeg import ffprobe_duration


def _make_video(path: Path, seconds: float = 3.0, *, audio: bool = True) -> Path:
    cmd = [
        "ffmpeg", "-y", "-nostdin", "-loglevel", "error",
        "-f", "lavfi", "-i", f"color=c=0x203050:s=540x960:r=30:d={seconds}",
    ]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=48000:duration={seconds}"]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    if audio:
        cmd += ["-c:a", "aac", "-shortest"]
    cmd += [str(path)]
    subprocess.run(cmd, check=True)
    return path


def _cfg(**overrides):
    base = dict(
        dolly_branding=True, dolly_watermark=True, dolly_end_screen=True,
        dolly_end_screen_seconds=1.2, dolly_end_screen_text="Edited by Dolly",
        dolly_end_screen_url="dollysetgo.com", dolly_watermark_text="dolly",
        dolly_watermark_opacity=0.9,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _probe_streams(path: Path):
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height", "-of", "json", str(path)],
        capture_output=True, text=True, check=True,
    ).stdout
    import json
    return json.loads(out).get("streams") or []


def test_full_branding_adds_end_screen_and_keeps_size(tmp_path):
    video = _make_video(tmp_path / "clip.mp4", 3.0)
    assert apply_dolly_branding(video, config=_cfg()) is True

    assert ffprobe_duration(video) == pytest.approx(4.2, abs=0.25)
    streams = _probe_streams(video)
    video_stream = next(s for s in streams if s["codec_type"] == "video")
    assert (video_stream["width"], video_stream["height"]) == (540, 960)
    assert any(s["codec_type"] == "audio" for s in streams)
    assert not list(tmp_path.glob(".*.branding*"))


def test_watermark_only_keeps_duration(tmp_path):
    video = _make_video(tmp_path / "clip.mp4", 3.0)
    assert apply_dolly_branding(video, config=_cfg(dolly_end_screen=False)) is True
    assert ffprobe_duration(video) == pytest.approx(3.0, abs=0.2)


def test_end_screen_only_works(tmp_path):
    video = _make_video(tmp_path / "clip.mp4", 3.0)
    assert apply_dolly_branding(video, config=_cfg(dolly_watermark=False)) is True
    assert ffprobe_duration(video) == pytest.approx(4.2, abs=0.25)


def test_branding_without_audio_stream(tmp_path):
    video = _make_video(tmp_path / "clip.mp4", 2.0, audio=False)
    assert apply_dolly_branding(video, config=_cfg()) is True
    assert ffprobe_duration(video) == pytest.approx(3.2, abs=0.25)
    assert all(s["codec_type"] != "audio" for s in _probe_streams(video))


def test_disabled_branding_leaves_file_untouched(tmp_path):
    video = _make_video(tmp_path / "clip.mp4", 2.0)
    before = hashlib.sha256(video.read_bytes()).hexdigest()
    assert apply_dolly_branding(video, config=_cfg(dolly_branding=False)) is False
    assert hashlib.sha256(video.read_bytes()).hexdigest() == before
    assert apply_dolly_branding(video, config=_cfg(dolly_watermark=False, dolly_end_screen=False)) is False


def test_missing_file_returns_false(tmp_path):
    assert apply_dolly_branding(tmp_path / "nope.mp4", config=_cfg()) is False


def test_branding_uses_dolly_fonts_and_site_line(tmp_path):
    assert _wordmark_font_path().name == "Archivo-Bold.ttf"
    assert _ui_font_path().name == "Archivo-Regular.ttf"
    video = _make_video(tmp_path / "clip.mp4", 2.0)
    assert apply_dolly_branding(video, config=_cfg()) is True
    assert ffprobe_duration(video) == pytest.approx(3.2, abs=0.25)


def test_wordmark_ass_matches_site_archivo_wordmark():
    ass = build_wordmark_ass(1080, 1920, "dolly", 0.9, 65, 32)
    assert "PlayResX: 1080" in ass and "PlayResY: 1920" in ass
    # libass uses a 2/3 pixel scale for ASS Fontsize, so 65px becomes 98.
    assert "Style: Wordmark,Archivo,98,&H1AFFFFFF,&H1AFFFFFF,&HFF000000,&HA6000000,-1," in ass
    assert r"{\an9\pos(1048.00,7.50)\fsp-3.25}dolly" in ass


def test_endcard_ass_uses_site_font_tracking_and_layout():
    layout = end_card_layout(1080, 1920)
    ass = build_endcard_ass(1080, 1920, "Edited by Dolly", "dollysetgo.com", layout)
    assert "Style: Title,Archivo,114," in ass
    assert "Style: Url,Archivo,48," in ass
    assert "&H47FFFFFF" in ass
    assert r"{\an8\pos(540.00,1012.50)\fsp-3.80}Edited by Dolly" in ass
    assert r"{\an8\pos(540.00,1133.00)}dollysetgo.com" in ass


def test_apply_dolly_branding_wires_wordmark_and_endcard_ass(tmp_path, monkeypatch):
    from src.media import branding

    real_filtergraph = branding.brand_filtergraph
    captured = {}

    def spy(*args, **kwargs):
        graph = real_filtergraph(*args, **kwargs)
        captured["graph"] = graph
        return graph

    monkeypatch.setattr(branding, "brand_filtergraph", spy)
    video = _make_video(tmp_path / "clip.mp4", 2.0)
    assert branding.apply_dolly_branding(video, config=_cfg()) is True
    graph = captured["graph"]
    assert "[base]ass=filename=" in graph and ".branding-wordmark.ass" in graph
    assert "[end1]ass=filename=" in graph and ".branding-endcard.ass" in graph
    assert "drawtext=" not in graph
    assert not list(tmp_path.glob(".*.branding*"))


def test_brand_filtergraph_contains_overlay_endcard_and_fallback_text():
    graph = brand_filtergraph(
        1080, 1920, "30/1", True,
        watermark=True, end_screen=True, opacity=0.9, seconds=1.2,
        text="Edited by Dolly", url="dollysetgo.com", watermark_text="dolly",
        wordmark_font=Path("/app/fonts/Archivo-Bold.ttf"),
        ui_font=Path("/app/fonts/Archivo-Regular.ttf"), duration=20.0,
    )
    assert "[base]drawtext=" in graph and "text='dolly'" in graph
    assert "fontcolor=white@0.90" in graph
    assert "[base][wm]" not in graph and "split=2" not in graph
    assert "Edited by Dolly" in graph and "dollysetgo.com" in graph
    assert "Archivo-Bold.ttf" in graph and "Archivo-Regular.ttf" in graph
    assert "concat=n=2:v=1:a=0" in graph
    assert "apad=whole_dur=21.200" in graph
    bare = brand_filtergraph(
        1080, 1920, "30/1", False,
        watermark=False, end_screen=True, opacity=0.9, seconds=1.2,
        text="Edited by Dolly", url="dollysetgo.com", wordmark_font=None, ui_font=None, duration=10.0,
    )
    assert "drawtext=" not in bare and "apad" not in bare
    wm_only = brand_filtergraph(
        1080, 1920, "30/1", True,
        watermark=True, end_screen=False, opacity=0.9, seconds=1.2,
        text="Edited by Dolly", wordmark_font=Path("/app/fonts/Archivo-Bold.ttf"),
    )
    assert "text='dolly'" in wm_only and "concat" not in wm_only and "dollysetgo.com" not in wm_only


def test_end_card_layout_centers_logo_title_and_url_as_a_block():
    for width, height in ((1080, 1920), (1920, 1080), (1080, 1080), (720, 1280)):
        layout = end_card_layout(width, height)
        center = (layout["block_top"] + layout["block_bottom"]) / 2.0
        assert center == pytest.approx(height / 2.0, abs=1.0)
        assert layout["logo_y"] < layout["title_y"] < layout["url_y"]
        assert layout["logo_size"] <= width and layout["title_size"] <= width
