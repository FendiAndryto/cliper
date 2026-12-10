import json
import struct
import subprocess
import wave
from pathlib import Path

import pytest

from app.pipeline import download_segment, ingest, render_clip, validate_youtube_url
from app.pipeline.analysis import _rank_moments, apply_subtitle_corrections, is_clip_range
from app.pipeline.process import media_executable, run_process
from app.pipeline.render import _make_subtitles
from app.pipeline.transcribe import is_transcript_sparse, min_words_for_clip, transcribe_groq
from app.pipeline.whisper_worker import strip_hallucination_loops


@pytest.mark.parametrize("url", [
    "https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=PL123",
    " https://youtu.be/dQw4w9WgXcQ?t=22 ",
    "https://m.youtube.com/shorts/dQw4w9WgXcQ",
    "https://youtube.com/live/dQw4w9WgXcQ",
])
def test_youtube_urls_are_canonicalized_to_one_video(url):
    assert validate_youtube_url(url) == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


@pytest.mark.parametrize("url", [
    "", "file:///watch?v=dQw4w9WgXcQ", "https://youtube.com.evil.test/watch?v=dQw4w9WgXcQ",
    "https://evil.test@youtube.com/watch?v=dQw4w9WgXcQ", "https://www.youtube.com/playlist?list=PL123",
    "https://www.youtube.com/watch?v=short", "https://youtu.be/dQw4w9WgXcQ/path",
])
def test_invalid_video_urls_are_rejected(url):
    with pytest.raises(ValueError):
        validate_youtube_url(url)


@pytest.mark.parametrize(("info", "error"), [
    ({"duration": 25}, None),
    ({"duration": 25, "live_status": "was_live"}, None),
    ({"duration": 25, "live_status": "is_live"}, "selesai ditayangkan"),
    ({"live_status": "is_upcoming"}, "selesai ditayangkan"),
    ({"duration": float("inf")}, "durasi yang valid"),
    ({"duration": 0}, "durasi yang valid"),
    ({"duration": True}, "durasi yang valid"),
    (None, "durasi yang valid"),
])
def test_get_video_duration_requests_only_metadata(monkeypatch, info, error):
    class MetadataDownload:
        def __init__(self, options):
            assert options["skip_download"] is True
            assert options["socket_timeout"] == 15

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def extract_info(self, url, *, download):
            assert url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
            assert download is False
            return info

    monkeypatch.setattr("yt_dlp.YoutubeDL", MetadataDownload)
    url = "https://youtu.be/dQw4w9WgXcQ?t=40"
    if error is None:
        assert ingest.get_video_duration(url) == 25.0
    else:
        with pytest.raises(RuntimeError, match=error):
            ingest.get_video_duration(url)


@pytest.mark.parametrize("found_ffmpeg", ["C:/tools/ffmpeg.exe", None])
def test_v1_10_get_video_duration_passes_ffmpeg_location(monkeypatch, found_ffmpeg):
    captured_options = {}

    class MetadataDownload:
        def __init__(self, options):
            captured_options.update(options)

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def extract_info(self, url, *, download):
            return {"duration": 42}

    monkeypatch.setattr(ingest, "find_media_executable", lambda name: found_ffmpeg if name == "ffmpeg" else None)
    monkeypatch.setattr("yt_dlp.YoutubeDL", MetadataDownload)
    assert ingest.get_video_duration("https://youtu.be/dQw4w9WgXcQ") == 42.0
    if found_ffmpeg:
        assert captured_options["ffmpeg_location"] == found_ffmpeg
    else:
        assert "ffmpeg_location" not in captured_options


def test_get_video_metadata_extracts_title_channel_and_valid_handle(monkeypatch):
    samples = [
        {
            "duration": 120,
            "title": "  Rahasia Bisnis   2026  ",
            "channel": "Deddy Corbuzier",
            "uploader_id": "@DeddyCorbuzier",
        },
        {
            "duration": 90,
            "title": "Video Tanpa Handle",
            "uploader": "Channel Lama",
            "uploader_id": "UC1234567890",
        },
    ]
    iterator = iter(samples)

    class MetadataDownload:
        def __init__(self, options):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def extract_info(self, url, *, download):
            return next(iterator)

    monkeypatch.setattr("yt_dlp.YoutubeDL", MetadataDownload)
    first = ingest.get_video_metadata("https://youtu.be/dQw4w9WgXcQ")
    assert first == {
        "duration": 120.0,
        "title": "Rahasia Bisnis 2026",
        "channel_name": "Deddy Corbuzier",
        "channel_handle": "@DeddyCorbuzier",
    }
    second = ingest.get_video_metadata("https://youtu.be/dQw4w9WgXcQ")
    assert second == {
        "duration": 90.0,
        "title": "Video Tanpa Handle",
        "channel_name": "Channel Lama",
        "channel_handle": None,
    }


def test_parse_youtube_json3_transcript_formats_timestamped_buckets():
    payload = {
        "events": [
            {"tStartMs": 1000, "segs": [{"utf8": "Halo"}, {"utf8": " semuanya"}]},
            {"tStartMs": 5000, "segs": [{"utf8": "selamat datang."}]},
            {"tStartMs": 65000, "segs": [{"utf8": "Ini bahas doa ibu dan email."}]},
        ]
    }
    text = ingest.parse_youtube_json3_transcript(payload, bucket_sec=20.0)
    assert text is not None
    assert "[00:00:01] Halo semuanya selamat datang." in text
    assert "[00:01:05] Ini bahas doa ibu dan email." in text


def test_download_segment_accepts_padded_long_clip_over_150s(tmp_path, monkeypatch):
    captured = {}

    def fake_download(url, scratch, ffmpeg, options):
        ranges = options["download_ranges"]({"duration": 4894.0}, None)
        captured["ranges"] = ranges
        media = scratch / "source.mp4"
        media.write_bytes(b"mp4-bytes")
        return media

    monkeypatch.setattr(ingest, "media_executable", lambda name: name)
    monkeypatch.setattr(ingest, "_download", fake_download)
    dest = tmp_path / "segment.mp4"
    ingest.download_segment("https://www.youtube.com/watch?v=f8j99y64CDQ", 2272.0, 2423.0, dest)
    assert captured["ranges"] == [{"start_time": 2272.0, "end_time": 2423.0}]
    assert dest.read_bytes() == b"mp4-bytes"


def test_v1_02_twitch_url_validation_and_rich_metadata_heatmap(monkeypatch):
    from app.pipeline.ingest import extract_heatmap_peaks, get_rich_video_metadata, validate_video_url

    assert validate_video_url("https://www.twitch.tv/videos/123456789?t=01h02m") == "https://www.twitch.tv/videos/123456789"
    assert validate_video_url("https://clips.twitch.tv/AwesomeClutchPlay") == "https://clips.twitch.tv/AwesomeClutchPlay"
    assert validate_video_url("https://twitch.tv/shroud/clip/AwesomeClutchPlay") == "https://www.twitch.tv/shroud/clip/AwesomeClutchPlay"
    with pytest.raises(ValueError):
        validate_video_url("https://twitch.tv/shroud")

    class RichDownload:
        def __init__(self, options):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def extract_info(self, url, *, download):
            return {
                "duration": 600,
                "title": "Podcast Viral",
                "channel": "Channel Keren",
                "uploader_id": "@ChannelKeren",
                "width": 1920,
                "height": 1080,
                "fps": 30,
                "thumbnail": "https://img.youtube.com/vi/test/maxresdefault.jpg",
                "chapters": [{"start_time": 0, "end_time": 300, "title": "Intro & Topik 1"}],
                "heatmap": [
                    {"start_time": 0, "end_time": 60, "value": 0.2},
                    {"start_time": 120, "end_time": 180, "value": 2.0},
                    {"start_time": 300, "end_time": 360, "value": 1.6},
                ],
            }

    monkeypatch.setattr("yt_dlp.YoutubeDL", RichDownload)
    meta = get_rich_video_metadata("https://youtu.be/dQw4w9WgXcQ")
    assert meta["platform"] == "youtube"
    assert meta["width"] == 1920 and meta["height"] == 1080 and meta["fps"] == 30.0
    assert meta["thumbnail"].endswith("maxresdefault.jpg")
    assert len(meta["chapters"]) == 1
    assert [h["value"] for h in meta["heatmap"]] == [0.1, 1.0, 0.8]
    peaks = extract_heatmap_peaks(meta["heatmap"])
    assert [p["start_time"] for p in peaks] == [120.0, 300.0]


def test_v1_03_audio_energy_silence_chunking_and_transcript_cache(tmp_path, monkeypatch):
    from array import array
    import importlib
    import math

    tr = importlib.import_module("app.pipeline.transcribe")

    wav_path = tmp_path / "sample.wav"
    sr = 16000
    samples = array("h")
    # 0-2s loud speech, 2-4s silence, 4-6s louder hype
    for i in range(sr * 6):
        t = i / sr
        if 0.0 <= t < 2.0:
            samples.append(int(4000 * math.sin(2 * math.pi * 300 * t)))
        elif 4.0 <= t < 6.0:
            samples.append(int(9000 * math.sin(2 * math.pi * 300 * t)))
        else:
            samples.append(0)
    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())

    energy, silences = tr.compute_audio_energy_and_silences(wav_path)
    assert len(energy) == 6
    assert energy[4]["rms"] > energy[0]["rms"] > energy[2]["rms"]
    assert any(1.8 <= g["start"] <= 2.2 and 3.8 <= g["end"] <= 4.2 for g in silences)

    # Chunked Groq transcription stitches offsets accurately
    chunk_calls = []

    def fake_run_process(cmd, msg, **kwargs):
        Path(cmd[-1]).write_bytes(b"ID3chunk")

    def fake_groq(chunk_path, *, api_key, model="whisper-large-v3-turbo", prompt=None):
        chunk_calls.append(chunk_path.name)
        return [{"start": 0.5, "end": 1.0, "word": f"kata{len(chunk_calls)}"}]

    monkeypatch.setattr(tr, "media_executable", lambda name: name)
    monkeypatch.setattr(tr, "run_process", fake_run_process)
    monkeypatch.setattr(tr, "transcribe_groq", fake_groq)
    stitched = tr.transcribe_groq_chunked(wav_path, api_key="k", max_bytes=100, chunk_duration_sec=3.0)
    assert len(chunk_calls) == 2
    assert stitched[0]["start"] == pytest.approx(0.5)
    assert stitched[1]["start"] == pytest.approx(3.5)

    # Idempotent cache: second call skips transcription completely
    calls = []
    monkeypatch.setattr(tr, "transcribe", lambda p: calls.append("local") or [{"start": 0.1, "end": 0.5, "word": "Halo."}])
    cache_file = tmp_path / "transcript.json"
    first = tr.transcribe_with_cache(wav_path, cache_file, provider="local_whisper")
    second = tr.transcribe_with_cache(wav_path, cache_file, provider="local_whisper")
    assert calls == ["local"]
    assert first == second
    assert first["segments"][0]["text"] == "Halo."
    assert len(first["audio_energy"]) == 6
    assert len(first["silence_gaps"]) >= 1


def test_extract_segment_audio_writes_mono_pcm_wav(tmp_path):
    try:
        ffmpeg = media_executable("ffmpeg")
    except RuntimeError as exc:
        pytest.skip(str(exc))

    segment = tmp_path / "segment.mp4"
    destination = tmp_path / "audio.wav"
    run_process(
        [ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=160x90:r=24:d=1",
         "-f", "lavfi", "-i", "sine=frequency=700:sample_rate=44100:duration=1",
         "-c:v", "libx264", "-ac", "2", "-c:a", "aac", str(segment)],
        "Failed to generate segment audio fixture",
    )

    ingest.extract_segment_audio(segment, destination)

    with wave.open(str(destination), "rb") as audio:
        assert (audio.getnchannels(), audio.getsampwidth(), audio.getframerate()) == (1, 2, 16000)
        assert audio.getnframes() / audio.getframerate() == pytest.approx(1, abs=0.05)
    assert set(tmp_path.iterdir()) == {segment, destination}


def test_download_segment_keeps_existing_output_when_range_fails(tmp_path, monkeypatch):
    from yt_dlp.utils import DownloadError

    output = tmp_path / "segment.mp4"
    output.write_bytes(b"existing segment")
    monkeypatch.setattr(ingest, "media_executable", lambda name: name)

    class FailedDownload:
        def __init__(self, options):
            self.options = options

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def extract_info(self, url, *, download):
            assert download
            assert self.options["download_ranges"]({"duration": 20}, self) == [{"start_time": 3.25, "end_time": 7.5}]
            assert self.options["force_keyframes_at_cuts"] is True
            partial = Path(self.options["outtmpl"].replace("%(ext)s", "mp4.part"))
            partial.write_bytes(b"incomplete segment")
            raise DownloadError("range request failed")

    monkeypatch.setattr("yt_dlp.YoutubeDL", FailedDownload)
    with pytest.raises(RuntimeError, match="range request failed"):
        download_segment("https://youtu.be/dQw4w9WgXcQ", 3.25, 7.5, output)
    assert list(tmp_path.iterdir()) == [output]
    assert output.read_bytes() == b"existing segment"


@pytest.mark.parametrize("status", ["is_live", "is_upcoming"])
def test_download_rejects_live_and_upcoming_streams(status):
    with pytest.raises(RuntimeError, match="selesai ditayangkan"):
        ingest._require_video_on_demand({"live_status": status}, incomplete=False)


def test_rank_only_keeps_up_to_three_unique_valid_moments():
    candidates = [
        {"start": 0, "end": 1, "title": "First", "score": 30},
        {"start": 1, "end": 2, "title": "Second", "score": 70},
        {"start": 1, "end": 2, "title": "Duplicate", "score": 65},
        {"start": 2, "end": 3, "title": "Third", "score": 40},
        {"start": 3, "end": 4, "title": "Fourth", "score": 80},
        {"start": 3, "end": 12, "title": "Out of range", "score": 100},
        {"start": True, "end": 3, "title": "Invalid time", "score": 100},
    ]
    assert [moment["title"] for moment in _rank_moments(candidates, 10)] == ["Fourth", "Second", "Third"]
    assert len(_rank_moments(candidates[:3], 10)) == 2
    assert len(_rank_moments(candidates[:1], 10)) == 1
    assert _rank_moments(candidates[-2:], 10) == []


def test_rank_rejects_full_source_short_and_clips_over_180_seconds():
    assert _rank_moments([
        {"start": 0, "end": 30, "title": "Whole source", "score": 100},
        {"start": 0.04, "end": 29.96, "title": "Rounded whole source", "score": 100},
    ], 30) == []
    valid = {"start": 10, "end": 190, "title": "Maximum clip", "score": 90}
    assert _rank_moments([
        {"start": 10, "end": 190.01, "title": "Too long", "score": 100},
        {"start": 20, "end": 34.5, "title": "Too short on long source", "score": 95},
        valid,
    ], 300) == [valid]
    assert is_clip_range(10, 25, 120) is True
    assert is_clip_range(10, 24.9, 120) is False
    assert is_clip_range(2, 12, 60) is True


def test_v1_10_transcribe_groq_uses_temp_zero_strips_loops_and_checks_density(tmp_path, monkeypatch):
    import httpx

    audio = tmp_path / "clip.mp3"
    audio.write_bytes(b"ID3mock")
    seen_data = {}

    def fake_post(url, *, headers, data, files, timeout):
        seen_data.update(data)
        return httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "words": [
                    {"start": 0.1, "end": 0.4, "word": "Halo"},
                    {"start": 0.4, "end": 0.7, "word": "tes"},
                    {"start": 0.7, "end": 1.0, "word": "tes"},
                    {"start": 1.0, "end": 1.3, "word": "tes"},
                    {"start": 1.3, "end": 1.6, "word": "tes"},
                ]
            },
        )

    monkeypatch.setattr(httpx, "post", fake_post)
    words = transcribe_groq(audio, api_key="gsk-test")
    assert seen_data["temperature"] == "0"
    assert [w["word"] for w in words] == ["Halo", "tes"]
    assert min_words_for_clip(15.0) == 6
    assert min_words_for_clip(10.0) == 5
    assert is_transcript_sparse(words, 15.0) is True
    assert is_transcript_sparse([{"start": i * 0.5, "end": i * 0.5 + 0.3, "word": f"w{i}"} for i in range(6)], 15.0) is False
    assert is_transcript_sparse(words, 2.0) is False


_WORDS = [
    {"start": 0.30, "end": 0.75, "word": "before"},
    {"start": 0.90, "end": 1.40, "word": "opening"},
    {"start": 2.00, "end": 2.60, "word": "ending"},
    {"start": 2.70, "end": 2.90, "word": "after"},
]


def test_rank_rejects_heavily_overlapping_moments():
    candidates = [
        {"start": 100, "end": 145, "title": "Best", "score": 92},
        {"start": 102, "end": 147, "title": "Almost duplicate", "score": 88},
        {"start": 115, "end": 140, "title": "Nested inside best", "score": 85},
        {"start": 135, "end": 180, "title": "Slight overlap allowed", "score": 80},
    ]
    assert [moment["title"] for moment in _rank_moments(candidates, 300)] == [
        "Best",
        "Slight overlap allowed",
    ]


def test_subtitles_shift_and_clip_words_while_preserving_pause():
    assert _make_subtitles(_WORDS, 1.10, 2.45).splitlines() == [
        "Dialogue: 0,0:00:00.00,0:00:00.30,Default,,0,0,0,,opening",
        "Dialogue: 0,0:00:00.90,0:00:01.35,Default,,0,0,0,,ending",
    ]


def test_subtitles_clamp_overlapping_words_without_stacking():
    overlapping = [
        {"start": 0.00, "end": 0.55, "word": "satu"},
        {"start": 0.40, "end": 0.90, "word": "dua"},
        {"start": 0.90, "end": 1.20, "word": "tiga"},
    ]
    assert _make_subtitles(overlapping, 0.0, 1.5).splitlines() == [
        "Dialogue: 0,0:00:00.00,0:00:00.40,Default,,0,0,0,,satu",
        "Dialogue: 0,0:00:00.40,0:00:00.90,Default,,0,0,0,,dua",
        "Dialogue: 0,0:00:00.90,0:00:01.20,Default,,0,0,0,,tiga",
    ]


def test_strip_hallucination_loops_collapses_repeated_phrases():
    looped = [
        {"start": 0.0, "end": 0.3, "word": "Saya"},
        {"start": 0.3, "end": 0.6, "word": "ingat."},
        {"start": 1.0, "end": 1.3, "word": "Enggak"},
        {"start": 1.3, "end": 1.6, "word": "cek."},
        {"start": 1.6, "end": 1.9, "word": "Enggak"},
        {"start": 1.9, "end": 2.2, "word": "cek."},
        {"start": 2.2, "end": 2.5, "word": "Enggak"},
        {"start": 2.5, "end": 2.8, "word": "cek."},
        {"start": 2.8, "end": 3.1, "word": "Enggak"},
        {"start": 3.1, "end": 3.4, "word": "cek."},
    ]
    cleaned = strip_hallucination_loops(looped)
    assert [item["word"] for item in cleaned] == ["Saya", "ingat.", "Enggak", "cek."]


def test_apply_subtitle_corrections_fixes_splits_and_deletes_safely():
    words = [
        {"start": 0.0, "end": 0.4, "word": "dari"},
        {"start": 0.4, "end": 0.9, "word": "keringkat"},
        {"start": 0.9, "end": 1.5, "word": "kepalam4"},
        {"start": 1.5, "end": 1.8, "word": "noise"},
    ]
    fixed = apply_subtitle_corrections(words, [
        {"i": 1, "w": "keringat"},
        {"i": 2, "w": "kepala 4"},
        {"i": 3, "w": ""},
    ])
    assert [item["word"] for item in fixed] == ["dari", "keringat", "kepala", "4"]
    assert fixed[2]["start"] == pytest.approx(0.9)
    assert fixed[2]["end"] == pytest.approx(1.2)
    assert fixed[3]["start"] == pytest.approx(1.2)
    assert fixed[3]["end"] == pytest.approx(1.5)
    # Guard against accidental wipeout of almost all words
    assert apply_subtitle_corrections(words, [{"i": i, "w": ""} for i in range(4)]) == words


@pytest.mark.parametrize("source_offset", [0, 1.1])
def test_render_clip_keeps_audio_and_subtitles_aligned(tmp_path, source_offset):
    try:
        ffmpeg = media_executable("ffmpeg")
        ffprobe = media_executable("ffprobe")
    except RuntimeError as exc:
        pytest.skip(str(exc))

    source = tmp_path / "synthetic source.mp4"
    output = tmp_path / "finished clips" / "clip.mp4"
    run_process(
        [ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=320x180:r=24:d=3",
         "-f", "lavfi", "-i", "sine=frequency=700:sample_rate=16000:duration=3",
         "-af", "volume='if(between(t,1,1.4)+between(t,2,2.6),1,0)':eval=frame",
         "-c:v", "libx264", "-c:a", "aac", str(source)],
        "Failed to generate render fixture",
    )
    if source_offset:
        segment = tmp_path / "segment.mp4"
        run_process(
            [ffmpeg, "-v", "error", "-ss", str(source_offset), "-t", "1.35", "-i", str(source),
             "-c:v", "libx264", "-c:a", "aac", str(segment)],
            "Failed to generate ranged source fixture",
        )
        source = segment
    render_clip(
        source, _WORDS, {"start": 1.1, "end": 2.45, "title": "Fixture", "score": 80}, output,
        source_offset=source_offset,
    )

    metadata = json.loads(run_process(
        [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,duration",
         "-of", "json", str(output)],
        "Failed to probe rendered clip",
    ))["streams"][0]
    assert (metadata["width"], metadata["height"]) == (1080, 1920)
    assert float(metadata["duration"]) == pytest.approx(1.35, abs=1 / 24)

    for timestamp, speaking in [("0.1", True), ("0.6", False), ("1.15", True)]:
        decode = [ffmpeg, "-v", "error", "-ss", timestamp, "-i", str(output)]
        pixels = subprocess.check_output(
            decode + ["-frames:v", "1", "-vf", "crop=1080:240:0:1500", "-pix_fmt", "gray",
                      "-threads", "1", "-f", "rawvideo", "-"],
        )
        audio = subprocess.check_output(decode + ["-t", "0.08", "-f", "s16le", "-vn", "-"])
        peak = max(abs(sample) for (sample,) in struct.iter_unpack("<h", audio))
        assert (max(pixels) > 200) == speaking
        assert (peak > 100) == speaking
