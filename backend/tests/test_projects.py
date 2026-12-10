from time import monotonic, sleep

import pytest
from fastapi.testclient import TestClient

from app import pipeline
from app.main import create_app
from app.models import ClipEditPlan


VIDEO_URL = "https://www.youtube.com/watch?v=jNQXAC9IVRw"
WORDS = [
    {"start": 0, "end": 0.2, "word": "Awal"},
    {"start": 1.1, "end": 1.5, "word": "setelah"},
    {"start": 1.9, "end": 2.3, "word": "akhir"},
]
MOMENTS = [
    {"start": 6, "end": 8, "title": "Pertama", "score": 99},
    {"start": 8, "end": 10, "title": "Kedua", "score": 80},
    {"start": 10, "end": 12, "title": "Ketiga", "score": 75},
]


@pytest.fixture
def media_stages(monkeypatch):
    calls = []

    def get_video_duration(url):
        assert url == VIDEO_URL
        calls.append("metadata")
        return 15

    def download_segment(url, start, end, destination):
        assert url == VIDEO_URL
        calls.append(("segment", start, end))
        destination.write_bytes(b"selected interval")

    def extract_segment_audio(segment, audio):
        assert segment.read_bytes() == b"selected interval"
        calls.append("extract")
        audio.write_bytes(b"selected audio")

    def transcribe(audio):
        assert audio.read_bytes() == b"selected audio"
        calls.append("transcribe")
        return WORDS

    def analyze(url, duration, *, api_key, model, max_clips=3):
        assert url == VIDEO_URL and duration == 15
        assert api_key == "test-key"
        assert model == "test-model"
        calls.append("analyze")
        return MOMENTS

    def render(video, words, moment, destination, *, source_offset):
        assert video.read_bytes() == b"selected interval"
        assert source_offset == moment["start"]
        assert words[1]["start"] == pytest.approx(source_offset + 1.1)
        calls.append(moment["title"])
        destination.write_bytes(b"mock mp4")

    monkeypatch.setattr(pipeline, "get_video_duration", get_video_duration)
    monkeypatch.setattr(pipeline, "download_segment", download_segment)
    monkeypatch.setattr(pipeline, "extract_segment_audio", extract_segment_audio)
    monkeypatch.setattr(pipeline, "transcribe", transcribe)
    monkeypatch.setattr(pipeline, "analyze_youtube", analyze)
    monkeypatch.setattr(pipeline, "render_clip", render)
    return calls, render


def create_project(client):
    assert client.put("/api/settings", json={"gemini_api_key": "test-key", "gemini_model": "test-model"}).status_code == 200
    response = client.post("/api/projects/from-url", json={"url": f"  {VIDEO_URL}  "})
    assert response.status_code == 202, response.text
    return response.json()["id"]


def wait_for_project(client, project_id):
    deadline = monotonic() + 5
    while monotonic() < deadline:
        response = client.get(f"/api/projects/{project_id}")
        assert response.status_code == 200
        project = response.json()
        if project["status"] in {"ready", "failed"}:
            return project
        sleep(0.01)
    pytest.fail("Project did not finish")


def test_url_validation(tmp_path):
    with TestClient(create_app(tmp_path, run_worker=False)) as client:
        for url in ("", "https://youtube.com.example.com/watch?v=jNQXAC9IVRw"):
            response = client.post("/api/projects/from-url", json={"url": url})
            assert response.status_code == 422
        assert client.get("/api/projects/unknown").status_code == 404


def test_project_reports_metadata_failure(tmp_path, monkeypatch):
    def get_video_duration(_url):
        raise RuntimeError("unavailable video")

    monkeypatch.setattr(pipeline, "get_video_duration", get_video_duration)
    with TestClient(create_app(tmp_path)) as client:
        project = wait_for_project(client, create_project(client))
        assert (project["status"], project["stage"]) == ("failed", "download")
        assert "YouTube publik" in project["error"]


def test_project_stops_before_media_when_gemini_fails(tmp_path, monkeypatch, media_stages):
    calls, _ = media_stages

    def analyze(*args, **kwargs):
        raise RuntimeError("video input unavailable")

    monkeypatch.setattr(pipeline, "analyze_youtube", analyze)
    with TestClient(create_app(tmp_path)) as client:
        project = wait_for_project(client, create_project(client))
        assert (project["status"], project["stage"]) == ("failed", "analyze")
        assert calls == ["metadata"]


def test_segment_failure_stops_without_downloading_other_intervals(tmp_path, monkeypatch, media_stages):
    calls, _ = media_stages

    def download_segment(_url, start, end, destination):
        calls.append(("segment", start, end))
        destination.write_bytes(b"incomplete interval")
        raise RuntimeError("range unavailable")

    monkeypatch.setattr(pipeline, "download_segment", download_segment)
    with TestClient(create_app(tmp_path)) as client:
        project_id = create_project(client)
        project = wait_for_project(client, project_id)
        assert (project["status"], project["stage"]) == ("failed", "render")
        assert "Segmen video gagal" in project["error"]
        assert calls == ["metadata", "analyze", ("segment", 6, 8)]
        assert sorted(path.name for path in (tmp_path / "projects" / project_id).iterdir()) == ["moments.json"]


def test_whole_video_candidate_is_never_downloaded(tmp_path, monkeypatch, media_stages):
    calls, _ = media_stages
    whole = {"start": 0, "end": 15, "title": "Full source", "score": 100}
    monkeypatch.setattr(pipeline, "analyze_youtube", lambda *args, **kwargs: [whole, MOMENTS[0]])
    with TestClient(create_app(tmp_path)) as client:
        project = wait_for_project(client, create_project(client))
        assert project["status"] == "ready"
        assert [clip["title"] for clip in project["clips"]] == ["Pertama"]
        assert [call for call in calls if isinstance(call, tuple)] == [("segment", 6, 8)]


def test_retry_keeps_completed_clip_and_finishes_job(tmp_path, monkeypatch, media_stages):
    calls, render = media_stages

    def fail_second(_video, _words, moment, destination, *, source_offset):
        if moment == MOMENTS[1]:
            raise RuntimeError("render failed")
        render(_video, _words, moment, destination, source_offset=source_offset)

    monkeypatch.setattr(pipeline, "render_clip", fail_second)
    app = create_app(tmp_path)
    with TestClient(app) as client:
        project_id = create_project(client)
        failed = wait_for_project(client, project_id)
        assert (failed["status"], failed["stage"]) == ("failed", "render"), failed
        assert len(failed["clips"]) == 1

        monkeypatch.setattr(pipeline, "render_clip", render)
        assert client.post(f"/api/projects/{project_id}/retry").status_code == 202
        ready = wait_for_project(client, project_id)
        assert (ready["status"], ready["stage"], ready["progress"]) == ("ready", "ready", 100), ready
        assert ready["job_id"] != failed["job_id"]
        assert client.post(f"/api/projects/{project_id}/retry").json()["job_id"] == ready["job_id"]
        assert ready["clips"][0] == failed["clips"][0]
        assert [clip["title"] for clip in ready["clips"]] == [moment["title"] for moment in MOMENTS]
        assert calls == [
            "metadata", "analyze", ("segment", 6, 8), "extract", "transcribe", "Pertama",
            ("segment", 8, 10), "extract", "transcribe",
            ("segment", 8, 10), "extract", "transcribe", "Kedua",
            ("segment", 10, 12), "extract", "transcribe", "Ketiga",
        ]
        project_dir = tmp_path / "projects" / project_id
        assert len(list(project_dir.rglob("*.mp4"))) == 3
        assert not list(project_dir.rglob("*.wav"))
        assert (project_dir / "moments.json").is_file()
        response = client.get(ready["clips"][0]["play_url"], headers={"Range": "bytes=0-3"})
        assert response.status_code == 206
        assert response.content == b"mock"
        assert client.get(ready["clips"][0]["download_url"]).headers["content-disposition"].startswith("attachment")
        with app.state.db.connect() as connection:
            row = connection.execute("SELECT plan_json FROM clips WHERE id = ?", (ready["clips"][0]["id"],)).fetchone()
        words = ClipEditPlan.model_validate_json(row["plan_json"]).captions.words
        assert [word.word for word in words] == ["Awal", "setelah", "akhir"]
        assert words[0].start == 0
        assert words[1].start == pytest.approx(1.1)
        assert words[-1].end == 2


@pytest.mark.parametrize("count", [0, 1, 2])
def test_projects_can_finish_with_fewer_than_three_clips(tmp_path, monkeypatch, media_stages, count):
    calls, _ = media_stages
    monkeypatch.setattr(pipeline, "analyze_youtube", lambda *args, **kwargs: MOMENTS[:count])
    with TestClient(create_app(tmp_path)) as client:
        project = wait_for_project(client, create_project(client))
        assert project["status"] == "ready", project
        assert len(project["clips"]) == count
        assert [call for call in calls if isinstance(call, tuple)] == [
            ("segment", moment["start"], moment["end"]) for moment in MOMENTS[:count]
        ]


def test_v1_10_project_respects_custom_max_clips(tmp_path, monkeypatch, media_stages):
    calls, _ = media_stages
    many_moments = [
        {"start": 0.5 + i * 1.5, "end": 1.8 + i * 1.5, "title": f"Klip {i + 1}", "score": 95 - i}
        for i in range(8)
    ]
    seen_max = []

    def analyze(url, duration, *, api_key, model, max_clips=3):
        seen_max.append(max_clips)
        return many_moments[:max_clips]

    monkeypatch.setattr(pipeline, "analyze_youtube", analyze)
    with TestClient(create_app(tmp_path)) as client:
        assert client.put("/api/settings", json={"gemini_api_key": "test-key", "gemini_model": "test-model"}).status_code == 200
        assert client.post("/api/projects/from-url", json={"url": VIDEO_URL, "max_clips": 0}).status_code == 422
        assert client.post("/api/projects/from-url", json={"url": VIDEO_URL, "max_clips": 11}).status_code == 422

        created = client.post("/api/projects/from-url", json={"url": VIDEO_URL, "max_clips": 5})
        assert created.status_code == 202
        assert created.json()["max_clips"] == 5
        project = wait_for_project(client, created.json()["id"])
        assert project["status"] == "ready"
        assert seen_max == [5]
        assert len(project["clips"]) == 5


def test_v1_10_groq_sparse_falls_back_to_local_and_gemini(tmp_path, monkeypatch):
    from app.projects import render_from_url

    calls = []

    def fake_download(url, start, end, dest):
        dest.write_bytes(b"fake-segment")

    def fake_extract(segment, audio):
        audio.write_bytes(b"RIFFmockwav")

    def fake_compress(audio, mp3):
        mp3.write_bytes(b"ID3mockmp3")

    def fake_groq(audio_mp3, *, api_key):
        calls.append("groq")
        return [
            {"start": 0.0, "end": 0.5, "word": "Terima"},
            {"start": 0.5, "end": 1.0, "word": "kasih."},
        ]

    def fake_local(audio):
        calls.append("local")
        return [{"start": i * 0.8, "end": i * 0.8 + 0.4, "word": f"kata{i}"} for i in range(8)]

    def fake_retranscribe(audio_mp3, words, *, api_key, model):
        calls.append("gemini_retranscribe")
        return [
            {"start": i * 0.8, "end": i * 0.8 + 0.4, "word": f"benar{i}"}
            for i in range(len(words))
        ]

    def fake_render(video, words, moment, output, *, source_offset):
        calls.append(("render", [w["word"] for w in words]))
        output.write_bytes(b"mock-mp4")

    monkeypatch.setattr(pipeline, "download_segment", fake_download)
    monkeypatch.setattr(pipeline, "extract_segment_audio", fake_extract)
    monkeypatch.setattr(pipeline, "compress_audio_for_proofread", fake_compress)
    monkeypatch.setattr(pipeline, "transcribe_groq", fake_groq)
    monkeypatch.setattr(pipeline, "transcribe", fake_local)
    monkeypatch.setattr(pipeline, "retranscribe_segments_with_gemini", fake_retranscribe)
    monkeypatch.setattr(pipeline, "render_clip", fake_render)

    plan = render_from_url(
        VIDEO_URL,
        {"start": 10.0, "end": 25.0, "title": "Test", "score": 90},
        tmp_path / "out.mp4",
        clip_id="c1",
        project_id="p1",
        gemini_api_key="g-key",
        gemini_model="gemini-test",
        transcription_provider="groq",
        groq_api_key="groq-key",
    )
    assert calls[:3] == ["groq", "local", "gemini_retranscribe"]
    assert [w.word for w in plan.captions.words] == [f"benar{i}" for i in range(8)]


def test_v1_10_empty_local_whisper_falls_back_to_gemini_direct(tmp_path, monkeypatch):
    from app.projects import render_from_url

    calls = []

    monkeypatch.setattr(pipeline, "download_segment", lambda u, s, e, d: d.write_bytes(b"seg"))
    monkeypatch.setattr(pipeline, "extract_segment_audio", lambda s, a: a.write_bytes(b"RIFFmockwav"))
    monkeypatch.setattr(pipeline, "compress_audio_for_proofread", lambda a, m: m.write_bytes(b"ID3mockmp3"))
    monkeypatch.setattr(pipeline, "transcribe", lambda a: calls.append("local") or [])
    monkeypatch.setattr(
        pipeline,
        "transcribe_audio_with_gemini",
        lambda mp3, *, clip_duration, api_key, model: (
            calls.append(("gemini_direct", clip_duration))
            or [{"start": i * 1.0, "end": i * 1.0 + 0.5, "word": f"direct{i}"} for i in range(7)]
        ),
    )
    monkeypatch.setattr(pipeline, "render_clip", lambda v, w, m, o, *, source_offset: o.write_bytes(b"mp4"))

    plan = render_from_url(
        VIDEO_URL,
        {"start": 5.0, "end": 20.0, "title": "Direct", "score": 88},
        tmp_path / "direct.mp4",
        clip_id="c2",
        project_id="p2",
        gemini_api_key="g-key",
        gemini_model="gemini-test",
        transcription_provider="local_whisper",
    )
    assert calls == ["local", ("gemini_direct", 15.0)]
    assert [w.word for w in plan.captions.words] == [f"direct{i}" for i in range(7)]


def test_padded_download_snaps_mid_sentence_ending_to_complete_thought(tmp_path, monkeypatch):
    from app.projects import render_from_url

    fetched_ranges = []

    def fake_download(url, start, end, dest):
        fetched_ranges.append((start, end))
        dest.write_bytes(b"fake-segment")

    # Padded download is [92.0, 165.0] for rough moment [100.0, 130.0] (-8s head, +35s tail).
    # At t=130.0 (rel 38.0), speaker is mid-sentence ("kalau kamu"); sentence finishes at rel 42.0 ("sukses.").
    padded_words = [
        {"start": 8.2, "end": 8.8, "word": "Bahaya"},
        {"start": 8.8, "end": 9.4, "word": "mimpi"},
        {"start": 9.4, "end": 10.0, "word": "rendah."},
        {"start": 37.0, "end": 37.6, "word": "kalau"},
        {"start": 37.6, "end": 38.1, "word": "kamu"},
        {"start": 38.2, "end": 39.0, "word": "berani"},
        {"start": 39.0, "end": 40.0, "word": "mencoba"},
        {"start": 40.0, "end": 41.2, "word": "pasti"},
        {"start": 41.2, "end": 42.0, "word": "sukses."},
        {"start": 44.0, "end": 44.8, "word": "Selanjutnya"},
    ]

    monkeypatch.setattr(pipeline, "download_segment", fake_download)
    monkeypatch.setattr(pipeline, "extract_segment_audio", lambda s, a: a.write_bytes(b"fake-audio"))
    monkeypatch.setattr(pipeline, "transcribe", lambda a: padded_words)
    monkeypatch.setattr(pipeline, "render_clip", lambda v, w, m, o, *, source_offset: o.write_bytes(b"mp4"))

    plan = render_from_url(
        VIDEO_URL,
        {"start": 100.0, "end": 130.0, "title": "Mimpi", "score": 90},
        tmp_path / "snapped.mp4",
        clip_id="c3",
        project_id="p3",
        source_duration=600.0,
    )
    assert fetched_ranges == [(92.0, 165.0)]
    assert plan.source_end == pytest.approx(92.0 + 42.0 + 0.25, abs=0.05)
    assert plan.captions.words[-1].word == "sukses."


def test_build_clip_filename_sanitizes_and_deduplicates():
    from app.projects import build_clip_filename

    assert build_clip_filename("Jangan Kejar Kupu-Kupu, Buat Taman", "abcdef123456") == (
        "Jangan Kejar Kupu-Kupu, Buat Taman.mp4"
    )
    assert build_clip_filename("Kapan Harus Mulai Delegasi?", "abcdef123456") == (
        "Kapan Harus Mulai Delegasi.mp4"
    )
    assert build_clip_filename('Rahasia: "Sukses" / Cepat | 100%*', "abcdef123456") == (
        "Rahasia Sukses Cepat 100%.mp4"
    )
    assert build_clip_filename("???...", "abcdef123456") == "clip-abcdef12.mp4"
    assert build_clip_filename("CON", "abcdef123456") == "CON (abcdef12).mp4"
    assert build_clip_filename("Judul Sudah.mp4", "abcdef123456") == "Judul Sudah.mp4"

    used: set[str] = set()
    assert build_clip_filename("Judul Sama", "11111111aaaa", used_names=used) == "Judul Sama.mp4"
    assert build_clip_filename("Judul Sama", "22222222bbbb", used_names=used) == "Judul Sama (2).mp4"
    assert build_clip_filename("judul sama", "33333333cccc", used_names=used) == "judul sama (3).mp4"


def test_clip_download_and_output_use_generated_title(tmp_path, monkeypatch, media_stages):
    from urllib.parse import unquote

    titled_moments = [
        {"start": 6, "end": 8, "title": "Jangan Kejar Kupu-Kupu, Buat Taman", "score": 96},
        {"start": 8, "end": 10, "title": "Kapan Harus Mulai Delegasi?", "score": 92},
    ]
    monkeypatch.setattr(pipeline, "analyze_youtube", lambda *args, **kwargs: titled_moments)

    with TestClient(create_app(tmp_path)) as client:
        project_id = create_project(client)
        ready = wait_for_project(client, project_id)
        assert ready["status"] == "ready"
        assert [clip["filename"] for clip in ready["clips"]] == [
            "Jangan Kejar Kupu-Kupu, Buat Taman.mp4",
            "Kapan Harus Mulai Delegasi.mp4",
        ]

        project_dir = tmp_path / "projects" / project_id
        mp4_names = sorted(path.name for path in project_dir.glob("*.mp4"))
        assert mp4_names == [
            "Jangan Kejar Kupu-Kupu, Buat Taman.mp4",
            "Kapan Harus Mulai Delegasi.mp4",
        ]

        for clip in ready["clips"]:
            response = client.get(clip["download_url"])
            assert response.status_code == 200
            disposition = unquote(response.headers["content-disposition"])
            assert disposition.startswith("attachment")
            assert clip["filename"] in disposition


def test_caption_credit_and_source_credit_formatting():
    from app.projects import build_source_credit_text, format_caption_with_credit

    formatted = format_caption_with_credit(
        "Fokus bangun kualitas diri dulu. #Mindset #Quotes #Sukses",
        channel_handle="@DeddyCorbuzier",
        channel_name="Deddy Corbuzier",
        source_title="PRILLY: JANGAN KEJAR KUPU-KUPU!",
    )
    assert formatted == (
        "Fokus bangun kualitas diri dulu.\n\n"
        "Source / Full Video: @DeddyCorbuzier (YouTube)\n"
        "Episode: PRILLY: JANGAN KEJAR KUPU-KUPU!\n\n"
        "#Mindset #Quotes #Sukses"
    )
    # Idempotent if called again
    assert format_caption_with_credit(
        formatted,
        channel_handle="@DeddyCorbuzier",
        channel_name="Deddy Corbuzier",
        source_title="PRILLY: JANGAN KEJAR KUPU-KUPU!",
    ) == formatted

    # Falls back to channel name when @handle is absent
    fallback = format_caption_with_credit(
        "Ringkasan singkat.",
        channel_handle=None,
        channel_name="Podcast Bisnis",
        source_title="Strategi 2026",
    )
    assert "Source / Full Video: Podcast Bisnis (YouTube)" in fallback
    assert "Episode: Strategi 2026" in fallback

    assert build_source_credit_text("Deddy Corbuzier", "@DeddyCorbuzier") == "Cr: YT / Deddy Corbuzier"
    assert build_source_credit_text(None, "@poinnyaginii") == "Cr: YT / @poinnyaginii"
    assert build_source_credit_text(None, None) is None


def test_project_stores_youtube_metadata_and_applies_branding(tmp_path, monkeypatch, media_stages):
    monkeypatch.setattr(
        pipeline,
        "get_video_metadata",
        lambda url: {
            "duration": 15.0,
            "title": "Cara Bangun Tim Kuat",
            "channel_name": "Raymond Chin",
            "channel_handle": "@RaymondChin",
        },
    )
    rich_moments = [
        {
            "start": 6,
            "end": 8,
            "title": "Kapan Mulai Delegasi",
            "score": 94,
            "social_caption": "Belajar delegasi sejak awal. #Bisnis #Leadership",
        }
    ]
    monkeypatch.setattr(pipeline, "analyze_youtube", lambda *args, **kwargs: rich_moments)

    app = create_app(tmp_path)
    with TestClient(app) as client:
        assert client.put(
            "/api/settings",
            json={
                "gemini_api_key": "test-key",
                "gemini_model": "test-model",
                "brand_watermark": "@poinnyaginii",
                "watermark_position": "anti_theft",
                "show_source_credit": True,
            },
        ).status_code == 200

        created = client.post("/api/projects/from-url", json={"url": VIDEO_URL})
        assert created.status_code == 202
        ready = wait_for_project(client, created.json()["id"])
        assert ready["status"] == "ready"
        assert ready["source_title"] == "Cara Bangun Tim Kuat"
        assert ready["channel_name"] == "Raymond Chin"
        assert ready["channel_handle"] == "@RaymondChin"

        caption = ready["clips"][0]["social_caption"]
        assert "Belajar delegasi sejak awal." in caption
        assert "Source / Full Video: @RaymondChin (YouTube)" in caption
        assert "Episode: Cara Bangun Tim Kuat" in caption
        assert caption.endswith("#Bisnis #Leadership")

        with app.state.db.connect() as connection:
            row = connection.execute(
                "SELECT plan_json FROM clips WHERE id = ?",
                (ready["clips"][0]["id"],),
            ).fetchone()
        plan = ClipEditPlan.model_validate_json(row["plan_json"])
        assert plan.branding is not None
        assert plan.branding.watermark_text == "@poinnyaginii"
        assert plan.branding.watermark_position == "anti_theft"
        assert plan.branding.source_credit_text == "Cr: YT / Raymond Chin"


def test_v1_07_list_delete_and_options_flow(tmp_path, monkeypatch, media_stages):
    captured = {}

    def analyze(url, duration, *, api_key, model, max_clips=3, duration_preset="standard", language="auto"):
        captured["max_clips"] = max_clips
        captured["duration_preset"] = duration_preset
        captured["language"] = language
        return MOMENTS[:1]

    monkeypatch.setattr(pipeline, "analyze_youtube", analyze)

    app = create_app(tmp_path)
    with TestClient(app) as client:
        assert client.put("/api/settings", json={"gemini_api_key": "test-key", "gemini_model": "test-model"}).status_code == 200
        created = client.post(
            "/api/projects/from-url",
            json={"url": VIDEO_URL, "max_clips": 5, "duration_preset": "short", "language": "id"},
        )
        assert created.status_code == 202
        project_id = created.json()["id"]
        ready = wait_for_project(client, project_id)
        assert ready["status"] == "ready"
        assert ready["duration_preset"] == "short"
        assert ready["language"] == "id"
        assert captured == {"max_clips": 5, "duration_preset": "short", "language": "id"}

        listed = client.get("/api/projects").json()
        assert len(listed) == 1
        assert listed[0]["id"] == project_id
        assert listed[0]["clip_count"] == 1
        assert listed[0]["status"] == "ready"

        # Running project cannot be deleted
        with app.state.db.connect() as conn:
            conn.execute("UPDATE projects SET status = 'running' WHERE id = ?", (project_id,))
        assert client.delete(f"/api/projects/{project_id}").status_code == 409

        # Ready project can be deleted cleanly (DB + files)
        with app.state.db.connect() as conn:
            conn.execute("UPDATE projects SET status = 'ready' WHERE id = ?", (project_id,))
        assert (tmp_path / "projects" / project_id).is_dir()
        assert client.delete(f"/api/projects/{project_id}").status_code == 204
        assert not (tmp_path / "projects" / project_id).exists()
        assert client.get("/api/projects").json() == []
        assert client.delete(f"/api/projects/{project_id}").status_code == 404


def test_quality_grounding_renames_clip_and_proofreads_groq(tmp_path, monkeypatch):
    from array import array
    import math
    import wave

    def write_test_wav(dest):
        sr = 16000
        samples = array("h")
        for i in range(sr * 25):
            val = int(4000 * math.sin(2 * math.pi * 440 * (i / sr)))
            samples.append(val)
        with wave.open(str(dest), "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(samples.tobytes())

    monkeypatch.setattr(
        pipeline,
        "get_video_metadata",
        lambda url: {"duration": 600.0, "title": "Podcast Jerome Polin", "channel_name": "Suara Berkelas", "channel_handle": "@SuaraBerkelas"},
    )
    monkeypatch.setattr(pipeline, "get_youtube_transcript_anchor", lambda url, language="auto": "[00:01:40] Jerome bahas survei lokasi")
    monkeypatch.setattr(
        pipeline,
        "analyze_youtube",
        lambda url, duration, **kwargs: [{"start": 100.0, "end": 130.0, "title": "Judul Meleset Awal", "score": 95}],
    )
    monkeypatch.setattr(pipeline, "download_segment", lambda url, s, e, dest: dest.write_bytes(b"fake-seg"))
    monkeypatch.setattr(pipeline, "extract_segment_audio", lambda seg, wav: write_test_wav(wav))
    monkeypatch.setattr(pipeline, "compress_audio_for_proofread", lambda wav, mp3: mp3.write_bytes(b"ID3mp3"))
    monkeypatch.setattr(
        pipeline,
        "transcribe_groq",
        lambda mp3, *, api_key: [
            {"start": 8.0 + i * 0.9, "end": 8.6 + i * 0.9, "word": word}
            for i, word in enumerate([
                "Jerome", "Pauline", "bilang", "survei", "lokasi", "itu", "penting", "banget",
                "karena", "kita", "harus", "lihat", "medan", "bangunan", "langsung", "di",
                "lapangan", "sebelum", "syuting", "dimulai", "supaya", "semua", "tim", "bisa",
                "bekerja", "dengan", "aman", "nyaman", "dan", "lancar.",
            ])
        ],
    )
    monkeypatch.setattr(
        pipeline,
        "proofread_transcript_text_with_gemini",
        lambda words, **kwargs: [{**w, "word": "Polin" if w["word"] == "Pauline" else w["word"]} for w in words],
    )
    monkeypatch.setattr(
        pipeline,
        "refine_and_ground_clip_with_gemini",
        lambda words, *, moment, approx_start, approx_end, fetch_start, fetch_end, **kwargs: {
            **moment,
            "start": 100.0,
            "end": 127.0,
            "title": "Pentingnya Survei Lokasi Sebelum Syuting",
            "hook_text": "Wajib Survei Lokasi!",
            "social_caption": "Survei lokasi menentukan kelancaran syuting. #Produksi #Podcast",
        },
    )
    monkeypatch.setattr(pipeline, "render_clip", lambda v, w, m, o, *, source_offset: o.write_bytes(b"mock-mp4"))

    app = create_app(tmp_path)
    with TestClient(app) as client:
        assert client.put(
            "/api/settings",
            json={
                "gemini_api_key": "test-key",
                "gemini_model": "test-model",
                "transcription_provider": "groq",
                "groq_api_key": "groq-key",
            },
        ).status_code == 200
        created = client.post("/api/projects/from-url", json={"url": VIDEO_URL})
        assert created.status_code == 202
        ready = wait_for_project(client, created.json()["id"])
        assert ready["status"] == "ready"
        clip = ready["clips"][0]
        assert clip["title"] == "Pentingnya Survei Lokasi Sebelum Syuting"
        assert clip["filename"] == "Pentingnya Survei Lokasi Sebelum Syuting.mp4"
        assert (tmp_path / "projects" / ready["id"] / "Pentingnya Survei Lokasi Sebelum Syuting.mp4").is_file()
        with app.state.db.connect() as conn:
            row = conn.execute("SELECT plan_json FROM clips WHERE id = ?", (clip["id"],)).fetchone()
        plan = ClipEditPlan.model_validate_json(row["plan_json"])
        words = [w.word for w in plan.captions.words]
        assert "Polin" in words
        assert "Pauline" not in words


def test_v1_08_clip_plan_edit_and_reexport(tmp_path, monkeypatch, media_stages):
    calls, _ = media_stages
    with TestClient(create_app(tmp_path)) as client:
        project_id = create_project(client)
        ready = wait_for_project(client, project_id)
        clip = ready["clips"][0]
        clip_id = clip["id"]

        fetched = client.get(f"/api/clips/{clip_id}/plan")
        assert fetched.status_code == 200
        plan = fetched.json()["plan"]
        assert plan["title"] == "Pertama"
        assert client.get("/api/clips/unknown/plan").status_code == 404

        # Edit title, subtitle preset, word typo/emphasis, hook banner, and trim
        plan["title"] = "Judul Baru Setelah Edit"
        plan["captions"]["preset"] = "minimal_cinematic"
        plan["captions"]["words"][0]["word"] = "Pembuka"
        plan["captions"]["words"][0]["emphasis"] = "alert"
        plan["hook_overlay"] = {"enabled": True, "text": "Hook Baru", "duration_sec": 2.5}
        plan["source_end"] = plan["source_end"] + 0.5

        saved = client.put(f"/api/clips/{clip_id}/plan", json=plan)
        assert saved.status_code == 200
        saved_plan = saved.json()["plan"]
        assert saved_plan["title"] == "Judul Baru Setelah Edit"
        assert saved_plan["captions"]["preset"] == "minimal_cinematic"
        assert saved_plan["captions"]["words"][0]["word"] == "Pembuka"
        assert saved_plan["captions"]["words"][0]["emphasis"] == "alert"

        # Validation: source_end beyond source_duration rejected
        bad_plan = {**saved_plan, "source_end": 999.0}
        assert client.put(f"/api/clips/{clip_id}/plan", json=bad_plan).status_code == 422

        # Re-export MP4 from updated plan -> renames file on disk, cleans up old file, updates play_url
        project_dir = tmp_path / "projects" / project_id
        assert (project_dir / "Pertama.mp4").is_file()
        exported = client.post(f"/api/clips/{clip_id}/export")
        assert exported.status_code == 200
        updated_clip = exported.json()["clip"]
        assert updated_clip["title"] == "Judul Baru Setelah Edit"
        assert updated_clip["filename"] == "Judul Baru Setelah Edit.mp4"
        assert "?v=" in updated_clip["play_url"]
        assert (project_dir / "Judul Baru Setelah Edit.mp4").is_file()
        assert not (project_dir / "Pertama.mp4").exists()


def test_v1_02_twitch_url_end_to_end_transcribes_and_saves_metadata(tmp_path, monkeypatch):
    twitch_url = "https://www.twitch.tv/videos/123456789"
    calls = []

    monkeypatch.setattr(
        pipeline,
        "get_rich_video_metadata",
        lambda url: {
            "platform": "twitch",
            "duration": 180.0,
            "title": "Clutch Gaming Highlight",
            "channel_name": "StreamerPro",
            "channel_handle": None,
            "width": 1920,
            "height": 1080,
            "fps": 60.0,
            "thumbnail": "https://static-cdn.jtvnw.net/thumb.jpg",
            "chapters": [],
            "heatmap": [],
        },
    )
    monkeypatch.setattr(
        pipeline,
        "download_source_audio",
        lambda url, dest: calls.append("twitch_audio") or dest.write_bytes(b"RIFFmockwav"),
    )
    monkeypatch.setattr(
        pipeline,
        "transcribe_with_cache",
        lambda wav, cache, **kwargs: (
            calls.append("transcribe_cache")
            or cache.write_text(
                '{"provider":"local_whisper","words":[{"start":20,"end":21,"word":"Clutch!"}],"segments":[{"start":20,"end":45,"text":"Clutch!"}],"silence_gaps":[],"audio_energy":[]}',
                encoding="utf-8",
            )
            or {"provider": "local_whisper", "words": [{"start": 20, "end": 21, "word": "Clutch!"}], "segments": [{"start": 20, "end": 45, "text": "Clutch!"}], "silence_gaps": [], "audio_energy": []}
        ),
    )
    monkeypatch.setattr(
        pipeline,
        "analyze_transcript_moments",
        lambda tr, dur, **kwargs: calls.append("analyze_transcript") or [{"start": 20.0, "end": 45.0, "title": "Momen Clutch", "score": 96}],
    )
    monkeypatch.setattr(pipeline, "download_segment", lambda url, s, e, dest: calls.append(("segment", s, e)) or dest.write_bytes(b"seg"))
    monkeypatch.setattr(pipeline, "extract_segment_audio", lambda seg, wav: wav.write_bytes(b"wav"))
    monkeypatch.setattr(pipeline, "transcribe", lambda wav: [{"start": 1.0, "end": 2.0, "word": "Clutch!"}])
    monkeypatch.setattr(pipeline, "render_clip", lambda v, w, m, o, *, source_offset: o.write_bytes(b"mp4"))

    with TestClient(create_app(tmp_path)) as client:
        assert client.put("/api/settings", json={"gemini_api_key": "test-key", "gemini_model": "test-model"}).status_code == 200
        created = client.post("/api/projects/from-url", json={"url": twitch_url})
        assert created.status_code == 202
        ready = wait_for_project(client, created.json()["id"])
        assert ready["status"] == "ready"
        assert ready["clips"][0]["title"] == "Momen Clutch"
        project_dir = tmp_path / "projects" / ready["id"]
        assert (project_dir / "metadata.json").is_file()
        assert (project_dir / "transcript.json").is_file()
        assert calls[:3] == ["twitch_audio", "transcribe_cache", "analyze_transcript"]


def test_v2_02_audio_library_bgm_upload_stream_and_delete(tmp_path):
    from app.models import AppSettings
    from app.projects import make_plan

    with TestClient(create_app(tmp_path, run_worker=False)) as client:
        lib = client.get("/api/audio/library")
        assert lib.status_code == 200
        data = lib.json()
        assert {item["id"] for item in data["sfx"]} == {"whoosh", "pop", "ding", "riser"}
        assert any(item["id"] == "warm_podcast_pad.wav" and item["builtin"] for item in data["bgm"])

        streamed = client.get("/api/audio/bgm/warm_podcast_pad.wav")
        assert streamed.status_code == 200
        assert streamed.content[:4] == b"RIFF"

        # Raw binary upload with query filename
        raw_bytes = b"ID3fake-mp3-audio-payload"
        up_raw = client.post(
            "/api/audio/bgm?filename=Lo-Fi%20Chill.mp3",
            content=raw_bytes,
            headers={"Content-Type": "audio/mpeg"},
        )
        assert up_raw.status_code == 201
        raw_track = up_raw.json()
        assert raw_track["id"] == "Lo-Fi_Chill.mp3"
        assert raw_track["builtin"] is False
        assert client.get(raw_track["url"]).content == raw_bytes

        # Standard multipart/form-data upload (zero third-party dependency)
        wav_bytes = b"RIFF0000WAVEfmt custom-wav"
        up_mp = client.post(
            "/api/audio/bgm",
            files={"file": ("Focus Beat.wav", wav_bytes, "audio/wav")},
        )
        assert up_mp.status_code == 201
        mp_track = up_mp.json()
        assert mp_track["id"] == "Focus_Beat.wav"
        assert client.get(mp_track["url"]).content == wav_bytes

        # Invalid extension and empty payload rejected
        assert client.post("/api/audio/bgm?filename=virus.exe", content=b"nope").status_code == 422
        assert client.post("/api/audio/bgm?filename=empty.mp3", content=b"").status_code == 422

        # Built-in track cannot be deleted, custom track can be deleted
        assert client.delete("/api/audio/bgm/warm_podcast_pad.wav").status_code == 400
        assert client.delete(f"/api/audio/bgm/{raw_track['id']}").status_code == 204
        assert client.get(raw_track["url"]).status_code == 404

    # Verify make_plan applies audio_settings defaults and auto-generates whoosh/ding SFX cues.
    settings = AppSettings(
        default_bgm_track="warm_podcast_pad.wav",
        default_bgm_volume=0.14,
        default_bgm_ducking=True,
        default_sfx_enabled=True,
        default_sfx_volume=0.4,
    )
    plan = make_plan(
        "clip_audio_test",
        "proj_audio_test",
        {
            "start": 10.0,
            "end": 22.0,
            "title": "Rahasia Penting",
            "score": 93,
            "hook_text": "RAHASIA BESAR",
            "emphasis_keywords": ["ini", "rahasia"],
        },
        [
            {"start": 10.2, "end": 10.8, "word": "Ini"},
            {"start": 17.2, "end": 17.9, "word": "rahasia"},
            {"start": 18.0, "end": 18.8, "word": "penting."},
        ],
        audio_settings=settings,
    )
    assert plan.audio.bgm_track == "warm_podcast_pad.wav"
    assert plan.audio.bgm_volume == pytest.approx(0.14)
    assert plan.audio.bgm_ducking is True
    assert plan.audio.sfx_enabled is True
    assert plan.audio.sfx_volume == pytest.approx(0.4)
    cue_names = [cue.name for cue in plan.audio.sfx_cues]
    assert "whoosh" in cue_names
    assert "ding" in cue_names


def test_v2_03_switching_layout_to_auto_switch_clears_stale_geometry():
    from app.models import ClipEditPlan
    from app.projects import _recompute_plan_after_edit

    existing = ClipEditPlan.model_validate({
        "clip_id": "clip_switch",
        "project_id": "proj_switch",
        "source_start": 10.0,
        "source_end": 30.0,
        "title": "Podcast Debat",
        "hook_overlay": {"enabled": False, "text": "", "duration_sec": 0.0},
        "viral_score": {"overall": 90},
        "content_type": "podcast",
        "layout": {
            "mode": "podcast_split",
            "crop_keyframes": [{"t": 0.0, "cx": 0.5, "cy": 0.45, "scale": 1.0}],
            "split_regions": [
                {"slot": "top", "cx": 0.25, "cy": 0.45, "width_ratio": 0.4},
                {"slot": "bottom", "cx": 0.75, "cy": 0.45, "width_ratio": 0.4},
            ],
            "split_windows": None,
        },
        "pacing": {
            "jump_cut_enabled": False,
            "min_silence_sec": 1.1,
            "keep_segments": [{"start": 10.0, "end": 30.0}],
            "punch_in_moments": [],
        },
        "captions": {"preset": "bold_viral", "safe_zone": "tiktok_reels", "words": []},
        "audio": {"normalize_lufs": -14.0, "voice_clarity": True},
    })
    updated = existing.model_copy(
        update={"layout": existing.layout.model_copy(update={"mode": "podcast_auto_switch"})}
    )
    cleaned = _recompute_plan_after_edit(existing, updated, source_duration=120.0)
    assert cleaned.layout.mode == "podcast_auto_switch"
    assert cleaned.layout.crop_keyframes == []
    assert cleaned.layout.split_regions is None
    assert cleaned.layout.split_windows is None


def test_v2_04_export_clip_passes_configured_render_engine(tmp_path, monkeypatch):
    seen_engines: list[str] = []

    monkeypatch.setattr(pipeline, "get_video_duration", lambda url: 30.0)
    monkeypatch.setattr(
        pipeline,
        "analyze_youtube",
        lambda url, duration, *, api_key, model, max_clips=3: [
            {"start": 5.0, "end": 12.0, "title": "Remotion Engine Clip", "score": 95}
        ],
    )
    monkeypatch.setattr(
        pipeline,
        "download_segment",
        lambda url, start, end, dest: dest.write_bytes(b"\x00\x00\x00\x18ftypmp42mockvideo"),
    )
    monkeypatch.setattr(pipeline, "extract_segment_audio", lambda seg, wav: wav.write_bytes(b"fake-wav"))
    monkeypatch.setattr(pipeline, "transcribe", lambda wav: [{"start": 1.0, "end": 1.5, "word": "Halo"}])
    monkeypatch.setattr(
        pipeline,
        "analyze_clip_layout",
        lambda seg, **kwargs: {"mode": "blur_fill", "crop_keyframes": [], "split_regions": None},
    )

    def fake_render_plan(video, plan, output, *, source_offset=0.0, data_dir=None, render_engine="ffmpeg"):
        seen_engines.append(render_engine)
        output.write_bytes(b"\x00\x00\x00\x18ftypmp42rendered")

    monkeypatch.setattr(pipeline, "render_plan", fake_render_plan)

    with TestClient(create_app(tmp_path)) as client:
        assert client.put(
            "/api/settings",
            json={"gemini_api_key": "test-key", "gemini_model": "test-model", "render_engine": "remotion"},
        ).status_code == 200
        created = client.post("/api/projects/from-url", json={"url": VIDEO_URL})
        assert created.status_code == 202
        ready = wait_for_project(client, created.json()["id"])
        assert ready["status"] == "ready"
        assert seen_engines == ["remotion"]

        clip_id = ready["clips"][0]["id"]
        assert client.put("/api/settings", json={"render_engine": "ffmpeg"}).status_code == 200
        assert client.post(f"/api/clips/{clip_id}/export").status_code == 200
        assert seen_engines == ["remotion", "ffmpeg"]
        project_dir = tmp_path / "projects" / ready["id"]
        assert len(list(project_dir.rglob("*.mp4"))) == 1


def test_draft_curation_selective_render_and_discover_more(tmp_path, monkeypatch):
    from app.pipeline.analysis import _rank_moments, extract_transcript_snippet, recommended_draft_count

    assert recommended_draft_count(600) == 6
    assert recommended_draft_count(1800) == 10
    assert recommended_draft_count(3600) == 15

    anchor = (
        "[00:01:40] Pembahasan pertama soal manajemen waktu yang sering dilupakan.\n"
        "[00:02:00] Jadi kuncinya fokus satu hal besar dulu setiap pagi.\n"
        "[00:08:20] Cerita lucu waktu pertama kali lari maraton 5K pace 6.\n"
    )
    snippet = extract_transcript_snippet(anchor, 100.0, 130.0)
    assert snippet and "manajemen waktu" in snippet and "fokus satu hal besar" in snippet

    # _rank_moments with exclude_ranges filters out overlapping moments
    ranked_more = _rank_moments(
        [
            {"start": 100.0, "end": 140.0, "title": "Duplikat", "score": 99},
            {"start": 500.0, "end": 545.0, "title": "Momen Baru", "score": 91},
        ],
        1200.0,
        max_clips=5,
        exclude_ranges=[(98.0, 142.0)],
    )
    assert [m["title"] for m in ranked_more] == ["Momen Baru"]

    analyze_calls: list[dict] = []
    rendered_calls: list[tuple[str, str]] = []

    monkeypatch.setattr(pipeline, "get_video_duration", lambda url: 3600.0)
    monkeypatch.setattr(pipeline, "get_youtube_transcript_anchor", lambda url, language="auto": anchor)

    def fake_analyze(url, duration, *, api_key, model, max_clips=3, exclude_ranges=None, **kwargs):
        analyze_calls.append({"max_clips": max_clips, "exclude_ranges": exclude_ranges})
        if exclude_ranges:
            return [
                {"start": 100.0, "end": 135.0, "title": "Duplikat Lama", "score": 98},
                {
                    "start": 500.0,
                    "end": 555.0,
                    "title": "Lari 5K Pace 6",
                    "summary": "Cerita pengalaman pertama lari 5K langsung pace 6.",
                    "score": 93,
                    "category": "storytelling",
                },
            ]
        return [
            {
                "start": 100.0,
                "end": 135.0,
                "title": "Manajemen Waktu Pagi",
                "summary": "Tips fokus satu hal besar setiap pagi.",
                "score": 95,
                "category": "education",
                "hook_text": "Fokus Satu Hal!",
            },
            {
                "start": 250.0,
                "end": 295.0,
                "title": "Debat Kerja Keras vs Cerdas",
                "summary": "Opini panas soal kerja keras tanpa arah.",
                "score": 91,
                "category": "debate_hottake",
            },
        ]

    monkeypatch.setattr(pipeline, "analyze_youtube", fake_analyze)
    monkeypatch.setattr(
        pipeline,
        "download_segment",
        lambda url, s, e, dest: dest.write_bytes(b"\x00\x00\x00\x18ftypmp42mockvideo"),
    )
    monkeypatch.setattr(pipeline, "extract_segment_audio", lambda seg, wav: wav.write_bytes(b"fake-wav"))
    monkeypatch.setattr(pipeline, "transcribe", lambda wav: [{"start": 1.0, "end": 1.5, "word": "Mantap"}])
    monkeypatch.setattr(
        pipeline,
        "analyze_clip_layout",
        lambda seg, **kwargs: {"mode": "blur_fill", "crop_keyframes": [], "split_regions": None},
    )

    def fake_render_plan(video, plan, output, *, source_offset=0.0, data_dir=None, render_engine="ffmpeg"):
        rendered_calls.append((plan.title, render_engine))
        output.write_bytes(b"\x00\x00\x00\x18ftypmp42rendered")

    monkeypatch.setattr(pipeline, "render_plan", fake_render_plan)

    with TestClient(create_app(tmp_path)) as client:
        assert client.put(
            "/api/settings",
            json={"gemini_api_key": "test-key", "gemini_model": "test-model"},
        ).status_code == 200

        # 1) Create project in draft curation mode -> discovers drafts WITHOUT rendering any MP4.
        created = client.post(
            "/api/projects/from-url",
            json={"url": VIDEO_URL, "mode": "draft"},
        )
        assert created.status_code == 202
        project_id = created.json()["id"]
        discovered = wait_for_project(client, project_id)
        assert discovered["status"] == "ready"
        assert discovered["mode"] == "draft"
        assert discovered["clips"] == []
        assert len(discovered["drafts"]) == 2
        assert analyze_calls[0]["max_clips"] == 15  # auto-scaled for 60-min video
        assert rendered_calls == []
        first_draft = discovered["drafts"][0]
        assert first_draft["rendered"] is False
        assert first_draft["summary"] == "Tips fokus satu hal besar setiap pagi."
        assert first_draft["snippet"] and "manajemen waktu" in first_draft["snippet"]
        assert "&t=100s" in first_draft["watch_url"]

        # Project history reports draft_count accurately.
        listed = client.get("/api/projects").json()
        assert listed[0]["draft_count"] == 2
        assert listed[0]["clip_count"] == 0

        # 2) Selectively render ONLY the second draft using Remotion override.
        second_id = discovered["drafts"][1]["id"]
        trigger = client.post(
            f"/api/projects/{project_id}/drafts/render",
            json={"draft_ids": [second_id], "render_engine": "remotion"},
        )
        assert trigger.status_code == 202
        after_render = wait_for_project(client, project_id)
        assert after_render["status"] == "ready"
        assert len(after_render["clips"]) == 1
        assert after_render["clips"][0]["id"] == second_id
        assert rendered_calls == [("Debat Kerja Keras vs Cerdas", "remotion")]
        draft_by_id = {d["id"]: d for d in after_render["drafts"]}
        assert draft_by_id[first_draft["id"]]["rendered"] is False
        assert draft_by_id[second_id]["rendered"] is True
        assert len(list((tmp_path / "projects" / project_id).rglob("*.mp4"))) == 1

        # 3) Discover more moments -> passes exclude_ranges, deduplicates overlap, appends new draft.
        more = client.post(f"/api/projects/{project_id}/drafts/discover-more", json={"count": 8})
        assert more.status_code == 202
        after_more = wait_for_project(client, project_id)
        assert after_more["status"] == "ready"
        assert len(after_more["drafts"]) == 3
        assert after_more["drafts"][2]["title"] == "Lari 5K Pace 6"
        assert after_more["drafts"][2]["rendered"] is False
        assert after_more["drafts"][2]["snippet"] and "lari maraton" in after_more["drafts"][2]["snippet"]
        assert analyze_calls[1]["exclude_ranges"] == [(100.0, 135.0), (250.0, 295.0)]
        # Previously rendered clip stays intact!
        assert len(after_more["clips"]) == 1


def test_source_and_clip_thumbnail_endpoints(tmp_path, monkeypatch):
    thumb_url = "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg"
    monkeypatch.setattr(
        pipeline,
        "get_rich_video_metadata",
        lambda url: {
            "id": "dQw4w9WgXcQ",
            "title": "Podcast Episode Thumbnail",
            "duration": 60.0,
            "channel": "Poinnya Gini",
            "uploader_id": "@poinnyaginii",
            "thumbnail": thumb_url,
            "chapters": [],
            "heatmap": [],
        },
    )
    monkeypatch.setattr(
        pipeline,
        "analyze_youtube",
        lambda url, duration, *, api_key, model, max_clips=3, **kwargs: [
            {"start": 5.0, "end": 18.0, "title": "Tips Cover Viral", "score": 94, "hook_text": "WAJIB TAHU"}
        ],
    )
    monkeypatch.setattr(
        pipeline,
        "download_segment",
        lambda url, s, e, dest: dest.write_bytes(b"\x00\x00\x00\x18ftypmp42mockvideo"),
    )
    monkeypatch.setattr(pipeline, "extract_segment_audio", lambda seg, wav: wav.write_bytes(b"fake-wav"))
    monkeypatch.setattr(pipeline, "transcribe", lambda wav: [{"start": 1.0, "end": 1.6, "word": "Mantap"}])
    monkeypatch.setattr(
        pipeline,
        "analyze_clip_layout",
        lambda seg, **kwargs: {"mode": "blur_fill", "crop_keyframes": [], "split_regions": None},
    )
    monkeypatch.setattr(
        pipeline,
        "render_plan",
        lambda video, plan, output, **kwargs: output.write_bytes(b"\x00\x00\x00\x18ftypmp42rendered"),
    )
    # Auto-thumbnail generator is skipped on synthetic mock MP4 bytes (non-fatal)
    monkeypatch.setattr(pipeline, "generate_clip_thumbnail", lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("mock")))

    app = create_app(tmp_path)
    with TestClient(app) as client:
        assert client.put(
            "/api/settings",
            json={"gemini_api_key": "test-key", "gemini_model": "test-model"},
        ).status_code == 200
        created = client.post("/api/projects/from-url", json={"url": VIDEO_URL})
        assert created.status_code == 202
        project_id = created.json()["id"]
        ready = wait_for_project(client, project_id)
        assert ready["status"] == "ready"
        assert ready["thumbnail"] == thumb_url

        listed = client.get("/api/projects").json()
        assert listed[0]["thumbnail"] == thumb_url

        # Legacy backfill: even if DB thumbnail column is NULL, metadata.json supplies it.
        with app.state.db.connect() as conn:
            conn.execute("UPDATE projects SET thumbnail = NULL WHERE id = ?", (project_id,))
        assert client.get(f"/api/projects/{project_id}").json()["thumbnail"] == thumb_url
        assert client.get("/api/projects").json()[0]["thumbnail"] == thumb_url

        clip = ready["clips"][0]
        clip_id = clip["id"]
        assert clip["thumbnail_url"] and f"/api/projects/{project_id}/clips/{clip_id}/thumbnail" in clip["thumbnail_url"]
        assert clip["thumbnail_download_url"] and "download=true" in clip["thumbnail_download_url"]

        # Reject invalid / empty uploads
        assert client.put(f"/api/clips/{clip_id}/thumbnail", content=b"", headers={"Content-Type": "image/jpeg"}).status_code == 422
        assert client.put(f"/api/clips/{clip_id}/thumbnail", content=b"not-an-image", headers={"Content-Type": "image/jpeg"}).status_code == 422

        # Upload custom JPEG cover
        fake_jpg = b"\xff\xd8\xff\xe0\x00\x10JFIF\x00\x01\x01\x00\x00\x01\x00\x01\x00\x00\xff\xd9"
        up_jpg = client.put(
            f"/api/clips/{clip_id}/thumbnail",
            content=fake_jpg,
            headers={"Content-Type": "image/jpeg"},
        )
        assert up_jpg.status_code == 200
        updated_clip = up_jpg.json()["clip"]
        assert updated_clip["thumbnail_url"] and "?v=" in updated_clip["thumbnail_url"]

        # Inline fetch + download=true attachment
        fetched = client.get(f"/api/projects/{project_id}/clips/{clip_id}/thumbnail")
        assert fetched.status_code == 200
        assert fetched.content == fake_jpg
        assert fetched.headers["content-type"].startswith("image/jpeg")

        downloaded = client.get(f"/api/projects/{project_id}/clips/{clip_id}/thumbnail?download=true")
        assert downloaded.status_code == 200
        assert "attachment" in downloaded.headers.get("content-disposition", "")
        assert "Cover.jpg" in downloaded.headers.get("content-disposition", "")

        # Multipart PNG upload is also accepted
        fake_png = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDRfake-png"
        up_png = client.put(
            f"/api/clips/{clip_id}/thumbnail",
            files={"file": ("cover.png", fake_png, "image/png")},
        )
        assert up_png.status_code == 200
        assert client.get(f"/api/projects/{project_id}/clips/{clip_id}/thumbnail").content == fake_png

        # Thumbnails live outside MP4 files
        project_dir = tmp_path / "projects" / project_id
        assert len(list(project_dir.rglob("*.mp4"))) == 1
        assert (project_dir / "thumbnails" / f"{clip_id}.jpg").is_file()


def test_youtube_audio_fallback_and_draft_merge_and_range_edit(tmp_path, monkeypatch):
    import json

    seen_anchors: list[str | None] = []

    monkeypatch.setattr(pipeline, "get_video_duration", lambda url: 1200.0)
    monkeypatch.setattr(pipeline, "get_youtube_transcript_anchor", lambda url, language="auto": None)
    monkeypatch.setattr(pipeline, "download_source_audio", lambda url, dest: dest.write_bytes(b"RIFFmockwav"))
    def fake_transcribe_cache(wav, cache, **kwargs):
        data = {
            "provider": "groq",
            "words": [],
            "segments": [
                {"start": 100.0, "end": 135.0, "text": "Tujuan hidup menentukan arah kita."},
                {"start": 150.0, "end": 210.0, "text": "Tanpa tujuan semua hiburan jadi distraksi."},
                {"start": 600.0, "end": 680.0, "text": "Efek samping filter konten bikin jarang gosip."},
            ],
            "silence_gaps": [],
            "audio_energy": [],
        }
        cache.write_text(json.dumps(data), encoding="utf-8")
        return data

    monkeypatch.setattr(pipeline, "transcribe_with_cache", fake_transcribe_cache)

    def fake_analyze(url, duration, *, api_key, model, max_clips=3, transcript_anchor=None, **kwargs):
        seen_anchors.append(transcript_anchor)
        return [
            {"start": 100.0, "end": 135.0, "title": "Pentingnya Tujuan Hidup", "summary": "Setup soal tujuan hidup.", "score": 94},
            {"start": 150.0, "end": 210.0, "title": "Hidup Tanpa Tujuan Jadi Distraksi", "summary": "Lanjutan soal distraksi.", "score": 92},
            {"start": 600.0, "end": 680.0, "title": "Efek Samping Filter Konten", "summary": "Jadi jarang ikut gosip.", "score": 90},
        ]

    monkeypatch.setattr(pipeline, "analyze_youtube", fake_analyze)

    with TestClient(create_app(tmp_path)) as client:
        assert client.put(
            "/api/settings",
            json={"gemini_api_key": "test-key", "gemini_model": "test-model"},
        ).status_code == 200
        created = client.post("/api/projects/from-url", json={"url": VIDEO_URL, "mode": "draft"})
        assert created.status_code == 202
        pid = created.json()["id"]
        ready = wait_for_project(client, pid)
        assert ready["status"] == "ready"
        assert seen_anchors[0] is not None and "Tujuan hidup menentukan arah kita" in seen_anchors[0]
        assert len(ready["drafts"]) == 3
        assert ready["drafts"][0]["snippet"] and "Tujuan hidup" in ready["drafts"][0]["snippet"]

        d1, d2, d3 = ready["drafts"]
        d3_orig_id = d3["id"]

        # Reject merging drafts > 180s apart (100..680 = 580s)
        too_wide = client.post(f"/api/projects/{pid}/drafts/merge", json={"draft_ids": [d1["id"], d3["id"]]})
        assert too_wide.status_code == 422

        # Merge d1 + d2 (100..210 = 110s) -> 1 combined draft, d3 ID stays pinned!
        merged = client.post(f"/api/projects/{pid}/drafts/merge", json={"draft_ids": [d1["id"], d2["id"]]})
        assert merged.status_code == 200
        body = merged.json()
        assert len(body["drafts"]) == 2
        combined = body["drafts"][0]
        assert combined["start_s"] == 100.0 and combined["end_s"] == 210.0 and combined["duration_s"] == 110.0
        assert "Setup soal tujuan hidup" in (combined["summary"] or "")
        assert "Lanjutan soal distraksi" in (combined["summary"] or "")
        assert combined["snippet"] and "hiburan jadi distraksi" in combined["snippet"]
        assert body["drafts"][1]["id"] == d3_orig_id

        # PATCH draft time range & title
        patched = client.patch(
            f"/api/projects/{pid}/drafts/{d3_orig_id}",
            json={"start_s": 595.0, "end_s": 710.0, "title": "Filter Konten Bikin Tenang"},
        )
        assert patched.status_code == 200
        updated_d3 = next(d for d in patched.json()["drafts"] if d["id"] == d3_orig_id)
        assert updated_d3["start_s"] == 595.0
        assert updated_d3["end_s"] == 710.0
        assert updated_d3["duration_s"] == 115.0
        assert updated_d3["title"] == "Filter Konten Bikin Tenang"

        # Reject invalid duration (> 180s or < 5s)
        assert client.patch(f"/api/projects/{pid}/drafts/{d3_orig_id}", json={"start_s": 100.0, "end_s": 400.0}).status_code == 422
        assert client.patch(f"/api/projects/{pid}/drafts/{d3_orig_id}", json={"start_s": 600.0, "end_s": 603.0}).status_code == 422
