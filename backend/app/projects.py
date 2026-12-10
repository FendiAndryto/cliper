from collections.abc import Callable
from email import policy as email_policy
from email.parser import BytesParser
import inspect
import json
import logging
from pathlib import Path
import re
import shutil
from tempfile import TemporaryDirectory
from typing import Literal
from uuid import NAMESPACE_URL, uuid4, uuid5

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from . import pipeline
from .db import Database
from .models import AppSettings, ClipBranding, ClipEditPlan, RenderEngine
from .pipeline.analysis import GeminiAnalysisError
from .pipeline.audio_fx import BUILTIN_BGM, bgm_dir
from .pipeline.ingest import (
    download_source_audio as _DEFAULT_DOWNLOAD_SOURCE_AUDIO,
    get_rich_video_metadata as _DEFAULT_GET_RICH_METADATA,
    get_video_duration as _DEFAULT_GET_VIDEO_DURATION,
    get_video_metadata as _DEFAULT_GET_VIDEO_METADATA,
    get_youtube_transcript_anchor as _DEFAULT_GET_TRANSCRIPT_ANCHOR,
)
from .pipeline.process import MediaToolUnavailable
from .pipeline.remotion import RemotionRenderError
from .worker import JobError, update_job

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/projects")
clips_router = APIRouter(prefix="/api/clips")
audio_router = APIRouter(prefix="/api/audio")
_MAX_BGM_UPLOAD_BYTES = 20 * 1024 * 1024
_MAX_THUMBNAIL_UPLOAD_BYTES = 10 * 1024 * 1024

_INVALID_FILENAME_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_WHITESPACE_RUN = re.compile(r"\s+")
_WINDOWS_RESERVED_NAMES = {
    "CON", "PRN", "AUX", "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_MAX_FILENAME_STEM_LENGTH = 100
_TRAILING_HASHTAGS = re.compile(r"(?:\s+#[\w\u00C0-\u024F]+)+\s*$")
_MAX_SOURCE_CREDIT_LABEL = 32


def build_source_credit_text(channel_name: str | None, channel_handle: str | None) -> str | None:
    """Build compact on-screen attribution like 'Cr: YT / Deddy Corbuzier'."""
    label = " ".join((channel_name or channel_handle or "").split())
    if not label:
        return None
    if len(label) > _MAX_SOURCE_CREDIT_LABEL:
        label = label[: _MAX_SOURCE_CREDIT_LABEL - 1].rstrip(" .,-_") + "…"
    return f"Cr: YT / {label}"


def format_caption_with_credit(
    social_caption: str | None,
    *,
    channel_handle: str | None = None,
    channel_name: str | None = None,
    source_title: str | None = None,
) -> str | None:
    """Append YouTube source attribution (@handle & episode title) before trailing hashtags."""
    raw = (social_caption or "").strip()
    if raw and "Source / Full Video:" in raw:
        return raw

    source_ref = " ".join((channel_handle or channel_name or "").split())
    episode = " ".join((source_title or "").split())
    credit_lines: list[str] = []
    if source_ref:
        credit_lines.append(f"Source / Full Video: {source_ref} (YouTube)")
    if episode:
        credit_lines.append(f"Episode: {episode}")

    if not credit_lines:
        return raw or None

    body = raw
    hashtags = ""
    if raw:
        match = _TRAILING_HASHTAGS.search(raw)
        if match:
            body = raw[: match.start()].rstrip()
            hashtags = " ".join(match.group(0).split())

    sections = [section for section in (body, "\n".join(credit_lines), hashtags) if section]
    return "\n\n".join(sections)


def build_clip_filename(
    title: str | None,
    clip_id: str,
    *,
    used_names: set[str] | None = None,
) -> str:
    """Turn a generated clip title into a safe, human-readable .mp4 filename."""
    fallback_stem = f"clip-{clip_id[:8]}"
    raw = (title or "").strip()
    if raw.lower().endswith(".mp4"):
        raw = raw[:-4]
    cleaned = _INVALID_FILENAME_CHARS.sub(" ", raw)
    cleaned = _WHITESPACE_RUN.sub(" ", cleaned).strip(" .")
    if len(cleaned) > _MAX_FILENAME_STEM_LENGTH:
        truncated = cleaned[:_MAX_FILENAME_STEM_LENGTH]
        if " " in truncated and truncated.rfind(" ") >= _MAX_FILENAME_STEM_LENGTH // 2:
            truncated = truncated[:truncated.rfind(" ")]
        cleaned = truncated.strip(" .-_")
    stem = cleaned or fallback_stem
    if stem.upper() in _WINDOWS_RESERVED_NAMES:
        stem = f"{stem} ({clip_id[:8]})"

    candidate = f"{stem}.mp4"
    if used_names is not None:
        suffix = 2
        while candidate.lower() in used_names:
            candidate = f"{stem} ({suffix}).mp4"
            suffix += 1
        used_names.add(candidate.lower())
    return candidate


DurationPreset = Literal["auto", "short", "standard", "long"]
ClipLanguage = Literal["auto", "id", "en"]
ProjectMode = Literal["draft", "auto"]


class ProjectInput(BaseModel):
    url: str = Field(max_length=2048)
    max_clips: int = Field(default=3, ge=1, le=10)
    duration_preset: DurationPreset = "auto"
    language: ClipLanguage = "auto"
    mode: ProjectMode = "auto"


class RenderDraftsInput(BaseModel):
    draft_ids: list[str] = Field(min_length=1, max_length=20)
    render_engine: RenderEngine | None = None


class DiscoverMoreInput(BaseModel):
    count: int = Field(default=8, ge=3, le=15)


class MergeDraftsInput(BaseModel):
    draft_ids: list[str] = Field(min_length=2, max_length=10)
    title: str | None = Field(default=None, max_length=120)


class UpdateDraftInput(BaseModel):
    start_s: float | None = Field(default=None, ge=0)
    end_s: float | None = Field(default=None, gt=0)
    title: str | None = Field(default=None, max_length=120)


def _draft_id(project_id: str, index: int) -> str:
    return uuid5(NAMESPACE_URL, f"cliper:{project_id}:{index}").hex


def _build_watch_url_at(source_url: str, start_sec: float) -> str:
    sec = max(0, int(round(start_sec)))
    if "youtube.com/watch" in source_url:
        sep = "&" if "?" in source_url else "?"
        return f"{source_url}{sep}t={sec}s"
    if "twitch.tv/videos/" in source_url:
        hours, rem = divmod(sec, 3600)
        minutes, secs = divmod(rem, 60)
        return f"{source_url}?t={hours}h{minutes}m{secs}s"
    return source_url


def _extract_twitch_snippet(transcript_path: Path, start_sec: float, end_sec: float, *, max_chars: int = 280) -> str | None:
    if not transcript_path.is_file():
        return None
    try:
        data = json.loads(transcript_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    segments = data.get("segments") or []
    parts = [
        str(seg.get("text") or "").strip()
        for seg in segments
        if isinstance(seg, dict)
        and float(seg.get("end", 0)) >= start_sec - 2.0
        and float(seg.get("start", 0)) <= end_sec + 2.0
        and str(seg.get("text") or "").strip()
    ]
    if not parts:
        return None
    combined = " ".join(parts)
    if len(combined) <= max_chars:
        return combined
    cut = combined[:max_chars].rsplit(" ", 1)[0].rstrip(" ,.;:-")
    return (cut or combined[:max_chars]) + "…"


def _load_project_drafts(
    project_dir: Path,
    project_id: str,
    source_url: str,
    rendered_clip_ids: set[str],
) -> list[dict]:
    moments_path = project_dir / "moments.json"
    if not moments_path.is_file():
        return []
    try:
        raw_moments = json.loads(moments_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw_moments, list):
        return []

    anchor_path = project_dir / "transcript_anchor.txt"
    anchor_text = anchor_path.read_text(encoding="utf-8") if anchor_path.is_file() else None
    twitch_transcript_path = project_dir / "transcript.json"

    drafts: list[dict] = []
    for idx, moment in enumerate(raw_moments):
        if not isinstance(moment, dict) or "start" not in moment or "end" not in moment:
            continue
        start_s = float(moment["start"])
        end_s = float(moment["end"])
        if end_s <= start_s:
            continue
        did = str(moment.get("id") or _draft_id(project_id, idx))
        snippet = moment.get("snippet")
        if not snippet and anchor_text:
            snippet = pipeline.extract_transcript_snippet(anchor_text, start_s, end_s)
        if not snippet and twitch_transcript_path.is_file():
            snippet = _extract_twitch_snippet(twitch_transcript_path, start_s, end_s)
        score = round(float(moment.get("score") or 0))
        drafts.append({
            "id": did,
            "title": str(moment.get("title") or f"Momen #{idx + 1}"),
            "start_s": start_s,
            "end_s": end_s,
            "duration_s": round(end_s - start_s, 1),
            "score": score,
            "viral_score": {
                "overall": score,
                "hook": moment.get("hook_score"),
                "pacing": moment.get("pacing_score"),
                "value_or_emotion": moment.get("value_score"),
                "reasoning": moment.get("reasoning"),
            },
            "category": moment.get("category"),
            "hook_text": moment.get("hook_text"),
            "summary": moment.get("summary"),
            "snippet": snippet,
            "reasoning": moment.get("reasoning"),
            "recommended_layout": moment.get("recommended_layout"),
            "social_caption": moment.get("social_caption"),
            "watch_url": _build_watch_url_at(source_url, start_s),
            "rendered": did in rendered_clip_ids,
            "clip_id": did if did in rendered_clip_ids else None,
        })
    return drafts


def _clip_thumbnail_path(project_dir: Path, clip_id: str) -> Path:
    return project_dir / "thumbnails" / f"{clip_id}.jpg"


def _read_metadata_thumbnail(project_dir: Path) -> str | None:
    meta_path = project_dir / "metadata.json"
    if not meta_path.is_file():
        return None
    try:
        data = json.loads(meta_path.read_text(encoding="utf-8"))
        thumb = data.get("thumbnail")
        return thumb if isinstance(thumb, str) and thumb.startswith(("http://", "https://")) else None
    except (OSError, ValueError):
        return None


def _build_thumbnail_filename(title: str | None, clip_id: str) -> str:
    mp4_name = build_clip_filename(title, clip_id)
    stem = mp4_name[:-4] if mp4_name.lower().endswith(".mp4") else mp4_name
    return f"{stem} - Cover.jpg"


def _try_generate_clip_thumbnail(mp4_path: Path, plan: ClipEditPlan, project_dir: Path) -> Path | None:
    if not mp4_path.is_file() or not _is_mp4_file(mp4_path):
        return None
    thumb_path = _clip_thumbnail_path(project_dir, plan.clip_id)
    try:
        pipeline.generate_clip_thumbnail(mp4_path, plan, thumb_path)
        return thumb_path if thumb_path.is_file() else None
    except Exception:
        logger.warning("Auto clip thumbnail generation failed for clip %s", plan.clip_id, exc_info=True)
        return None


def _count_project_drafts(project_dir: Path) -> int:
    moments_path = project_dir / "moments.json"
    if not moments_path.is_file():
        return 0
    try:
        raw = json.loads(moments_path.read_text(encoding="utf-8"))
        return len(raw) if isinstance(raw, list) else 0
    except (OSError, ValueError):
        return 0


def read_project(db: Database, project_id: str) -> dict:
    with db.connect() as connection:
        project = connection.execute(
            """SELECT p.*, j.id AS job_id, j.action AS job_action, j.stage, j.progress, j.detail AS stage_detail
               FROM projects p JOIN jobs j ON j.project_id = p.id
               WHERE p.id = ? ORDER BY j.rowid DESC LIMIT 1""",
            (project_id,),
        ).fetchone()
        if project is None:
            raise HTTPException(404, "Project tidak ditemukan.")
        clip_rows = connection.execute(
            "SELECT id, plan_json, output_path FROM clips WHERE project_id = ? ORDER BY rowid",
            (project_id,),
        ).fetchall()

    project_dir = db.path.parent / "projects" / project_id
    clips = []
    used_names: set[str] = set()
    rendered_clip_ids: set[str] = set()
    source_title = project["title"]
    channel_name = project["channel_name"]
    channel_handle = project["channel_handle"]
    source_thumbnail = project["thumbnail"] or _read_metadata_thumbnail(project_dir)
    for row in clip_rows:
        rendered_clip_ids.add(row["id"])
        plan = json.loads(row["plan_json"])
        media_url = f"/api/projects/{project_id}/clips/{row['id']}/video"
        output_file = Path(row["output_path"])
        version_qs = f"v={int(output_file.stat().st_mtime_ns)}" if output_file.is_file() else ""
        play_url = f"{media_url}?{version_qs}" if version_qs else media_url
        download_url = f"{media_url}?download=true&{version_qs}" if version_qs else f"{media_url}?download=true"
        thumb_file = _clip_thumbnail_path(project_dir, row["id"])
        has_thumb = thumb_file.is_file() or (output_file.is_file() and _is_mp4_file(output_file))
        thumb_base = f"/api/projects/{project_id}/clips/{row['id']}/thumbnail"
        thumb_qs = (
            f"v={int(thumb_file.stat().st_mtime_ns)}"
            if thumb_file.is_file()
            else version_qs
        )
        thumbnail_url = (f"{thumb_base}?{thumb_qs}" if thumb_qs else thumb_base) if has_thumb else None
        thumbnail_download_url = (
            (f"{thumb_base}?download=true&{thumb_qs}" if thumb_qs else f"{thumb_base}?download=true")
            if has_thumb
            else None
        )
        viral = plan.get("viral_score") or {}
        hook_overlay = plan.get("hook_overlay") or {}
        layout = plan.get("layout") or {}
        captions = plan.get("captions") or {}
        filename = build_clip_filename(plan.get("title"), row["id"], used_names=used_names)
        formatted_caption = format_caption_with_credit(
            plan.get("social_caption"),
            channel_handle=channel_handle,
            channel_name=channel_name,
            source_title=source_title,
        )
        clips.append({
            "id": row["id"],
            "title": plan["title"],
            "filename": filename,
            "start_s": plan["source_start"],
            "end_s": plan["source_end"],
            "score": viral.get("overall", 0),
            "category": plan.get("category"),
            "hook_text": hook_overlay.get("text") if hook_overlay.get("enabled") else None,
            "reasoning": viral.get("reasoning"),
            "viral_score": viral,
            "content_type": plan.get("content_type"),
            "layout_mode": layout.get("mode"),
            "subtitle_preset": captions.get("preset"),
            "social_caption": formatted_caption,
            "play_url": play_url,
            "download_url": download_url,
            "thumbnail_url": thumbnail_url,
            "thumbnail_download_url": thumbnail_download_url,
        })
    drafts = _load_project_drafts(project_dir, project_id, project["source_url"], rendered_clip_ids)
    return {
        "id": project_id,
        "url": project["source_url"],
        "source_title": source_title,
        "channel_name": channel_name,
        "channel_handle": channel_handle,
        "thumbnail": source_thumbnail,
        "duration": project["duration"],
        "status": project["status"],
        "mode": project["mode"] or "auto",
        "max_clips": int(project["max_clips"] or 3),
        "duration_preset": project["duration_preset"] or "auto",
        "language": project["language"] or "auto",
        "created_at": project["created_at"],
        "job_id": project["job_id"],
        "job_action": project["job_action"] or "full",
        "stage": project["stage"],
        "stage_detail": project["stage_detail"],
        "progress": project["progress"],
        "error": project["error"],
        "drafts": drafts,
        "clips": clips,
    }


def list_projects(db: Database, *, limit: int = 50) -> list[dict]:
    with db.connect() as connection:
        rows = connection.execute(
            """SELECT p.id, p.source_url, p.title, p.channel_name, p.channel_handle, p.thumbnail,
                      p.status, p.mode, p.max_clips, p.duration_preset, p.language,
                      p.error, p.created_at, p.updated_at,
                      (SELECT j.stage FROM jobs j WHERE j.project_id = p.id ORDER BY j.rowid DESC LIMIT 1) AS stage,
                      (SELECT j.progress FROM jobs j WHERE j.project_id = p.id ORDER BY j.rowid DESC LIMIT 1) AS progress,
                      (SELECT COUNT(*) FROM clips c WHERE c.project_id = p.id) AS clip_count
               FROM projects p
               ORDER BY p.created_at DESC, p.rowid DESC
               LIMIT ?""",
            (limit,),
        ).fetchall()
    projects_root = db.path.parent / "projects"
    return [
        {
            "id": row["id"],
            "url": row["source_url"],
            "source_title": row["title"],
            "channel_name": row["channel_name"],
            "channel_handle": row["channel_handle"],
            "thumbnail": row["thumbnail"] or _read_metadata_thumbnail(projects_root / row["id"]),
            "status": row["status"],
            "mode": row["mode"] or "auto",
            "stage": row["stage"] or "queued",
            "progress": int(row["progress"] or 0),
            "max_clips": int(row["max_clips"] or 3),
            "duration_preset": row["duration_preset"] or "auto",
            "language": row["language"] or "auto",
            "clip_count": int(row["clip_count"] or 0),
            "draft_count": _count_project_drafts(projects_root / row["id"]),
            "created_at": row["created_at"],
            "error": row["error"],
        }
        for row in rows
    ]


@router.get("")
def get_projects(request: Request) -> list[dict]:
    return list_projects(request.app.state.db)


@router.post("/from-url", status_code=202)
def create_project(payload: ProjectInput, request: Request) -> dict:
    try:
        url = pipeline.validate_video_url(payload.url)
    except ValueError as error:
        raise HTTPException(422, "Masukkan URL video YouTube atau Twitch publik yang valid.") from error

    project_id, job_id = uuid4().hex, uuid4().hex
    action = "discover" if payload.mode == "draft" else "full"
    db = request.app.state.db
    with db.connect() as connection:
        connection.execute(
            """INSERT INTO projects (id, source_url, status, mode, max_clips, duration_preset, language)
               VALUES (?, ?, 'queued', ?, ?, ?, ?)""",
            (project_id, url, payload.mode, payload.max_clips, payload.duration_preset, payload.language),
        )
        connection.execute(
            "INSERT INTO jobs (id, project_id, status, action) VALUES (?, ?, 'queued', ?)",
            (job_id, project_id, action),
        )
    request.app.state.worker.wake()
    return read_project(db, project_id)


@router.delete("/{project_id}", status_code=204)
def delete_project(project_id: str, request: Request) -> None:
    db = request.app.state.db
    with db.connect() as connection:
        row = connection.execute(
            "SELECT status FROM projects WHERE id = ?",
            (project_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Project tidak ditemukan.")
        if row["status"] == "running":
            raise HTTPException(409, "Proyek sedang diproses. Tunggu hingga selesai sebelum menghapus.")
        connection.execute("DELETE FROM projects WHERE id = ?", (project_id,))
    project_dir = db.path.parent / "projects" / project_id
    if project_dir.exists():
        shutil.rmtree(project_dir, ignore_errors=True)


@router.get("/{project_id}")
def get_project(project_id: str, request: Request) -> dict:
    return read_project(request.app.state.db, project_id)


@router.post("/{project_id}/retry", status_code=202)
def retry_project(project_id: str, request: Request) -> dict:
    db = request.app.state.db
    with db.connect() as connection:
        prev_job = connection.execute(
            "SELECT action, payload_json FROM jobs WHERE project_id = ? ORDER BY rowid DESC LIMIT 1",
            (project_id,),
        ).fetchone()
        updated = connection.execute(
            """UPDATE projects SET status = 'queued', error = NULL, updated_at = CURRENT_TIMESTAMP
               WHERE id = ? AND status = 'failed'""",
            (project_id,),
        )
        if updated.rowcount:
            action = (prev_job["action"] if prev_job else None) or "full"
            payload_json = prev_job["payload_json"] if prev_job else None
            connection.execute(
                "INSERT INTO jobs (id, project_id, status, action, payload_json) VALUES (?, ?, 'queued', ?, ?)",
                (uuid4().hex, project_id, action, payload_json),
            )
        else:
            if not connection.execute("SELECT 1 FROM projects WHERE id = ?", (project_id,)).fetchone():
                raise HTTPException(404, "Project tidak ditemukan.")
    request.app.state.worker.wake()
    return read_project(db, project_id)


@router.post("/{project_id}/drafts/render", status_code=202)
def render_project_drafts(project_id: str, payload: RenderDraftsInput, request: Request) -> dict:
    db = request.app.state.db
    with db.connect() as connection:
        row = connection.execute(
            "SELECT id, source_url, status FROM projects WHERE id = ?",
            (project_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Project tidak ditemukan.")
        if row["status"] in ("queued", "running"):
            raise HTTPException(409, "Proyek sedang diproses. Tunggu hingga selesai sebelum merender draft baru.")

    project_dir = db.path.parent / "projects" / project_id
    drafts = _load_project_drafts(project_dir, project_id, row["source_url"], set())
    known_ids = {draft["id"] for draft in drafts}
    selected_ids: list[str] = []
    for raw_id in payload.draft_ids:
        if raw_id in known_ids and raw_id not in selected_ids:
            selected_ids.append(raw_id)
    if not selected_ids:
        raise HTTPException(422, "Pilih minimal satu draft momen yang valid.")

    job_payload = json.dumps(
        {"draft_ids": selected_ids, "render_engine": payload.render_engine},
        ensure_ascii=False,
    )
    with db.connect() as connection:
        connection.execute(
            """UPDATE projects SET status = 'queued', error = NULL, updated_at = CURRENT_TIMESTAMP
               WHERE id = ?""",
            (project_id,),
        )
        connection.execute(
            """INSERT INTO jobs (id, project_id, status, action, payload_json)
               VALUES (?, ?, 'queued', 'render_drafts', ?)""",
            (uuid4().hex, project_id, job_payload),
        )
    request.app.state.worker.wake()
    return read_project(db, project_id)


@router.post("/{project_id}/drafts/discover-more", status_code=202)
def discover_more_drafts(
    project_id: str,
    request: Request,
    payload: DiscoverMoreInput | None = None,
) -> dict:
    db = request.app.state.db
    with db.connect() as connection:
        row = connection.execute(
            "SELECT id, status FROM projects WHERE id = ?",
            (project_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Project tidak ditemukan.")
        if row["status"] in ("queued", "running"):
            raise HTTPException(409, "Proyek sedang diproses. Tunggu hingga selesai sebelum mencari momen baru.")

        count = payload.count if payload is not None else 8
        job_payload = json.dumps({"count": count}, ensure_ascii=False)
        connection.execute(
            """UPDATE projects SET status = 'queued', error = NULL, updated_at = CURRENT_TIMESTAMP
               WHERE id = ?""",
            (project_id,),
        )
        connection.execute(
            """INSERT INTO jobs (id, project_id, status, action, payload_json)
               VALUES (?, ?, 'queued', 'discover_more', ?)""",
            (uuid4().hex, project_id, job_payload),
        )
    request.app.state.worker.wake()
    return read_project(db, project_id)


def _load_pinned_moments(project_dir: Path, project_id: str) -> list[dict]:
    moments_path = project_dir / "moments.json"
    if not moments_path.is_file():
        return []
    try:
        raw = json.loads(moments_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    pinned: list[dict] = []
    for idx, item in enumerate(raw):
        if not isinstance(item, dict):
            continue
        entry = dict(item)
        if not entry.get("id"):
            entry["id"] = _draft_id(project_id, idx)
        pinned.append(entry)
    return pinned


@router.post("/{project_id}/drafts/merge")
def merge_project_drafts(project_id: str, payload: MergeDraftsInput, request: Request) -> dict:
    db = request.app.state.db
    with db.connect() as connection:
        row = connection.execute(
            "SELECT id, status, duration FROM projects WHERE id = ?",
            (project_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "Project tidak ditemukan.")
    if row["status"] in ("queued", "running"):
        raise HTTPException(409, "Tunggu proses selesai sebelum menggabungkan draft.")

    project_dir = db.path.parent / "projects" / project_id
    moments = _load_pinned_moments(project_dir, project_id)
    wanted = set(payload.draft_ids)
    selected = [m for m in moments if str(m.get("id")) in wanted]
    if len(selected) < 2:
        raise HTTPException(422, "Pilih minimal 2 draft yang valid untuk digabungkan.")

    merged_start = min(float(m["start"]) for m in selected)
    merged_end = max(float(m["end"]) for m in selected)
    merged_dur = merged_end - merged_start
    if merged_dur <= 0:
        raise HTTPException(422, "Rentang waktu gabungan tidak valid.")
    if merged_dur > 180.5:
        raise HTTPException(
            422,
            f"Rentang gabungan terlalu panjang ({merged_dur:.0f} detik). Maksimal 1 klip adalah 180 detik (3 menit).",
        )

    ordered = sorted(selected, key=lambda m: float(m["start"]))
    best = max(selected, key=lambda m: (float(m.get("score") or 0), float(m["end"]) - float(m["start"])))
    merged_title = (payload.title or "").strip() or str(best.get("title") or "Klip Gabungan")

    summaries: list[str] = []
    for item in ordered:
        s = str(item.get("summary") or "").strip()
        if s and s not in summaries:
            summaries.append(s)
    combined_summary = " ".join(summaries)[:240] if summaries else best.get("summary")

    merged_entry = {
        **best,
        "id": uuid4().hex,
        "start": round(merged_start, 3),
        "end": round(merged_end, 3),
        "title": merged_title,
        "summary": combined_summary,
        "snippet": None,
        "user_adjusted": True,
    }

    first_idx = next(i for i, m in enumerate(moments) if str(m.get("id")) in wanted)
    remaining = [m for m in moments if str(m.get("id")) not in wanted]
    insert_pos = min(first_idx, len(remaining))
    remaining.insert(insert_pos, merged_entry)
    write_checkpoint(project_dir / "moments.json", remaining)
    return read_project(db, project_id)


@router.patch("/{project_id}/drafts/{draft_id}")
def update_project_draft(project_id: str, draft_id: str, payload: UpdateDraftInput, request: Request) -> dict:
    db = request.app.state.db
    with db.connect() as connection:
        row = connection.execute(
            "SELECT id, status, duration FROM projects WHERE id = ?",
            (project_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "Project tidak ditemukan.")
    if row["status"] in ("queued", "running"):
        raise HTTPException(409, "Tunggu proses selesai sebelum mengubah draft.")

    project_dir = db.path.parent / "projects" / project_id
    moments = _load_pinned_moments(project_dir, project_id)
    target = next((m for m in moments if str(m.get("id")) == draft_id), None)
    if target is None:
        raise HTTPException(404, "Draft tidak ditemukan.")

    new_start = float(payload.start_s) if payload.start_s is not None else float(target["start"])
    new_end = float(payload.end_s) if payload.end_s is not None else float(target["end"])
    source_dur = float(row["duration"]) if row["duration"] is not None else None
    if source_dur is not None:
        new_end = min(new_end, source_dur)
    if new_end <= new_start:
        raise HTTPException(422, "Waktu akhir harus lebih besar dari waktu mulai.")
    span = new_end - new_start
    if span < 5.0:
        raise HTTPException(422, "Durasi draft minimal 5 detik.")
    if span > 180.5:
        raise HTTPException(422, "Durasi 1 klip maksimal 180 detik (3 menit).")

    target["start"] = round(new_start, 3)
    target["end"] = round(new_end, 3)
    if payload.title is not None and payload.title.strip():
        target["title"] = payload.title.strip()
    target["snippet"] = None
    target["user_adjusted"] = True
    write_checkpoint(project_dir / "moments.json", moments)
    return read_project(db, project_id)


@router.get("/{project_id}/clips/{clip_id}/video")
def get_clip_video(project_id: str, clip_id: str, request: Request, download: bool = False):
    with request.app.state.db.connect() as connection:
        clip_rows = connection.execute(
            "SELECT id, plan_json, output_path FROM clips WHERE project_id = ? ORDER BY rowid",
            (project_id,),
        ).fetchall()
    used_names: set[str] = set()
    selected_path: str | None = None
    download_filename: str | None = None
    for row in clip_rows:
        try:
            title = json.loads(row["plan_json"]).get("title")
        except (TypeError, ValueError):
            title = None
        candidate_name = build_clip_filename(title, row["id"], used_names=used_names)
        if row["id"] == clip_id:
            selected_path = row["output_path"]
            download_filename = candidate_name
            break
    if selected_path is None or download_filename is None or not Path(selected_path).is_file():
        raise HTTPException(404, "File klip tidak ditemukan.")
    return FileResponse(
        selected_path,
        media_type="video/mp4",
        filename=download_filename,
        content_disposition_type="attachment" if download else "inline",
        headers={"Cache-Control": "no-cache"},
    )


@router.get("/{project_id}/clips/{clip_id}/thumbnail")
def get_clip_thumbnail(project_id: str, clip_id: str, request: Request, download: bool = False):
    db = request.app.state.db
    with db.connect() as connection:
        row = connection.execute(
            "SELECT id, plan_json, output_path FROM clips WHERE id = ? AND project_id = ?",
            (clip_id, project_id),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "Klip tidak ditemukan.")

    project_dir = db.path.parent / "projects" / project_id
    thumb_path = _clip_thumbnail_path(project_dir, clip_id)
    plan = ClipEditPlan.model_validate_json(row["plan_json"])
    if not thumb_path.is_file():
        generated = _try_generate_clip_thumbnail(Path(row["output_path"]), plan, project_dir)
        if generated is None or not generated.is_file():
            raise HTTPException(404, "Thumbnail klip belum tersedia.")
        thumb_path = generated

    raw_head = thumb_path.read_bytes()[:8]
    is_png = raw_head.startswith(b"\x89PNG\r\n\x1a\n")
    media_type = "image/png" if is_png else "image/jpeg"
    download_name = _build_thumbnail_filename(plan.title, clip_id)
    if is_png and download_name.lower().endswith(".jpg"):
        download_name = download_name[:-4] + ".png"

    return FileResponse(
        thumb_path,
        media_type=media_type,
        filename=download_name,
        content_disposition_type="attachment" if download else "inline",
        headers={"Cache-Control": "no-cache"},
    )


@clips_router.put("/{clip_id}/thumbnail")
async def upload_clip_thumbnail(clip_id: str, request: Request) -> dict:
    db = request.app.state.db
    row, _plan = _load_clip_record(db, clip_id)
    content_type = request.headers.get("content-type", "")
    read_limit = _MAX_THUMBNAIL_UPLOAD_BYTES + (
        64 * 1024 if content_type.lower().startswith("multipart/form-data") else 0
    )
    raw = await _read_bounded_body(request, read_limit)
    if content_type.lower().startswith("multipart/form-data"):
        _, data = _extract_multipart_file(content_type, raw)
    else:
        data = raw

    if not data:
        raise HTTPException(422, "File thumbnail kosong.")
    if len(data) > _MAX_THUMBNAIL_UPLOAD_BYTES:
        raise HTTPException(413, "Ukuran thumbnail maksimal 10 MB.")
    is_jpeg = data[:3] == b"\xff\xd8\xff"
    is_png = data[:8] == b"\x89PNG\r\n\x1a\n"
    if not (is_jpeg or is_png):
        raise HTTPException(422, "Format thumbnail harus JPG atau PNG.")

    project_dir = db.path.parent / "projects" / row["project_id"]
    thumb_path = _clip_thumbnail_path(project_dir, clip_id)
    thumb_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = thumb_path.with_suffix(".tmp")
    tmp_path.write_bytes(data)
    tmp_path.replace(thumb_path)
    return _clip_plan_response(db, clip_id)


@clips_router.post("/{clip_id}/thumbnail/auto")
def regenerate_auto_clip_thumbnail(clip_id: str, request: Request) -> dict:
    db = request.app.state.db
    row, plan = _load_clip_record(db, clip_id)
    project_dir = db.path.parent / "projects" / row["project_id"]
    output_path = Path(row["output_path"])
    if not output_path.is_file() or not _is_mp4_file(output_path):
        raise HTTPException(404, "Video klip belum tersedia untuk auto-thumbnail.")
    generated = _try_generate_clip_thumbnail(output_path, plan, project_dir)
    if generated is None:
        raise HTTPException(500, "Gagal membuat ulang auto-thumbnail klip.")
    return _clip_plan_response(db, clip_id)


def _load_clip_record(db: Database, clip_id: str) -> tuple[dict, ClipEditPlan]:
    with db.connect() as connection:
        row = connection.execute(
            """SELECT c.id, c.project_id, c.plan_json, c.output_path,
                      p.source_url, p.duration AS source_duration, p.title AS source_title,
                      p.channel_name, p.channel_handle
               FROM clips c
               JOIN projects p ON p.id = c.project_id
               WHERE c.id = ?""",
            (clip_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(404, "Klip tidak ditemukan.")
    plan = ClipEditPlan.model_validate_json(row["plan_json"])
    return dict(row), plan


def _clip_plan_response(db: Database, clip_id: str) -> dict:
    row, plan = _load_clip_record(db, clip_id)
    project = read_project(db, row["project_id"])
    clip_summary = next((c for c in project["clips"] if c["id"] == clip_id), None)
    return {
        "clip_id": clip_id,
        "project_id": row["project_id"],
        "source_duration": row["source_duration"],
        "clip": clip_summary,
        "plan": plan.model_dump(),
    }


def _recompute_plan_after_edit(existing: ClipEditPlan, updated: ClipEditPlan, source_duration: float | None) -> ClipEditPlan:
    if updated.clip_id != existing.clip_id or updated.project_id != existing.project_id:
        raise HTTPException(422, "clip_id dan project_id tidak boleh diubah.")
    if source_duration is not None and updated.source_end > float(source_duration) + 0.25:
        raise HTTPException(422, "Waktu akhir melebihi durasi video sumber.")
    if (updated.source_end - updated.source_start) > 180.5:
        raise HTTPException(422, "Durasi klip maksimal 180 detik (3 menit).")

    start_shift = updated.source_start - existing.source_start
    new_duration = updated.source_end - updated.source_start

    # If the user trimmed start/end without manually re-shifting words, shift relative word timestamps cleanly.
    words_data = [w.model_dump() for w in updated.captions.words]
    if abs(start_shift) > 1e-3 and updated.captions.words == existing.captions.words:
        shifted: list[dict] = []
        for w in words_data:
            ns = round(w["start"] - start_shift, 4)
            ne = round(w["end"] - start_shift, 4)
            if ne > 0.0 and ns < new_duration:
                cs = max(0.0, ns)
                ce = min(new_duration, ne)
                if ce > cs:
                    shifted.append({**w, "start": cs, "end": ce})
        words_data = shifted
    else:
        clamped: list[dict] = []
        for w in words_data:
            cs = max(0.0, float(w["start"]))
            ce = min(new_duration, float(w["end"]))
            text = " ".join(str(w["word"]).split())
            if ce > cs and text:
                clamped.append({**w, "word": text, "start": round(cs, 4), "end": round(ce, 4)})
        words_data = clamped

    # Recompute keep_segments cleanly according to jump_cut_enabled & new source range.
    if updated.pacing.jump_cut_enabled and words_data:
        abs_words = [
            {
                "word": w["word"],
                "start": updated.source_start + w["start"],
                "end": updated.source_start + w["end"],
                "emphasis": w.get("emphasis", "none"),
            }
            for w in words_data
        ]
        keep_segments = pipeline.compute_keep_segments(
            abs_words,
            updated.source_start,
            updated.source_end,
            min_silence_sec=max(0.4, updated.pacing.min_silence_sec),
            pad_sec=0.18,
        )
    else:
        keep_segments = [{"start": round(updated.source_start, 3), "end": round(updated.source_end, 3)}]

    payload = updated.model_dump()
    payload["captions"]["words"] = words_data
    payload["pacing"]["keep_segments"] = keep_segments
    payload["pacing"]["jump_cut_enabled"] = bool(updated.pacing.jump_cut_enabled and len(keep_segments) > 1)
    if updated.layout.mode != existing.layout.mode:
        # Clear geometry computed for the previous layout mode so export re-analyzes cleanly.
        payload["layout"]["crop_keyframes"] = []
        payload["layout"]["split_regions"] = None
        payload["layout"]["split_windows"] = None
    return ClipEditPlan.model_validate(payload)


@clips_router.get("/{clip_id}/plan")
def get_clip_plan(clip_id: str, request: Request) -> dict:
    return _clip_plan_response(request.app.state.db, clip_id)


@clips_router.put("/{clip_id}/plan")
def update_clip_plan(clip_id: str, payload: ClipEditPlan, request: Request) -> dict:
    db = request.app.state.db
    row, existing = _load_clip_record(db, clip_id)
    cleaned = _recompute_plan_after_edit(existing, payload, row["source_duration"])
    with db.connect() as connection:
        connection.execute(
            "UPDATE clips SET plan_json = ? WHERE id = ?",
            (cleaned.model_dump_json(), clip_id),
        )
    return _clip_plan_response(db, clip_id)


@clips_router.post("/{clip_id}/export")
def export_clip(clip_id: str, request: Request) -> dict:
    db = request.app.state.db
    row, plan = _load_clip_record(db, clip_id)
    project_id = row["project_id"]
    project_dir = db.path.parent / "projects" / project_id
    project_dir.mkdir(parents=True, exist_ok=True)
    old_output = Path(row["output_path"])

    # Determine unique filename matching updated title while excluding this clip's own old filename.
    with db.connect() as connection:
        siblings = connection.execute(
            "SELECT id, plan_json FROM clips WHERE project_id = ? ORDER BY rowid",
            (project_id,),
        ).fetchall()
    used_names: set[str] = set()
    final_filename = build_clip_filename(plan.title, clip_id)
    for sib in siblings:
        try:
            sib_title = json.loads(sib["plan_json"]).get("title")
        except (TypeError, ValueError):
            sib_title = None
        name = build_clip_filename(sib_title, sib["id"], used_names=used_names)
        if sib["id"] == clip_id:
            final_filename = name
    final_output = project_dir / final_filename

    try:
        with TemporaryDirectory(prefix="reexport-", dir=project_dir) as directory:
            segment = Path(directory) / "segment.mp4"
            pipeline.download_segment(row["source_url"], plan.source_start, plan.source_end, segment)

            is_real_video = _is_mp4_file(segment)
            render_plan_obj = plan
            # If user switched layout mode and lacks geometry for that mode, re-analyze frames cleanly.
            needs_layout = is_real_video and (
                (plan.layout.mode == "podcast_split" and not plan.layout.split_regions)
                or (plan.layout.mode == "podcast_auto_switch" and not plan.layout.crop_keyframes)
                or (plan.layout.mode == "gaming_webcam" and not plan.layout.split_regions)
                or (plan.layout.mode == "solo_face_track" and not plan.layout.crop_keyframes)
            )
            if needs_layout:
                rel_audible: list[dict[str, float]] | None = None
                if plan.layout.mode == "podcast_auto_switch":
                    try:
                        seg_wav = Path(directory) / "reexport_audio.wav"
                        pipeline.extract_segment_audio(segment, seg_wav)
                        if _is_wav_file(seg_wav):
                            rel_audible = pipeline.compute_audible_intervals(seg_wav, offset_sec=0.0)
                    except Exception:
                        rel_audible = None
                    if not rel_audible and plan.captions.words:
                        rel_audible = [{"start": w.start, "end": w.end} for w in plan.captions.words]
                analyze_layout_kwargs: dict = {"preferred_mode": plan.layout.mode}
                sig_params = inspect.signature(pipeline.analyze_clip_layout).parameters
                if rel_audible is not None and (
                    "audible_intervals" in sig_params
                    or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_params.values())
                ):
                    analyze_layout_kwargs["audible_intervals"] = rel_audible
                detected = pipeline.analyze_clip_layout(segment, **analyze_layout_kwargs)
                detected.pop("color_theme", None)
                updated_dump = plan.model_dump()
                updated_dump["layout"] = detected
                render_plan_obj = ClipEditPlan.model_validate(updated_dump)

            if is_real_video:
                settings = db.get_settings()
                render_kwargs: dict = {"source_offset": plan.source_start, "data_dir": db.path.parent}
                render_params = inspect.signature(pipeline.render_plan).parameters
                if "render_engine" in render_params or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in render_params.values()
                ):
                    render_kwargs["render_engine"] = settings.render_engine
                pipeline.render_plan(
                    segment,
                    render_plan_obj,
                    final_output,
                    **render_kwargs,
                )
            else:
                moment_stub = {
                    "start": render_plan_obj.source_start,
                    "end": render_plan_obj.source_end,
                    "title": render_plan_obj.title,
                    "score": render_plan_obj.viral_score.overall,
                }
                abs_words = [
                    {
                        "word": w.word,
                        "start": render_plan_obj.source_start + w.start,
                        "end": render_plan_obj.source_start + w.end,
                        "emphasis": w.emphasis,
                    }
                    for w in render_plan_obj.captions.words
                ]
                pipeline.render_clip(segment, abs_words, moment_stub, final_output, source_offset=plan.source_start)
    except MediaToolUnavailable as error:
        raise HTTPException(503, str(error)) from None
    except Exception:
        logger.exception("Clip re-export failed for clip %s", clip_id)
        raise HTTPException(500, "Ekspor ulang klip gagal. Periksa FFmpeg dan koneksi YouTube.") from None

    if old_output != final_output and old_output.is_file():
        try:
            old_output.unlink()
        except OSError:
            pass

    with db.connect() as connection:
        connection.execute(
            "UPDATE clips SET plan_json = ?, output_path = ? WHERE id = ?",
            (render_plan_obj.model_dump_json(), str(final_output), clip_id),
        )
    _try_generate_clip_thumbnail(final_output, render_plan_obj, project_dir)
    return _clip_plan_response(db, clip_id)


def write_checkpoint(path: Path, value) -> None:
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)


def _is_wav_file(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(4) == b"RIFF"
    except OSError:
        return False


def _is_mp4_file(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            header = handle.read(12)
            return len(header) >= 8 and header[4:8] == b"ftyp"
    except OSError:
        return False


@audio_router.get("/library")
def get_audio_library(request: Request) -> dict:
    return pipeline.list_audio_library(request.app.state.db.path.parent)


@audio_router.get("/bgm/{track_id}")
def stream_bgm_track(track_id: str, request: Request):
    path = pipeline.resolve_bgm_path(request.app.state.db.path.parent, track_id)
    if path is None:
        raise HTTPException(404, "Track BGM tidak ditemukan.")
    return FileResponse(path)


async def _read_bounded_body(request: Request, max_bytes: int) -> bytes:
    chunks: list[bytes] = []
    total = 0
    async for chunk in request.stream():
        if not chunk:
            continue
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(413, "Ukuran file BGM maksimal 20 MB.")
        chunks.append(chunk)
    return b"".join(chunks)


def _extract_multipart_file(content_type: str, raw: bytes) -> tuple[str | None, bytes]:
    header = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode("latin-1", errors="ignore")
    message = BytesParser(policy=email_policy.default).parsebytes(header + raw)
    if not message.is_multipart():
        return None, b""
    for part in message.iter_parts():
        part_filename = part.get_filename()
        if part_filename:
            payload = part.get_payload(decode=True)
            return part_filename, payload or b""
    return None, b""


@audio_router.post("/bgm", status_code=201)
async def upload_bgm_track(request: Request, filename: str | None = None) -> dict:
    content_type = request.headers.get("content-type", "")
    # Allow a tiny overhead for multipart boundaries while still capping actual audio at 20 MB.
    read_limit = _MAX_BGM_UPLOAD_BYTES + (64 * 1024 if content_type.lower().startswith("multipart/form-data") else 0)
    raw = await _read_bounded_body(request, read_limit)

    if content_type.lower().startswith("multipart/form-data"):
        extracted_name, data = _extract_multipart_file(content_type, raw)
        resolved_name = extracted_name or filename or request.headers.get("x-filename")
    else:
        resolved_name = filename or request.headers.get("x-filename")
        data = raw

    if not resolved_name:
        raise HTTPException(422, "Nama file BGM tidak valid.")
    try:
        safe_name = pipeline.sanitize_bgm_filename(resolved_name)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    if safe_name in BUILTIN_BGM:
        safe_name = f"custom_{safe_name}"

    if not data:
        raise HTTPException(422, "File BGM kosong.")
    if len(data) > _MAX_BGM_UPLOAD_BYTES:
        raise HTTPException(413, "Ukuran file BGM maksimal 20 MB.")

    data_dir = request.app.state.db.path.parent
    pipeline.ensure_builtin_audio_assets(data_dir)
    target = bgm_dir(data_dir) / safe_name
    target.write_bytes(data)
    return {
        "id": safe_name,
        "label": target.stem.replace("_", " ").strip(),
        "builtin": False,
        "url": f"/api/audio/bgm/{safe_name}",
    }


@audio_router.delete("/bgm/{track_id}", status_code=204)
def delete_bgm_track(track_id: str, request: Request) -> None:
    if track_id in BUILTIN_BGM:
        raise HTTPException(400, "Track BGM bawaan tidak dapat dihapus.")
    path = pipeline.resolve_bgm_path(request.app.state.db.path.parent, track_id)
    if path is None:
        raise HTTPException(404, "Track BGM tidak ditemukan.")
    path.unlink(missing_ok=True)


def _build_default_sfx_cues(
    *,
    hook_enabled: bool,
    punch_offsets: list[float],
    rel_words: list[dict],
) -> list[dict]:
    cues: list[dict] = []
    if hook_enabled:
        cues.append({"t": 0.05, "name": "whoosh", "volume": 0.35})

    last_t = 0.05 if cues else -10.0
    for offset in punch_offsets:
        if offset >= 3.5 and offset - last_t >= 5.0 and len(cues) < 4:
            cues.append({"t": round(float(offset), 2), "name": "pop", "volume": 0.28})
            last_t = float(offset)

    for word in rel_words:
        if word.get("emphasis") == "alert" and word["start"] >= 3.5 and word["start"] - last_t >= 6.0 and len(cues) < 5:
            cues.append({"t": round(float(word["start"]), 2), "name": "ding", "volume": 0.25})
            last_t = float(word["start"])
            break
    return sorted(cues, key=lambda item: item["t"])


def make_plan(
    clip_id: str,
    project_id: str,
    moment: dict,
    words: list[dict],
    *,
    layout: dict | None = None,
    branding: ClipBranding | None = None,
    audio_settings: AppSettings | None = None,
    audible_intervals: list[dict[str, float]] | None = None,
    enable_pro_edit: bool = True,
) -> ClipEditPlan:
    start, end = moment["start"], moment["end"]
    tagged_words = pipeline.apply_emphasis_keywords(words, moment.get("emphasis_keywords"))
    keep_segments = (
        pipeline.compute_keep_segments(
            tagged_words,
            start,
            end,
            min_silence_sec=1.1,
            pad_sec=0.18,
            audible_intervals=audible_intervals,
        )
        if enable_pro_edit and tagged_words
        else [{"start": start, "end": end}]
    )
    jump_cut_enabled = enable_pro_edit and len(keep_segments) > 1
    hook_text = (moment.get("hook_text") or "").strip()
    hook_enabled = bool(enable_pro_edit and hook_text)
    preset = moment.get("recommended_preset") or pipeline.default_preset_for_category(moment.get("category"))
    resolved_layout = dict(layout) if layout else {"mode": "blur_fill", "crop_keyframes": [], "split_regions": None}
    color_theme = resolved_layout.pop("color_theme", "neutral_dark")
    punch_offsets = list(moment.get("punch_in_offsets") or []) if enable_pro_edit else []
    rel_words = [
        {
            "word": word["word"],
            "start": max(word["start"], start) - start,
            "end": min(word["end"], end) - start,
            "emphasis": word.get("emphasis", "none"),
        }
        for word in tagged_words if min(word["end"], end) > max(word["start"], start)
    ]
    sfx_enabled = bool(enable_pro_edit and audio_settings and audio_settings.default_sfx_enabled)
    sfx_cues = (
        _build_default_sfx_cues(hook_enabled=hook_enabled, punch_offsets=punch_offsets, rel_words=rel_words)
        if enable_pro_edit
        else []
    )

    return ClipEditPlan.model_validate({
        "clip_id": clip_id,
        "project_id": project_id,
        "source_start": start,
        "source_end": end,
        "title": moment["title"],
        "category": moment.get("category"),
        "social_caption": moment.get("social_caption"),
        "hook_overlay": {
            "enabled": hook_enabled,
            "text": hook_text,
            "duration_sec": 3.0 if hook_enabled else 0.0,
        },
        "viral_score": {
            "overall": round(moment["score"]),
            "hook": moment.get("hook_score"),
            "pacing": moment.get("pacing_score"),
            "value_or_emotion": moment.get("value_score"),
            "reasoning": moment.get("reasoning"),
        },
        "content_type": moment.get("content_type") or "general",
        "layout": resolved_layout,
        "pacing": {
            "jump_cut_enabled": jump_cut_enabled,
            "min_silence_sec": 1.1,
            "keep_segments": keep_segments,
            "punch_in_moments": punch_offsets,
        },
        "captions": {
            "preset": preset,
            "safe_zone": "tiktok_reels",
            "color_theme": color_theme,
            "words": rel_words,
        },
        "audio": {
            "normalize_lufs": -14.0 if enable_pro_edit else None,
            "voice_clarity": bool(enable_pro_edit),
            "voice_volume": 1.0,
            "bgm_track": audio_settings.default_bgm_track if (enable_pro_edit and audio_settings) else None,
            "bgm_volume": audio_settings.default_bgm_volume if audio_settings else 0.14,
            "bgm_ducking": audio_settings.default_bgm_ducking if audio_settings else True,
            "sfx_enabled": sfx_enabled,
            "sfx_volume": audio_settings.default_sfx_volume if audio_settings else 0.32,
            "sfx_cues": sfx_cues,
        },
        "branding": branding.model_dump() if branding is not None else None,
    })


def _fill_transcript_speech_gaps(
    audio: Path,
    scratch_dir: Path,
    words: list[pipeline.Word],
    *,
    clip_duration: float,
    audible_intervals: list[dict[str, float]] | None,
    focus_start: float | None = None,
    focus_end: float | None = None,
    groq_api_key: str | None = None,
    gemini_api_key: str | None = None,
    gemini_model: str | None = None,
    on_status: Callable[[str], None] | None = None,
) -> list[pipeline.Word]:
    """Repair dropped Whisper 30s windows where real speech is audible but words are missing."""
    if not audible_intervals or clip_duration < 6.0:
        return words

    raw_gaps = pipeline.find_transcript_speech_gaps(
        words, clip_duration, audible_intervals=audible_intervals, min_gap_sec=5.5,
    )
    if focus_start is not None and focus_end is not None:
        gaps = [
            (gs, ge)
            for gs, ge in raw_gaps
            if min(ge, focus_end) - max(gs, focus_start) >= 2.0
        ]
    else:
        gaps = raw_gaps
    if not gaps:
        return words

    if on_status:
        on_status(f"Melengkapi {len(gaps)} jeda subtitle yang terlewat")

    merged = list(words)
    groq_params = inspect.signature(pipeline.transcribe_groq).parameters
    groq_accepts_model = "model" in groq_params or any(
        p.kind == inspect.Parameter.VAR_KEYWORD for p in groq_params.values()
    )

    for idx, (gs, ge) in enumerate(gaps[:4]):
        slice_start = max(0.0, gs - 0.35)
        slice_end = min(clip_duration, ge + 0.35)
        slice_dur = slice_end - slice_start
        if slice_dur < 1.0:
            continue
        recovered: list[pipeline.Word] = []
        gap_mp3 = scratch_dir / f"gap_{idx}.mp3"
        gap_wav = scratch_dir / f"gap_{idx}.wav"

        if groq_api_key:
            try:
                pipeline.slice_audio_window(audio, slice_start, slice_end, gap_mp3)
                groq_kwargs: dict = {"api_key": groq_api_key}
                if groq_accepts_model:
                    groq_kwargs["model"] = "whisper-large-v3"
                candidate = pipeline.transcribe_groq(gap_mp3, **groq_kwargs)
                if candidate and not pipeline.is_transcript_sparse(candidate, slice_dur):
                    recovered = candidate
            except Exception:
                logger.warning("Groq gap repair failed for [%.2f..%.2f]", gs, ge, exc_info=True)

        if not recovered:
            try:
                pipeline.slice_audio_window(audio, slice_start, slice_end, gap_wav)
                candidate = pipeline.transcribe(gap_wav)
                if candidate and not pipeline.is_transcript_sparse(candidate, slice_dur):
                    recovered = candidate
            except Exception:
                logger.warning("Local Whisper gap repair failed for [%.2f..%.2f]", gs, ge, exc_info=True)

        if not recovered and gemini_api_key and gemini_model:
            try:
                if not gap_mp3.is_file():
                    pipeline.slice_audio_window(audio, slice_start, slice_end, gap_mp3)
                recovered = pipeline.transcribe_audio_with_gemini(
                    gap_mp3,
                    clip_duration=slice_dur,
                    api_key=gemini_api_key,
                    model=gemini_model,
                )
            except Exception:
                logger.warning("Gemini gap repair failed for [%.2f..%.2f]", gs, ge, exc_info=True)

        for item in recovered:
            ws = round(slice_start + float(item["start"]), 4)
            we = round(slice_start + float(item["end"]), 4)
            mid = (ws + we) / 2.0
            if we > ws and gs <= mid <= ge and item["word"].strip():
                merged.append({
                    "start": max(gs, ws),
                    "end": min(ge, we),
                    "word": item["word"].strip(),
                })

    merged.sort(key=lambda item: (item["start"], item["end"]))
    return merged


def _transcribe_clip_words(
    audio: Path,
    scratch_dir: Path,
    *,
    url: str,
    start: float,
    end: float,
    gemini_api_key: str | None,
    gemini_model: str | None,
    transcription_provider: str,
    groq_api_key: str | None,
    source_title: str | None = None,
    channel_name: str | None = None,
    audible_intervals: list[dict[str, float]] | None = None,
    focus_start: float | None = None,
    focus_end: float | None = None,
    on_status: Callable[[str], None] | None,
) -> list[pipeline.Word]:
    """Transcribe a clip using Groq with density & gap validation + proofread, falling back to local Whisper + Gemini."""
    clip_duration = max(0.0, float(end) - float(start))
    has_real_wav = _is_wav_file(audio)
    compressed_audio: Path | None = None

    def get_compressed_audio() -> Path:
        nonlocal compressed_audio
        if compressed_audio is None:
            compressed_audio = scratch_dir / "speech.mp3"
            pipeline.compress_audio_for_proofread(audio, compressed_audio)
        return compressed_audio

    if transcription_provider == "groq" and groq_api_key and has_real_wav:
        if on_status:
            on_status("Membuat subtitle dengan Groq Whisper Large-v3")
        try:
            groq_words = pipeline.transcribe_groq(get_compressed_audio(), api_key=groq_api_key)
            if groq_words and not pipeline.is_transcript_sparse(groq_words, clip_duration):
                groq_words = _fill_transcript_speech_gaps(
                    audio,
                    scratch_dir,
                    groq_words,
                    clip_duration=clip_duration,
                    audible_intervals=audible_intervals,
                    focus_start=focus_start,
                    focus_end=focus_end,
                    groq_api_key=groq_api_key,
                    gemini_api_key=gemini_api_key,
                    gemini_model=gemini_model,
                    on_status=on_status,
                )
                if gemini_api_key and gemini_model:
                    if on_status:
                        on_status("Memeriksa ejaan nama & istilah subtitle")
                    try:
                        return pipeline.proofread_transcript_text_with_gemini(
                            groq_words,
                            source_title=source_title,
                            channel_name=channel_name,
                            api_key=gemini_api_key,
                            model=gemini_model,
                        )
                    except Exception:
                        logger.warning("Groq text proofread skipped for %s [%s..%s]", url, start, end, exc_info=True)
                return groq_words
            logger.warning(
                "Groq transcription incomplete (%d words for %.1fs clip), falling back to local Whisper",
                len(groq_words), clip_duration,
            )
        except Exception:
            logger.warning("Groq transcription failed, falling back to local Whisper", exc_info=True)

    if on_status:
        on_status("Membuat subtitle dengan Whisper lokal")
    try:
        local_words = pipeline.transcribe(audio)
    except MediaToolUnavailable as error:
        raise JobError(str(error)) from None
    except Exception:
        logger.exception("Segment transcription failed for %s [%s..%s]", url, start, end)
        raise JobError("Subtitle segmen gagal dibuat. Periksa model Whisper dan audio klip.") from None

    if has_real_wav and local_words:
        local_words = _fill_transcript_speech_gaps(
            audio,
            scratch_dir,
            local_words,
            clip_duration=clip_duration,
            audible_intervals=audible_intervals,
            focus_start=focus_start,
            focus_end=focus_end,
            groq_api_key=groq_api_key if transcription_provider == "groq" else None,
            gemini_api_key=gemini_api_key,
            gemini_model=gemini_model,
            on_status=on_status,
        )

    if not (gemini_api_key and gemini_model and has_real_wav):
        return local_words

    if clip_duration >= 10.0 and pipeline.is_transcript_sparse(local_words, clip_duration):
        if on_status:
            on_status("Membuat subtitle langsung dengan Gemini")
        try:
            direct_words = pipeline.transcribe_audio_with_gemini(
                get_compressed_audio(),
                clip_duration=clip_duration,
                api_key=gemini_api_key,
                model=gemini_model,
            )
            if len(direct_words) > len(local_words):
                return direct_words
        except Exception:
            logger.warning("Gemini direct audio transcription failed for %s [%s..%s]", url, start, end, exc_info=True)

    if local_words:
        if on_status:
            on_status("Menyempurnakan transkrip subtitle dengan Gemini")
        try:
            return pipeline.retranscribe_segments_with_gemini(
                get_compressed_audio(), local_words, api_key=gemini_api_key, model=gemini_model,
            )
        except Exception:
            logger.warning("Gemini segment re-transcription skipped for %s [%s..%s]", url, start, end, exc_info=True)

    return local_words


def render_from_url(
    url: str,
    moment: dict,
    output: Path,
    *,
    clip_id: str,
    project_id: str,
    source_duration: float | None = None,
    source_title: str | None = None,
    channel_name: str | None = None,
    language: str = "auto",
    gemini_api_key: str | None = None,
    gemini_model: str | None = None,
    transcription_provider: str = "local_whisper",
    groq_api_key: str | None = None,
    branding: ClipBranding | None = None,
    audio_settings: AppSettings | None = None,
    data_dir: Path | None = None,
    render_engine: str = "ffmpeg",
    on_status: Callable[[str], None] | None = None,
) -> ClipEditPlan:
    orig_start, orig_end = float(moment["start"]), float(moment["end"])
    use_padding = source_duration is not None and (orig_end - orig_start) >= 15.0
    if use_padding:
        fetch_start = max(0.0, orig_start - 8.0)
        fetch_end = min(float(source_duration), orig_end + 35.0, fetch_start + 225.0)
    else:
        fetch_start, fetch_end = orig_start, orig_end

    with TemporaryDirectory(prefix="segment-", dir=output.parent) as directory:
        segment = Path(directory) / "segment.mp4"
        audio = Path(directory) / "audio.wav"
        if on_status:
            on_status("Mengunduh segmen video")
        try:
            pipeline.download_segment(url, fetch_start, fetch_end, segment)
        except MediaToolUnavailable as error:
            raise JobError(str(error)) from None
        except Exception:
            logger.exception("Segment download failed for %s [%s..%s]", url, fetch_start, fetch_end)
            raise JobError("Segmen video gagal diambil dari YouTube. Coba lagi untuk melanjutkan render.") from None

        try:
            pipeline.extract_segment_audio(segment, audio)
        except MediaToolUnavailable as error:
            raise JobError(str(error)) from None
        except Exception:
            logger.exception("Audio extraction failed for %s [%s..%s]", url, fetch_start, fetch_end)
            raise JobError("Audio segmen gagal diekstrak.") from None

        has_real_wav = _is_wav_file(audio)
        audible_intervals = (
            pipeline.compute_audible_intervals(audio, offset_sec=fetch_start)
            if has_real_wav
            else None
        )
        rel_audible_fetch = (
            [
                {"start": round(max(0.0, iv["start"] - fetch_start), 3), "end": round(max(0.0, iv["end"] - fetch_start), 3)}
                for iv in audible_intervals
            ]
            if audible_intervals
            else None
        )

        local_words = _transcribe_clip_words(
            audio,
            Path(directory),
            url=url,
            start=fetch_start,
            end=fetch_end,
            gemini_api_key=gemini_api_key,
            gemini_model=gemini_model,
            transcription_provider=transcription_provider,
            groq_api_key=groq_api_key,
            source_title=source_title,
            channel_name=channel_name,
            audible_intervals=rel_audible_fetch,
            focus_start=max(0.0, orig_start - fetch_start),
            focus_end=min(fetch_end - fetch_start, max(0.1, orig_end - fetch_start + 25.0)),
            on_status=on_status,
        )

        words = [
            {
                "word": word["word"],
                "start": fetch_start + word["start"],
                "end": fetch_start + word["end"],
                **({"emphasis": word["emphasis"]} if "emphasis" in word else {}),
            }
            for word in local_words
        ]

        grounded_moment = {**moment}
        refined_start, refined_end = orig_start, orig_end
        if use_padding and words:
            if gemini_api_key and gemini_model and has_real_wav:
                if on_status:
                    on_status("Menyelaraskan batas kalimat, judul & caption")
                try:
                    grounded_moment = pipeline.refine_and_ground_clip_with_gemini(
                        words,
                        moment=moment,
                        approx_start=orig_start,
                        approx_end=orig_end,
                        fetch_start=fetch_start,
                        fetch_end=fetch_end,
                        api_key=gemini_api_key,
                        model=gemini_model,
                        language=language,
                    )
                    refined_start = float(grounded_moment["start"])
                    refined_end = float(grounded_moment["end"])
                except Exception:
                    logger.warning("Gemini clip grounding skipped, using sentence snapper", exc_info=True)
                    refined_start, refined_end = pipeline.snap_clip_boundaries(
                        words,
                        approx_start=orig_start,
                        approx_end=orig_end,
                        fetch_start=fetch_start,
                        fetch_end=fetch_end,
                    )
            else:
                refined_start, refined_end = pipeline.snap_clip_boundaries(
                    words,
                    approx_start=orig_start,
                    approx_end=orig_end,
                    fetch_start=fetch_start,
                    fetch_end=fetch_end,
                )

        if audible_intervals:
            refined_end = pipeline.extend_end_past_laughter(
                refined_end,
                audible_intervals=audible_intervals,
                fetch_end=fetch_end,
                words=words,
            )

        refined_moment = {**grounded_moment, "start": refined_start, "end": refined_end}
        preferred_layout = refined_moment.get("recommended_layout") or "solo_face_track"
        if audio_settings is not None:
            if (
                audio_settings.default_podcast_layout == "podcast_auto_switch"
                and preferred_layout in ("solo_face_track", "podcast_split", "podcast_auto_switch")
            ):
                preferred_layout = "podcast_auto_switch"
            elif (
                audio_settings.default_podcast_layout == "podcast_split"
                and preferred_layout in ("podcast_split", "podcast_auto_switch")
            ):
                preferred_layout = "podcast_split"

        is_real_video = _is_mp4_file(segment)
        if is_real_video:
            if on_status:
                on_status("Menganalisis wajah & active speaker framing")
            rel_audible = (
                [
                    {
                        "start": max(0.0, iv["start"] - refined_start),
                        "end": min(max(0.1, refined_end - refined_start), iv["end"] - refined_start),
                    }
                    for iv in audible_intervals
                    if iv["end"] > refined_start and iv["start"] < refined_end
                ]
                if audible_intervals
                else None
            )
            layout_kwargs: dict = {
                "preferred_mode": preferred_layout,
                "start_offset": max(0.0, refined_start - fetch_start),
                "end_offset": max(0.1, refined_end - fetch_start),
            }
            layout_params = inspect.signature(pipeline.analyze_clip_layout).parameters
            if rel_audible and (
                "audible_intervals" in layout_params
                or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in layout_params.values())
            ):
                layout_kwargs["audible_intervals"] = rel_audible
            layout = pipeline.analyze_clip_layout(segment, **layout_kwargs)
        else:
            layout = {"mode": "blur_fill", "crop_keyframes": [], "split_regions": None}

        plan = make_plan(
            clip_id, project_id, refined_moment, words,
            layout=layout, branding=branding, audio_settings=audio_settings,
            audible_intervals=audible_intervals, enable_pro_edit=is_real_video,
        )

        if on_status:
            on_status(
                "Merender motion graphics Remotion Studio"
                if render_engine == "remotion" and is_real_video
                else "Merender video pro MP4 1080×1920"
            )
        if is_real_video:
            render_kwargs: dict = {"source_offset": fetch_start, "data_dir": data_dir}
            render_params = inspect.signature(pipeline.render_plan).parameters
            if "render_engine" in render_params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in render_params.values()
            ):
                render_kwargs["render_engine"] = render_engine
            if on_status is not None and (
                "on_status" in render_params
                or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in render_params.values())
            ):
                render_kwargs["on_status"] = on_status
            pipeline.render_plan(segment, plan, output, **render_kwargs)
        else:
            pipeline.render_clip(segment, words, refined_moment, output, source_offset=fetch_start)
    return plan


def _moment_overlaps_existing(moment: dict, existing: list[dict], *, threshold: float = 0.45) -> bool:
    ms, me = float(moment["start"]), float(moment["end"])
    md = me - ms
    if md <= 0:
        return True
    for item in existing:
        es, ee = float(item["start"]), float(item["end"])
        ov = min(me, ee) - max(ms, es)
        if ov <= 0:
            continue
        shorter = min(md, ee - es)
        if shorter > 0 and (ov / shorter) >= threshold:
            return True
    return False


def _discover_project_moments(
    db: Database,
    *,
    project_id: str,
    job_id: str,
    project_dir: Path,
    url: str,
    platform: str,
    duration: float,
    rich_meta: dict | None,
    settings: AppSettings,
    gemini_key: str | None,
    groq_key: str | None,
    target_count: int,
    duration_preset: str,
    language: str,
    exclude_ranges: list[tuple[float, float]] | None = None,
    detail_label: str = "Gemini sedang mencari momen terbaik…",
) -> list[dict]:
    if platform == "twitch":
        if not gemini_key:
            raise JobError("Isi Gemini API Key di Pengaturan, lalu coba lagi.")
        transcript_path = project_dir / "transcript.json"
        update_job(db, job_id, stage="transcribe", progress=28, detail="Mengunduh & mentranskripsi audio Twitch…")
        try:
            if transcript_path.is_file():
                transcript_result = json.loads(transcript_path.read_text(encoding="utf-8"))
            else:
                with TemporaryDirectory(prefix="twitch-audio-", dir=project_dir) as directory:
                    source_wav = Path(directory) / "source.wav"
                    pipeline.download_source_audio(url, source_wav)
                    transcript_result = pipeline.transcribe_with_cache(
                        source_wav,
                        transcript_path,
                        provider=settings.transcription_provider,
                        groq_api_key=groq_key,
                    )
        except MediaToolUnavailable as error:
            raise JobError(str(error)) from None
        except Exception:
            logger.exception("Twitch audio transcription failed for project %s", project_id)
            raise JobError("Audio video Twitch gagal ditranskripsi. Periksa akses video dan pengaturan transkripsi.") from None

        update_job(db, job_id, stage="analyze", progress=55, detail=detail_label)
        try:
            tr_kwargs: dict = {
                "api_key": gemini_key,
                "model": settings.gemini_model,
                "max_clips": target_count,
                "duration_preset": duration_preset,
                "language": language,
            }
            tr_params = inspect.signature(pipeline.analyze_transcript_moments).parameters
            tr_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in tr_params.values())
            if exclude_ranges and (tr_var_kw or "exclude_ranges" in tr_params):
                tr_kwargs["exclude_ranges"] = exclude_ranges
            return pipeline.analyze_transcript_moments(transcript_result, duration, **tr_kwargs)
        except GeminiAnalysisError as error:
            logger.warning("Gemini transcript analysis failed for project %s: %s", project_id, error)
            raise JobError(str(error)) from None
        except Exception:
            logger.exception("Unexpected Gemini transcript analysis failure for project %s", project_id)
            raise JobError("Gemini gagal menganalisis transkrip video. Periksa API key, model, dan kuota.") from None

    update_job(db, job_id, stage="analyze", progress=55, detail=detail_label)
    if not gemini_key:
        raise JobError("Isi Gemini API Key di Pengaturan, lalu coba lagi.")
    try:
        transcript_anchor: str | None = None
        anchor_path = project_dir / "transcript_anchor.txt"
        transcript_cache_path = project_dir / "transcript.json"
        is_real_youtube_probe = (
            pipeline.get_video_duration is _DEFAULT_GET_VIDEO_DURATION
            and pipeline.get_video_metadata is _DEFAULT_GET_VIDEO_METADATA
            and pipeline.get_rich_video_metadata is _DEFAULT_GET_RICH_METADATA
        )
        if anchor_path.exists():
            transcript_anchor = anchor_path.read_text(encoding="utf-8") or None
        elif (
            pipeline.get_youtube_transcript_anchor is not _DEFAULT_GET_TRANSCRIPT_ANCHOR
            or is_real_youtube_probe
        ):
            transcript_anchor = pipeline.get_youtube_transcript_anchor(url, language=language)
            if transcript_anchor:
                anchor_path.write_text(transcript_anchor, encoding="utf-8")

        # Audio-first transcript fallback when YouTube lacks captions so timestamps & draft previews stay 100% grounded.
        if not transcript_anchor and transcript_cache_path.is_file():
            try:
                cached_tr = json.loads(transcript_cache_path.read_text(encoding="utf-8"))
                transcript_anchor = pipeline.format_transcript_result_as_anchor(cached_tr)
                if transcript_anchor:
                    anchor_path.write_text(transcript_anchor, encoding="utf-8")
            except Exception:
                logger.warning("Failed reading cached YouTube transcript.json for project %s", project_id, exc_info=True)

        audio_fallback_overridden = pipeline.download_source_audio is not _DEFAULT_DOWNLOAD_SOURCE_AUDIO
        can_run_audio_fallback = (
            not transcript_anchor
            and duration <= 7200.0
            and (
                audio_fallback_overridden
                or (
                    is_real_youtube_probe
                    and ((settings.transcription_provider == "groq" and bool(groq_key)) or duration <= 1800.0)
                )
            )
        )
        if can_run_audio_fallback:
            update_job(
                db,
                job_id,
                stage="transcribe",
                progress=34,
                detail="Subtitle YouTube tidak tersedia — mentranskripsi audio agar timestamp & judul akurat…",
            )
            try:
                with TemporaryDirectory(prefix="yt-audio-", dir=project_dir) as directory:
                    source_wav = Path(directory) / "source.wav"
                    pipeline.download_source_audio(url, source_wav)
                    yt_transcript = pipeline.transcribe_with_cache(
                        source_wav,
                        transcript_cache_path,
                        provider=settings.transcription_provider,
                        groq_api_key=groq_key,
                    )
                transcript_anchor = pipeline.format_transcript_result_as_anchor(yt_transcript)
                if transcript_anchor:
                    anchor_path.write_text(transcript_anchor, encoding="utf-8")
            except Exception:
                logger.warning(
                    "Audio-first transcript fallback skipped for YouTube project %s; continuing with direct video analysis",
                    project_id,
                    exc_info=True,
                )
            update_job(db, job_id, stage="analyze", progress=55, detail=detail_label)

        heatmap_peaks = (
            pipeline.extract_heatmap_peaks(rich_meta.get("heatmap") or [])
            if rich_meta
            else []
        )
        analyze_kwargs: dict = {
            "api_key": gemini_key,
            "model": settings.gemini_model,
            "max_clips": target_count,
        }
        sig_params = inspect.signature(pipeline.analyze_youtube).parameters
        accepts_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_params.values())
        if accepts_var_kw or "duration_preset" in sig_params:
            analyze_kwargs["duration_preset"] = duration_preset
        if accepts_var_kw or "language" in sig_params:
            analyze_kwargs["language"] = language
        if transcript_anchor and (accepts_var_kw or "transcript_anchor" in sig_params):
            analyze_kwargs["transcript_anchor"] = transcript_anchor
        if heatmap_peaks and (accepts_var_kw or "heatmap_peaks" in sig_params):
            analyze_kwargs["heatmap_peaks"] = heatmap_peaks
        if exclude_ranges and (accepts_var_kw or "exclude_ranges" in sig_params):
            analyze_kwargs["exclude_ranges"] = exclude_ranges
        return pipeline.analyze_youtube(url, duration, **analyze_kwargs)
    except GeminiAnalysisError as error:
        logger.warning("Gemini analysis failed for project %s: %s", project_id, error)
        raise JobError(str(error)) from None
    except Exception:
        logger.exception("Unexpected Gemini analysis failure for project %s", project_id)
        raise JobError("Gemini gagal menganalisis link YouTube. Periksa akses video, API key, model, dan kuota.") from None


def _render_moment_entries(
    db: Database,
    *,
    project_id: str,
    job_id: str,
    project_dir: Path,
    url: str,
    duration: float,
    source_title: str | None,
    channel_name: str | None,
    language: str,
    settings: AppSettings,
    gemini_key: str | None,
    groq_key: str | None,
    branding: ClipBranding | None,
    entries: list[tuple[str, dict]],
    render_engine: str,
    force_rerender: bool = False,
    start_progress: int = 70,
) -> None:
    if not entries:
        return
    total = len(entries)
    span = max(1, 99 - start_progress)
    update_job(db, job_id, stage="render", progress=start_progress, detail=f"Menyiapkan {total} klip terpilih…")

    # Seed used_names with existing unrelated clips on disk so selective/batch renders never collide.
    entry_ids = {cid for cid, _ in entries}
    used_names: set[str] = set()
    with db.connect() as connection:
        existing_rows = connection.execute(
            "SELECT id, output_path FROM clips WHERE project_id = ?",
            (project_id,),
        ).fetchall()
    for row in existing_rows:
        if row["id"] not in entry_ids:
            used_names.add(Path(row["output_path"]).name.lower())

    for index, (clip_id, moment) in enumerate(entries):
        filename = build_clip_filename(moment.get("title"), clip_id, used_names=used_names)
        output = project_dir / filename
        clip_progress = start_progress + index * span // total
        try:
            with db.connect() as connection:
                saved = connection.execute("SELECT output_path FROM clips WHERE id = ?", (clip_id,)).fetchone()
            old_output = Path(saved["output_path"]) if saved is not None else None
            saved_exists = old_output is not None and old_output.is_file()
            if force_rerender or not saved_exists:
                def report_status(step: str, *, clip_num: int = index + 1, base_progress: int = clip_progress) -> None:
                    update_job(
                        db, job_id, stage="render", progress=base_progress,
                        detail=f"Klip {clip_num}/{total}: {step}…",
                    )

                plan = render_from_url(
                    url, moment, output,
                    clip_id=clip_id,
                    project_id=project_id,
                    source_duration=duration,
                    source_title=source_title,
                    channel_name=channel_name,
                    language=language,
                    gemini_api_key=gemini_key,
                    gemini_model=settings.gemini_model,
                    transcription_provider=settings.transcription_provider,
                    groq_api_key=groq_key,
                    branding=branding,
                    audio_settings=settings,
                    data_dir=db.path.parent,
                    render_engine=render_engine,
                    on_status=report_status,
                )
                final_output = output
                if plan.title != moment.get("title"):
                    used_names.discard(filename.lower())
                    final_filename = build_clip_filename(plan.title, clip_id, used_names=used_names)
                    candidate_output = project_dir / final_filename
                    if candidate_output != output and output.is_file():
                        output.replace(candidate_output)
                        final_output = candidate_output
                if old_output is not None and old_output != final_output and old_output.is_file():
                    try:
                        old_output.unlink()
                    except OSError:
                        pass
                with db.connect() as connection:
                    connection.execute(
                        """INSERT INTO clips (id, project_id, plan_json, output_path) VALUES (?, ?, ?, ?)
                           ON CONFLICT(id) DO UPDATE SET plan_json = excluded.plan_json,
                           output_path = excluded.output_path""",
                        (clip_id, project_id, plan.model_dump_json(), str(final_output)),
                    )
                _try_generate_clip_thumbnail(final_output, plan, project_dir)
        except MediaToolUnavailable as error:
            raise JobError(str(error)) from None
        except RemotionRenderError as error:
            logger.warning("Remotion render failed for project %s clip %s: %s", project_id, clip_id, error)
            raise JobError(str(error)) from None
        except JobError:
            raise
        except Exception:
            logger.exception("Clip render failed for project %s clip %s", project_id, clip_id)
            raise JobError("Render klip gagal. Periksa instalasi FFmpeg dan ruang penyimpanan.") from None
        update_job(
            db, job_id, stage="render", progress=start_progress + (index + 1) * span // total,
            detail=f"Klip {index + 1}/{total} selesai.",
        )


def process_job(db: Database, job: dict) -> None:
    project_id, job_id = job["project_id"], job["id"]
    action = job.get("action") or "full"
    payload: dict = {}
    if job.get("payload_json"):
        try:
            parsed = json.loads(job["payload_json"])
            if isinstance(parsed, dict):
                payload = parsed
        except ValueError:
            payload = {}

    project_dir = db.path.parent / "projects" / project_id
    project_dir.mkdir(parents=True, exist_ok=True)
    with db.connect() as connection:
        project = connection.execute(
            """SELECT source_url, duration, max_clips, duration_preset, language,
                      title, channel_name, channel_handle
               FROM projects WHERE id = ?""",
            (project_id,),
        ).fetchone()
    url, duration = project["source_url"], project["duration"]
    duration_preset = project["duration_preset"] or "auto"
    language = project["language"] or "auto"
    source_title, channel_name, channel_handle = (
        project["title"], project["channel_name"], project["channel_handle"],
    )
    max_clips = max(1, min(10, int(project["max_clips"] or 3)))
    platform = pipeline.detect_video_platform(url)
    metadata_path = project_dir / "metadata.json"
    rich_meta: dict | None = (
        json.loads(metadata_path.read_text(encoding="utf-8"))
        if metadata_path.is_file()
        else None
    )
    if duration is None:
        update_job(db, job_id, stage="download", progress=5, detail="Memeriksa metadata & durasi video…")
        try:
            if pipeline.get_rich_video_metadata is not _DEFAULT_GET_RICH_METADATA:
                meta = pipeline.get_rich_video_metadata(url)
                rich_meta = meta
            elif pipeline.get_video_metadata is not _DEFAULT_GET_VIDEO_METADATA:
                meta = pipeline.get_video_metadata(url)
            elif pipeline.get_video_duration is not _DEFAULT_GET_VIDEO_DURATION:
                meta = {
                    "duration": pipeline.get_video_duration(url),
                    "title": None,
                    "channel_name": None,
                    "channel_handle": None,
                }
            else:
                meta = pipeline.get_rich_video_metadata(url)
                rich_meta = meta
            duration = float(meta["duration"])
            source_title = meta.get("title")
            channel_name = meta.get("channel_name")
            channel_handle = meta.get("channel_handle")
            source_thumbnail = meta.get("thumbnail")
            if rich_meta is not None:
                write_checkpoint(metadata_path, rich_meta)
        except Exception:
            logger.exception("Video duration probe failed for project %s (%s)", project_id, url)
            raise JobError("Video tidak bisa diperiksa. Pastikan link YouTube publik atau Twitch publik dan tayangannya sudah selesai.") from None
        with db.connect() as connection:
            connection.execute(
                "UPDATE projects SET duration = ?, title = ?, channel_name = ?, channel_handle = ?, thumbnail = ? WHERE id = ?",
                (duration, source_title, channel_name, channel_handle, source_thumbnail, project_id),
            )

    settings = db.get_settings()
    source_credit_text = (
        build_source_credit_text(channel_name, channel_handle)
        if settings.show_source_credit
        else None
    )
    branding = (
        ClipBranding(
            watermark_text=settings.brand_watermark,
            watermark_position=settings.watermark_position,
            source_credit_text=source_credit_text,
        )
        if (settings.brand_watermark or source_credit_text)
        else None
    )
    gemini_key = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else None
    groq_key = settings.groq_api_key.get_secret_value() if settings.groq_api_key else None
    checkpoint = project_dir / "moments.json"

    if action == "discover":
        if not checkpoint.exists():
            draft_target = pipeline.recommended_draft_count(duration)
            raw_moments = _discover_project_moments(
                db,
                project_id=project_id,
                job_id=job_id,
                project_dir=project_dir,
                url=url,
                platform=platform,
                duration=duration,
                rich_meta=rich_meta,
                settings=settings,
                gemini_key=gemini_key,
                groq_key=groq_key,
                target_count=draft_target,
                duration_preset=duration_preset,
                language=language,
                detail_label=f"Gemini sedang menggali hingga {draft_target} draft momen…",
            )
            valid_moments = [
                {**moment, "id": _draft_id(project_id, idx)}
                for idx, moment in enumerate(raw_moments)
                if pipeline.is_clip_range(moment["start"], moment["end"], duration)
            ]
            write_checkpoint(checkpoint, valid_moments)
        return

    if action == "discover_more":
        existing_raw: list[dict] = (
            json.loads(checkpoint.read_text(encoding="utf-8"))
            if checkpoint.exists()
            else []
        )
        existing = [
            {**moment, "id": str(moment.get("id") or _draft_id(project_id, idx))}
            for idx, moment in enumerate(existing_raw)
            if isinstance(moment, dict) and "start" in moment and "end" in moment
        ]
        exclude_ranges = [(float(m["start"]), float(m["end"])) for m in existing]
        extra_count = max(3, min(15, int(payload.get("count") or 8)))
        new_candidates = _discover_project_moments(
            db,
            project_id=project_id,
            job_id=job_id,
            project_dir=project_dir,
            url=url,
            platform=platform,
            duration=duration,
            rich_meta=rich_meta,
            settings=settings,
            gemini_key=gemini_key,
            groq_key=groq_key,
            target_count=extra_count,
            duration_preset=duration_preset,
            language=language,
            exclude_ranges=exclude_ranges,
            detail_label=f"Gemini sedang mencari +{extra_count} momen baru di bagian lain…",
        )
        added = 0
        for candidate in new_candidates:
            if not pipeline.is_clip_range(candidate["start"], candidate["end"], duration):
                continue
            if _moment_overlaps_existing(candidate, existing):
                continue
            new_idx = len(existing)
            existing.append({**candidate, "id": _draft_id(project_id, new_idx)})
            added += 1
        write_checkpoint(checkpoint, existing)
        update_job(
            db, job_id, stage="analyze", progress=95,
            detail=(
                f"Ditemukan {added} draft momen baru (total {len(existing)} draft)."
                if added > 0
                else "Tidak ada momen baru di luar rentang yang sudah ditemukan."
            ),
        )
        return

    if action == "render_drafts":
        if not checkpoint.exists():
            raise JobError("Daftar draft momen tidak ditemukan. Scan ulang video terlebih dahulu.")
        stored = json.loads(checkpoint.read_text(encoding="utf-8"))
        by_id: dict[str, dict] = {}
        for idx, moment in enumerate(stored):
            if not isinstance(moment, dict) or "start" not in moment or "end" not in moment:
                continue
            did = str(moment.get("id") or _draft_id(project_id, idx))
            by_id[did] = moment
        requested_ids = [str(item) for item in (payload.get("draft_ids") or [])]
        entries = [
            (did, by_id[did])
            for did in requested_ids
            if did in by_id and pipeline.is_clip_range(by_id[did]["start"], by_id[did]["end"], duration)
        ]
        if not entries:
            raise JobError("Draft momen terpilih tidak valid untuk dirender.")
        chosen_engine = payload.get("render_engine") or settings.render_engine
        _render_moment_entries(
            db,
            project_id=project_id,
            job_id=job_id,
            project_dir=project_dir,
            url=url,
            duration=duration,
            source_title=source_title,
            channel_name=channel_name,
            language=language,
            settings=settings,
            gemini_key=gemini_key,
            groq_key=groq_key,
            branding=branding,
            entries=entries,
            render_engine=chosen_engine,
            force_rerender=True,
            start_progress=10,
        )
        return

    # Default action == "full": discover up to max_clips and immediately render all of them.
    if checkpoint.exists():
        moments = json.loads(checkpoint.read_text(encoding="utf-8"))
    else:
        moments = _discover_project_moments(
            db,
            project_id=project_id,
            job_id=job_id,
            project_dir=project_dir,
            url=url,
            platform=platform,
            duration=duration,
            rich_meta=rich_meta,
            settings=settings,
            gemini_key=gemini_key,
            groq_key=groq_key,
            target_count=max_clips,
            duration_preset=duration_preset,
            language=language,
        )
        write_checkpoint(checkpoint, moments)

    valid = [moment for moment in moments if pipeline.is_clip_range(moment["start"], moment["end"], duration)][:max_clips]
    entries = [(str(moment.get("id") or _draft_id(project_id, idx)), moment) for idx, moment in enumerate(valid)]
    _render_moment_entries(
        db,
        project_id=project_id,
        job_id=job_id,
        project_dir=project_dir,
        url=url,
        duration=duration,
        source_title=source_title,
        channel_name=channel_name,
        language=language,
        settings=settings,
        gemini_key=gemini_key,
        groq_key=groq_key,
        branding=branding,
        entries=entries,
        render_engine=settings.render_engine,
        force_rerender=False,
        start_progress=70,
    )
