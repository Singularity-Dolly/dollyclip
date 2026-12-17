"""Dolly Clip on-video branding: watermark + "Edited by Dolly" end screen.

``apply_dolly_branding`` runs on a finished clip as the last pass before it is
stored. It overlays the white lowercase "dolly" wordmark in the top-right
corner and appends a short branded end card with the Dolly mark, the
"Edited by Dolly" line and the website. The wordmark and title use Archivo
Bold (700) with the site's -0.05em tracking, and the website line uses
Archivo Regular (400). Every failure leaves the original file untouched: a
clip must never be lost to branding.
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

# dollysetgo.com's .wordmark uses Archivo at weight 700 with this tracking.
_WORDMARK_TRACKING_EM = -0.05
# libass renders an ASS Fontsize at 2/3 of a CSS/ffmpeg pixel em. Scaling by
# 1.5 keeps layout sizes in the same pixel units used by end_card_layout().
_ASS_FONT_SCALE = 1.5
# libass places the top of a line box one quarter-em above lowercase ascenders.
_ASS_TOP_GAP_RATIO = 0.25
_ASS_UNBOUNDED_END = "9:59:59.99"
_ASS_STYLE_FORMAT = (
    "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
    "OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, "
    "ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, "
    "MarginR, MarginV, Encoding"
)
_ASS_EVENT_FORMAT = (
    "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text"
)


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


def _font_dirs() -> list[Path]:
    directories = []
    env_dir = os.getenv("FONTS_DIR")
    if env_dir:
        directories.append(Path(env_dir))
    directories.append(Path(__file__).resolve().parents[2] / "fonts")
    directories.append(Path("/app/fonts"))
    return directories


def _first_font(names: tuple[str, ...], system_fallbacks: tuple[str, ...] = ()) -> Optional[Path]:
    for directory in _font_dirs():
        for name in names:
            candidate = directory / name
            if candidate.is_file():
                return candidate
    for raw in system_fallbacks:
        if Path(raw).is_file():
            return Path(raw)
    return None


def _wordmark_font_path() -> Optional[Path]:
    """Dolly's wordmark face from dollysetgo.com: Archivo Bold at weight 700."""
    return _first_font(
        ("Archivo-Bold.ttf", "Archivo-Variable.ttf", "Archivo.ttf", "DMSans.ttf"),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",),
    )


def _ui_font_path() -> Optional[Path]:
    """Dolly's website face from dollysetgo.com: Archivo Regular at weight 400."""
    return _first_font(
        ("Archivo-Regular.ttf", "Archivo-Variable.ttf", "Archivo.ttf", "DMSans.ttf", "WorkSans.ttf"),
        ("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",),
    )


def _escape_drawtext(text: str) -> str:
    return (
        text.replace("\\", "\\\\").replace(":", "\\:")
        .replace("'", "\\'").replace("%", "\\%")
    )


def _escape_ass_text(text: str) -> str:
    return (
        text.replace("\r", " ").replace("\n", " ")
        .replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")
    )


def _escape_filter_path(path: Path) -> str:
    return str(path).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")


def _watermark_metrics(width: int, height: int) -> tuple[int, int]:
    shortest = min(width, height)
    font_size = max(28, int(round(shortest * 0.060)))
    margin = max(14, int(round(shortest * 0.030)))
    return font_size, margin


def _ass_font_size(pixel_size: int) -> int:
    return max(1, int(round(pixel_size * _ASS_FONT_SCALE)))


def _ass_color(rgb: tuple[int, int, int], opacity: float) -> str:
    opacity = max(0.0, min(1.0, float(opacity)))
    transparency = int(round((1.0 - opacity) * 255.0 + 1e-9))
    red, green, blue = rgb
    return f"&H{transparency:02X}{blue:02X}{green:02X}{red:02X}"


def _ass_document(
    width: int, height: int, styles: list[str], events: list[str]
) -> str:
    lines = [
        "[Script Info]",
        "ScriptType: v4.00+",
        f"PlayResX: {width}",
        f"PlayResY: {height}",
        "ScaledBorderAndShadow: yes",
        "WrapStyle: 2",
        "",
        "[V4+ Styles]",
        _ASS_STYLE_FORMAT,
        *styles,
        "",
        "[Events]",
        _ASS_EVENT_FORMAT,
        *events,
        "",
    ]
    return "\n".join(lines)


def _ass_style(
    name: str, ass_size: int, primary: str, bold: bool, shadow: int, back: str
) -> str:
    return (
        f"Style: {name},Archivo,{ass_size},{primary},{primary},&HFF000000,"
        f"{back},{-1 if bold else 0},0,0,0,100,100,0,0,1,0,{shadow},8,0,0,0,1"
    )


def build_wordmark_ass(
    width: int, height: int, text: str, opacity: float, font_size: int, margin: int
) -> str:
    """ASS for the top-right dolly wordmark, matching dollysetgo.com's tracking."""
    ass_size = _ass_font_size(font_size)
    spacing = font_size * _WORDMARK_TRACKING_EM
    x = width - margin
    # \pos anchors the line box; shift up so visible ink starts at the margin.
    y = margin - ass_size * _ASS_TOP_GAP_RATIO
    primary = _ass_color((255, 255, 255), opacity)
    style = _ass_style("Wordmark", ass_size, primary, True, 2, _ass_color((0, 0, 0), 0.35))
    event = (
        f"Dialogue: 0,0:00:00.00,{_ASS_UNBOUNDED_END},Wordmark,,0,0,0,,"
        f"{{\\an9\\pos({x:.2f},{y:.2f})\\fsp{spacing:.2f}}}{_escape_ass_text(text)}"
    )
    return _ass_document(width, height, [style], [event])


def build_endcard_ass(
    width: int, height: int, text: str, url: str, layout: Dict[str, int]
) -> str:
    """ASS for the end-card title and website, both centered on their lines."""
    styles: list[str] = []
    events: list[str] = []
    if text.strip():
        title_size = layout["title_size"]
        ass_size = _ass_font_size(title_size)
        spacing = title_size * _WORDMARK_TRACKING_EM
        x = width / 2.0
        y = layout["title_y"] - ass_size * _ASS_TOP_GAP_RATIO
        primary = _ass_color((255, 255, 255), 1.0)
        styles.append(
            _ass_style("Title", ass_size, primary, True, 2, _ass_color((0, 0, 0), 0.35))
        )
        events.append(
            f"Dialogue: 0,0:00:00.00,{_ASS_UNBOUNDED_END},Title,,0,0,0,,"
            f"{{\\an8\\pos({x:.2f},{y:.2f})\\fsp{spacing:.2f}}}{_escape_ass_text(text)}"
        )
    if url.strip():
        url_size = layout["url_size"]
        ass_size = _ass_font_size(url_size)
        x = width / 2.0
        y = layout["url_y"] - ass_size * _ASS_TOP_GAP_RATIO
        primary = _ass_color((255, 255, 255), 0.72)
        styles.append(_ass_style("Url", ass_size, primary, False, 0, "&HFF000000"))
        events.append(
            f"Dialogue: 0,0:00:00.00,{_ASS_UNBOUNDED_END},Url,,0,0,0,,"
            f"{{\\an8\\pos({x:.2f},{y:.2f})}}{_escape_ass_text(url)}"
        )
    if not events:
        return ""
    return _ass_document(width, height, styles, events)


def end_card_layout(width: int, height: int) -> Dict[str, int]:
    """Vertical layout of the end card: logo, title and website centered as one block."""
    shortest = min(width, height)
    logo_size = max(120, int(round(shortest * 0.22)))
    gap_logo_title = max(24, int(round(shortest * 0.055)))
    title_size = max(32, int(round(shortest * 0.070)))
    gap_title_url = max(12, int(round(shortest * 0.026)))
    url_size = max(18, int(round(shortest * 0.030)))
    block = logo_size + gap_logo_title + title_size + gap_title_url + url_size
    top = max(0, int(round((height - block) / 2.0)))
    logo_y = top
    title_y = logo_y + logo_size + gap_logo_title
    url_y = title_y + title_size + gap_title_url
    return {
        "logo_size": logo_size, "logo_y": logo_y,
        "title_size": title_size, "title_y": title_y,
        "url_size": url_size, "url_y": url_y,
        "block_top": top, "block_bottom": url_y + url_size,
    }


def _ass_filter(path: Path, fonts_dir: Optional[Path] = None) -> str:
    options = f"filename={_escape_filter_path(path)}"
    if fonts_dir is not None:
        options += f":fontsdir={_escape_filter_path(fonts_dir)}"
    return f"ass={options}"


def brand_filtergraph(
    width: int, height: int, rate: str, has_audio: bool, *,
    watermark: bool, end_screen: bool, opacity: float, seconds: float,
    text: str, url: str = "", watermark_text: str = "dolly",
    wordmark_font: Optional[Path] = None, ui_font: Optional[Path] = None,
    watermark_ass: Optional[Path] = None, endcard_ass: Optional[Path] = None,
    fonts_dir: Optional[Path] = None, duration: Optional[float] = None,
) -> str:
    """Filtergraph for the white dolly wordmark and the appended end card."""
    wm_font_size, wm_margin = _watermark_metrics(width, height)
    opacity = max(0.05, min(1.0, opacity))
    layout = end_card_layout(width, height)
    logo_size = layout["logo_size"]

    parts: list[str] = []
    if end_screen:
        parts.append(f"[1:v]format=rgba,scale={logo_size}:{logo_size}:flags=lanczos[logo]")

    parts.append("[0:v]format=yuv420p[base]")
    if watermark and watermark_ass is not None:
        parts.append(f"[base]{_ass_filter(watermark_ass, fonts_dir)}[vmain]")
    elif watermark and wordmark_font is not None and watermark_text.strip():
        parts.append(
            f"[base]drawtext=fontfile={wordmark_font}:text='{_escape_drawtext(watermark_text)}':"
            f"fontcolor=white@{opacity:.2f}:fontsize={wm_font_size}:"
            f"x=w-text_w-{wm_margin}:y={wm_margin}:"
            "shadowcolor=black@0.35:shadowx=0:shadowy=2[vmain]"
        )
    else:
        parts.append("[base]null[vmain]")

    if end_screen:
        parts.append(f"color=c={_BRAND_BG}:s={width}x{height}:r={rate}:d={seconds:.3f}[endbg]")
        parts.append(f"[endbg][logo]overlay=(W-w)/2:{layout['logo_y']}:format=auto[end1]")
        current = "[end1]"
        if endcard_ass is not None:
            parts.append(f"{current}{_ass_filter(endcard_ass, fonts_dir)}[vend]")
        else:
            title_font = wordmark_font or ui_font
            if title_font is not None and text.strip():
                parts.append(
                    f"{current}drawtext=fontfile={title_font}:text='{_escape_drawtext(text)}':"
                    f"fontcolor=white:fontsize={layout['title_size']}:x=(w-text_w)/2:"
                    f"y={layout['title_y']}:shadowcolor=black@0.35:shadowx=0:shadowy=2[vendt]"
                )
                current = "[vendt]"
            if ui_font is not None and url.strip():
                parts.append(
                    f"{current}drawtext=fontfile={ui_font}:text='{_escape_drawtext(url)}':"
                    f"fontcolor=white@0.72:fontsize={layout['url_size']}:x=(w-text_w)/2:"
                    f"y={layout['url_y']}[vend]"
                )
            else:
                parts.append(f"{current}null[vend]")
        parts.append("[vmain][vend]concat=n=2:v=1:a=0[vout]")
        if has_audio:
            total = (duration or 0.0) + seconds
            if total > 0:
                parts.append(f"[0:a]apad=whole_dur={total:.3f},atrim=0:{total:.3f}[aout]")
            else:
                parts.append(f"[0:a]apad=pad_dur={seconds:.3f}[aout]")
    else:
        parts.append("[vmain]null[vout]")
    return ";".join(parts)


def apply_dolly_branding(video_path: Path, config: Optional[Config] = None) -> bool:
    """Overlay the Dolly wordmark and append the "Edited by Dolly" end screen, in place.

    Returns True when branding was applied. Disabled or failed branding leaves
    the original file untouched and returns False.
    """
    cfg = config or get_config()
    if not getattr(cfg, "dolly_branding", True):
        return False
    watermark = bool(getattr(cfg, "dolly_watermark", True))
    end_screen = bool(getattr(cfg, "dolly_end_screen", True))
    if not (watermark or end_screen):
        return False
    path = Path(video_path)
    if not path.is_file():
        return False
    if end_screen and not MARK_PNG.is_file():
        return False
    info = _probe_video(path)
    if info is None:
        logger.debug("Dolly branding skipped: could not probe %s", path)
        return False

    opacity = float(getattr(cfg, "dolly_watermark_opacity", 0.8) or 0.8)
    seconds = max(0.5, min(5.0, float(getattr(cfg, "dolly_end_screen_seconds", 1.2) or 1.2)))
    text = getattr(cfg, "dolly_end_screen_text", None) or "Edited by Dolly"
    url = getattr(cfg, "dolly_end_screen_url", None) or "dollysetgo.com"
    watermark_text = getattr(cfg, "dolly_watermark_text", None) or "dolly"
    wordmark_font = _wordmark_font_path()
    ui_font = _ui_font_path()
    use_ass = bool(
        wordmark_font is not None
        and wordmark_font.name == "Archivo-Bold.ttf"
        and ui_font is not None
        and ui_font.name == "Archivo-Regular.ttf"
    )
    if not use_ass and wordmark_font and wordmark_font.name != "Archivo-Bold.ttf":
        logger.warning("Dolly wordmark font missing; using %s", wordmark_font.name)

    width, height = info["width"], info["height"]
    layout = end_card_layout(width, height)
    wm_font_size, wm_margin = _watermark_metrics(width, height)
    temp_path = path.with_name(f".{path.stem}.branding.mp4")
    wordmark_ass_path = path.with_name(f".{path.stem}.branding-wordmark.ass")
    endcard_ass_path = path.with_name(f".{path.stem}.branding-endcard.ass")
    font_dir = wordmark_font.parent if use_ass and wordmark_font is not None else None
    watermark_ass: Optional[Path] = None
    endcard_ass: Optional[Path] = None

    try:
        if use_ass and watermark and watermark_text.strip():
            wordmark_ass_path.write_text(
                build_wordmark_ass(
                    width, height, watermark_text, opacity, wm_font_size, wm_margin
                ),
                encoding="utf-8",
            )
            watermark_ass = wordmark_ass_path
        if use_ass and end_screen:
            ass = build_endcard_ass(width, height, text, url, layout)
            if ass:
                endcard_ass_path.write_text(ass, encoding="utf-8")
                endcard_ass = endcard_ass_path

        graph = brand_filtergraph(
            width, height, info["rate"], info["has_audio"],
            watermark=watermark, end_screen=end_screen, opacity=opacity, seconds=seconds,
            text=text, url=url, watermark_text=watermark_text,
            wordmark_font=wordmark_font, ui_font=ui_font,
            watermark_ass=watermark_ass, endcard_ass=endcard_ass,
            fonts_dir=font_dir, duration=info["duration"],
        )
        cmd = ["ffmpeg", "-y", "-nostdin", "-loglevel", "error", "-i", str(path)]
        if end_screen:
            cmd += ["-i", str(MARK_PNG)]
        cmd += ["-filter_complex", graph, "-map", "[vout]"]
        if info["has_audio"]:
            cmd += ["-map", "[aout]" if end_screen else "0:a:0"]
        cmd += [
            "-c:v", "libx264", "-preset", "superfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart",
        ]
        if info["has_audio"]:
            cmd += (["-c:a", "aac", "-b:a", "192k"] if end_screen else ["-c:a", "copy"])
        cmd += [str(temp_path)]

        result = run_ffmpeg_command(cmd, timeout=600)
        if result.returncode != 0 or not temp_path.exists() or temp_path.stat().st_size == 0:
            logger.warning(
                "Dolly branding render failed for %s (ffmpeg exit %s)",
                path.name, getattr(result, "returncode", "?"),
            )
            return False
        os.replace(temp_path, path)
        logger.info(
            "Applied Dolly branding (watermark=%s, end_screen=%s) to %s",
            watermark, end_screen, path.name,
        )
        return True
    except Exception as error:  # noqa: BLE001 - branding must never lose a clip
        logger.warning("Dolly branding skipped for %s (%s)", path.name, type(error).__name__)
        return False
    finally:
        for temp_file in (temp_path, wordmark_ass_path, endcard_ass_path):
            temp_file.unlink(missing_ok=True)
