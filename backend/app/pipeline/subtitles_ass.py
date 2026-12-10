import math
from dataclasses import dataclass

from .types import SubtitlePreset, VideoColorTheme, Word


@dataclass(frozen=True)
class ThemePalette:
    primary_color: str       # ASS &HAABBGGRR
    active_color: str        # ASS &HAABBGGRR
    highlight_color: str     # ASS &HAABBGGRR
    alert_color: str         # ASS &HAABBGGRR
    outline_color: str
    back_color: str
    hook_color: str
    outline_boost: float = 0.0


THEME_PALETTES: dict[VideoColorTheme, ThemePalette] = {
    "warm_studio": ThemePalette(
        primary_color="&H00F7FDFF",      # crisp warm ivory (#FFFDF7)
        active_color="&H0066D1FF",       # warm champagne gold (#FFD166)
        highlight_color="&H00D0F3A7",    # soft sage mint (#A7F3D0)
        alert_color="&H00758AFF",        # warm terracotta coral (#FF8A75)
        outline_color="&H000D1116",      # deep espresso charcoal (#16110D)
        back_color="&H88000000",         # soft drop shadow
        hook_color="&H00D4EEFF",         # soft warm cream-gold (#FFEED4)
    ),
    "cool_studio": ThemePalette(
        primary_color="&H00FCFAF8",      # crisp cool white (#F8FAFC)
        active_color="&H00FCD37D",       # soft sky cyan (#7DD3FC)
        highlight_color="&H00B7E76E",    # soft cool mint (#6EE7B7)
        alert_color="&H0047E0FD",        # balanced warm gold (#FDE047)
        outline_color="&H0020110B",      # deep midnight navy (#0B1120)
        back_color="&H88000000",
        hook_color="&H00FEF3E0",         # crisp ice-white (#E0F3FE)
    ),
    "bright_daylight": ThemePalette(
        primary_color="&H00FFFFFF",      # pure white
        active_color="&H0015CCFA",       # rich amber-gold (#FACC15)
        highlight_color="&H0080DE4A",    # legible emerald (#4ADE80)
        alert_color="&H008571FB",        # legible rose-coral (#FB7185)
        outline_color="&H002A170F",      # deep slate (#0F172A)
        back_color="&H99000000",
        hook_color="&H00FFFFFF",
        outline_boost=1.0,
    ),
    "neutral_dark": ThemePalette(
        primary_color="&H00FCFAF8",      # crisp white (#F8FAFC)
        active_color="&H008AE6FD",       # refined soft gold (#FDE68A)
        highlight_color="&H00ACEF86",    # soft emerald (#86EFAC)
        alert_color="&H00AFA4FD",        # soft rose (#FDA4AF)
        outline_color="&H00140F0D",      # deep obsidian (#0D0F14)
        back_color="&H80000000",
        hook_color="&H00FCFAF8",
    ),
}


@dataclass(frozen=True)
class PresetStyle:
    font_name: str
    font_size: int
    primary_color: str       # ASS &HAABBGGRR
    active_color: str        # ASS &HAABBGGRR
    highlight_color: str     # ASS &HAABBGGRR
    alert_color: str         # ASS &HAABBGGRR
    outline_color: str
    back_color: str
    bold: int                # -1 = bold, 0 = normal
    spacing: float
    border_style: int        # 1 = outline+shadow (no box background)
    outline: float
    shadow: float
    uppercase: bool
    pop_scale: int           # e.g., 106 for subtle pop-in, 100 for calm


PRESET_STYLES: dict[SubtitlePreset, PresetStyle] = {
    "bold_viral": PresetStyle(
        font_name="Segoe UI",
        font_size=74,
        primary_color="&H00FCFAF8",
        active_color="&H008AE6FD",
        highlight_color="&H00ACEF86",
        alert_color="&H00AFA4FD",
        outline_color="&H00140F0D",
        back_color="&H80000000",
        bold=-1,
        spacing=0.4,
        border_style=1,
        outline=5.2,
        shadow=2.8,
        uppercase=True,
        pop_scale=106,
    ),
    "clean_editorial": PresetStyle(
        font_name="Segoe UI",
        font_size=64,
        primary_color="&H00FCFAF8",
        active_color="&H008AE6FD",
        highlight_color="&H00ACEF86",
        alert_color="&H00AFA4FD",
        outline_color="&H00140F0D",
        back_color="&H80000000",
        bold=-1,
        spacing=0.2,
        border_style=1,
        outline=4.2,
        shadow=2.2,
        uppercase=False,
        pop_scale=103,
    ),
    "minimal_cinematic": PresetStyle(
        font_name="Segoe UI",
        font_size=58,
        primary_color="&H00F1F5F9",
        active_color="&H00FFFFFF",
        highlight_color="&H008AE6FD",
        alert_color="&H00AFA4FD",
        outline_color="&H00140F0D",
        back_color="&H75000000",
        bold=0,
        spacing=1.2,
        border_style=1,
        outline=3.2,
        shadow=2.0,
        uppercase=False,
        pop_scale=100,
    ),
}


def resolve_preset_style(preset: SubtitlePreset, color_theme: VideoColorTheme = "neutral_dark") -> tuple[PresetStyle, str]:
    """Combine a subtitle preset with the video's detected color theme (always box-free)."""
    base = PRESET_STYLES.get(preset, PRESET_STYLES["clean_editorial"])
    palette = THEME_PALETTES.get(color_theme, THEME_PALETTES["neutral_dark"])
    active = "&H00FFFFFF" if preset == "minimal_cinematic" else palette.active_color
    themed = PresetStyle(
        font_name=base.font_name,
        font_size=base.font_size,
        primary_color=palette.primary_color,
        active_color=active,
        highlight_color=palette.highlight_color,
        alert_color=palette.alert_color,
        outline_color=palette.outline_color,
        back_color=palette.back_color,
        bold=base.bold,
        spacing=base.spacing,
        border_style=1,
        outline=round(base.outline + palette.outline_boost, 1),
        shadow=base.shadow,
        uppercase=base.uppercase,
        pop_scale=base.pop_scale,
    )
    return themed, palette.hook_color

SAFE_ZONE_MARGIN_V: dict[str, int] = {
    "tiktok_reels": 360,
    "youtube_shorts": 320,
}


def _centiseconds(seconds: float) -> int:
    return max(0, math.floor((seconds + 1e-9) * 100))


def _ass_time(centiseconds: int) -> str:
    seconds, fraction = divmod(centiseconds, 100)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}.{fraction:02}"


def _escape_ass(text: str) -> str:
    clean = " ".join(text.split())
    return clean.replace("\\", "\\\u2060").replace("{", r"\{").replace("}", r"\}")


def group_caption_words(
    words: list[Word],
    *,
    max_words: int = 3,
    max_chars: int = 24,
    pause_break_sec: float = 0.35,
) -> list[list[Word]]:
    """Group word-level timestamps into short, punchy 2-4 word short-form phrases."""
    groups: list[list[Word]] = []
    current: list[Word] = []
    char_count = 0

    for word in sorted(words, key=lambda item: (item["start"], item["end"])):
        text = " ".join(word["word"].split())
        if not text or word["end"] <= word["start"]:
            continue
        item: Word = {
            "start": word["start"],
            "end": word["end"],
            "word": text,
            "emphasis": word.get("emphasis", "none"),
        }

        if current:
            gap = item["start"] - current[-1]["end"]
            prev_ends_sentence = current[-1]["word"][-1] in ".!?,"
            would_exceed = len(current) >= max_words or (char_count + 1 + len(text) > max_chars)
            if gap > pause_break_sec or prev_ends_sentence or would_exceed:
                groups.append(current)
                current = []
                char_count = 0

        current.append(item)
        char_count += len(text) + (1 if len(current) > 1 else 0)

    if current:
        groups.append(current)
    return groups


def _format_hook_banner(text: str, *, uppercase: bool, max_lines: int = 3) -> tuple[str, int]:
    """Wrap hook banner text into balanced lines with adaptive font size so it never clips off-screen."""
    clean = " ".join(text.split())
    if not clean:
        return "", 50
    if uppercase:
        clean = clean.upper()

    if len(clean) <= 20:
        font_size, max_chars = 50, 20
    elif len(clean) <= 44:
        font_size, max_chars = 44, 22
    else:
        font_size, max_chars = 38, 26

    # Split abnormally long single tokens so no unspaced word can overflow the margins.
    tokens: list[str] = []
    for word in clean.split(" "):
        while len(word) > max_chars:
            tokens.append(word[:max_chars])
            word = word[max_chars:]
        if word:
            tokens.append(word)

    num_lines = min(max_lines, max(1, math.ceil(len(clean) / max_chars)))
    target = min(max_chars, math.ceil(len(clean) / num_lines) + 2)

    lines: list[str] = []
    current = ""
    truncated = False
    for index, token in enumerate(tokens):
        candidate = token if not current else f"{current} {token}"
        limit = max_chars if len(lines) == max_lines - 1 else target
        if not current or len(candidate) <= limit:
            current = candidate
            continue
        if len(lines) + 1 >= max_lines:
            truncated = True
            break
        lines.append(current)
        current = token
    if current:
        if truncated and len(current) >= max_chars:
            current = current[: max_chars - 1].rstrip() + "…"
        elif truncated:
            current = current.rstrip(" ,.;:") + "…"
        lines.append(current)

    escaped = "\\N".join(_escape_ass(line) for line in lines if line)
    return escaped, font_size


def _style_header(
    style: PresetStyle,
    hook_color: str,
    safe_zone: str,
    *,
    hook_margin_v: int = 190,
    watermark_position: str = "top_center",
    is_split_layout: bool = False,
) -> str:
    margin_v = SAFE_ZONE_MARGIN_V.get(safe_zone, 360)
    common = (
        f"{style.font_name},{style.font_size},{style.primary_color},{style.primary_color},"
        f"{style.outline_color},{style.back_color},{style.bold},0,0,0,100,100,{style.spacing},0,"
        f"{style.border_style},{style.outline},{style.shadow}"
    )
    hook_outline = round(max(4.0, style.outline - 0.5), 1)
    if watermark_position == "anti_theft":
        wm_margin_v = 760 if is_split_layout else 520
        watermark_style = (
            f"Style: BrandWatermark,{style.font_name},34,&HBAFFFFFF,&HBAFFFFFF,&HC0140F0D,&HC0000000,"
            f"-1,0,0,0,100,100,1.0,0,1,1.0,1.5,2,96,96,{wm_margin_v},1\n"
        )
    else:
        watermark_style = (
            f"Style: BrandWatermark,{style.font_name},32,&H99FFFFFF,&H99FFFFFF,&HAA140F0D,&HB0000000,"
            f"-1,0,0,0,100,100,0.8,0,1,1.2,1.8,8,96,96,242,1\n"
        )
    credit_style = (
        f"Style: SourceCredit,{style.font_name},24,&H66FFFFFF,&H66FFFFFF,&H88140F0D,&HA0000000,"
        f"0,0,0,0,100,100,0.4,0,1,1.4,1.2,7,64,220,190,1\n"
    )
    return (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        "PlayResX: 1080\n"
        "PlayResY: 1920\n"
        "WrapStyle: 0\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        f"Style: Default,{common},2,90,150,{margin_v},1\n"
        f"Style: SplitCenter,{common},5,96,96,0,1\n"
        f"Style: HookBanner,{style.font_name},50,{hook_color},{hook_color},{style.outline_color},{style.back_color},"
        f"-1,0,0,0,100,100,0.4,0,1,{hook_outline},2.5,8,96,96,{hook_margin_v},1\n"
        f"{watermark_style}"
        f"{credit_style}\n"
        "[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )


def _is_in_split_shot(
    t_sec: float,
    layout_mode: str,
    split_windows: list[dict[str, float]] | None,
) -> bool:
    if layout_mode == "podcast_split":
        if split_windows is None:
            return True
        return any(w["start"] <= t_sec <= w["end"] for w in split_windows)
    if layout_mode == "podcast_auto_switch" and split_windows:
        return any(w["start"] <= t_sec <= w["end"] for w in split_windows)
    return False


def build_kinetic_ass(
    words: list[Word],
    *,
    clip_duration: float,
    preset: SubtitlePreset = "bold_viral",
    safe_zone: str = "tiktok_reels",
    hook_text: str = "",
    hook_duration_sec: float = 0.0,
    layout_mode: str = "solo_face_track",
    split_windows: list[dict[str, float]] | None = None,
    color_theme: VideoColorTheme = "neutral_dark",
    watermark_text: str | None = None,
    watermark_position: str = "top_center",
    source_credit_text: str | None = None,
) -> str:
    """Generate a complete professional .ass subtitle file with active-word highlighting, hook banner & branding."""
    style, hook_color = resolve_preset_style(preset, color_theme)
    is_split_layout = layout_mode == "podcast_split" and (split_windows is None or len(split_windows) > 0)
    hook_margin_v = 135 if _is_in_split_shot(0.5, layout_mode, split_windows) else 190
    header = _style_header(
        style,
        hook_color,
        safe_zone,
        hook_margin_v=hook_margin_v,
        watermark_position=watermark_position,
        is_split_layout=is_split_layout,
    )
    lines: list[str] = []
    clip_end_cs = _centiseconds(max(0.0, clip_duration))
    hook_end_cs = 0

    if hook_text.strip() and hook_duration_sec > 0.2:
        hook_end = _centiseconds(min(clip_duration, hook_duration_sec))
        banner, hook_font_size = _format_hook_banner(hook_text, uppercase=style.uppercase)
        if hook_end > 0 and banner:
            hook_end_cs = hook_end
            lines.append(
                f"Dialogue: 1,0:00:00.00,{_ass_time(hook_end)},HookBanner,,0,0,0,,"
                f"{{\\fs{hook_font_size}\\fad(180,260)}}{banner}\n"
            )

    clean_credit = _escape_ass(source_credit_text or "")
    if clean_credit and clip_end_cs > 0:
        lines.append(
            f"Dialogue: 0,0:00:00.00,{_ass_time(clip_end_cs)},SourceCredit,,0,0,0,,"
            f"{{\\fad(200,0)}}{clean_credit}\n"
        )

    clean_watermark = _escape_ass(watermark_text or "")
    if clean_watermark and clip_end_cs > 0:
        # Avoid overlapping HookBanner in top-center mode by fading the brand watermark in right after the hook.
        wm_start_cs = (hook_end_cs + 10) if (watermark_position == "top_center" and hook_end_cs > 0) else 0
        if wm_start_cs < clip_end_cs:
            fade_in_ms = 300 if wm_start_cs > 0 else 200
            lines.append(
                f"Dialogue: 0,{_ass_time(wm_start_cs)},{_ass_time(clip_end_cs)},BrandWatermark,,0,0,0,,"
                f"{{\\fad({fade_in_ms},0)}}{clean_watermark}\n"
            )

    clamped_words: list[Word] = []
    for word in sorted(words, key=lambda item: (item["start"], item["end"])):
        ws = max(0.0, word["start"])
        we = min(clip_duration, word["end"])
        if we > ws and word["word"].strip():
            clamped_words.append({
                "start": ws,
                "end": we,
                "word": word["word"].strip(),
                "emphasis": word.get("emphasis", "none"),
            })

    groups = group_caption_words(clamped_words)
    events: list[tuple[int, int, str, str]] = []

    for group in groups:
        group_mid = (group[0]["start"] + group[-1]["end"]) / 2.0
        event_style = "SplitCenter" if _is_in_split_shot(group_mid, layout_mode, split_windows) else "Default"
        for active_idx, active_word in enumerate(group):
            ev_start = _centiseconds(active_word["start"])
            # Hold the active highlight until the next word in the group starts (or its own end).
            raw_end = active_word["end"]
            if active_idx + 1 < len(group):
                next_start = group[active_idx + 1]["start"]
                if next_start > active_word["start"]:
                    raw_end = max(raw_end, min(next_start, active_word["end"] + 0.15))
            ev_end = _centiseconds(min(clip_duration, raw_end))
            if ev_start >= ev_end:
                continue

            rendered_tokens: list[str] = []
            for idx, token in enumerate(group):
                raw_text = token["word"].upper() if style.uppercase else token["word"]
                escaped = _escape_ass(raw_text)
                emphasis = token.get("emphasis", "none")

                if idx == active_idx:
                    color = (
                        style.alert_color if emphasis == "alert"
                        else style.highlight_color if emphasis == "highlight"
                        else style.active_color
                    )
                    if style.pop_scale > 100:
                        tag = (
                            f"{{\\c{color}\\t(0,70,\\fscx{style.pop_scale}\\fscy{style.pop_scale})"
                            f"\\t(70,150,\\fscx100\\fscy100)}}"
                        )
                    else:
                        tag = f"{{\\c{color}}}"
                    rendered_tokens.append(f"{tag}{escaped}{{\\r}}")
                elif emphasis == "alert":
                    rendered_tokens.append(f"{{\\c{style.alert_color}}}{escaped}{{\\r}}")
                elif emphasis == "highlight":
                    rendered_tokens.append(f"{{\\c{style.highlight_color}}}{escaped}{{\\r}}")
                else:
                    rendered_tokens.append(escaped)

            events.append((ev_start, ev_end, event_style, " ".join(rendered_tokens)))

    # Strict non-overlapping clamp so libass never double-stacks consecutive phrases.
    for index, (ev_start, ev_end, event_style, payload) in enumerate(events):
        if index + 1 < len(events):
            next_start = events[index + 1][0]
            if next_start < ev_end:
                ev_end = next_start
        if ev_start >= ev_end:
            continue
        lines.append(f"Dialogue: 0,{_ass_time(ev_start)},{_ass_time(ev_end)},{event_style},,0,0,0,,{payload}\n")

    if not lines:
        return ""
    return header + "".join(lines)
