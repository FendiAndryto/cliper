import sqlite3
from pathlib import Path
from threading import Event

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import main
from app.db import Database
from app.models import ClipEditPlan
from app.worker import JobWorker


def test_settings_persist_and_redact_keys(tmp_path):
    with TestClient(main.create_app(tmp_path, run_worker=False)) as client:
        assert client.get("/api/settings").json()["gemini_configured"] is False
        response = client.put(
            "/api/settings",
            json={
                "gemini_api_key": "secret-gemini-key",
                "groq_api_key": "secret-groq-key",
                "gemini_model": "test-model",
                "transcription_provider": "groq",
            },
        )
        assert response.status_code == 200
        assert "secret-" not in response.text
        assert response.json()["gemini_api_key_masked"]
        assert response.json()["groq_configured"] is True
        invalid = client.put("/api/settings", json={"unexpected": "secret-gemini-key"})
        assert invalid.status_code == 422
        assert "secret-" not in invalid.text
        assert client.app.state.db.get_settings().gemini_api_key.get_secret_value() == "secret-gemini-key"

    with TestClient(main.create_app(tmp_path, run_worker=False)) as client:
        assert client.get("/api/settings").json() == response.json()
        cleared = client.put("/api/settings", json={"groq_api_key": None}).json()
        assert cleared["groq_configured"] is False
        assert cleared["gemini_configured"] is True
        assert cleared["gemini_model"] == "test-model"

        branded = client.put(
            "/api/settings",
            json={
                "brand_watermark": "  @poinnyaginii  ",
                "watermark_position": "anti_theft",
                "show_source_credit": False,
            },
        ).json()
        assert branded["brand_watermark"] == "@poinnyaginii"
        assert branded["watermark_position"] == "anti_theft"
        assert branded["show_source_credit"] is False

    with TestClient(main.create_app(tmp_path, run_worker=False)) as client:
        reloaded = client.get("/api/settings").json()
        assert reloaded["brand_watermark"] == "@poinnyaginii"
        assert reloaded["watermark_position"] == "anti_theft"
        assert reloaded["show_source_credit"] is False
        reset = client.put("/api/settings", json={"brand_watermark": ""}).json()
        assert reset["brand_watermark"] is None


def test_clip_edit_plan_validates_spec_example():
    spec = Path(__file__).resolve().parents[2] / "docs" / "SPEC.md"
    example = spec.read_text(encoding="utf-8").split("```json", 1)[1].split("```", 1)[0]
    plan = ClipEditPlan.model_validate_json(example)
    assert ClipEditPlan.model_validate_json(plan.model_dump_json()) == plan
    with pytest.raises(ValidationError, match="source_end must be after source_start"):
        ClipEditPlan.model_validate(plan.model_dump() | {"source_end": plan.source_start})


def test_database_preserves_serial_queue_and_recovers_interrupted_job(tmp_path):
    app = main.create_app(tmp_path, run_worker=False)
    with TestClient(app) as client:
        db: Database = app.state.db
        with pytest.raises(sqlite3.IntegrityError), db.connect() as conn:
            conn.execute("INSERT INTO jobs (id, project_id) VALUES ('missing', 'no-project')")
        with db.connect() as conn:
            for job_id in ("first", "second", "interrupted"):
                conn.execute(
                    "INSERT INTO projects (id, source_url) VALUES (?, 'https://example.com')",
                    (job_id,),
                )
                conn.execute("INSERT INTO jobs (id, project_id) VALUES (?, ?)", (job_id, job_id))
            conn.execute("UPDATE jobs SET status = 'running', stage = 'render' WHERE id = 'interrupted'")

        handled = []
        finished = Event()

        def handle_job(db, job):
            handled.append(job["id"])
            if len(handled) == 2:
                finished.set()

        worker = JobWorker(db, handle_job)
        worker.start()
        try:
            assert finished.wait(timeout=5)
        finally:
            worker.stop()
        assert handled == ["first", "second"]
        assert client.get("/api/jobs/first").json()["progress"] == 100
        assert client.get("/api/jobs/second").json()["stage"] == "ready"
        interrupted = client.get("/api/jobs/interrupted").json()
        assert interrupted["status"] == "failed"
        assert interrupted["stage"] == "render"
        assert client.get("/api/jobs/missing").status_code == 404
        with db.connect() as conn:
            statuses = dict(conn.execute("SELECT id, status FROM projects").fetchall())
        assert statuses == {"first": "ready", "second": "ready", "interrupted": "failed"}


def test_database_migrates_legacy_projects_without_max_clips(tmp_path):
    db_path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE projects (
                id TEXT PRIMARY KEY NOT NULL,
                source_url TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                title TEXT,
                duration REAL,
                source_path TEXT,
                error TEXT
            );
            CREATE TABLE jobs (
                id TEXT PRIMARY KEY NOT NULL,
                project_id TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'queued',
                stage TEXT NOT NULL DEFAULT 'queued',
                progress INTEGER NOT NULL DEFAULT 0,
                error TEXT
            );
            INSERT INTO projects (id, source_url) VALUES ('legacy', 'https://youtube.com/watch?v=dQw4w9WgXcQ');
            """
        )

    db = Database(db_path)
    db.initialize()
    with db.connect() as conn:
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(projects)").fetchall()}
        row = conn.execute("SELECT max_clips FROM projects WHERE id = 'legacy'").fetchone()
    assert "max_clips" in cols
    assert row["max_clips"] == 3


def test_health_and_static_frontend(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<h1>Cliper</h1>", encoding="utf-8")
    (dist / "app.js").write_text("console.log('Cliper')", encoding="utf-8")
    monkeypatch.setattr(main, "FRONTEND_DIST", dist)
    monkeypatch.setattr(main.shutil, "which", lambda name: name)
    monkeypatch.setattr(main, "_has_amf", lambda ffmpeg: True)

    with TestClient(main.create_app(tmp_path / "data", run_worker=False)) as client:
        assert client.get("/api/health").json() == {
            "ffmpeg": True,
            "ffprobe": True,
            "yt_dlp": True,
            "video_encoder": "h264_amf",
        }
        assert client.get("/").text == "<h1>Cliper</h1>"
        assert client.get("/app.js").text == "console.log('Cliper')"
        headers = {"Accept": "text/html"}
        assert client.get("/projects/example", headers=headers).text == "<h1>Cliper</h1>"
        assert client.get("/api/unknown", headers=headers).status_code == 404


def test_v2_02_audio_settings_persist_including_zero_values(tmp_path):
    data_dir = tmp_path / "data"
    with TestClient(main.create_app(data_dir, run_worker=False)) as client:
        defaults = client.get("/api/settings").json()
        assert defaults["default_podcast_layout"] == "auto"
        assert defaults["default_bgm_track"] is None
        assert defaults["default_bgm_volume"] == pytest.approx(0.14)
        assert defaults["default_bgm_ducking"] is True
        assert defaults["default_sfx_enabled"] is False
        assert defaults["default_sfx_volume"] == pytest.approx(0.32)

        updated = client.put(
            "/api/settings",
            json={
                "default_podcast_layout": "podcast_auto_switch",
                "default_bgm_track": "warm_podcast_pad.wav",
                "default_bgm_volume": 0.0,
                "default_bgm_ducking": False,
                "default_sfx_enabled": False,
                "default_sfx_volume": 0.0,
            },
        )
        assert updated.status_code == 200
        body = updated.json()
        assert body["default_podcast_layout"] == "podcast_auto_switch"
        assert body["default_bgm_track"] == "warm_podcast_pad.wav"
        assert body["default_bgm_volume"] == 0.0
        assert body["default_bgm_ducking"] is False
        assert body["default_sfx_enabled"] is False
        assert body["default_sfx_volume"] == 0.0

    # Verify persistence across app restart (specifically ensuring 0.0 is NOT lost).
    with TestClient(main.create_app(data_dir, run_worker=False)) as client:
        reloaded = client.get("/api/settings").json()
        assert reloaded["default_podcast_layout"] == "podcast_auto_switch"
        assert reloaded["default_bgm_track"] == "warm_podcast_pad.wav"
        assert reloaded["default_bgm_volume"] == 0.0
        assert reloaded["default_bgm_ducking"] is False
        assert reloaded["default_sfx_enabled"] is False
        assert reloaded["default_sfx_volume"] == 0.0


def test_v2_04_render_engine_settings_and_renderers_status(tmp_path):
    data_dir = tmp_path / "data"
    with TestClient(main.create_app(data_dir, run_worker=False)) as client:
        assert client.get("/api/settings").json()["render_engine"] == "ffmpeg"
        assert client.put("/api/settings", json={"render_engine": "unknown"}).status_code == 422
        assert client.put("/api/settings", json={"render_engine": None}).status_code == 422

        updated = client.put("/api/settings", json={"render_engine": "remotion"})
        assert updated.status_code == 200
        assert updated.json()["render_engine"] == "remotion"

        renderers = client.get("/api/renderers")
        assert renderers.status_code == 200
        body = renderers.json()
        assert body["active_engine"] == "remotion"
        assert "ffmpeg" in body
        assert body["remotion"]["resources"]["recommended_concurrency"] >= 1
        assert body["remotion"]["resources"]["cpu_count"] >= 1
        assert body["remotion"]["resources"]["total_ram_gb"] > 0

    with TestClient(main.create_app(data_dir, run_worker=False)) as client:
        assert client.get("/api/settings").json()["render_engine"] == "remotion"
