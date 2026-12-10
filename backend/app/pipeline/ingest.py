import json
import math
import re
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from .analysis import is_clip_range
from .process import find_media_executable, media_executable, run_process

_YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com"}
_TWITCH_HOSTS = {"twitch.tv", "www.twitch.tv", "m.twitch.tv", "clips.twitch.tv"}
_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_TWITCH_VIDEO_ID = re.compile(r"[0-9]{4,16}")
_TWITCH_CLIP_SLUG = re.compile(r"[A-Za-z0-9_-]{6,120}")
_URL_ERROR = "Masukkan URL video YouTube atau Twitch publik yang valid."


def validate_youtube_url(url: str) -> str:
    try:
        parts = urlsplit(url.strip())
        if parts.scheme not in {"https", "http"} or parts.netloc.lower() not in _YOUTUBE_HOSTS | {"youtu.be"}:
            raise ValueError(_URL_ERROR)
    except ValueError:
        raise ValueError(_URL_ERROR) from None

    path = parts.path.rstrip("/").split("/")
    video_id = ""
    if parts.netloc.lower() == "youtu.be":
        if len(path) == 2:
            video_id = path[1]
    elif path == ["", "watch"]:
        ids = parse_qs(parts.query, keep_blank_values=True).get("v", [])
        if len(ids) == 1:
            video_id = ids[0]
    elif len(path) == 3 and path[1] in {"shorts", "live"}:
        video_id = path[2]

    if not _VIDEO_ID.fullmatch(video_id):
        raise ValueError(_URL_ERROR)
    return f"https://www.youtube.com/watch?v={video_id}"


def validate_twitch_url(url: str) -> str:
    try:
        parts = urlsplit(url.strip())
        host = parts.netloc.lower()
        if parts.scheme not in {"https", "http"} or host not in _TWITCH_HOSTS:
            raise ValueError(_URL_ERROR)
    except ValueError:
        raise ValueError(_URL_ERROR) from None

    segments = [seg for seg in parts.path.split("/") if seg]
    if host == "clips.twitch.tv":
        if len(segments) == 1 and _TWITCH_CLIP_SLUG.fullmatch(segments[0]):
            return f"https://clips.twitch.tv/{segments[0]}"
        raise ValueError(_URL_ERROR)

    if len(segments) == 2 and segments[0] == "videos" and _TWITCH_VIDEO_ID.fullmatch(segments[1]):
        return f"https://www.twitch.tv/videos/{segments[1]}"
    if (
        len(segments) == 3
        and segments[1] == "clip"
        and _TWITCH_CLIP_SLUG.fullmatch(segments[0])
        and _TWITCH_CLIP_SLUG.fullmatch(segments[2])
    ):
        return f"https://www.twitch.tv/{segments[0]}/clip/{segments[2]}"
    raise ValueError(_URL_ERROR)


def validate_video_url(url: str) -> str:
    """Canonicalize a supported public YouTube or Twitch video/clip URL."""
    try:
        return validate_youtube_url(url)
    except ValueError:
        return validate_twitch_url(url)


def detect_video_platform(url: str) -> str:
    host = urlsplit(url.strip()).netloc.lower()
    if host in _TWITCH_HOSTS:
        return "twitch"
    return "youtube"


def _allowed_extractors_for(url: str) -> list[str]:
    if detect_video_platform(url) == "twitch":
        return ["twitch:vod", "twitch:clips", "twitch"]
    return ["youtube"]


def _require_video_on_demand(info: dict, *, incomplete: bool) -> None:
    if info.get("live_status") in ("is_live", "is_upcoming"):
        raise RuntimeError("Gunakan video YouTube yang sudah selesai ditayangkan.")


def _normalize_handle(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if cleaned.startswith("@") and len(cleaned) > 1 and " " not in cleaned:
        return cleaned
    return None


def _clean_meta_text(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    cleaned = " ".join(raw.split())
    return cleaned or None


def normalize_heatmap(raw_heatmap: object) -> list[dict[str, float]]:
    """Normalize YouTube Most Replayed heatmap entries to [0.0, 1.0] intensity."""
    if not isinstance(raw_heatmap, list):
        return []
    entries: list[dict[str, float]] = []
    for item in raw_heatmap:
        if not isinstance(item, dict):
            continue
        start = item.get("start_time")
        end = item.get("end_time")
        val = item.get("value")
        if (
            type(start) in (int, float)
            and type(end) in (int, float)
            and type(val) in (int, float)
            and math.isfinite(start)
            and math.isfinite(end)
            and math.isfinite(val)
            and 0 <= start < end
        ):
            entries.append({"start_time": float(start), "end_time": float(end), "value": max(0.0, float(val))})
    if not entries:
        return []
    max_val = max(e["value"] for e in entries)
    if max_val > 0:
        for entry in entries:
            entry["value"] = round(min(1.0, entry["value"] / max_val), 4)
    entries.sort(key=lambda item: item["start_time"])
    return entries


def extract_heatmap_peaks(
    heatmap: list[dict[str, float]],
    *,
    threshold: float = 0.65,
    limit: int = 8,
) -> list[dict[str, float]]:
    """Return top Most Replayed peak intervals from a normalized heatmap."""
    peaks = [item for item in heatmap if item.get("value", 0.0) >= threshold]
    peaks.sort(key=lambda item: item["value"], reverse=True)
    return peaks[:limit]


def _parse_chapters(raw_chapters: object) -> list[dict]:
    if not isinstance(raw_chapters, list):
        return []
    chapters: list[dict] = []
    for item in raw_chapters:
        if not isinstance(item, dict):
            continue
        start = item.get("start_time")
        end = item.get("end_time")
        title = _clean_meta_text(item.get("title"))
        if type(start) in (int, float) and type(end) in (int, float) and end > start and title:
            chapters.append({"start_time": round(float(start), 2), "end_time": round(float(end), 2), "title": title})
    return chapters


def _probe_video_info(url: str) -> dict:
    from yt_dlp import YoutubeDL
    from yt_dlp.utils import DownloadError

    clean_url = validate_video_url(url)
    ffmpeg = find_media_executable("ffmpeg")
    options: dict = {
        "allowed_extractors": _allowed_extractors_for(clean_url),
        "noplaylist": True,
        "skip_download": True,
        "ignore_no_formats_error": True,
        "js_runtimes": {"deno": {}, "node": {}} if shutil.which("node") else {"deno": {}},
        "socket_timeout": 15,
        "retries": 2,
        "extractor_retries": 1,
        "quiet": True,
    }
    if detect_video_platform(clean_url) == "youtube":
        options["extractor_args"] = {"youtube": {"skip": ["hls", "dash"]}}
    if ffmpeg:
        options["ffmpeg_location"] = ffmpeg
    try:
        with YoutubeDL(options) as downloader:
            info = downloader.extract_info(clean_url, download=False)
    except DownloadError as exc:
        raise RuntimeError(f"Metadata video tidak dapat dibaca. {exc}") from exc

    if info:
        _require_video_on_demand(info, incomplete=False)
        duration = info.get("duration")
        if type(duration) in (int, float) and math.isfinite(duration) and duration > 0:
            return info
    raise RuntimeError("Video tidak memiliki durasi yang valid.")


def get_rich_video_metadata(url: str) -> dict:
    """Extract full video metadata including thumbnail, chapters, resolution, fps & YouTube Most Replayed heatmap."""
    clean_url = validate_video_url(url)
    info = _probe_video_info(clean_url)
    platform = detect_video_platform(clean_url)
    title = _clean_meta_text(info.get("title"))
    channel_name = _clean_meta_text(info.get("channel")) or _clean_meta_text(info.get("uploader"))
    channel_handle = _normalize_handle(info.get("uploader_id"))
    width = info.get("width") if type(info.get("width")) is int else None
    height = info.get("height") if type(info.get("height")) is int else None
    fps = float(info["fps"]) if type(info.get("fps")) in (int, float) and math.isfinite(info["fps"]) else None
    thumbnail = info.get("thumbnail") if isinstance(info.get("thumbnail"), str) else None
    return {
        "platform": platform,
        "duration": float(info["duration"]),
        "title": title,
        "channel_name": channel_name,
        "channel_handle": channel_handle,
        "width": width,
        "height": height,
        "fps": fps,
        "thumbnail": thumbnail,
        "chapters": _parse_chapters(info.get("chapters")),
        "heatmap": normalize_heatmap(info.get("heatmap")),
    }


def get_video_metadata(url: str) -> dict:
    rich = get_rich_video_metadata(url)
    return {
        "duration": rich["duration"],
        "title": rich["title"],
        "channel_name": rich["channel_name"],
        "channel_handle": rich["channel_handle"],
    }


def get_video_duration(url: str) -> float:
    return float(get_video_metadata(url)["duration"])


def _format_hms_short(seconds: float) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    return f"{hours:02d}:{minutes:02d}:{secs:02d}"


def parse_youtube_json3_transcript(
    payload: dict,
    *,
    bucket_sec: float = 20.0,
    max_chars: int = 18000,
) -> str | None:
    """Convert YouTube json3 caption payload into compact [HH:MM:SS] lines spanning the whole video."""
    events = payload.get("events")
    if not isinstance(events, list):
        return None

    buckets: list[tuple[float, list[str]]] = []
    for event in events:
        if not isinstance(event, dict):
            continue
        start_ms = event.get("tStartMs")
        segs = event.get("segs")
        if type(start_ms) not in (int, float) or not isinstance(segs, list):
            continue
        text = "".join(
            seg.get("utf8", "")
            for seg in segs
            if isinstance(seg, dict) and isinstance(seg.get("utf8"), str)
        )
        text = " ".join(text.split())
        if not text:
            continue
        start_sec = max(0.0, float(start_ms) / 1000.0)
        if not buckets or (start_sec - buckets[-1][0]) >= bucket_sec:
            buckets.append((start_sec, [text]))
        else:
            buckets[-1][1].append(text)

    if not buckets:
        return None

    lines = [f"[{_format_hms_short(ts)}] {' '.join(parts)}" for ts, parts in buckets]
    full_text = "\n".join(lines)
    if len(full_text) <= max_chars:
        return full_text

    # Trim each bucket evenly so the entire video timeline stays covered without exceeding max_chars.
    per_line_budget = max(48, (max_chars // len(lines)) - 12)
    compact_lines: list[str] = []
    for ts, parts in buckets:
        body = " ".join(parts)
        if len(body) > per_line_budget:
            body = body[: per_line_budget - 1].rstrip() + "…"
        compact_lines.append(f"[{_format_hms_short(ts)}] {body}")
    return "\n".join(compact_lines)[:max_chars]


def _pick_caption_url(info: dict, *, language: str = "auto") -> str | None:
    video_lang = (info.get("language") or "").strip().lower()
    if language == "id":
        lang_order = ["id", "id-orig", "en", "en-orig"]
    elif language == "en":
        lang_order = ["en", "en-orig", "id", "id-orig"]
    else:
        lang_order = []
        if video_lang:
            lang_order.extend([video_lang, f"{video_lang}-orig"])
        lang_order.extend(["id", "id-orig", "en", "en-orig"])

    def find_json3(tracks: object) -> str | None:
        if not isinstance(tracks, list):
            return None
        for track in tracks:
            if isinstance(track, dict) and track.get("ext") == "json3" and isinstance(track.get("url"), str):
                return track["url"]
        return None

    for source_key in ("subtitles", "automatic_captions"):
        catalog = info.get(source_key)
        if not isinstance(catalog, dict):
            continue
        for code in lang_order:
            url = find_json3(catalog.get(code))
            if url:
                return url
        for code, tracks in catalog.items():
            if isinstance(code, str) and code.endswith("-orig"):
                url = find_json3(tracks)
                if url:
                    return url
        for tracks in catalog.values():
            url = find_json3(tracks)
            if url:
                return url
    return None


def get_youtube_transcript_anchor(url: str, *, language: str = "auto") -> str | None:
    """Best-effort fetch of YouTube's timed captions so Gemini anchors moments to exact timestamps."""
    try:
        import httpx
        from yt_dlp import YoutubeDL

        clean_url = validate_youtube_url(url)
        ffmpeg = find_media_executable("ffmpeg")
        options: dict = {
            "allowed_extractors": ["youtube"],
            "noplaylist": True,
            "skip_download": True,
            "ignore_no_formats_error": True,
            "js_runtimes": {"deno": {}, "node": {}} if shutil.which("node") else {"deno": {}},
            "extractor_args": {"youtube": {"skip": ["hls", "dash"]}},
            "socket_timeout": 15,
            "retries": 1,
            "quiet": True,
        }
        if ffmpeg:
            options["ffmpeg_location"] = ffmpeg
        with YoutubeDL(options) as downloader:
            info = downloader.extract_info(clean_url, download=False)
        if not isinstance(info, dict):
            return None
        caption_url = _pick_caption_url(info, language=language)
        if not caption_url:
            return None
        response = httpx.get(caption_url, timeout=10.0, follow_redirects=True)
        response.raise_for_status()
        payload = json.loads(response.text)
        return parse_youtube_json3_transcript(payload)
    except Exception:
        return None


def _download(url: str, scratch: Path, ffmpeg: str, options: dict) -> Path:
    from yt_dlp import YoutubeDL
    from yt_dlp.postprocessor.ffmpeg import FFmpegPostProcessor
    from yt_dlp.utils import DownloadError

    # The ranged downloader checks FFmpeg availability outside the YoutubeDL instance.
    location = FFmpegPostProcessor._ffmpeg_location.set(ffmpeg)
    try:
        dl_options: dict = {
            "allowed_extractors": _allowed_extractors_for(url),
            "noplaylist": True,
            "match_filter": _require_video_on_demand,
            "ffmpeg_location": ffmpeg,
            "outtmpl": str(scratch / "source.%(ext)s"),
            "js_runtimes": {"deno": {}, "node": {}} if shutil.which("node") else {"deno": {}},
            "socket_timeout": 15,
            "retries": 2,
            "extractor_retries": 1,
            "fragment_retries": 2,
            "quiet": True,
            "noprogress": True,
            **options,
        }
        if detect_video_platform(url) == "youtube":
            dl_options["extractor_args"] = {"youtube": {"skip": ["hls", "dash"]}}
        with YoutubeDL(dl_options) as downloader:
            downloader.extract_info(url, download=True)
    except DownloadError as exc:
        raise RuntimeError(f"Media tidak dapat diunduh. {exc}") from exc
    finally:
        FFmpegPostProcessor._ffmpeg_location.reset(location)

    downloads = list(scratch.glob("source.*"))
    if len(downloads) != 1 or not downloads[0].is_file() or not downloads[0].stat().st_size:
        raise RuntimeError("Unduhan tidak menghasilkan satu file media yang valid.")
    return downloads[0]


def extract_segment_audio(segment: Path, destination: Path) -> None:
    ffmpeg = media_executable("ffmpeg")
    destination = destination.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)

    with TemporaryDirectory(dir=destination.parent) as directory:
        audio = Path(directory) / "audio.wav"
        run_process(
            [ffmpeg, "-v", "error", "-i", str(segment), "-map", "0:a:0", "-af", "aresample=async=1:first_pts=0",
             "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", str(audio)],
            "Audio video tidak dapat diekstrak",
        )
        audio.replace(destination)


def compress_audio_for_proofread(audio_wav: Path, destination: Path) -> None:
    ffmpeg = media_executable("ffmpeg")
    destination = destination.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as directory:
        mp3 = Path(directory) / "audio.mp3"
        run_process(
            [ffmpeg, "-v", "error", "-i", str(audio_wav), "-ac", "1", "-ar", "16000", "-b:a", "32k", str(mp3)],
            "Audio tidak dapat dikompresi untuk koreksi subtitle",
        )
        mp3.replace(destination)


def download_source_audio(url: str, destination: Path) -> None:
    """Download audio-only track and convert to 16kHz mono PCM WAV (used for Twitch VODs)."""
    url = validate_video_url(url)
    ffmpeg = media_executable("ffmpeg")
    destination = destination.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as directory:
        media = _download(url, Path(directory), ffmpeg, {
            "format": "bestaudio/best",
        })
        extract_segment_audio(media, destination)


def download_segment(url: str, start: float, end: float, output_path: Path) -> None:
    url = validate_video_url(url)
    if not math.isfinite(start) or not math.isfinite(end) or not 0 <= start < end:
        raise ValueError("Rentang waktu klip tidak valid.")
    ffmpeg = media_executable("ffmpeg")
    destination = output_path.resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)

    def download_range(info: dict, _) -> list[dict[str, float]]:
        duration = info.get("duration")
        if type(duration) in (int, float) and not is_clip_range(
            start, min(end, duration), duration, max_duration=240,
        ):
            raise ValueError("Rentang waktu klip tidak valid untuk durasi video.")
        return [{"start_time": start, "end_time": end}]

    fmt = (
        "bestvideo[height<=1440][protocol=https]+bestaudio[protocol=https]"
        "/bestvideo[height<=1080][protocol=https]+bestaudio[protocol=https]"
        "/best[height<=1080][protocol=https][ext=mp4]"
        if detect_video_platform(url) == "youtube"
        else "bestvideo[height<=1440]+bestaudio/bestvideo[height<=1080]+bestaudio/best[height<=1080]/best"
    )
    with TemporaryDirectory(dir=destination.parent) as directory:
        segment = _download(url, Path(directory), ffmpeg, {
            "format": fmt,
            "merge_output_format": "mp4",
            "download_ranges": download_range,
            "force_keyframes_at_cuts": True,
            "external_downloader_args": {
                "ffmpeg_i": ["-seekable", "1", "-rw_timeout", "15000000"],
                "ffmpeg_o": ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-threads", "4", "-c:a", "aac"],
            },
        })
        segment.replace(destination)
