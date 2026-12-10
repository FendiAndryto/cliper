from collections.abc import Callable
from functools import lru_cache
import inspect
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

from ..models import ClipEditPlan, SfxCue
from .audio_fx import resolve_bgm_path, resolve_sfx_path
from .pacing import (
    remap_intervals_for_segments,
    remap_keyframes_for_segments,
    remap_relative_offsets,
    remap_words_for_segments,
)
from .process import media_executable, run_process
from .subtitles_ass import build_kinetic_ass
from .types import Moment, Word

_ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,76,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,5,2,2,72,72,240,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

_BLUR_FILL = (
    "[0:v:0]scale=trunc(iw*sar/2)*2:ih,setsar=1,split[background][foreground];"
    "[background]scale=270:480:force_original_aspect_ratio=increase,"
    "crop=270:480,gblur=sigma=8,scale=1080:1920,setsar=1[blurred];"
    "[foreground]scale=1080:1920:force_original_aspect_ratio=decrease,"
    "setsar=1[fitted];"
    "[blurred][fitted]overlay=(W-w)/2:(H-h)/2"
)


def _centiseconds(seconds: float) -> int:
    return math.floor((seconds + 1e-9) * 100)


def _ass_time(centiseconds: int) -> str:
    seconds, fraction = divmod(centiseconds, 100)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}.{fraction:02}"


def _make_subtitles(words: list[Word], start: float, end: float) -> str:
    events: list[tuple[int, int, str]] = []
    for word in sorted(words, key=lambda item: (item["start"], item["end"])):
        word_start = _centiseconds(max(start, word["start"]) - start)
        word_end = _centiseconds(min(end, word["end"]) - start)
        if word_start >= word_end:
            continue
        text = " ".join(word["word"].split())
        text = text.replace("\\", "\\\u2060").replace("{", r"\{").replace("}", r"\}")
        if text:
            events.append((word_start, word_end, text))

    lines = []
    for index, (word_start, word_end, text) in enumerate(events):
        if index + 1 < len(events):
            next_start = events[index + 1][0]
            if next_start < word_end:
                word_end = next_start
        if word_start >= word_end:
            continue
        lines.append(f"Dialogue: 0,{_ass_time(word_start)},{_ass_time(word_end)},Default,,0,0,0,,{text}\n")
    return "".join(lines)


@lru_cache(maxsize=4)
def probe_video_encoder(ffmpeg: str) -> str:
    """Verify whether AMD h264_amf actually encodes a frame; fall back safely to libx264."""
    try:
        result = subprocess.run(
            [
                ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=128x128:r=24:d=0.05",
                "-frames:v", "1", "-c:v", "h264_amf", "-pix_fmt", "yuv420p", "-f", "null", "-",
            ],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=6,
            check=False,
        )
        if result.returncode == 0:
            return "h264_amf"
    except (OSError, subprocess.SubprocessError):
        pass
    return "libx264"


def _encoder_args(ffmpeg: str, *, intermediate: bool = False) -> list[str]:
    if probe_video_encoder(ffmpeg) == "h264_amf":
        qp_i, qp_p = ("16", "17") if intermediate else ("18", "20")
        return ["-c:v", "h264_amf", "-quality", "balanced", "-rc", "cqp", "-qp_i", qp_i, "-qp_p", qp_p]
    crf = "16" if intermediate else "18"
    return ["-c:v", "libx264", "-preset", "fast", "-crf", crf, "-threads", "4"]


def _downsample_keyframes(keyframes: list[dict[str, float]], limit: int = 48) -> list[dict[str, float]]:
    if len(keyframes) <= limit:
        return keyframes
    step = (len(keyframes) - 1) / (limit - 1)
    return [keyframes[round(i * step)] for i in range(limit)]


def _piecewise_expr(points: list[tuple[float, float]], default: float, *, hard_cut: bool = False) -> str:
    """Build a compact FFmpeg camera expression that holds steady before cuts and pans smoothly on motion."""
    if not points:
        return f"{default:.4f}"
    if len(points) == 1:
        return f"{points[0][1]:.4f}"

    expr = f"{points[-1][1]:.4f}"
    for index in range(len(points) - 2, -1, -1):
        t0, v0 = points[index]
        t1, v1 = points[index + 1]
        dt = t1 - t0
        dv = v1 - v0
        if hard_cut or dt <= 1e-4 or abs(dv) < 1e-4:
            seg = f"{v0:.4f}"
        elif abs(dv) >= 0.14:
            # Large jump = camera cut/snap: hold speaker steady until the exact cut time (zero pre-cut drift).
            seg = f"{v0:.4f}"
        elif dt > 1.5:
            # Speaker was stationary for >1.5s then moved: hold steady, then glide over the final 0.35s.
            t_move = t1 - 0.35
            slope = dv / 0.35
            seg = f"if(lt(t,{t_move:.3f}),{v0:.4f},({v0:.4f}+{slope:.5f}*(t-{t_move:.3f})))"
        else:
            slope = dv / dt
            seg = f"({v0:.4f}+{slope:.5f}*(t-{t0:.3f}))"
        expr = f"if(lt(t,{t1:.3f}),{seg},{expr})"
    return expr


def _punch_in_enable_expr(punch_moments: list[float], *, hold_sec: float = 3.2) -> str | None:
    """Return an FFmpeg timeline enable expression for crisp editor-style punch-in cuts."""
    valid = sorted({round(t, 2) for t in punch_moments if t >= 0.3})[:5]
    if not valid:
        return None
    return "+".join(f"between(t,{t:.2f},{t + hold_sec:.2f})" for t in valid)


def _apply_punch_in(input_label: str, punch_moments: list[float], output_label: str, *, zoom: float = 1.07) -> str:
    enable = _punch_in_enable_expr(punch_moments)
    if not enable:
        return f"{input_label}null{output_label}"
    zw = int(round(1080 * zoom / 2) * 2)
    zh = int(round(1920 * zoom / 2) * 2)
    return (
        f"{input_label}split[pz_base][pz_src];"
        f"[pz_src]scale={zw}:{zh}:flags=lanczos,crop=1080:1920[pz_zoom];"
        f"[pz_base][pz_zoom]overlay=0:0:enable='{enable}'{output_label}"
    )


def _windows_enable_expr(windows: list[dict[str, float]]) -> str | None:
    parts = [f"between(t,{w['start']:.3f},{w['end']:.3f})" for w in windows if w["end"] > w["start"]]
    return "+".join(parts) if parts else None


def _median_scale(keyframes: list[dict[str, float]]) -> float:
    scales = sorted(
        max(1.0, min(1.35, float(kf.get("scale", 1.0))))
        for kf in keyframes
    )
    if not scales:
        return 1.0
    mid = len(scales) // 2
    return scales[mid] if len(scales) % 2 == 1 else (scales[mid - 1] + scales[mid]) / 2.0


def _build_solo_crop_filter(
    input_label: str,
    crop_keyframes: list[dict[str, float]],
    output_label: str,
    *,
    hard_cut: bool = False,
) -> str:
    sampled = _downsample_keyframes(crop_keyframes)
    cx_expr = _piecewise_expr([(kf["t"], kf["cx"]) for kf in sampled], 0.5, hard_cut=hard_cut)
    cy_expr = _piecewise_expr([(kf["t"], kf["cy"]) for kf in sampled], 0.45, hard_cut=hard_cut)
    zoom = _median_scale(sampled)
    if zoom > 1.01:
        cw = f"max(2,trunc(min(iw,ih*9/16)/{zoom:.3f}/2)*2)"
        ch = f"max(2,trunc(min(ih,min(iw,ih*9/16)*16/9)/{zoom:.3f}/2)*2)"
    else:
        cw = "min(iw,trunc(ih*9/16/2)*2)"
        ch = "min(ih,trunc(min(iw,ih*9/16)*16/9/2)*2)"
    return (
        f"{input_label}crop='{cw}':'{ch}':"
        f"'max(0,min(iw-ow,iw*{cx_expr}-ow/2))':'max(0,min(ih-oh,ih*{cy_expr}-oh/2))',"
        f"scale=1080:1920:flags=lanczos,setsar=1{output_label}"
    )


def _build_split_panels(split_regions: list[dict]) -> str:
    top = split_regions[0]
    bot = split_regions[1]
    top_cx = float(top.get("cx", 0.26))
    top_cy = float(top.get("cy", 0.45))
    bot_cx = float(bot.get("cx", 0.74))
    bot_cy = float(bot.get("cy", 0.45))
    split_mid = round(max(0.35, min(0.65, (top_cx + bot_cx) / 2.0)), 2)
    top_wr = max(0.24, min(0.48, min(float(top.get("width_ratio", 0.44)), split_mid)))
    bot_wr = max(0.24, min(0.48, min(float(bot.get("width_ratio", 0.44)), round(1.0 - split_mid, 2))))
    top_cw = f"min(trunc(iw*{top_wr:.3f}/2)*2,trunc(ih*1080/958/2)*2)"
    bot_cw = f"min(trunc(iw*{bot_wr:.3f}/2)*2,trunc(ih*1080/958/2)*2)"
    return (
        f"[s_top]crop='{top_cw}':'min(ih,trunc(ow*958/1080/2)*2)':"
        f"'max(0,min(iw*{split_mid:.2f}-ow,iw*{top_cx:.4f}-ow/2))':'max(0,min(ih-oh,ih*{top_cy:.4f}-oh/2))',"
        "scale=1080:958:flags=lanczos,pad=1080:962:0:0:#0B0D12,setsar=1[v_top];"
        f"[s_bot]crop='{bot_cw}':'min(ih,trunc(ow*958/1080/2)*2)':"
        f"'max(iw*{split_mid:.2f},min(iw-ow,iw*{bot_cx:.4f}-ow/2))':'max(0,min(ih-oh,ih*{bot_cy:.4f}-oh/2))',"
        "scale=1080:958:flags=lanczos,setsar=1[v_bot];"
    )


def _build_layout_filter(
    input_label: str,
    layout_mode: str,
    crop_keyframes: list[dict[str, float]],
    split_regions: list[dict] | None,
    punch_moments: list[float],
    output_label: str,
    *,
    split_windows: list[dict[str, float]] | None = None,
) -> str:
    norm = f"{input_label}scale=trunc(iw*sar/2)*2:ih,setsar=1[v_norm];"

    if layout_mode == "podcast_auto_switch":
        split_enable = _windows_enable_expr(split_windows) if (split_windows and split_regions and len(split_regions) >= 2) else None
        if split_enable and split_regions:
            split_panels = _build_split_panels(split_regions)
            return (
                norm
                + "[v_norm]split=3[s_solo][s_top][s_bot];"
                + _build_solo_crop_filter("[s_solo]", crop_keyframes, "[v_solo_raw]", hard_cut=True) + ";"
                + _apply_punch_in("[v_solo_raw]", punch_moments, "[v_solo]", zoom=1.06) + ";"
                + split_panels
                + "[v_top][v_bot]vstack=inputs=2[v_split];"
                + f"[v_solo][v_split]overlay=0:0:enable='{split_enable}'{output_label}"
            )
        base = norm + _build_solo_crop_filter("[v_norm]", crop_keyframes, "[v_track]", hard_cut=True) + ";"
        return base + _apply_punch_in("[v_track]", punch_moments, output_label, zoom=1.06)

    if layout_mode == "podcast_split" and split_regions and len(split_regions) >= 2:
        split_panels = _build_split_panels(split_regions)
        if split_windows is None:
            return norm + "[v_norm]split[s_top][s_bot];" + split_panels + f"[v_top][v_bot]vstack=inputs=2{output_label}"
        split_enable = _windows_enable_expr(split_windows)
        if split_enable:
            return (
                norm
                + "[v_norm]split=3[s_solo][s_top][s_bot];"
                + _build_solo_crop_filter("[s_solo]", crop_keyframes, "[v_solo]") + ";"
                + split_panels
                + "[v_top][v_bot]vstack=inputs=2[v_split];"
                + f"[v_solo][v_split]overlay=0:0:enable='{split_enable}'{output_label}"
            )
        # All split shots were trimmed away -> fall back cleanly to solo_face_track.
        layout_mode = "solo_face_track"

    if layout_mode == "gaming_webcam" and split_regions and len(split_regions) >= 2:
        cam = split_regions[0]
        game = split_regions[1]
        cam_cx = float(cam.get("cx", 0.16))
        cam_cy = float(cam.get("cy", 0.22))
        cam_wr = max(0.18, min(0.45, float(cam.get("width_ratio", 0.30))))
        game_cx = float(game.get("cx", 0.50))
        game_cy = float(game.get("cy", 0.50))
        return (
            norm
            + "[v_norm]split[s_cam][s_game];"
            + f"[s_cam]crop='trunc(iw*{cam_wr:.3f}/2)*2':'min(ih,trunc(iw*{cam_wr:.3f}*730/1080/2)*2)':"
              f"'max(0,min(iw-ow,iw*{cam_cx:.4f}-ow/2))':'max(0,min(ih-oh,ih*{cam_cy:.4f}-oh/2))',"
              f"scale=1080:730:flags=lanczos,pad=1080:734:0:0:#0B0D12,setsar=1[v_cam];"
            + f"[s_game]crop='min(iw,trunc(ih*1080/1186/2)*2)':'min(ih,trunc(min(iw,ih*1080/1186)*1186/1080/2)*2)':"
              f"'max(0,min(iw-ow,iw*{game_cx:.4f}-ow/2))':'max(0,min(ih-oh,ih*{game_cy:.4f}-oh/2))',"
              f"scale=1080:1186:flags=lanczos,setsar=1[v_game];"
            + f"[v_cam][v_game]vstack=inputs=2{output_label}"
        )

    if layout_mode == "solo_face_track":
        base = norm + _build_solo_crop_filter("[v_norm]", crop_keyframes, "[v_track]") + ";"
        return base + _apply_punch_in("[v_track]", punch_moments, output_label, zoom=1.07)

    # Default: blur_fill (16:9 intact centered over soft blurred vertical background)
    base = (
        norm
        + "[v_norm]split[bg_src][fg_src];"
        + "[bg_src]scale=270:480:force_original_aspect_ratio=increase,"
          "crop=270:480,gblur=sigma=8,scale=1080:1920,setsar=1[blurred];"
        + "[fg_src]scale=1080:1920:force_original_aspect_ratio=decrease,setsar=1[fitted];"
        + "[blurred][fitted]overlay=(W-w)/2:(H-h)/2[v_blur];"
    )
    return base + _apply_punch_in("[v_blur]", punch_moments, output_label, zoom=1.06)


def _build_audio_chain(voice_clarity: bool, normalize_lufs: float | None) -> list[str]:
    filters: list[str] = []
    if voice_clarity:
        filters.append("highpass=f=80")
        filters.append("acompressor=threshold=-20dB:ratio=3:attack=10:release=120:makeup=2")
    if normalize_lufs is not None:
        lufs = max(-24.0, min(-8.0, float(normalize_lufs)))
        filters.append(f"loudnorm=I={lufs:.1f}:TP=-1.5:LRA=11")
    return filters


def _has_audio_stream(video_path: Path) -> bool:
    try:
        ffprobe = media_executable("ffprobe")
        out = run_process(
            [ffprobe, "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_type",
             "-of", "csv=p=0", str(video_path)],
            "Probe audio stream gagal",
        )
        return "audio" in out
    except Exception:
        return True


def _default_assets_root(destination: Path) -> Path:
    if len(destination.parents) >= 3 and destination.parents[1].name == "projects":
        return destination.parents[2]
    return Path(__file__).resolve().parents[3] / "data"


def render_plan(
    video_path: str | Path,
    plan: ClipEditPlan,
    output_path: str | Path,
    *,
    source_offset: float = 0.0,
    data_dir: Path | None = None,
    render_engine: str = "ffmpeg",
    on_status: Callable[[str], None] | None = None,
) -> None:
    """Render a full ClipEditPlan with Smart Framing, Jump-Cut, Kinetic Subtitles (FFmpeg ASS or Remotion) & Audio Mastering."""
    ffmpeg = media_executable("ffmpeg")
    source = Path(video_path).resolve()
    destination = Path(output_path).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    assets_root = Path(data_dir).resolve() if data_dir is not None else _default_assets_root(destination)
    has_audio = _has_audio_stream(source)
    use_remotion = render_engine == "remotion"

    keep_segments = [
        {"start": seg.start, "end": seg.end}
        for seg in plan.pacing.keep_segments
        if seg.end > seg.start
    ]
    use_jump_cut = plan.pacing.jump_cut_enabled and len(keep_segments) > 1

    # Convert plan words (clip-relative) back to source coords for uniform remapping when jump-cutting.
    source_words: list[Word] = [
        {
            "start": plan.source_start + w.start,
            "end": plan.source_start + w.end,
            "word": w.word,
            "emphasis": w.emphasis,  # type: ignore[typeddict-item]
        }
        for w in plan.captions.words
    ]
    keyframes = [kf.model_dump() for kf in plan.layout.crop_keyframes]
    punch_moments = list(plan.pacing.punch_in_moments)
    raw_split_windows = (
        [w.model_dump() for w in plan.layout.split_windows]
        if plan.layout.split_windows is not None
        else None
    )

    if use_jump_cut:
        clip_duration = sum(seg["end"] - seg["start"] for seg in keep_segments)
        timeline_words = remap_words_for_segments(source_words, keep_segments)
        timeline_keyframes = remap_keyframes_for_segments(keyframes, plan.source_start, keep_segments)
        timeline_punches = remap_relative_offsets(punch_moments, plan.source_start, keep_segments)
        timeline_split_windows = (
            remap_intervals_for_segments(raw_split_windows, plan.source_start, keep_segments)
            if raw_split_windows is not None
            else None
        )
    else:
        clip_duration = plan.source_end - plan.source_start
        timeline_words = [
            {
                "start": w.start,
                "end": w.end,
                "word": w.word,
                "emphasis": w.emphasis,  # type: ignore[typeddict-item]
            }
            for w in plan.captions.words
        ]
        timeline_keyframes = keyframes
        timeline_punches = punch_moments
        timeline_split_windows = raw_split_windows

    with TemporaryDirectory(dir=destination.parent) as directory:
        scratch = Path(directory)
        temporary_mp4 = scratch / "clip.mp4"
        ass_content = (
            ""
            if use_remotion
            else build_kinetic_ass(
                timeline_words,
                clip_duration=clip_duration,
                preset=plan.captions.preset,
                safe_zone=plan.captions.safe_zone,
                hook_text=plan.hook_overlay.text if plan.hook_overlay.enabled else "",
                hook_duration_sec=plan.hook_overlay.duration_sec if plan.hook_overlay.enabled else 0.0,
                layout_mode=plan.layout.mode,
                split_windows=timeline_split_windows,
                color_theme=plan.captions.color_theme,
                watermark_text=plan.branding.watermark_text if plan.branding else None,
                watermark_position=plan.branding.watermark_position if plan.branding else "top_center",
                source_credit_text=plan.branding.source_credit_text if plan.branding else None,
            )
        )

        filter_parts: list[str] = []
        cmd_input: list[str]
        video_in: str
        audio_in: str | None = "0:a:0?" if has_audio else None

        if use_jump_cut:
            cmd_input = ["-i", str(source)]
            v_concat_inputs = []
            a_concat_inputs = []
            for idx, seg in enumerate(keep_segments):
                rel_s = max(0.0, seg["start"] - source_offset)
                rel_e = max(rel_s + 0.04, seg["end"] - source_offset)
                seg_dur = rel_e - rel_s
                filter_parts.append(f"[0:v:0]trim=start={rel_s:.3f}:end={rel_e:.3f},setpts=PTS-STARTPTS[vseg{idx}]")
                v_concat_inputs.append(f"[vseg{idx}]")
                if has_audio:
                    fade = min(0.015, seg_dur / 4.0)
                    af = f"[0:a:0]atrim=start={rel_s:.3f}:end={rel_e:.3f},asetpts=PTS-STARTPTS"
                    if idx > 0 and fade > 0.002:
                        af += f",afade=t=in:st=0:d={fade:.3f}"
                    if idx + 1 < len(keep_segments) and fade > 0.002:
                        af += f",afade=t=out:st={max(0.0, seg_dur - fade):.3f}:d={fade:.3f}"
                    af += f"[aseg{idx}]"
                    filter_parts.append(af)
                    a_concat_inputs.append(f"[aseg{idx}]")
            filter_parts.append(f"{''.join(v_concat_inputs)}concat=n={len(keep_segments)}:v=1:a=0[v_base]")
            video_in = "[v_base]"
            if has_audio:
                filter_parts.append(f"{''.join(a_concat_inputs)}concat=n={len(keep_segments)}:v=0:a=1[a_base]")
                audio_in = "[a_base]"
        else:
            cmd_input = [
                "-ss", f"{max(0.0, plan.source_start - source_offset):.3f}",
                "-t", f"{clip_duration:.3f}",
                "-i", str(source),
            ]
            video_in = "[0:v:0]"

        layout_filter = _build_layout_filter(
            video_in,
            plan.layout.mode,
            timeline_keyframes,
            plan.layout.split_regions,
            timeline_punches,
            "[v_framed]",
            split_windows=timeline_split_windows,
        )
        filter_parts.append(layout_filter)

        if ass_content:
            (scratch / "subtitles.ass").write_text(ass_content, encoding="utf-8")
            filter_parts.append("[v_framed]ass=subtitles.ass[v_out]")
            video_out = "[v_out]"
        else:
            video_out = "[v_framed]"

        extra_inputs: list[str] = []
        next_input_idx = 1
        bgm_path = (
            resolve_bgm_path(assets_root, plan.audio.bgm_track)
            if (plan.audio.bgm_track and plan.audio.bgm_volume > 0.001)
            else None
        )
        bgm_input_idx: int | None = None
        if bgm_path is not None:
            extra_inputs.extend(["-stream_loop", "-1", "-i", str(bgm_path)])
            bgm_input_idx = next_input_idx
            next_input_idx += 1

        sfx_inputs: list[tuple[int, int, float]] = []
        timeline_sfx_cues: list[dict] = []
        if plan.audio.sfx_enabled and plan.audio.sfx_volume > 0.001:
            raw_cues = list(plan.audio.sfx_cues)
            if not raw_cues and plan.hook_overlay.enabled and plan.hook_overlay.text.strip():
                raw_cues = [SfxCue(t=0.05, name="whoosh", volume=0.35)]
            for cue in raw_cues[:6]:
                if use_jump_cut:
                    mapped = remap_relative_offsets([cue.t], plan.source_start, keep_segments)
                    if not mapped:
                        continue
                    cue_t = mapped[0]
                else:
                    cue_t = cue.t
                if cue_t >= clip_duration:
                    continue
                timeline_sfx_cues.append({"t": round(cue_t, 3), "name": cue.name, "volume": cue.volume})
                sfx_file = resolve_sfx_path(assets_root, cue.name)
                if sfx_file is None:
                    continue
                extra_inputs.extend(["-i", str(sfx_file)])
                delay_ms = max(0, int(round(cue_t * 1000)))
                eff_vol = max(0.0, min(1.0, float(cue.volume) * float(plan.audio.sfx_volume) * 2.5))
                sfx_inputs.append((next_input_idx, delay_ms, eff_vol))
                next_input_idx += 1

        needs_mix = bgm_input_idx is not None or bool(sfx_inputs)
        audio_map: list[str] = []
        if has_audio and needs_mix:
            fmt = "aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo"
            voice_filters: list[str] = []
            if plan.audio.voice_clarity:
                voice_filters.append("highpass=f=80")
                voice_filters.append("acompressor=threshold=-20dB:ratio=3:attack=10:release=120:makeup=2")
            if abs(plan.audio.voice_volume - 1.0) > 0.01:
                voice_filters.append(f"volume={plan.audio.voice_volume:.3f}")
            voice_filters.append(fmt)
            a_src = audio_in if audio_in and audio_in.startswith("[") else "[0:a:0]"
            filter_parts.append(f"{a_src}{','.join(voice_filters)}[a_voice]")

            mix_labels: list[str] = []
            if bgm_input_idx is not None and plan.audio.bgm_ducking:
                filter_parts.append("[a_voice]asplit=2[a_voice_mix][a_voice_sc]")
                mix_labels.append("[a_voice_mix]")
            else:
                mix_labels.append("[a_voice]")

            if bgm_input_idx is not None:
                fade_in_d = min(0.6, clip_duration * 0.25)
                fade_out_d = min(1.0, clip_duration * 0.3)
                fade_out_st = max(0.0, clip_duration - fade_out_d)
                bgm_chain = (
                    f"[{bgm_input_idx}:a:0]atrim=0:{clip_duration:.3f},asetpts=PTS-STARTPTS,"
                    f"afade=t=in:st=0:d={fade_in_d:.3f},"
                    f"afade=t=out:st={fade_out_st:.3f}:d={fade_out_d:.3f},"
                    f"volume={plan.audio.bgm_volume:.3f},{fmt},apad"
                )
                if plan.audio.bgm_ducking:
                    filter_parts.append(f"{bgm_chain}[a_bgm_raw]")
                    filter_parts.append(
                        "[a_bgm_raw][a_voice_sc]sidechaincompress="
                        "threshold=0.02:ratio=6:attack=35:release=350:makeup=1[a_bgm]"
                    )
                else:
                    filter_parts.append(f"{bgm_chain}[a_bgm]")
                mix_labels.append("[a_bgm]")

            for idx_i, (inp_idx, delay_ms, eff_vol) in enumerate(sfx_inputs):
                filter_parts.append(
                    f"[{inp_idx}:a:0]{fmt},volume={eff_vol:.3f},adelay={delay_ms}|{delay_ms},apad[a_sfx_{idx_i}]"
                )
                mix_labels.append(f"[a_sfx_{idx_i}]")

            n_inputs = len(mix_labels)
            # Keep every auxiliary track padded with `apad` so `amix` maintains a constant 1/N gain
            # across the entire clip on both FFmpeg 4.x and 6.x+, then restore exact unity gain.
            master_tail: list[str] = [
                f"amix=inputs={n_inputs}:duration=first:dropout_transition=0",
                f"volume={n_inputs:.2f}",
            ]
            if plan.audio.normalize_lufs is not None:
                lufs = max(-24.0, min(-8.0, float(plan.audio.normalize_lufs)))
                master_tail.append(f"loudnorm=I={lufs:.1f}:TP=-1.5:LRA=11")
            master_tail.append("alimiter=limit=0.95")
            filter_parts.append(f"{''.join(mix_labels)}{','.join(master_tail)}[a_out]")
            audio_map = ["-map", "[a_out]", "-c:a", "aac", "-b:a", "192k"]
        elif has_audio:
            audio_chain = _build_audio_chain(plan.audio.voice_clarity, plan.audio.normalize_lufs)
            if abs(plan.audio.voice_volume - 1.0) > 0.01:
                audio_chain.insert(0, f"volume={plan.audio.voice_volume:.3f}")
            if audio_chain:
                a_src = audio_in if audio_in and audio_in.startswith("[") else "[0:a:0]"
                filter_parts.append(f"{a_src}{','.join(audio_chain)}[a_out]")
                audio_map = ["-map", "[a_out]", "-c:a", "aac", "-b:a", "192k"]
            elif audio_in and audio_in.startswith("["):
                audio_map = ["-map", audio_in, "-c:a", "aac", "-b:a", "192k"]
            else:
                audio_map = ["-map", "0:a:0?", "-c:a", "aac", "-b:a", "192k"]

        base_target = (scratch / "base_framed.mp4") if use_remotion else temporary_mp4
        remotion_cfr_args = ["-r", "30"] if use_remotion else []
        command = [
            ffmpeg, "-v", "error", "-abort_on", "empty_output",
            *cmd_input,
            *extra_inputs,
            "-filter_complex_threads", "2",
            "-filter_complex", ";".join(filter_parts),
            "-map", video_out,
            *audio_map,
            *_encoder_args(ffmpeg, intermediate=use_remotion),
            *remotion_cfr_args,
            "-pix_fmt", "yuv420p",
            "-t", f"{clip_duration:.3f}",
            "-movflags", "+faststart",
            str(base_target),
        ]
        run_process(command, "Klip tidak dapat dirender dengan FFmpeg", cwd=scratch)

        if use_remotion:
            # Lazy import ensures zero extra module/memory overhead in default FFmpeg mode.
            from .remotion import render_with_remotion

            remotion_video = scratch / "remotion_video.mp4"
            rem_kwargs: dict = {
                "timeline_duration": clip_duration,
                "timeline_words": timeline_words,
                "timeline_punches": timeline_punches,
                "timeline_split_windows": timeline_split_windows,
                "timeline_sfx_cues": timeline_sfx_cues,
            }
            if on_status is not None:
                rem_params = inspect.signature(render_with_remotion).parameters
                if "on_progress" in rem_params or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in rem_params.values()
                ):
                    rem_kwargs["on_progress"] = on_status
            render_with_remotion(
                base_target,
                plan,
                remotion_video,
                **rem_kwargs,
            )
            if has_audio:
                run_process(
                    [
                        ffmpeg, "-v", "error", "-abort_on", "empty_output",
                        "-i", str(remotion_video),
                        "-i", str(base_target),
                        "-map", "0:v:0",
                        "-map", "1:a:0",
                        "-c:v", "copy",
                        "-c:a", "copy",
                        "-t", f"{clip_duration:.3f}",
                        "-shortest",
                        "-movflags", "+faststart",
                        str(temporary_mp4),
                    ],
                    "Gagal menggabungkan audio master dengan video Remotion",
                    cwd=scratch,
                )
            else:
                remotion_video.replace(temporary_mp4)

        temporary_mp4.replace(destination)


def render_clip(
    video_path: str | Path, words: list[Word], moment: Moment, output_path: str | Path, *, source_offset: float = 0,
) -> None:
    ffmpeg = media_executable("ffmpeg")
    source = Path(video_path).resolve()
    destination = Path(output_path).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    start, end = moment["start"], moment["end"]

    with TemporaryDirectory(dir=destination.parent) as directory:
        scratch = Path(directory)
        temporary_mp4 = scratch / "clip.mp4"
        subtitles = _make_subtitles(words, start, end)
        filters = _BLUR_FILL
        if subtitles:
            (scratch / "subtitles.ass").write_text(_ASS_HEADER + subtitles, encoding="utf-8")
            filters += ",ass=subtitles.ass"
        run_process(
            [ffmpeg, "-v", "error", "-abort_on", "empty_output", "-ss", str(start - source_offset), "-i", str(source),
             "-t", str(end - start), "-filter_complex_threads", "2", "-filter_complex", filters + "[video]",
             "-map", "[video]", "-map", "0:a:0?", "-c:v", "libx264", "-preset", "fast", "-threads", "4",
             "-pix_fmt", "yuv420p", "-c:a", "aac", "-movflags", "+faststart", str(temporary_mp4)],
            "Klip tidak dapat dirender dengan FFmpeg",
            cwd=scratch,
        )
        temporary_mp4.replace(destination)
