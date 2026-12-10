from array import array
import math
from pathlib import Path
import sys
import wave

from .types import Word


def compute_audible_intervals(
    wav_path: Path,
    *,
    offset_sec: float = 0.0,
    window_sec: float = 0.05,
    min_audible_ratio: float = 0.14,
) -> list[dict[str, float]]:
    """Detect audible intervals (speech, laughter, reactions, applause) from 16-bit PCM WAV."""
    try:
        with wave.open(str(wav_path), "rb") as wf:
            channels = wf.getnchannels()
            sample_width = wf.getsampwidth()
            sample_rate = wf.getframerate()
            total_frames = wf.getnframes()
            if sample_width != 2 or sample_rate <= 0 or total_frames <= 0:
                return []
            raw = wf.readframes(total_frames)
    except (OSError, wave.Error):
        return []

    samples = array("h")
    samples.frombytes(raw)
    if sys.byteorder == "big":
        samples.byteswap()

    frames_per_window = max(1, int(round(sample_rate * window_sec)))
    step = frames_per_window * channels
    if step <= 0 or len(samples) < step:
        return []

    rms_values: list[float] = []
    for idx in range(0, len(samples), step):
        chunk = samples[idx : idx + step]
        if not chunk:
            continue
        mean_sq = sum(s * s for s in chunk) / len(chunk)
        rms_values.append(math.sqrt(mean_sq))

    if not rms_values:
        return []

    sorted_rms = sorted(rms_values)
    noise_floor = sorted_rms[max(0, int(len(sorted_rms) * 0.10))]
    speech_level = sorted_rms[min(len(sorted_rms) - 1, int(len(sorted_rms) * 0.85))]
    if speech_level < 120.0:
        return []

    threshold = max(180.0, noise_floor * 2.6, speech_level * min_audible_ratio)

    intervals: list[list[float]] = []
    for idx, rms in enumerate(rms_values):
        if rms < threshold:
            continue
        start = offset_sec + idx * window_sec
        end = start + window_sec
        if intervals and start <= intervals[-1][1] + 0.15:
            intervals[-1][1] = end
        else:
            intervals.append([start, end])

    return [{"start": round(s, 3), "end": round(e, 3)} for s, e in intervals if e > s]


def _gap_has_audible_activity(
    gap_start: float,
    gap_end: float,
    audible_intervals: list[dict[str, float]] | None,
) -> bool:
    """Return True if a gap between spoken words contains real sound (e.g. laughter or reactions)."""
    if not audible_intervals or gap_end <= gap_start:
        return False
    gap_len = gap_end - gap_start
    audible_sec = 0.0
    for interval in audible_intervals:
        ov = min(gap_end, interval["end"]) - max(gap_start, interval["start"])
        if ov > 0:
            audible_sec += ov
    return audible_sec >= 0.20 or (gap_len > 0 and (audible_sec / gap_len) >= 0.22)


def extend_end_past_laughter(
    end_sec: float,
    *,
    audible_intervals: list[dict[str, float]] | None,
    fetch_end: float,
    words: list[Word] | None = None,
    max_tail_sec: float = 3.5,
) -> float:
    """If non-speech laughter/reaction continues immediately after end_sec, let it finish without leaking into new speech."""
    if not audible_intervals or end_sec >= fetch_end:
        return end_sec

    limit = min(fetch_end, end_sec + max_tail_sec)
    if words:
        next_word_start = min(
            (w["start"] for w in words if w["end"] > w["start"] and w["word"].strip() and w["start"] >= end_sec - 0.05),
            default=None,
        )
        if next_word_start is not None:
            # Never spill into the next spoken sentence; only keep non-speech laughter before it.
            limit = min(limit, max(end_sec, next_word_start - 0.10))

    if limit <= end_sec + 0.05:
        return round(end_sec, 3)

    extended = end_sec
    for interval in sorted(audible_intervals, key=lambda item: item["start"]):
        if interval["end"] <= extended:
            continue
        # Only bridge sound that is already active or starts within 0.45s of current end.
        if interval["start"] <= extended + 0.45:
            extended = min(limit, max(extended, interval["end"] + 0.20))
            if extended >= limit:
                break
        else:
            break
    return round(min(limit, extended), 3)


def compute_keep_segments(
    words: list[Word],
    source_start: float,
    source_end: float,
    *,
    min_silence_sec: float = 0.55,
    pad_sec: float = 0.10,
    max_segments: int = 16,
    audible_intervals: list[dict[str, float]] | None = None,
) -> list[dict[str, float]]:
    """Compute non-silent keep segments in source coordinates, preserving laughter and reactions."""
    if not words or source_end <= source_start:
        return [{"start": round(source_start, 3), "end": round(source_end, 3)}]

    clipped: list[tuple[float, float]] = []
    for word in sorted(words, key=lambda item: (item["start"], item["end"])):
        ws = max(source_start, word["start"] - pad_sec)
        we = min(source_end, word["end"] + pad_sec)
        if we > ws:
            clipped.append((ws, we))

    if not clipped:
        return [{"start": round(source_start, 3), "end": round(source_end, 3)}]

    merged: list[list[float]] = [[clipped[0][0], clipped[0][1]]]
    for ws, we in clipped[1:]:
        prev = merged[-1]
        if ws - prev[1] <= min_silence_sec or _gap_has_audible_activity(prev[1], ws, audible_intervals):
            prev[1] = max(prev[1], we)
        else:
            merged.append([ws, we])

    # Keep leading/trailing audio if close to bounds OR if audible reaction/laughter is present there.
    if merged[0][0] - source_start <= min_silence_sec or _gap_has_audible_activity(source_start, merged[0][0], audible_intervals):
        merged[0][0] = source_start
    if source_end - merged[-1][1] <= min_silence_sec or _gap_has_audible_activity(merged[-1][1], source_end, audible_intervals):
        merged[-1][1] = source_end

    # Cap total segment count by merging the shortest gaps first so FFmpeg stays fast.
    while len(merged) > max_segments:
        shortest_gap_idx = min(
            range(len(merged) - 1),
            key=lambda i: merged[i + 1][0] - merged[i][1],
        )
        merged[shortest_gap_idx][1] = merged[shortest_gap_idx + 1][1]
        merged.pop(shortest_gap_idx + 1)

    total_kept = sum(seg[1] - seg[0] for seg in merged)
    if total_kept < 1.0:
        return [{"start": round(source_start, 3), "end": round(source_end, 3)}]

    return [{"start": round(seg[0], 3), "end": round(seg[1], 3)} for seg in merged]


def remap_source_time(source_time: float, keep_segments: list[dict[str, float]]) -> float | None:
    """Map a source timestamp into the post-jump-cut compressed clip timeline (0-based)."""
    cursor = 0.0
    for seg in keep_segments:
        s, e = seg["start"], seg["end"]
        if source_time < s:
            return None
        if source_time <= e:
            return cursor + (source_time - s)
        cursor += e - s
    return None


def remap_words_for_segments(
    words: list[Word],
    keep_segments: list[dict[str, float]],
) -> list[Word]:
    """Remap source-coordinated words into 0-based post-jump-cut timeline."""
    remapped: list[Word] = []
    cursor = 0.0
    for seg in keep_segments:
        seg_start, seg_end = seg["start"], seg["end"]
        for word in words:
            ws = max(word["start"], seg_start)
            we = min(word["end"], seg_end)
            if we - ws < 0.02:
                continue
            item: Word = {
                "start": round(cursor + (ws - seg_start), 4),
                "end": round(cursor + (we - seg_start), 4),
                "word": word["word"],
            }
            if "emphasis" in word:
                item["emphasis"] = word["emphasis"]
            remapped.append(item)
        cursor += seg_end - seg_start
    return remapped


def remap_relative_offsets(
    offsets: list[float],
    source_start: float,
    keep_segments: list[dict[str, float]],
) -> list[float]:
    """Remap relative clip offsets (seconds from source_start) across jump-cut segments."""
    mapped: list[float] = []
    for offset in offsets:
        new_t = remap_source_time(source_start + offset, keep_segments)
        if new_t is not None and new_t >= 0.3:
            mapped.append(round(new_t, 3))
    return sorted(set(mapped))


def remap_keyframes_for_segments(
    keyframes: list[dict[str, float]],
    source_start: float,
    keep_segments: list[dict[str, float]],
) -> list[dict[str, float]]:
    """Remap clip-relative crop keyframes across jump-cut segments."""
    if not keyframes:
        return []
    mapped: list[dict[str, float]] = []
    for kf in keyframes:
        new_t = remap_source_time(source_start + kf["t"], keep_segments)
        if new_t is not None:
            mapped.append({**kf, "t": round(new_t, 3)})
    if not mapped:
        mapped.append({**keyframes[0], "t": 0.0})
    elif mapped[0]["t"] > 0.0:
        mapped.insert(0, {**mapped[0], "t": 0.0})
    return mapped


def remap_intervals_for_segments(
    intervals: list[dict[str, float]],
    source_start: float,
    keep_segments: list[dict[str, float]],
) -> list[dict[str, float]]:
    """Remap clip-relative [start, end] intervals (e.g. split_windows) across jump-cut segments."""
    if not intervals:
        return []
    mapped: list[list[float]] = []
    cursor = 0.0
    for seg in keep_segments:
        seg_start, seg_end = seg["start"], seg["end"]
        for interval in intervals:
            abs_s = source_start + interval["start"]
            abs_e = source_start + interval["end"]
            ov_s = max(abs_s, seg_start)
            ov_e = min(abs_e, seg_end)
            if ov_e - ov_s < 0.04:
                continue
            out_s = round(cursor + (ov_s - seg_start), 3)
            out_e = round(cursor + (ov_e - seg_start), 3)
            if mapped and out_s <= mapped[-1][1] + 0.05:
                mapped[-1][1] = max(mapped[-1][1], out_e)
            else:
                mapped.append([out_s, out_e])
        cursor += seg_end - seg_start
    return [{"start": s, "end": e} for s, e in mapped if e > s]
