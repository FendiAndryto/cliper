import math
from pathlib import Path
from tempfile import TemporaryDirectory

import cv2
import numpy as np

from ..models import ClipEditPlan
from .process import media_executable, run_process
from .subtitles_ass import _escape_ass
from .vision import _YUNET_MODEL


def _load_yunet_detector():
    if _YUNET_MODEL.is_file() and hasattr(cv2, "FaceDetectorYN"):
        try:
            return cv2.FaceDetectorYN.create(str(_YUNET_MODEL), "", (270, 480), 0.65, 0.3, 50)
        except Exception:
            return None
    return None

_CATEGORY_LABELS: dict[str, str] = {
    "comedy_rage": "LUCU / RAGE",
    "education": "EDUKASI",
    "debate_hottake": "DEBAT / OPINI",
    "hype_climax": "HYPE KLIMAKS",
    "storytelling": "CERITA",
    "quotable": "QUOTABLE",
}

_THEME_ACCENT_BGR: dict[str, tuple[int, int, int]] = {
    "warm_studio": (102, 209, 255),      # #FFD166
    "cool_studio": (252, 211, 125),      # #7DD3FC
    "bright_daylight": (21, 204, 250),   # #FACC15
    "neutral_dark": (241, 102, 99),      # #6366F1
}

_THEME_ACCENT_ASS: dict[str, str] = {
    "warm_studio": "&H0066D1FF",
    "cool_studio": "&H00FCD37D",
    "bright_daylight": "&H0015CCFA",
    "neutral_dark": "&H00F8A581",
}


def _word_active_at(plan: ClipEditPlan, t_sec: float) -> bool:
    for word in plan.captions.words:
        if word.start - 0.08 <= t_sec <= word.end + 0.08:
            return True
    return False


def pick_best_thumbnail_frame(
    video_path: str | Path,
    plan: ClipEditPlan,
) -> tuple[np.ndarray, float]:
    """Select the sharpest, well-lit face frame from a rendered clip (avoiding early hook overlap)."""
    cap = cv2.VideoCapture(str(Path(video_path).resolve()))
    if not cap.isOpened():
        raise RuntimeError("Video klip tidak dapat dibuka untuk membuat thumbnail.")
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
        frame_count = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        duration = (frame_count / fps) if (fps > 0 and frame_count > 0) else max(0.5, plan.source_end - plan.source_start)

        hook_end = plan.hook_overlay.duration_sec if plan.hook_overlay.enabled else 0.0
        start_search = min(max(0.2, hook_end + 0.45), max(0.2, duration * 0.45))
        end_search = max(start_search + 0.1, duration * 0.88)

        # Sample up to 9 evenly spaced points across the clean body of the clip
        num_samples = 9 if duration >= 4.0 else 5
        if num_samples <= 1:
            candidates = [min(duration * 0.5, start_search)]
        else:
            step = (end_search - start_search) / (num_samples - 1)
            candidates = [round(start_search + i * step, 3) for i in range(num_samples)]

        # Also add up to 2 punch-in moments (high-emotion beats!) if after hook_end
        for punch in plan.pacing.punch_in_moments[:2]:
            if start_search <= punch <= end_search:
                candidates.append(round(float(punch), 3))

        detector = _load_yunet_detector()
        best_frame: np.ndarray | None = None
        best_score = -1.0
        best_t = candidates[0] if candidates else 0.0

        for t_sec in sorted(set(candidates)):
            target_idx = max(0, min(max(0, frame_count - 1), int(round(t_sec * fps)))) if frame_count > 0 else 0
            cap.set(cv2.CAP_PROP_POS_FRAMES, target_idx)
            ok, frame = cap.read()
            if not ok or frame is None or frame.size == 0:
                continue

            small = cv2.resize(frame, (270, 480), interpolation=cv2.INTER_AREA)
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            sharpness = float(cv2.Laplacian(gray, cv2.CV_64F).var())
            brightness = float(gray.mean())
            # Reward well-exposed frames (avoid dark transitions or overblown flashes)
            exposure_score = max(0.0, 1.0 - abs(brightness - 118.0) / 118.0)

            face_score = 0.0
            if detector is not None:
                try:
                    detector.setInputSize((270, 480))
                    _, faces = detector.detect(small)
                    if faces is not None and len(faces) > 0:
                        best_face = max(faces, key=lambda f: float(f[2] * f[3]) * float(f[14]))
                        conf = float(best_face[14])
                        area_ratio = float(best_face[2] * best_face[3]) / (270.0 * 480.0)
                        face_score = conf * (1.2 + min(1.5, area_ratio * 12.0))
                except Exception:
                    face_score = 0.0

            clean_bonus = 0.45 if not _word_active_at(plan, t_sec) else 0.0
            score = (
                min(2.5, sharpness / 180.0)
                + exposure_score * 1.1
                + face_score * 2.2
                + clean_bonus
            )
            if score > best_score:
                best_score = score
                best_frame = frame
                best_t = t_sec

        if best_frame is None:
            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
            ok, frame = cap.read()
            if not ok or frame is None:
                raise RuntimeError("Tidak ada frame video yang bisa diambil untuk thumbnail.")
            best_frame = frame
            best_t = 0.0
        return best_frame, best_t
    finally:
        cap.release()


def _fit_cover_1080x1920(frame: np.ndarray) -> np.ndarray:
    h, w = frame.shape[:2]
    target_w, target_h = 1080, 1920
    if (w, h) == (target_w, target_h):
        return frame.copy()
    scale = max(target_w / max(1, w), target_h / max(1, h))
    nw = max(target_w, int(round(w * scale)))
    nh = max(target_h, int(round(h * scale)))
    resized = cv2.resize(frame, (nw, nh), interpolation=cv2.INTER_LANCZOS4)
    x0 = max(0, (nw - target_w) // 2)
    y0 = max(0, (nh - target_h) // 2)
    return resized[y0 : y0 + target_h, x0 : x0 + target_w].copy()


def _apply_cover_backdrop(canvas: np.ndarray, accent_bgr: tuple[int, int, int]) -> np.ndarray:
    """Apply subtle cinematic contrast boost, top/bottom dark gradient vignette, and center card backing."""
    img = canvas.astype(np.float32)
    # Gentle studio punch (+6% contrast)
    img = np.clip((img - 128.0) * 1.06 + 128.0, 0, 255)

    h, w = img.shape[:2]
    ys = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]
    # Soft top vignette (0..22%) and rich bottom/lower-center readability scrim (50%..100%)
    top_dark = np.clip((0.22 - ys) / 0.22, 0.0, 1.0) * 0.42
    bot_dark = np.clip((ys - 0.46) / 0.54, 0.0, 1.0) ** 1.25 * 0.78
    darken = np.clip(1.0 - np.maximum(top_dark, bot_dark), 0.18, 1.0)
    img *= darken[:, :, None]

    out = np.clip(img, 0, 255).astype(np.uint8)

    # Subtle accent bar anchored cleanly inside the 3:4 profile grid safe zone (y = 1135)
    bar_x1, bar_x2 = 380, 700
    bar_y1, bar_y2 = 1076, 1084
    cv2.rectangle(out, (bar_x1, bar_y1), (bar_x2, bar_y2), accent_bgr, thickness=-1)
    return out


def _wrap_cover_lines(text: str, *, max_lines: int = 3) -> tuple[str, int]:
    clean = " ".join(text.split()).upper()
    if not clean:
        return "", 76
    if len(clean) <= 18:
        font_size, max_chars = 88, 16
    elif len(clean) <= 36:
        font_size, max_chars = 76, 18
    else:
        font_size, max_chars = 66, 21

    words = clean.split(" ")
    num_lines = min(max_lines, max(1, math.ceil(len(clean) / max_chars)))
    target = min(max_chars, math.ceil(len(clean) / num_lines) + 2)

    lines: list[str] = []
    current = ""
    truncated = False
    for word in words:
        candidate = word if not current else f"{current} {word}"
        limit = max_chars if len(lines) == max_lines - 1 else target
        if not current or len(candidate) <= limit:
            current = candidate
            continue
        if len(lines) + 1 >= max_lines:
            truncated = True
            break
        lines.append(current)
        current = word
    if current:
        if truncated:
            current = current[: max(1, max_chars - 1)].rstrip(" ,.;:-") + "…"
        lines.append(current)

    escaped = "\\N".join(_escape_ass(line) for line in lines if line)
    return escaped, font_size


def _build_cover_ass(
    *,
    headline: str,
    kicker: str,
    watermark: str | None,
    accent_ass: str,
) -> str:
    wrapped_headline, headline_fs = _wrap_cover_lines(headline, max_lines=3)
    clean_kicker = _escape_ass(kicker.upper()) if kicker.strip() else ""
    clean_wm = _escape_ass(watermark or "")

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1080\n"
        "PlayResY: 1920\n"
        "WrapStyle: 0\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Kicker,Segoe UI,34,{accent_ass},{accent_ass},&H0010131C,&H90000000,-1,0,0,0,100,100,3.2,0,1,4.0,2.5,5,90,90,0,1\n"
        f"Style: Headline,Segoe UI,{headline_fs},&H00FFFFFF,&H00FFFFFF,&H000D0F14,&H95000000,-1,0,0,0,100,100,0.8,0,1,7.0,4.0,8,86,86,1112,1\n"
        "Style: Watermark,Segoe UI,32,&H88FFFFFF,&H88FFFFFF,&HAA0D0F14,&HB0000000,-1,0,0,0,100,100,1.0,0,1,1.6,2.0,8,90,90,178,1\n\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )
    events: list[str] = []
    if clean_kicker:
        events.append(
            f"Dialogue: 1,0:00:00.00,0:00:05.00,Kicker,,0,0,0,,{{\\pos(540,1030)}}{clean_kicker}\n"
        )
    if wrapped_headline:
        events.append(
            f"Dialogue: 2,0:00:00.00,0:00:05.00,Headline,,0,0,0,,{wrapped_headline}\n"
        )
    if clean_wm:
        events.append(
            f"Dialogue: 0,0:00:00.00,0:00:05.00,Watermark,,0,0,0,,{clean_wm}\n"
        )
    return header + "".join(events)


def generate_clip_thumbnail(
    video_path: str | Path,
    plan: ClipEditPlan,
    output_path: str | Path,
    *,
    headline: str | None = None,
    kicker: str | None = None,
) -> float:
    """Auto-generate a crisp 1080x1920 cover thumbnail JPG from the sharpest face frame of a clip."""
    ffmpeg = media_executable("ffmpeg")
    destination = Path(output_path).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)

    best_frame, best_t = pick_best_thumbnail_frame(video_path, plan)
    fitted = _fit_cover_1080x1920(best_frame)
    theme = plan.captions.color_theme
    accent_bgr = _THEME_ACCENT_BGR.get(theme, _THEME_ACCENT_BGR["neutral_dark"])
    accent_ass = _THEME_ACCENT_ASS.get(theme, _THEME_ACCENT_ASS["neutral_dark"])
    styled = _apply_cover_backdrop(fitted, accent_bgr)

    cover_headline = (
        headline.strip()
        if isinstance(headline, str) and headline.strip()
        else (plan.hook_overlay.text.strip() if plan.hook_overlay.enabled and plan.hook_overlay.text.strip() else plan.title)
    )
    cover_kicker = (
        kicker.strip()
        if isinstance(kicker, str) and kicker.strip()
        else _CATEGORY_LABELS.get(plan.category or "", "CLIP HIGHLIGHT")
    )
    watermark = plan.branding.watermark_text if plan.branding else None

    with TemporaryDirectory(prefix="thumb-", dir=destination.parent) as scratch_dir:
        scratch = Path(scratch_dir)
        base_png = scratch / "base.png"
        ass_file = scratch / "cover.ass"
        tmp_jpg = scratch / "cover.jpg"

        cv2.imwrite(str(base_png), styled)
        ass_content = _build_cover_ass(
            headline=cover_headline,
            kicker=cover_kicker,
            watermark=watermark,
            accent_ass=accent_ass,
        )
        ass_file.write_text(ass_content, encoding="utf-8")

        run_process(
            [
                ffmpeg, "-y", "-v", "error",
                "-i", str(base_png),
                "-vf", "ass=cover.ass",
                "-frames:v", "1",
                "-q:v", "2",
                str(tmp_jpg),
            ],
            "Gagal membuat cover thumbnail klip",
            cwd=scratch,
        )
        tmp_jpg.replace(destination)
    return round(float(best_t), 3)
