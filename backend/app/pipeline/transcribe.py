from array import array
import json
import math
import re
import sys
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

from .process import media_executable, run_process
from .types import Word

_TOKEN_CLEAN = re.compile(r"[^\w]+", re.UNICODE)


def _normalize_token(text: str) -> str:
    return _TOKEN_CLEAN.sub("", text).lower()


def strip_hallucination_loops(words: list[Word]) -> list[Word]:
    """Collapse abnormal back-to-back phrase repetitions produced by Whisper."""
    cleaned: list[Word] = []
    index = 0
    total = len(words)
    while index < total:
        collapsed = False
        for phrase_len in (1, 2, 3):
            if index + phrase_len * 3 > total:
                continue
            unit = [_normalize_token(words[index + offset]["word"]) for offset in range(phrase_len)]
            if not any(unit):
                continue
            repeats = 1
            while index + (repeats + 1) * phrase_len <= total:
                candidate = [
                    _normalize_token(words[index + repeats * phrase_len + offset]["word"])
                    for offset in range(phrase_len)
                ]
                if candidate == unit:
                    repeats += 1
                else:
                    break
            if repeats >= 3:
                cleaned.extend(words[index : index + phrase_len])
                index += repeats * phrase_len
                collapsed = True
                break
        if not collapsed:
            cleaned.append(words[index])
            index += 1
    return cleaned


def min_words_for_clip(duration_sec: float) -> int:
    """Return the minimum plausible word count for a spoken clip of duration_sec."""
    if duration_sec >= 10.0:
        return max(5, int(duration_sec * 0.4))
    return max(1, int(duration_sec * 0.4))


def is_transcript_sparse(words: list[Word], duration_sec: float) -> bool:
    """Return True when a transcript is too empty or sparse to trust alone."""
    return len(words) < min_words_for_clip(duration_sec)


def find_transcript_speech_gaps(
    words: list[Word],
    duration_sec: float,
    *,
    audible_intervals: list[dict[str, float]] | None = None,
    min_gap_sec: float = 5.5,
) -> list[tuple[float, float]]:
    """Detect long missing-subtitle windows where audible speech actually occurred (e.g. skipped Whisper 30s chunk)."""
    if duration_sec < min_gap_sec:
        return []
    ordered = sorted(
        (w for w in words if w["end"] > w["start"] and w["word"].strip()),
        key=lambda item: (item["start"], item["end"]),
    )
    candidates: list[tuple[float, float]] = []
    if not ordered:
        candidates.append((0.0, duration_sec))
    else:
        if ordered[0]["start"] >= min_gap_sec:
            candidates.append((0.0, float(ordered[0]["start"])))
        max_end = float(ordered[0]["end"])
        for word in ordered[1:]:
            ws = float(word["start"])
            if ws - max_end >= min_gap_sec:
                candidates.append((max_end, ws))
            if float(word["end"]) > max_end:
                max_end = float(word["end"])
        if duration_sec - max_end >= min_gap_sec:
            candidates.append((max_end, duration_sec))

    if not candidates:
        return []

    if audible_intervals is None:
        return [(round(s, 3), round(e, 3)) for s, e in candidates if (e - s) >= max(10.0, min_gap_sec)]

    gaps: list[tuple[float, float]] = []
    for gs, ge in candidates:
        gap_len = ge - gs
        audible_sec = 0.0
        for iv in audible_intervals:
            ov = min(ge, iv["end"]) - max(gs, iv["start"])
            if ov > 0:
                audible_sec += ov
        if audible_sec >= 2.2 and (audible_sec / max(0.1, gap_len)) >= 0.30:
            gaps.append((round(gs, 3), round(ge, 3)))
    return gaps


def slice_audio_window(
    audio_path: str | Path,
    start_sec: float,
    end_sec: float,
    output_path: str | Path,
) -> None:
    """Extract a short audio window from a WAV file (to WAV or compressed MP3) for gap re-transcription."""
    ffmpeg = media_executable("ffmpeg")
    dest = Path(output_path).resolve()
    dest.parent.mkdir(parents=True, exist_ok=True)
    dur = max(0.2, float(end_sec) - float(start_sec))
    codec_args = (
        ["-c:a", "libmp3lame", "-b:a", "48k"]
        if dest.suffix.lower() == ".mp3"
        else ["-c:a", "pcm_s16le"]
    )
    run_process(
        [
            ffmpeg, "-y", "-v", "error",
            "-ss", f"{max(0.0, float(start_sec)):.3f}",
            "-t", f"{dur:.3f}",
            "-i", str(Path(audio_path).resolve()),
            "-ac", "1", "-ar", "16000",
            *codec_args,
            str(dest),
        ],
        "Gagal memotong segmen audio untuk perbaikan subtitle",
    )


def transcribe(audio_path: str | Path) -> list[Word]:
    backend_dir = Path(__file__).resolve().parents[2]
    with TemporaryDirectory() as directory:
        output = Path(directory) / "words.json"
        run_process(
            [sys.executable, "-m", "app.pipeline.whisper_worker", str(Path(audio_path).resolve()), str(output)],
            "Transkripsi faster-whisper gagal",
            cwd=backend_dir,
        )
        return json.loads(output.read_text(encoding="utf-8"))


def transcribe_groq(
    audio_path: str | Path,
    *,
    api_key: str,
    model: str = "whisper-large-v3-turbo",
    prompt: str | None = None,
) -> list[Word]:
    """Transcribe a clip audio file via Groq Whisper API with word-level timestamps."""
    import httpx

    path = Path(audio_path)
    mime = "audio/mpeg" if path.suffix.lower() == ".mp3" else "audio/wav"
    form_data = {
        "model": model,
        "response_format": "verbose_json",
        "timestamp_granularities[]": "word",
        "temperature": "0",
    }
    if prompt and prompt.strip():
        form_data["prompt"] = " ".join(prompt.split())[:220]
    with path.open("rb") as handle:
        response = httpx.post(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            headers={"Authorization": f"Bearer {api_key.strip()}"},
            data=form_data,
            files={"file": (path.name, handle, mime)},
            timeout=60.0,
        )
    response.raise_for_status()
    payload = response.json()
    words: list[Word] = []
    for item in payload.get("words") or []:
        text = str(item.get("word") or "").strip()
        start, end = item.get("start"), item.get("end")
        if (
            text
            and type(start) in (int, float)
            and type(end) in (int, float)
            and math.isfinite(start)
            and math.isfinite(end)
            and 0 <= start < end
        ):
            words.append({"start": float(start), "end": float(end), "word": text})
    return strip_hallucination_loops(words)


def compute_audio_energy_and_silences(
    wav_path: str | Path,
    *,
    bucket_sec: float = 1.0,
    min_silence_sec: float = 0.75,
) -> tuple[list[dict[str, float]], list[dict[str, float]]]:
    """Compute normalized per-second RMS audio energy and acoustic silence_gaps from 16-bit PCM WAV."""
    path = Path(wav_path)
    try:
        with wave.open(str(path), "rb") as wf:
            channels = wf.getnchannels()
            sample_width = wf.getsampwidth()
            sample_rate = wf.getframerate()
            total_frames = wf.getnframes()
            if sample_width != 2 or sample_rate <= 0 or total_frames <= 0:
                return [], []
            raw = wf.readframes(total_frames)
    except (OSError, wave.Error):
        return [], []

    samples = array("h")
    samples.frombytes(raw)
    if sys.byteorder == "big":
        samples.byteswap()

    # 1) Fine 0.1s RMS for accurate silence_gaps
    fine_sec = 0.1
    fine_step = max(1, int(round(sample_rate * fine_sec))) * channels
    fine_rms: list[float] = []
    for idx in range(0, len(samples), fine_step):
        chunk = samples[idx : idx + fine_step]
        if chunk:
            fine_rms.append(math.sqrt(sum(s * s for s in chunk) / len(chunk)))
    if not fine_rms:
        return [], []

    sorted_fine = sorted(fine_rms)
    peak_rms = sorted_fine[min(len(sorted_fine) - 1, int(len(sorted_fine) * 0.95))]
    noise_floor = sorted_fine[max(0, int(len(sorted_fine) * 0.10))]
    silence_threshold = max(160.0, noise_floor * 2.2, peak_rms * 0.12)

    silence_gaps: list[dict[str, float]] = []
    silent_start: float | None = None
    for idx, val in enumerate(fine_rms):
        t = idx * fine_sec
        if val < silence_threshold:
            if silent_start is None:
                silent_start = t
        else:
            if silent_start is not None and (t - silent_start) >= min_silence_sec:
                silence_gaps.append({"start": round(silent_start, 3), "end": round(t, 3)})
            silent_start = None
    if silent_start is not None:
        end_t = len(fine_rms) * fine_sec
        if (end_t - silent_start) >= min_silence_sec:
            silence_gaps.append({"start": round(silent_start, 3), "end": round(end_t, 3)})

    # 2) Per-second normalized RMS audio_energy curve (0.0 .. 1.0)
    bucket_step = max(1, int(round(sample_rate * bucket_sec))) * channels
    raw_energy: list[tuple[float, float]] = []
    for b_idx, idx in enumerate(range(0, len(samples), bucket_step)):
        chunk = samples[idx : idx + bucket_step]
        if chunk:
            raw_energy.append((round(b_idx * bucket_sec, 2), math.sqrt(sum(s * s for s in chunk) / len(chunk))))
    max_energy = max((val for _, val in raw_energy), default=0.0)
    audio_energy = [
        {"t": t, "rms": round(min(1.0, val / max_energy), 4) if max_energy > 0 else 0.0}
        for t, val in raw_energy
    ]
    return audio_energy, silence_gaps


def build_transcript_segments(words: list[Word], *, max_duration_sec: float = 8.0, pause_gap_sec: float = 0.8) -> list[dict]:
    """Group word-level timestamps into readable timed segments."""
    if not words:
        return []
    ordered = sorted(words, key=lambda w: (w["start"], w["end"]))
    segments: list[dict] = []
    bucket: list[Word] = []

    def flush() -> None:
        if not bucket:
            return
        text = " ".join(w["word"].strip() for w in bucket if w["word"].strip())
        if text:
            segments.append({
                "start": round(float(bucket[0]["start"]), 3),
                "end": round(float(bucket[-1]["end"]), 3),
                "text": text,
            })
        bucket.clear()

    for word in ordered:
        if word["end"] <= word["start"] or not word["word"].strip():
            continue
        if bucket:
            gap = word["start"] - bucket[-1]["end"]
            span = word["end"] - bucket[0]["start"]
            ends_sentence = bucket[-1]["word"].strip()[-1] in ".!?"
            if gap > pause_gap_sec or span > max_duration_sec or (ends_sentence and span >= 2.5):
                flush()
        bucket.append(word)
    flush()
    return segments


def _probe_audio_duration(audio_path: Path) -> float:
    if audio_path.suffix.lower() == ".wav":
        try:
            with wave.open(str(audio_path), "rb") as wf:
                if wf.getframerate() > 0:
                    return wf.getnframes() / float(wf.getframerate())
        except (OSError, wave.Error):
            pass
    ffprobe = media_executable("ffprobe")
    out = run_process(
        [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(audio_path)],
        "Gagal membaca durasi audio",
    )
    return float(out.strip())


def transcribe_groq_chunked(
    audio_path: str | Path,
    *,
    api_key: str,
    model: str = "whisper-large-v3-turbo",
    prompt: str | None = None,
    max_bytes: int = 23_000_000,
    chunk_duration_sec: float = 600.0,
) -> list[Word]:
    """Transcribe audio with Groq, automatically splitting files > max_bytes into offset-stitched chunks."""
    path = Path(audio_path).resolve()
    if path.stat().st_size <= max_bytes:
        return transcribe_groq(path, api_key=api_key, model=model, prompt=prompt)

    ffmpeg = media_executable("ffmpeg")
    total_duration = _probe_audio_duration(path)
    stitched: list[Word] = []
    with TemporaryDirectory(prefix="groq-chunks-", dir=path.parent) as directory:
        scratch = Path(directory)
        offset = 0.0
        chunk_idx = 0
        while offset < total_duration - 0.1:
            chunk_file = scratch / f"chunk_{chunk_idx:03d}.mp3"
            run_process(
                [
                    ffmpeg, "-v", "error", "-y",
                    "-ss", f"{offset:.3f}",
                    "-t", f"{chunk_duration_sec:.3f}",
                    "-i", str(path),
                    "-ac", "1", "-ar", "16000", "-b:a", "32k",
                    str(chunk_file),
                ],
                "Gagal memecah audio untuk transkripsi Groq",
            )
            if chunk_file.is_file() and chunk_file.stat().st_size > 0:
                chunk_words = transcribe_groq(chunk_file, api_key=api_key, model=model, prompt=prompt)
                for w in chunk_words:
                    stitched.append({
                        "start": round(offset + float(w["start"]), 4),
                        "end": round(offset + float(w["end"]), 4),
                        "word": w["word"],
                    })
            offset += chunk_duration_sec
            chunk_idx += 1
    return strip_hallucination_loops(stitched)


def transcribe_with_cache(
    audio_path: str | Path,
    cache_path: str | Path,
    *,
    provider: str = "local_whisper",
    groq_api_key: str | None = None,
    force: bool = False,
) -> dict:
    """Run pluggable transcription + audio energy/silence analysis with idempotent transcript.json caching."""
    cache = Path(cache_path)
    if not force and cache.is_file():
        return json.loads(cache.read_text(encoding="utf-8"))

    audio = Path(audio_path).resolve()
    audio_energy, silence_gaps = compute_audio_energy_and_silences(audio)

    active_provider = "local_whisper"
    if provider == "groq" and groq_api_key:
        active_provider = "groq"
        words = transcribe_groq_chunked(audio, api_key=groq_api_key)
    else:
        words = transcribe(audio)

    result = {
        "provider": active_provider,
        "words": words,
        "segments": build_transcript_segments(words),
        "silence_gaps": silence_gaps,
        "audio_energy": audio_energy,
    }
    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_suffix(".tmp")
    tmp.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
    tmp.replace(cache)
    return result
