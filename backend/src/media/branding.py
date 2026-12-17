"""Dolly Clip on-video branding: watermark + "Edited by Dolly" end screen.

``apply_dolly_branding`` runs on a finished clip as the last pass before it is
stored. It overlays the Dolly mark in the top-right corner and appends a short
branded end card with the "Edited by Dolly" line. Every failure leaves the
original file untouched: a clip must never be lost to branding.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

from ..config import Config, get_config
from .ffmpeg import run_ffmpeg_command

logger = logging.getLogger(__name__)

_BRAND_DIR = Path(__file__).resolve().parent.parent / "fx_assets" / "branding"
MARK_PNG = _BRAND_DIR / "dolly-mark.png"
_BRAND_BG = "0x0B1670"  # Dolly gradient base (dolly-play.svg)


def _probe_video(path: Path) -> Optional[Dict[str, Any]]:
    try:
        result = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "stream=codec_type,width,height,r_frame_rate:format=duration",
                "-of", "json", str(path),
            ],
            capture_output=True, text=True, timeout=30,
        )
        if result.returncode != 0:
            return None
        payload = json.loads(result.stdout or "{}") or {}
        streams = payload.get("streams") or []
        fmt = payload.get("format") or {}
    except Exception:
        return None
    video = next((stream for stream in streams if stream.get("codec_type") == "video"), None)
    if not video:
        return None
    try:
        width = int(video.get("width") or 0)
        height = int(video.get("height") or 0)
        duration = float(fmt.get("duration") or 0.0)
    except (TypeError, ValueError):
        return None
    if width < 16 or height < 16 or duration <= 0:
        return None
    rate = str(video.get("r_frame_rate") or "30/1")
    try:
        num, den = rate.split("/")
        fps = float(num) / float(den)
    except Exception:
        fps = 30.0
        rate = "30/1"
    if not (1.0 <= fps <= 120.0):
        fps = 30.0
        rate = "30/1"
    has_audio = any(stream.get("codec_type") == "audio" for stream in streams)
    return {
        "width": width, "height": height, "fps": fps, "rate": rate,
        "duration": duration, "has_audio": has_audio,
    }


def _font_path() -> Optional[Path]:
    directories = []
    env_dir = os.getenv("FONTS_DIR")
    if env_dir:
        directories.append(Path(env_dir))
    directories.append(Path(__file__).resolve().parents[2] / "fonts")
    directories.append(Path("/app/fonts"))
    for directory in directories:
        for name in ("WorkSans.ttf", "DMSans.ttf", "Sora.ttf"):
            candidate = directory / name
            if candidate.is_file():
                return candidate
    for raw in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ):
        if Path(raw).is_file():
            return Path(raw)
    return None


def _escape_drawtext(text: str) -> str:
    return (
        text.replace("\\", "\\\\").replace(":", "\\:")
        .replace("'", "\\'").replace("%", "\\%")
    )


def brand_filtergraph(
    width: int, height: int, rate: str, has_audio: bool, *,
    watermark: bool, end_screen: bool, opacity: float, seconds: float,
    text: str, font: Optional[Path], duration: Optional[float] = None,
) -> str:
    """Filtergraph for the watermark overlay and the appended end card."""
    shortest = min(width, height)
    wm_size = max(40, int(round(shortest * 0.075)))
    wm_margin = max(14, int(round(shortest * 0.025)))
    logo_size = max(120, int(round(shortest * 0.22)))
    font_size = max(28, int(round(shortest * 0.055)))
    logo_y = int(round(height * 0.34))
    text_y = logo_y + logo_size + int(round(height * 0.045))
    opacity = max(0.05, min(1.0, opacity))

    parts: list[str] = []
    if watermark and end_screen:
        parts.append("[1:v]format=rgba,split=2[wm0][logo0]")
        parts.append(
            f"[wm0]scale={wm_size}:{wm_size}:flags=lanczos,colorchannelmixer=aa={opacity:.2f}[wm]"
        )
        parts.append(f"[logo0]scale={logo_size}:{logo_size}:flags=lanczos[logo]")
    elif watermark:
        parts.append(
            f"[1:v]format=rgba,scale={wm_size}:{wm_size}:flags=lanczos,"
            f"colorchannelmixer=aa={opacity:.2f}[wm]"
        )
    elif end_screen:
        parts.append(f"[1:v]format=rgba,scale={logo_size}:{logo_size}:flags=lanczos[logo]")

    parts.append("[0:v]format=yuv420p[base]")
    if watermark:
        parts.append(
            f"[base][wm]overlay={width - wm_size - wm_margin}:{wm_margin}:format=auto[vmain]"
        )
    else:
        parts.append("[base]null[vmain]")

    if end_screen:
        parts.append(f"color=c={_BRAND_BG}:s={width}x{height}:r={rate}:d={seconds:.3f}[endbg]")
        parts.append(f"[endbg][logo]overlay=(W-w)/2:{logo_y}:format=auto[end1]")
        if font is not None and text.strip():
            parts.append(
                f"[end1]drawtext=fontfile={font}:text='{_escape_drawtext(text)}':fontcolor=white:"
                f"fontsize={font_size}:x=(w-text_w)/2:y={text_y}:shadowcolor=black@0.35:shadowx=0:shadowy=2[vend]"
            )
        else:
            parts.append("[end1]null[vend]")
        parts.append("[vmain][vend]concat=n=2:v=1:a=0[vout]")
        if has_audio:
            total = (duration or 0.0) + seconds
            if total > 0:
                parts.append(
                    f"[0:a]apad=whole_dur={total:.3f},atrim=0:{total:.3f}[aout]"
                )
            else:
                parts.append(f"[0:a]apad=pad_dur={seconds:.3f}[aout]")
    else:
        parts.append("[vmain]null[vout]")
    return ";".join(parts)


def apply_dolly_branding(video_path: Path, config: Optional[Config] = None) -> bool:
    """Overlay the Dolly mark and append the "Edited by Dolly" end screen, in place.

    Returns True when branding was applied. Disabled or failed branding leaves
    the original clip untouched and returns False.
    """
    cfg = config or get_config()
    if not getattr(cfg, "dolly_branding", True):
        return False
    watermark = bool(getattr(cfg, "dolly_watermark", True))
    end_screen = bool(getattr(cfg, "dolly_end_screen", True))
    if not (watermark or end_screen):
        return False
    path = Path(video_path)
    if not path.is_file() or not MARK_PNG.is_file():
        return False
    info = _probe_video(path)
    if info is None:
        logger.debug("Dolly branding skipped: could not probe %s", path)
        return False

    opacity = float(getattr(cfg, "dolly_watermark_opacity", 0.8) or 0.8)
    seconds = max(0.5, min(5.0, float(getattr(cfg, "dolly_end_screen_seconds", 1.2) or 1.2)))
    text = getattr(cfg, "dolly_end_screen_text", None) or "Edited by Dolly"
    font = _font_path()
    graph = brand_filtergraph(
        info["width"], info["height"], info["rate"], info["has_audio"],
        watermark=watermark, end_screen=end_screen, opacity=opacity, seconds=seconds,
        text=text, font=font, duration=info["duration"],
    )
    temp_path = path.with_name(f".{path.stem}.branding.mp4")
    cmd = [
        "ffmpeg", "-y", "-nostdin", "-loglevel", "error",
        "-i", str(path), "-i", str(MARK_PNG),
        "-filter_complex", graph, "-map", "[vout]",
    ]
    if info["has_audio"]:
        cmd += ["-map", "[aout]" if end_screen else "0:a:0"]
    cmd += [
        "-c:v", "libx264", "-preset", "superfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart",
    ]
    if info["has_audio"]:
        cmd += (["-c:a", "aac", "-b:a", "192k"] if end_screen else ["-c:a", "copy"])
    cmd += [str(temp_path)]
    try:
        result = run_ffmpeg_command(cmd, timeout=600)
        if result.returncode != 0 or not temp_path.exists() or temp_path.stat().st_size == 0:
            logger.warning(
                "Dolly branding render failed for %s (ffmpeg exit %s)",
                path.name, getattr(result, "returncode", "?"),
            )
            temp_path.unlink(missing_ok=True)
            return False
        os.replace(temp_path, path)
        logger.info(
            "Applied Dolly branding (watermark=%s, end_screen=%s) to %s",
            watermark, end_screen, path.name,
        )
        return True
    except Exception as error:  # noqa: BLE001 - branding must never lose a clip
        temp_path.unlink(missing_ok=True)
        logger.warning("Dolly branding skipped for %s (%s)", path.name, type(error).__name__)
        return False
