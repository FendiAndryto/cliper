import json

import httpx
import pytest
from google import genai

from app.pipeline.analysis import (
    _rank_moments,
    analyze_youtube,
    parse_timestamp_seconds,
    proofread_subtitles,
    refine_clip_boundaries_with_gemini,
    snap_clip_boundaries,
    transcribe_audio_with_gemini,
)


def test_analyze_youtube_sends_video_uri_and_ranks_structured_moments(monkeypatch):
    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    model = "gemini-test"
    client_class = genai.Client

    def respond(request):
        assert request.url.path == f"/v1beta/models/{model}:generateContent"
        assert request.extensions["timeout"]["read"] == 180
        body = json.loads(request.content)
        assert body["contents"][0]["parts"] == [
            {"fileData": {"file_uri": url}},
            {"text": "Source duration: 120.000 seconds"},
        ]
        config = body["generationConfig"]
        assert config["responseMimeType"] == "application/json"
        schema = config["responseJsonSchema"]
        assert schema["type"] == "array"
        assert schema["items"]["required"] == ["start", "end", "title", "score"]
        candidates = [
            {"start": 35, "end": 68, "title": "Lower score", "score": 75},
            {"start": 5.25, "end": 42.5, "title": "  Best  ", "score": 90},
            {"start": 5.25, "end": 42.5, "title": "Duplicate", "score": 85},
            {"start": 98, "end": 125, "title": "Beyond source", "score": 100},
        ]
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": json.dumps(candidates)}]}}],
        })

    def client(*, api_key, http_options):
        return client_class(api_key=api_key, http_options={
            **http_options,
            "httpx_client": httpx.Client(transport=httpx.MockTransport(respond)),
        })

    monkeypatch.setattr(genai, "Client", client)

    assert analyze_youtube(url, 120, api_key="test-key", model=model) == [
        {"start": 5.25, "end": 42.5, "title": "Best", "score": 90.0},
        {"start": 35.0, "end": 68.0, "title": "Lower score", "score": 75.0},
    ]


def test_proofread_subtitles_sends_audio_and_applies_corrections(tmp_path, monkeypatch):
    audio = tmp_path / "clip.mp3"
    audio.write_bytes(b"ID3mock-audio")
    client_class = genai.Client

    def respond(request):
        body = json.loads(request.content)
        parts = body["contents"][0]["parts"]
        assert parts[0]["inlineData"]["mime_type"] == "audio/mpeg"
        corrections = [{"i": 1, "w": "menang"}]
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": json.dumps(corrections)}]}}],
        })

    def client(*, api_key, http_options):
        return client_class(api_key=api_key, http_options={
            **http_options,
            "httpx_client": httpx.Client(transport=httpx.MockTransport(respond)),
        })

    monkeypatch.setattr(genai, "Client", client)
    words = [
        {"start": 0.0, "end": 0.4, "word": "kadang"},
        {"start": 0.4, "end": 0.9, "word": "penang"},
        {"start": 0.9, "end": 1.3, "word": "kalah"},
    ]
    fixed = proofread_subtitles(audio, words, api_key="test-key", model="gemini-test")
    assert [w["word"] for w in fixed] == ["kadang", "menang", "kalah"]
    assert fixed[1]["start"] == 0.4 and fixed[1]["end"] == 0.9


def test_v1_10_analyze_youtube_long_video_prompt_and_max_clips(monkeypatch):
    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    client_class = genai.Client
    seen_instruction = ""

    def respond(request):
        nonlocal seen_instruction
        body = json.loads(request.content)
        seen_instruction = body["systemInstruction"]["parts"][0]["text"]
        candidates = [
            {"start": 90 + i * 70, "end": 140 + i * 70, "title": f"Moment {i}", "score": 95 - i}
            for i in range(8)
        ]
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": json.dumps(candidates)}]}}],
        })

    def client(*, api_key, http_options):
        return client_class(api_key=api_key, http_options={
            **http_options,
            "httpx_client": httpx.Client(transport=httpx.MockTransport(respond)),
        })

    monkeypatch.setattr(genai, "Client", client)
    moments = analyze_youtube(url, 3600.0, api_key="test-key", model="gemini-test", max_clips=5)
    assert len(moments) == 5
    assert "up to 12" in seen_instruction
    assert "60-90 seconds" in seen_instruction
    assert "40-85s" in seen_instruction


def test_v1_10_transcribe_audio_with_gemini_direct_segments(tmp_path, monkeypatch):
    audio = tmp_path / "clip.mp3"
    audio.write_bytes(b"ID3mock-audio")
    client_class = genai.Client

    def respond(request):
        segments = [
            {"start": 0.2, "end": 2.2, "text": "Halo semuanya ini"},
            {"start": 1.8, "end": 4.2, "text": "cerita lengkap."},
        ]
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": json.dumps(segments)}]}}],
        })

    def client(*, api_key, http_options):
        return client_class(api_key=api_key, http_options={
            **http_options,
            "httpx_client": httpx.Client(transport=httpx.MockTransport(respond)),
        })

    monkeypatch.setattr(genai, "Client", client)
    words = transcribe_audio_with_gemini(audio, clip_duration=15.0, api_key="test-key", model="gemini-test")
    assert [w["word"] for w in words] == ["Halo", "semuanya", "ini", "cerita", "lengkap."]
    assert words[0]["start"] == pytest.approx(0.2)
    assert words[3]["start"] >= words[2]["end"] - 1e-4
    assert words[-1]["end"] == pytest.approx(4.2)


def test_v1_10_hms_timestamps_rescue_mangled_seconds_and_deprioritize_intros():
    assert parse_timestamp_seconds("01:05:54") == 3954.0
    assert parse_timestamp_seconds("57:10") == 3430.0
    assert parse_timestamp_seconds("00:02:15.5") == 135.5
    assert parse_timestamp_seconds("bad") is None
    assert parse_timestamp_seconds("01:65:00") is None

    candidates = [
        {
            "start_time": "00:00:05",
            "end_time": "00:00:45",
            "start": 5,
            "end": 45,
            "title": "Opening Intro",
            "score": 98,
        },
        {
            "start_time": "00:57:10",
            "end_time": "00:58:20",
            "start": 5710,
            "end": 5790,
            "title": "Bongkar Harga DJ",
            "score": 92,
        },
        {
            "start_time": "01:05:54",
            "end_time": "01:07:04",
            "start": 39540,
            "end": 39620,
            "title": "Maraton Tiap Malam",
            "score": 89,
        },
    ]
    ranked = _rank_moments(candidates, 4325.0, max_clips=2)
    assert [m["title"] for m in ranked] == ["Bongkar Harga DJ", "Maraton Tiap Malam"]
    assert (ranked[0]["start"], ranked[0]["end"]) == (3430.0, 3500.0)
    assert (ranked[1]["start"], ranked[1]["end"]) == (3954.0, 4024.0)

    # When max_clips exceeds body moments, opening intro still stays available as fallback.
    ranked_three = _rank_moments(candidates, 4325.0, max_clips=3)
    assert [m["title"] for m in ranked_three] == ["Bongkar Harga DJ", "Maraton Tiap Malam", "Opening Intro"]


def test_boundary_refinement_extends_past_mid_sentence_cutoff(monkeypatch):
    words = [
        {"start": 98.0, "end": 98.8, "word": "sebelumnya."},
        {"start": 99.5, "end": 100.2, "word": "Bahaya"},
        {"start": 100.2, "end": 100.8, "word": "terbesar"},
        {"start": 129.0, "end": 129.6, "word": "tapi"},
        {"start": 129.6, "end": 130.1, "word": "kalau"},
        {"start": 130.2, "end": 131.0, "word": "kamu"},
        {"start": 131.0, "end": 132.0, "word": "terus"},
        {"start": 132.0, "end": 133.0, "word": "mencoba"},
        {"start": 133.0, "end": 134.0, "word": "pasti"},
        {"start": 134.0, "end": 135.0, "word": "berhasil."},
    ]
    snapped_s, snapped_e = snap_clip_boundaries(
        words, approx_start=100.0, approx_end=130.0, fetch_start=97.0, fetch_end=150.0,
    )
    assert snapped_s == pytest.approx(99.38, abs=0.05)
    assert snapped_e == pytest.approx(135.25, abs=0.05)

    client_class = genai.Client

    def respond(request):
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": json.dumps({"start": 99.5, "end": 135.0})}]}}],
        })

    def client(*, api_key, http_options):
        return client_class(api_key=api_key, http_options={
            **http_options,
            "httpx_client": httpx.Client(transport=httpx.MockTransport(respond)),
        })

    monkeypatch.setattr(genai, "Client", client)
    ref_s, ref_e = refine_clip_boundaries_with_gemini(
        words,
        approx_start=100.0,
        approx_end=130.0,
        fetch_start=97.0,
        fetch_end=150.0,
        title="Bahaya Mimpi",
        api_key="test-key",
        model="gemini-test",
    )
    assert ref_s == pytest.approx(99.38, abs=0.05)
    assert ref_e == pytest.approx(135.25, abs=0.05)


def test_analyze_youtube_retries_503_falls_back_model_and_transcript_only(monkeypatch):
    from app.pipeline import analysis as analysis_mod

    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    client_class = genai.Client
    monkeypatch.setattr(analysis_mod, "_RETRY_SLEEP", lambda _sec: None)

    # 1) Primary model hits 503 three times -> automatically recovers via fallback model gemini-2.5-flash-lite
    seen_paths: list[str] = []

    def respond_model_fallback(request):
        seen_paths.append(request.url.path)
        if "gemini-2.5-flash:" in request.url.path:
            return httpx.Response(503, json={"error": {"code": 503, "message": "Overloaded", "status": "UNAVAILABLE"}})
        candidates = [{"start": 10, "end": 42, "title": "Recovered Moment", "score": 92}]
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": json.dumps(candidates)}]}}],
        })

    monkeypatch.setattr(
        genai,
        "Client",
        lambda *, api_key, http_options: client_class(
            api_key=api_key,
            http_options={**http_options, "httpx_client": httpx.Client(transport=httpx.MockTransport(respond_model_fallback))},
        ),
    )
    moments = analyze_youtube(url, 180.0, api_key="test-key", model="gemini-2.5-flash")
    assert [m["title"] for m in moments] == ["Recovered Moment"]
    assert seen_paths.count("/v1beta/models/gemini-2.5-flash:generateContent") == 3
    assert seen_paths[-1] == "/v1beta/models/gemini-2.5-flash-lite:generateContent"

    # 2) Video-URI ingestion returns 503 across all models, but text-only transcript fallback succeeds
    video_calls = 0
    text_calls = 0

    def respond_text_fallback(request):
        nonlocal video_calls, text_calls
        body = json.loads(request.content)
        parts = body["contents"][0]["parts"]
        has_video = any("fileData" in p for p in parts)
        if has_video:
            video_calls += 1
            return httpx.Response(503, json={"error": {"code": 503, "message": "Overloaded", "status": "UNAVAILABLE"}})
        text_calls += 1
        candidates = [{"start": 25, "end": 65, "title": "Text Fallback Moment", "score": 91}]
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": json.dumps(candidates)}]}}],
        })

    monkeypatch.setattr(
        genai,
        "Client",
        lambda *, api_key, http_options: client_class(
            api_key=api_key,
            http_options={**http_options, "httpx_client": httpx.Client(transport=httpx.MockTransport(respond_text_fallback))},
        ),
    )
    anchor = "[00:00:25] " + ("Pembahasan penting tentang cara punya tujuan hidup yang jelas. " * 4)
    moments2 = analyze_youtube(
        url,
        300.0,
        api_key="test-key",
        model="gemini-test",
        transcript_anchor=anchor,
    )
    assert [m["title"] for m in moments2] == ["Text Fallback Moment"]
    assert video_calls == 3 and text_calls == 1

    # 3) All attempts 503 without transcript anchor -> clear actionable 503 error message
    def respond_always_503(request):
        return httpx.Response(503, json={"error": {"code": 503, "message": "Overloaded", "status": "UNAVAILABLE"}})

    monkeypatch.setattr(
        genai,
        "Client",
        lambda *, api_key, http_options: client_class(
            api_key=api_key,
            http_options={**http_options, "httpx_client": httpx.Client(transport=httpx.MockTransport(respond_always_503))},
        ),
    )
    with pytest.raises(analysis_mod.GeminiAnalysisError, match="kode 503"):
        analyze_youtube(url, 300.0, api_key="test-key", model="gemini-test")


def test_format_transcript_result_as_anchor_and_theme_dedup():
    from app.pipeline.analysis import format_transcript_result_as_anchor

    tr = {
        "segments": [
            {"start": 10.0, "end": 18.0, "text": "Kalau orang tidak punya tujuan hidup,"},
            {"start": 18.5, "end": 24.0, "text": "semua hal jadi distraksi."},
            {"start": 40.0, "end": 48.0, "text": "Makanya tentukan prioritas sebelum buka sosmed."},
        ],
    }
    anchor = format_transcript_result_as_anchor(tr)
    assert anchor is not None
    assert "[00:00:10]" in anchor and "tujuan hidup" in anchor
    assert "[00:00:40]" in anchor and "prioritas" in anchor

    # Near-duplicate theme titles collapse to the strongest pick, while distinct themes stay.
    ranked = _rank_moments(
        [
            {"start": 100.0, "end": 180.0, "title": "Punya Tujuan Hidup Bisa Pilih Distraksi", "score": 95},
            {"start": 400.0, "end": 445.0, "title": "Tujuan Hidup Bikin Bisa Pilih Distraksi", "score": 91},
            {"start": 600.0, "end": 690.0, "title": "Efek Samping Terlalu Pintar Filter Konten", "score": 90},
        ],
        1200.0,
        max_clips=5,
    )
    assert [m["title"] for m in ranked] == [
        "Punya Tujuan Hidup Bisa Pilih Distraksi",
        "Efek Samping Terlalu Pintar Filter Konten",
    ]
