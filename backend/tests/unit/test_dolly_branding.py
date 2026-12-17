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
        dolly_end_screen_url="dollysetgo.com", dolly_watermark_text="Dolly",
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
    assert not list(tmp_path.glob(".*.branding.mp4"))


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


def test_brand_filtergraph_contains_overlay_endcard_and_text():
    graph = brand_filtergraph(
        1080, 1920, "30/1", True,
        watermark=True, end_screen=True, opacity=0.9, seconds=1.2,
        text="Edited by Dolly", url="dollysetgo.com", watermark_text="Dolly",
        wordmark_font=Path("/app/fonts/Archivo-Bold.ttf"),
        ui_font=Path("/app/fonts/Archivo-Regular.ttf"), duration=20.0,
    )
    assert "[base]drawtext=" in graph and "text='Dolly'" in graph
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
    assert "text='Dolly'" in wm_only and "concat" not in wm_only and "dollysetgo.com" not in wm_only


def test_end_card_layout_centers_logo_title_and_url_as_a_block():
    for width, height in ((1080, 1920), (1920, 1080), (1080, 1080), (720, 1280)):
        layout = end_card_layout(width, height)
        center = (layout["block_top"] + layout["block_bottom"]) / 2.0
        assert center == pytest.approx(height / 2.0, abs=1.0)
        assert layout["logo_y"] < layout["title_y"] < layout["url_y"]
        assert layout["logo_size"] <= width and layout["title_size"] <= width
