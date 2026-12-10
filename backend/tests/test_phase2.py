import json
import pytest

from app.models import ClipEditPlan
from app.pipeline.analysis import (
    _rank_moments,
    align_segment_texts_to_words,
    apply_emphasis_keywords,
    build_speech_segments,
)
from app.pipeline.pacing import (
    compute_keep_segments,
    remap_intervals_for_segments,
    remap_keyframes_for_segments,
    remap_relative_offsets,
    remap_words_for_segments,
)
from app.pipeline.process import media_executable, run_process
from app.pipeline.render import _build_layout_filter, _piecewise_expr, render_plan
from app.pipeline.subtitles_ass import build_kinetic_ass, group_caption_words
from app.pipeline.vision import (
    FaceBox,
    FrameSample,
    classify_color_theme,
    resolve_layout_from_samples,
    smooth_face_track,
)


def test_v1_04_rank_preserves_rich_edit_intelligence():
    candidates = [{
        "start": 12.0,
        "end": 52.0,
        "title": "Marah Gara-Gara Kalah",
        "score": 93,
        "category": "comedy_rage",
        "hook_text": "JANGAN PERNAH KAYAK GINI!",
        "social_caption": "Momen paling kocak #podcast #komedi",
        "hook_score": 96,
        "pacing_score": 90,
        "value_score": 92,
        "reasoning": "Langsung pecah dengan reaksi spontan di detik pertama.",
        "content_type": "podcast",
        "recommended_layout": "podcast_split",
        "recommended_preset": "bold_viral",
        "emphasis_keywords": ["kalah", "jangan pernah", "gila"],
        "punch_in_offsets": [2.5, 18.0, 999.0],
    }]
    ranked = _rank_moments(candidates, 300.0)
    assert len(ranked) == 1
    moment = ranked[0]
    assert moment["category"] == "comedy_rage"
    assert moment["recommended_layout"] == "podcast_split"
    assert moment["recommended_preset"] == "bold_viral"
    assert moment["hook_score"] == 96
    assert moment["punch_in_offsets"] == [2.5, 18.0]  # 999.0 out-of-range filtered


def test_v1_04_apply_emphasis_keywords_handles_phrases_and_punctuation():
    words = [
        {"start": 0.0, "end": 0.3, "word": "Jangan"},
        {"start": 0.3, "end": 0.6, "word": "pernah!"},
        {"start": 0.6, "end": 0.9, "word": "menyerah"},
        {"start": 0.9, "end": 1.2, "word": "sekarang."},
    ]
    tagged = apply_emphasis_keywords(words, ["jangan pernah", "sekarang", "menyerah"])
    assert [w.get("emphasis", "none") for w in tagged] == ["alert", "alert", "highlight", "alert"]


def test_v1_05_smooth_face_track_deadzone_and_scene_cut_snap():
    samples = [
        FrameSample(t=0.0, faces=[FaceBox(cx=0.30, cy=0.45, w=0.2, h=0.3)]),
        # Tiny movement inside deadzone (0.02 < 0.04) -> ignored
        FrameSample(t=0.5, faces=[FaceBox(cx=0.32, cy=0.45, w=0.2, h=0.3)]),
        # Smooth pan within same scene -> EMA moved partially toward 0.60
        FrameSample(t=1.0, faces=[FaceBox(cx=0.60, cy=0.45, w=0.2, h=0.3)]),
        # Scene cut -> snaps immediately to 0.78
        FrameSample(t=1.5, faces=[FaceBox(cx=0.78, cy=0.45, w=0.2, h=0.3)], scene_cut=True),
    ]
    keyframes = smooth_face_track(samples)
    assert keyframes[0]["cx"] == pytest.approx(0.30)
    assert len(keyframes) == 3
    assert 0.35 < keyframes[1]["cx"] < 0.45  # smooth EMA
    assert keyframes[2]["cx"] == pytest.approx(0.78)  # instant snap on scene cut


def test_v1_05_resolve_layouts_and_blur_fill_fallback():
    # Two speakers left + right -> podcast_split
    podcast_samples = [
        FrameSample(t=i * 0.5, faces=[
            FaceBox(cx=0.25, cy=0.45, w=0.18, h=0.25),
            FaceBox(cx=0.75, cy=0.46, w=0.18, h=0.25),
        ])
        for i in range(6)
    ]
    layout_pod = resolve_layout_from_samples(podcast_samples, preferred_mode="podcast_split")
    assert layout_pod["mode"] == "podcast_split"
    assert len(layout_pod["split_regions"]) == 2

    # Small corner webcam -> gaming_webcam
    gaming_samples = [
        FrameSample(t=i * 0.5, faces=[FaceBox(cx=0.15, cy=0.20, w=0.14, h=0.18)])
        for i in range(6)
    ]
    layout_game = resolve_layout_from_samples(gaming_samples, preferred_mode="gaming_webcam")
    assert layout_game["mode"] == "gaming_webcam"
    assert layout_game["split_regions"][0]["slot"] == "webcam"

    # No faces -> automatic fallback to blur_fill
    empty_samples = [FrameSample(t=i * 0.5, faces=[]) for i in range(6)]
    assert resolve_layout_from_samples(empty_samples, preferred_mode="solo_face_track")["mode"] == "blur_fill"
    assert resolve_layout_from_samples(empty_samples, preferred_mode="gaming_webcam")["mode"] == "blur_fill"


def test_v1_05_auto_promotes_simultaneous_two_person_shot_to_podcast_split():
    # Even when Gemini recommends solo_face_track, 2 simultaneous speakers auto-promote to podcast_split.
    two_person_wide = [
        FrameSample(t=i * 0.3, faces=[
            FaceBox(cx=0.30, cy=0.45, w=0.14, h=0.22),
            FaceBox(cx=0.72, cy=0.45, w=0.15, h=0.22),
        ])
        for i in range(8)
    ]
    resolved = resolve_layout_from_samples(two_person_wide, preferred_mode="solo_face_track")
    assert resolved["mode"] == "podcast_split"
    assert len(resolved["split_regions"]) == 2

    # Alternating single-speaker close-ups (never simultaneous) stay solo_face_track.
    alternating_cuts = [
        FrameSample(t=0.0, faces=[FaceBox(cx=0.32, cy=0.45, w=0.22, h=0.30)]),
        FrameSample(t=0.3, faces=[FaceBox(cx=0.33, cy=0.45, w=0.22, h=0.30)]),
        FrameSample(t=0.6, faces=[FaceBox(cx=0.70, cy=0.45, w=0.22, h=0.30)], scene_cut=True),
        FrameSample(t=0.9, faces=[FaceBox(cx=0.71, cy=0.45, w=0.22, h=0.30)]),
    ]
    resolved_cuts = resolve_layout_from_samples(alternating_cuts, preferred_mode="solo_face_track")
    assert resolved_cuts["mode"] == "solo_face_track"


def test_v1_05_speaker_lock_prevents_two_face_ping_pong():
    # Two faces with slightly alternating sizes should NOT bounce camera back and forth.
    samples = [
        FrameSample(t=0.0, faces=[
            FaceBox(cx=0.28, cy=0.45, w=0.15, h=0.20),
            FaceBox(cx=0.74, cy=0.45, w=0.14, h=0.20),
        ]),
        FrameSample(t=0.3, faces=[
            FaceBox(cx=0.29, cy=0.45, w=0.14, h=0.20),
            FaceBox(cx=0.73, cy=0.45, w=0.16, h=0.20),
        ]),
        FrameSample(t=0.6, faces=[
            FaceBox(cx=0.28, cy=0.45, w=0.15, h=0.20),
            FaceBox(cx=0.74, cy=0.45, w=0.14, h=0.20),
        ]),
        FrameSample(t=0.9, faces=[
            FaceBox(cx=0.28, cy=0.45, w=0.14, h=0.20),
            FaceBox(cx=0.74, cy=0.45, w=0.16, h=0.20),
        ]),
    ]
    kfs = smooth_face_track(samples)
    assert all(kf["cx"] < 0.35 for kf in kfs)


def test_v1_04_segment_retranscription_alignment_fixes_mangled_token_counts():
    rough_words = [
        {"start": 0.0, "end": 0.4, "word": "Kamu"},
        {"start": 0.4, "end": 0.8, "word": "carang"},
        {"start": 0.8, "end": 1.1, "word": "ke"},
        {"start": 1.1, "end": 1.5, "word": "kietan"},
        {"start": 1.5, "end": 2.0, "word": "spedan."},
        {"start": 2.8, "end": 3.2, "word": "Ini"},
        {"start": 3.2, "end": 3.7, "word": "tiseng."},
    ]
    segments = build_speech_segments(rough_words)
    assert len(segments) == 2
    aligned = align_segment_texts_to_words(
        segments,
        [
            {"id": 0, "text": "Kamu jarang kegiatan sepedaan."},
            {"id": 1, "text": "Ini iseng."},
        ],
        rough_words,
    )
    assert [w["word"] for w in aligned] == ["Kamu", "jarang", "kegiatan", "sepedaan.", "Ini", "iseng."]
    assert aligned[0]["start"] == pytest.approx(0.0)
    assert aligned[3]["end"] == pytest.approx(2.0)
    assert aligned[4]["start"] == pytest.approx(2.8)
    assert aligned[5]["end"] == pytest.approx(3.7)


def test_v1_06_jump_cut_segments_and_exact_timestamp_remapping():
    words = [
        {"start": 10.0, "end": 10.5, "word": "Halo"},
        {"start": 10.5, "end": 11.0, "word": "semua"},
        # 2.0s silence gap between 11.0 and 13.0
        {"start": 13.0, "end": 13.6, "word": "lanjut", "emphasis": "alert"},
    ]
    segments = compute_keep_segments(words, 10.0, 14.0, min_silence_sec=0.55, pad_sec=0.10)
    assert len(segments) == 2
    assert segments[0] == {"start": 10.0, "end": 11.1}
    assert segments[1] == {"start": 12.9, "end": 14.0}

    remapped_words = remap_words_for_segments(words, segments)
    assert [w["word"] for w in remapped_words] == ["Halo", "semua", "lanjut"]
    assert remapped_words[0]["start"] == pytest.approx(0.0)
    # 13.0 is 0.1s into second segment (which begins at compressed t=1.1s) -> 1.2s
    assert remapped_words[2]["start"] == pytest.approx(1.2)
    assert remapped_words[2]["emphasis"] == "alert"

    remapped_punches = remap_relative_offsets([0.5, 2.0, 3.2], 10.0, segments)
    assert remapped_punches == [0.5, 1.4]  # offset 2.0 fell inside trimmed silence

    remapped_kf = remap_keyframes_for_segments(
        [{"t": 0.0, "cx": 0.4, "cy": 0.5, "scale": 1.0}, {"t": 3.2, "cx": 0.6, "cy": 0.5, "scale": 1.0}],
        10.0,
        segments,
    )
    assert remapped_kf[0]["t"] == 0.0
    assert remapped_kf[-1]["t"] == pytest.approx(1.4)


def test_v1_06_kinetic_ass_grouping_presets_and_hook_banner():
    words = [
        {"start": 0.0, "end": 0.4, "word": "Ini"},
        {"start": 0.35, "end": 0.8, "word": "rahasia", "emphasis": "alert"},
        {"start": 0.8, "end": 1.2, "word": "terbesar."},
        {"start": 1.8, "end": 2.3, "word": "Simak", "emphasis": "highlight"},
        {"start": 2.3, "end": 2.7, "word": "baik-baik"},
    ]
    groups = group_caption_words(words)
    assert len(groups) == 2
    assert [w["word"] for w in groups[0]] == ["Ini", "rahasia", "terbesar."]

    for preset in ("bold_viral", "clean_editorial", "minimal_cinematic"):
        ass = build_kinetic_ass(
            words,
            clip_duration=3.0,
            preset=preset,  # type: ignore[arg-type]
            safe_zone="tiktok_reels",
            hook_text="RAHASIA BESAR",
            hook_duration_sec=2.5,
        )
        assert "Style: HookBanner" in ass
        assert "RAHASIA BESAR" in ass
        assert "Dialogue: 0," in ass
        assert "Dialogue: 1," in ass


@pytest.mark.parametrize("layout_mode", ["solo_face_track", "podcast_split", "gaming_webcam", "blur_fill"])
def test_v1_06_render_plan_all_layouts_jump_cut_and_audio_mastering(tmp_path, layout_mode):
    try:
        ffmpeg = media_executable("ffmpeg")
        ffprobe = media_executable("ffprobe")
    except RuntimeError as exc:
        pytest.skip(str(exc))

    source = tmp_path / "source.mp4"
    output = tmp_path / f"out_{layout_mode}.mp4"
    run_process(
        [
            ffmpeg, "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=24:duration=3.5",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=16000:duration=3.5",
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", str(source),
        ],
        "Failed to create synthetic 16:9 fixture",
    )

    split_regions = None
    keyframes = []
    if layout_mode == "solo_face_track":
        keyframes = [
            {"t": 0.0, "cx": 0.35, "cy": 0.45, "scale": 1.0},
            {"t": 1.5, "cx": 0.65, "cy": 0.45, "scale": 1.0},
        ]
    elif layout_mode == "podcast_split":
        split_regions = [
            {"slot": "top", "cx": 0.28, "cy": 0.45, "width_ratio": 0.52},
            {"slot": "bottom", "cx": 0.72, "cy": 0.45, "width_ratio": 0.52},
        ]
    elif layout_mode == "gaming_webcam":
        split_regions = [
            {"slot": "webcam", "cx": 0.16, "cy": 0.22, "width_ratio": 0.30},
            {"slot": "content", "cx": 0.50, "cy": 0.50, "width_ratio": 0.72},
        ]

    # Exercise jump-cut on solo_face_track (trims 1.0s silence out of 3.0s -> ~2.0s output)
    use_jump = layout_mode == "solo_face_track"
    plan = ClipEditPlan.model_validate({
        "clip_id": f"clip_{layout_mode}",
        "project_id": "proj_test",
        "source_start": 0.0,
        "source_end": 3.0,
        "title": f"Test {layout_mode}",
        "category": "comedy_rage",
        "hook_overlay": {"enabled": True, "text": "HOOK TEST", "duration_sec": 1.5},
        "viral_score": {"overall": 90, "hook": 92, "pacing": 88, "value_or_emotion": 90, "reasoning": "Solid"},
        "content_type": "podcast",
        "layout": {"mode": layout_mode, "crop_keyframes": keyframes, "split_regions": split_regions},
        "pacing": {
            "jump_cut_enabled": use_jump,
            "min_silence_sec": 0.55,
            "keep_segments": (
                [{"start": 0.0, "end": 1.0}, {"start": 2.0, "end": 3.0}]
                if use_jump else [{"start": 0.0, "end": 3.0}]
            ),
            "punch_in_moments": [0.5],
        },
        "captions": {
            "preset": "bold_viral",
            "safe_zone": "tiktok_reels",
            "words": [
                {"word": "Halo", "start": 0.1, "end": 0.5, "emphasis": "none"},
                {"word": "dunia!", "start": 0.5, "end": 0.9, "emphasis": "alert"},
                {"word": "Mantap", "start": 2.1, "end": 2.8, "emphasis": "highlight"},
            ],
        },
        "audio": {"normalize_lufs": -14.0, "voice_clarity": True},
    })

    render_plan(source, plan, output, source_offset=0.0)
    assert output.is_file() and output.stat().st_size > 10_000

    meta = json.loads(run_process(
        [ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height,duration",
         "-of", "json", str(output)],
        "Failed to probe rendered pro clip",
    ))["streams"][0]
    assert (meta["width"], meta["height"]) == (1080, 1920)
    expected_dur = 2.0 if use_jump else 3.0
    assert float(meta["duration"]) == pytest.approx(expected_dur, abs=0.25)


def test_v1_10_podcast_split_rejects_non_simultaneous_or_close_faces():
    # Single person alternating left and right across cuts even with preferred_mode='podcast_split'
    # must fall back to solo_face_track instead of duplicating one face in both panels.
    alternating = [
        FrameSample(t=0.0, faces=[FaceBox(cx=0.25, cy=0.45, w=0.18, h=0.26)]),
        FrameSample(t=0.3, faces=[FaceBox(cx=0.26, cy=0.45, w=0.18, h=0.26)]),
        FrameSample(t=0.6, faces=[FaceBox(cx=0.74, cy=0.45, w=0.18, h=0.26)], scene_cut=True),
        FrameSample(t=0.9, faces=[FaceBox(cx=0.75, cy=0.45, w=0.18, h=0.26)]),
    ]
    resolved = resolve_layout_from_samples(alternating, preferred_mode="podcast_split")
    assert resolved["mode"] == "solo_face_track"

    # Two faces too close near center (separation < 0.24 or not outside [0.46, 0.54]) -> solo_face_track
    too_close = [
        FrameSample(t=i * 0.3, faces=[
            FaceBox(cx=0.42, cy=0.45, w=0.14, h=0.20),
            FaceBox(cx=0.58, cy=0.45, w=0.14, h=0.20),
        ])
        for i in range(6)
    ]
    assert resolve_layout_from_samples(too_close, preferred_mode="podcast_split")["mode"] == "solo_face_track"

    # True simultaneous wide speakers -> podcast_split with 0.48 width_ratio
    simultaneous = [
        FrameSample(t=i * 0.3, faces=[
            FaceBox(cx=0.24, cy=0.44, w=0.15, h=0.22),
            FaceBox(cx=0.76, cy=0.46, w=0.15, h=0.22),
        ])
        for i in range(6)
    ]
    split = resolve_layout_from_samples(simultaneous, preferred_mode="podcast_split")
    assert split["mode"] == "podcast_split"
    assert split["split_regions"][0]["width_ratio"] == 0.48
    assert split["split_regions"][1]["width_ratio"] == 0.48


def test_v1_10_podcast_split_render_has_zero_horizontal_overlap(tmp_path):
    import subprocess

    filter_expr = _build_layout_filter(
        "[0:v:0]",
        "podcast_split",
        [],
        [
            {"slot": "top", "cx": 0.45, "cy": 0.45, "width_ratio": 0.52},
            {"slot": "bottom", "cx": 0.55, "cy": 0.45, "width_ratio": 0.52},
        ],
        [],
        "[v_out]",
    )
    assert "trunc(iw*0.480/2)*2" in filter_expr
    assert "min(iw*0.50-ow," in filter_expr
    assert "max(iw*0.50," in filter_expr

    try:
        ffmpeg = media_executable("ffmpeg")
    except RuntimeError as exc:
        pytest.skip(str(exc))

    # Create a 640x360 source whose left half (x<320) is pure RED and right half (x>=320) is pure BLUE.
    source = tmp_path / "split_color.mp4"
    output = tmp_path / "split_out.mp4"
    run_process(
        [
            ffmpeg, "-v", "error",
            "-f", "lavfi", "-i", "color=c=#FF0000:s=320x360:r=24:d=1",
            "-f", "lavfi", "-i", "color=c=#0000FF:s=320x360:r=24:d=1",
            "-filter_complex", "[0:v][1:v]hstack=inputs=2[v]",
            "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(source),
        ],
        "Failed to create red/blue split fixture",
    )

    plan = ClipEditPlan.model_validate({
        "clip_id": "split_zero_overlap",
        "project_id": "proj_test",
        "source_start": 0.0,
        "source_end": 0.8,
        "title": "Split Zero Overlap",
        "hook_overlay": {"enabled": False, "text": "", "duration_sec": 0.0},
        "viral_score": {"overall": 90},
        "content_type": "podcast",
        "layout": {
            "mode": "podcast_split",
            "crop_keyframes": [],
            "split_regions": [
                {"slot": "top", "cx": 0.45, "cy": 0.5, "width_ratio": 0.52},
                {"slot": "bottom", "cx": 0.55, "cy": 0.5, "width_ratio": 0.52},
            ],
        },
        "pacing": {
            "jump_cut_enabled": False,
            "min_silence_sec": 0.55,
            "keep_segments": [{"start": 0.0, "end": 0.8}],
            "punch_in_moments": [],
        },
        "captions": {"preset": "bold_viral", "safe_zone": "tiktok_reels", "words": []},
        "audio": {"normalize_lufs": None, "voice_clarity": False},
    })
    render_plan(source, plan, output, source_offset=0.0)

    # Sample top panel center (y=480) and bottom panel center (y=1440) -> top must be red, bottom must be blue.
    top_rgb = subprocess.check_output([
        ffmpeg, "-v", "error", "-ss", "0.2", "-i", str(output),
        "-frames:v", "1", "-vf", "crop=40:40:520:460,scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
    ])
    bot_rgb = subprocess.check_output([
        ffmpeg, "-v", "error", "-ss", "0.2", "-i", str(output),
        "-frames:v", "1", "-vf", "crop=40:40:520:1420,scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
    ])
    tr, tg, tb = top_rgb[0], top_rgb[1], top_rgb[2]
    br, bg, bb = bot_rgb[0], bot_rgb[1], bot_rgb[2]
    assert tr > 200 and tb < 30
    assert bb > 200 and br < 30


def test_v1_10_long_hook_banner_wraps_without_horizontal_clipping(tmp_path):
    import subprocess

    long_hook = "Padahal lari futsal, tapi pakai celana pendek banget sampai bikin kaget!"
    ass = build_kinetic_ass(
        [],
        clip_duration=2.0,
        preset="bold_viral",
        hook_text=long_hook,
        hook_duration_sec=2.0,
    )
    assert "WrapStyle: 0" in ass
    assert "\\N" in ass

    try:
        ffmpeg = media_executable("ffmpeg")
    except RuntimeError as exc:
        pytest.skip(str(exc))

    (tmp_path / "hook.ass").write_text(ass, encoding="utf-8")
    left = subprocess.check_output([
        ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=1080x1920:r=24:d=1",
        "-vf", "ass=hook.ass,crop=40:400:0:150", "-ss", "0.5", "-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo", "-",
    ], cwd=tmp_path)
    right = subprocess.check_output([
        ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=1080x1920:r=24:d=1",
        "-vf", "ass=hook.ass,crop=40:400:1040:150", "-ss", "0.5", "-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo", "-",
    ], cwd=tmp_path)
    center = subprocess.check_output([
        ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=1080x1920:r=24:d=1",
        "-vf", "ass=hook.ass,crop=400:400:340:150", "-ss", "0.5", "-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo", "-",
    ], cwd=tmp_path)
    assert max(center) > 200
    assert max(left) < 10 and max(right) < 10


def test_dynamic_split_screen_switches_to_solo_on_single_person_shots(tmp_path):
    import subprocess

    # Wide 2-shot (0.0..3.0s) -> 1-person close-up (3.0..6.0s) -> wide 2-shot (6.0..9.0s)
    samples = []
    for i in range(9):  # 0.0 .. 2.67s: wide 2-shot
        samples.append(FrameSample(
            t=i / 3.0,
            faces=[
                FaceBox(cx=0.25, cy=0.45, w=0.14, h=0.22),
                FaceBox(cx=0.75, cy=0.45, w=0.14, h=0.22),
            ],
        ))
    for i in range(9, 18):  # 3.0 .. 5.67s: single-speaker close-up centered
        samples.append(FrameSample(
            t=i / 3.0,
            faces=[FaceBox(cx=0.50, cy=0.42, w=0.24, h=0.34)],
            scene_cut=(i == 9),
        ))
    for i in range(18, 27):  # 6.0 .. 8.67s: wide 2-shot again
        samples.append(FrameSample(
            t=i / 3.0,
            faces=[
                FaceBox(cx=0.25, cy=0.45, w=0.14, h=0.22),
                FaceBox(cx=0.75, cy=0.45, w=0.14, h=0.22),
            ],
            scene_cut=(i == 18),
        ))

    layout = resolve_layout_from_samples(samples, preferred_mode="podcast_split")
    assert layout["mode"] == "podcast_split"
    assert layout["split_windows"] == [{"start": 0.0, "end": 3.0}, {"start": 6.0, "end": 9.0}]
    # Solo fallback keyframes come strictly from the 1-person close-up shots (centered around 0.50).
    assert len(layout["crop_keyframes"]) >= 1
    assert all(0.45 <= kf["cx"] <= 0.55 for kf in layout["crop_keyframes"])

    # Jump-cut remapping of split_windows
    remapped = remap_intervals_for_segments(
        layout["split_windows"],
        10.0,
        [{"start": 10.0, "end": 12.0}, {"start": 14.0, "end": 19.0}],
    )
    assert remapped == [{"start": 0.0, "end": 2.0}, {"start": 4.0, "end": 7.0}]

    # Verify ASS places captions at SplitCenter (middle y=960) during split shots and Default during solo shots.
    ass = build_kinetic_ass(
        [
            {"start": 0.2, "end": 0.8, "word": "Halo"},
            {"start": 3.5, "end": 4.1, "word": "Solo"},
        ],
        clip_duration=6.0,
        preset="bold_viral",
        layout_mode="podcast_split",
        split_windows=[{"start": 0.0, "end": 2.0}],
    )
    assert "Style: SplitCenter," in ass
    assert ",SplitCenter,,0,0,0,," in ass
    assert ",Default,,0,0,0,," in ass

    try:
        ffmpeg = media_executable("ffmpeg")
    except RuntimeError as exc:
        pytest.skip(str(exc))

    # Pixel-level check: source left half RED, right half BLUE.
    # split_windows=[0.0..1.0], solo keyframe focuses left RED half (cx=0.25) on 1.0..2.0s.
    source = tmp_path / "dyn_split.mp4"
    output = tmp_path / "dyn_out.mp4"
    run_process(
        [
            ffmpeg, "-v", "error",
            "-f", "lavfi", "-i", "color=c=#FF0000:s=320x360:r=24:d=2.2",
            "-f", "lavfi", "-i", "color=c=#0000FF:s=320x360:r=24:d=2.2",
            "-filter_complex", "[0:v][1:v]hstack=inputs=2[v]",
            "-map", "[v]", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(source),
        ],
        "Failed to create red/blue dynamic split fixture",
    )
    plan = ClipEditPlan.model_validate({
        "clip_id": "dyn_split_clip",
        "project_id": "proj_test",
        "source_start": 0.0,
        "source_end": 2.0,
        "title": "Dynamic Split",
        "hook_overlay": {"enabled": False, "text": "", "duration_sec": 0.0},
        "viral_score": {"overall": 90},
        "content_type": "podcast",
        "layout": {
            "mode": "podcast_split",
            "crop_keyframes": [{"t": 0.0, "cx": 0.20, "cy": 0.5, "scale": 1.0}],
            "split_regions": [
                {"slot": "top", "cx": 0.25, "cy": 0.5, "width_ratio": 0.48},
                {"slot": "bottom", "cx": 0.75, "cy": 0.5, "width_ratio": 0.48},
            ],
            "split_windows": [{"start": 0.0, "end": 1.0}],
        },
        "pacing": {
            "jump_cut_enabled": False,
            "min_silence_sec": 0.75,
            "keep_segments": [{"start": 0.0, "end": 2.0}],
            "punch_in_moments": [],
        },
        "captions": {
            "preset": "bold_viral",
            "safe_zone": "tiktok_reels",
            "words": [{"word": "TENGAH", "start": 0.2, "end": 0.8, "emphasis": "none"}],
        },
        "audio": {"normalize_lufs": None, "voice_clarity": False},
    })
    render_plan(source, plan, output, source_offset=0.0)

    def sample_rgb(ts: str, crop: str) -> tuple[int, int, int]:
        raw = subprocess.check_output([
            ffmpeg, "-v", "error", "-ss", ts, "-i", str(output),
            "-frames:v", "1", "-vf", f"crop={crop},scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
        ])
        return raw[0], raw[1], raw[2]

    # t=0.5s (split shot): top panel RED, bottom panel BLUE, center seam has bright caption pixels.
    tr, _, tb = sample_rgb("0.5", "40:40:520:420")
    br, _, bb = sample_rgb("0.5", "40:40:520:1420")
    assert tr > 200 and tb < 30
    assert bb > 200 and br < 30

    mid_band = subprocess.check_output([
        ffmpeg, "-v", "error", "-ss", "0.5", "-i", str(output),
        "-frames:v", "1", "-vf", "crop=400:180:340:870", "-pix_fmt", "gray", "-f", "rawvideo", "-",
    ])
    assert max(mid_band) > 200  # caption rendered cleanly at vertical center y~960

    # t=1.5s (outside split_window -> solo full-screen): BOTH top and bottom are RED (left speaker full screen).
    sr1, _, sb1 = sample_rgb("1.5", "40:40:520:420")
    sr2, _, sb2 = sample_rgb("1.5", "40:40:520:1420")
    assert sr1 > 200 and sb1 < 30
    assert sr2 > 200 and sb2 < 30


def test_camera_holds_steady_before_cut_and_tracks_motion_without_drift():
    # Large jump across a 24s gap must NOT linearly drift from 0.4576 -> 0.8400 over 24s!
    cut_expr = _piecewise_expr([(0.0, 0.4576), (24.691, 0.84)], 0.5)
    assert cut_expr == "if(lt(t,24.691),0.4576,0.8400)"

    # Long stationary hold followed by a small smooth move holds steady until t1-0.35, then glides.
    hold_then_move = _piecewise_expr([(0.0, 0.45), (10.0, 0.52)], 0.5)
    assert "if(lt(t,9.650),0.4500," in hold_then_move

    # Short consecutive motion frames interpolate smoothly.
    smooth_pan = _piecewise_expr([(1.0, 0.45), (1.333, 0.51)], 0.5)
    assert "(0.4500+" in smooth_pan and "*(t-1.000))" in smooth_pan


def test_subtitles_have_no_box_background_and_adapt_to_video_color_theme():
    assert classify_color_theme(45.0, 70.0, 95.0, 75.0) == "warm_studio"
    assert classify_color_theme(105.0, 72.0, 55.0, 76.0) == "cool_studio"
    assert classify_color_theme(180.0, 185.0, 190.0, 185.0) == "bright_daylight"
    assert classify_color_theme(50.0, 52.0, 54.0, 52.0) == "neutral_dark"

    words = [
        {"start": 0.1, "end": 0.5, "word": "Halo", "emphasis": "none"},
        {"start": 0.5, "end": 0.9, "word": "penting", "emphasis": "alert"},
    ]
    for preset in ("bold_viral", "clean_editorial", "minimal_cinematic"):
        for theme in ("warm_studio", "cool_studio", "bright_daylight", "neutral_dark"):
            ass = build_kinetic_ass(
                words,
                clip_duration=2.0,
                preset=preset,  # type: ignore[arg-type]
                hook_text="Hook Test",
                hook_duration_sec=1.5,
                color_theme=theme,  # type: ignore[arg-type]
            )
            # Verify ZERO BorderStyle=3 boxes on Default, SplitCenter, or HookBanner
            for line in ass.splitlines():
                if line.startswith("Style: "):
                    fields = line.split(",")
                    assert fields[15] == "1", f"Unexpected BorderStyle in {line}"

    warm_ass = build_kinetic_ass(words, clip_duration=2.0, preset="bold_viral", color_theme="warm_studio")
    cool_ass = build_kinetic_ass(words, clip_duration=2.0, preset="bold_viral", color_theme="cool_studio")
    assert "&H0066D1FF" in warm_ass  # warm champagne gold active accent
    assert "&H00FCD37D" in cool_ass  # cool sky cyan active accent


def test_brand_watermark_and_source_credit_ass_positioning():
    words = [{"start": 0.2, "end": 0.8, "word": "Mantap", "emphasis": "none"}]

    # Opsi Rapi (top_center): watermark fades in AFTER HookBanner ends, source credit stays at top-left
    rapi_ass = build_kinetic_ass(
        words,
        clip_duration=10.0,
        hook_text="Hook Awal",
        hook_duration_sec=3.0,
        watermark_text="@poinnyaginii",
        watermark_position="top_center",
        source_credit_text="Cr: YT / Deddy Corbuzier",
    )
    assert "Style: BrandWatermark," in rapi_ass
    assert "Style: SourceCredit," in rapi_ass
    wm_line = next(line for line in rapi_ass.splitlines() if ",BrandWatermark," in line)
    credit_line = next(line for line in rapi_ass.splitlines() if ",SourceCredit," in line)
    assert wm_line.startswith("Dialogue: 0,0:00:03.10,0:00:10.00,BrandWatermark,")
    assert "@poinnyaginii" in wm_line
    assert credit_line.startswith("Dialogue: 0,0:00:00.00,0:00:10.00,SourceCredit,")
    assert "Cr: YT / Deddy Corbuzier" in credit_line

    # Opsi Anti-Maling (anti_theft): starts at 0:00, adapts MarginV between solo & split screen
    solo_anti = build_kinetic_ass(
        words,
        clip_duration=10.0,
        hook_text="Hook Awal",
        hook_duration_sec=3.0,
        layout_mode="solo_face_track",
        watermark_text="@poinnyaginii",
        watermark_position="anti_theft",
    )
    split_anti = build_kinetic_ass(
        words,
        clip_duration=10.0,
        hook_text="Hook Awal",
        hook_duration_sec=3.0,
        layout_mode="podcast_split",
        watermark_text="@poinnyaginii",
        watermark_position="anti_theft",
    )
    solo_wm_style = next(line for line in solo_anti.splitlines() if line.startswith("Style: BrandWatermark,"))
    split_wm_style = next(line for line in split_anti.splitlines() if line.startswith("Style: BrandWatermark,"))
    assert solo_wm_style.split(",")[21] == "520"
    assert split_wm_style.split(",")[21] == "760"
    solo_wm_dialogue = next(line for line in solo_anti.splitlines() if ",BrandWatermark," in line)
    assert solo_wm_dialogue.startswith("Dialogue: 0,0:00:00.00,0:00:10.00,BrandWatermark,")


def test_audio_aware_jump_cut_preserves_laughter_and_cuts_dead_silence(tmp_path):
    from array import array
    import math
    import wave

    from app.pipeline.pacing import (
        compute_audible_intervals,
        compute_keep_segments,
        extend_end_past_laughter,
    )

    wav_path = tmp_path / "clip.wav"
    sr = 16000
    total_sec = 12
    samples = array("h")
    for i in range(sr * total_sec):
        t = i / sr
        # 0-2s speech, 2-4.2s LOUD LAUGHTER (untranscribed!), 4.2-6s speech,
        # 6-8.5s DEAD SILENCE, 8.5-9.5s punchline, 9.5-11.0s trailing laughter
        if (0.0 <= t < 2.0) or (2.1 <= t < 4.1) or (4.2 <= t < 6.0) or (8.5 <= t < 11.0):
            amp = 5500 if (2.1 <= t < 4.1 or 9.5 <= t < 11.0) else 7000
            samples.append(int(amp * math.sin(2 * math.pi * 320 * t)))
        else:
            samples.append(0)

    with wave.open(str(wav_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(samples.tobytes())

    audible = compute_audible_intervals(wav_path, offset_sec=100.0)
    words = [
        {"start": 100.2, "end": 101.8, "word": "Lucu"},
        # 2.4s gap during laughter (101.8..104.2) -> MUST BE KEPT!
        {"start": 104.3, "end": 105.8, "word": "banget."},
        # 2.7s dead silence (105.8..108.5) -> SHOULD BE CUT!
        {"start": 108.6, "end": 109.4, "word": "Serius!"},
    ]
    segs = compute_keep_segments(
        words,
        100.0,
        111.5,
        min_silence_sec=1.1,
        pad_sec=0.15,
        audible_intervals=audible,
    )
    # Only the dead silence gap (106..108.5) should split the clip into 2 segments; laughter (101.8..104.3) is preserved!
    assert len(segs) == 2
    assert segs[0]["start"] == pytest.approx(100.0, abs=0.05)
    assert segs[0]["end"] >= 105.8
    assert segs[1]["start"] >= 108.3
    assert segs[1]["end"] == pytest.approx(111.5, abs=0.05)

    # Trailing laughter after final word (109.65) extends smoothly to ~111.2s when no speech follows
    extended = extend_end_past_laughter(109.65, audible_intervals=audible, fetch_end=112.0, words=words)
    assert extended >= 110.9

    # Regression: if a NEW spoken sentence starts 0.3s after end_sec, NEVER leak into it!
    words_with_next_sentence = [
        *words,
        {"start": 109.95, "end": 110.4, "word": "Nah"},
        {"start": 110.4, "end": 110.9, "word": "untuk"},
    ]
    capped = extend_end_past_laughter(
        109.65,
        audible_intervals=audible,
        fetch_end=112.0,
        words=words_with_next_sentence,
    )
    assert capped <= 109.85


def test_snap_clip_boundaries_never_stops_on_unanswered_question_or_dangling_word():
    from app.pipeline.analysis import snap_clip_boundaries

    words = [
        {"start": 9.4, "end": 10.1, "word": "bang?"},
        {"start": 10.2, "end": 11.0, "word": "Karena"},
        {"start": 11.0, "end": 12.0, "word": "cerita."},
        {"start": 28.0, "end": 28.8, "word": "Gimana"},
        {"start": 28.8, "end": 29.5, "word": "doa"},
        {"start": 29.5, "end": 30.0, "word": "ibu?"},
        {"start": 30.8, "end": 31.6, "word": "Jadi"},
        {"start": 31.6, "end": 32.5, "word": "berarti"},
        {"start": 33.4, "end": 34.2, "word": "caranya"},
        {"start": 34.2, "end": 35.0, "word": "simpel."},
    ]
    # approx_start=10.0 lands on the tail of previous sentence's "bang?" -> MUST start cleanly on "Karena" (>=10.12)
    # approx_end=30.1 lands right on "ibu?" -> MUST extend past the question & dangling "berarti" to "simpel."!
    start, end = snap_clip_boundaries(
        words,
        approx_start=10.0,
        approx_end=30.1,
        fetch_start=8.0,
        fetch_end=40.0,
    )
    assert start >= 10.12
    assert end == pytest.approx(35.25, abs=0.05)


def test_distant_split_zooms_in_uses_dynamic_midpoint_and_avoids_flicker(tmp_path):
    from app.pipeline.render import _build_layout_filter
    from app.pipeline.vision import detect_podcast_split, detect_split_windows

    # Simulate a wide 3-person podcast shot where the camera is far back (small faces w=0.06, h=0.11)
    # and left speaker is slightly center-left (cx=0.41) while right speaker is at cx=0.73.
    # Include a 1.3s brief occlusion dropout (frames 9..12) WITHOUT a scene cut -> must NOT flicker!
    samples = []
    for i in range(30):  # 0..9.67s at 3fps
        if 9 <= i <= 12:
            faces = [FaceBox(cx=0.41, cy=0.34, w=0.06, h=0.11)]
        else:
            faces = [
                FaceBox(cx=0.41, cy=0.34, w=0.06, h=0.11),
                FaceBox(cx=0.73, cy=0.32, w=0.06, h=0.11),
            ]
        samples.append(FrameSample(t=i / 3.0, faces=faces, scene_cut=False))

    regions = detect_podcast_split(samples, require_simultaneous=True)
    assert regions is not None
    assert regions[0]["width_ratio"] <= 0.30
    assert regions[1]["width_ratio"] <= 0.30
    assert regions[0]["cy"] > 0.34  # slight head-and-shoulders downward offset
    # Dynamic midpoint = (0.41 + 0.73) / 2 = 0.57 -> keeps cx=0.41 centered instead of hitting 0.50 wall
    filter_expr = _build_layout_filter("[0:v]", "podcast_split", [], regions, [], "[v_out]")
    assert "min(iw*0.57-ow," in filter_expr
    assert "max(iw*0.57," in filter_expr

    # Anti-flicker: brief 1.3s dropout without a scene cut stays unified as static split (None)
    assert detect_split_windows(samples) is None

    # Distant solo speaker gets gentle adaptive zoom (> 1.2x) and valid FFmpeg crop filter
    distant_solo = [
        FrameSample(t=i / 3.0, faces=[FaceBox(cx=0.48, cy=0.35, w=0.06, h=0.11)])
        for i in range(6)
    ]
    solo_kfs = smooth_face_track(distant_solo)
    assert solo_kfs[0]["scale"] >= 1.3
    solo_filter = _build_layout_filter("[0:v]", "solo_face_track", solo_kfs, None, [], "[v_out]")
    assert "/1.350/2)*2" in solo_filter

    # Render a quick real frame with FFmpeg to guarantee zoomed solo + dynamic midpoint split filters compile cleanly
    try:
        ffmpeg = media_executable("ffmpeg")
    except RuntimeError as exc:
        pytest.skip(str(exc))

    source = tmp_path / "wide.mp4"
    run_process(
        [
            ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=#223344:s=640x360:r=24:d=0.6",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(source),
        ],
        "Failed to generate wide fixture",
    )
    for mode, layout_dict in (
        ("podcast_split", {"mode": "podcast_split", "crop_keyframes": [], "split_regions": regions}),
        ("solo_face_track", {"mode": "solo_face_track", "crop_keyframes": solo_kfs, "split_regions": None}),
    ):
        out = tmp_path / f"out_{mode}.mp4"
        plan = ClipEditPlan.model_validate({
            "clip_id": f"zoom_{mode}",
            "project_id": "proj_test",
            "source_start": 0.0,
            "source_end": 0.5,
            "title": "Zoom Test",
            "hook_overlay": {"enabled": False, "text": "", "duration_sec": 0.0},
            "viral_score": {"overall": 90},
            "content_type": "podcast",
            "layout": layout_dict,
            "pacing": {"jump_cut_enabled": False, "min_silence_sec": 1.1, "keep_segments": [{"start": 0.0, "end": 0.5}], "punch_in_moments": []},
            "captions": {"preset": "bold_viral", "safe_zone": "tiktok_reels", "words": []},
            "audio": {"normalize_lufs": None, "voice_clarity": False},
        })
        render_plan(source, plan, out, source_offset=0.0)
        assert out.is_file() and out.stat().st_size > 0


def test_v2_02_builtin_audio_assets_and_ffmpeg_ducking_sfx_render(tmp_path):
    from app.pipeline.audio_fx import (
        BUILTIN_BGM,
        BUILTIN_SFX,
        bgm_dir,
        ensure_builtin_audio_assets,
        list_audio_library,
        sfx_dir,
    )

    ensure_builtin_audio_assets(tmp_path)
    for name in BUILTIN_SFX:
        path = sfx_dir(tmp_path) / f"{name}.wav"
        assert path.is_file()
        assert path.read_bytes()[:4] == b"RIFF"
    for filename in BUILTIN_BGM:
        path = bgm_dir(tmp_path) / filename
        assert path.is_file()
        assert path.read_bytes()[:4] == b"RIFF"

    library = list_audio_library(tmp_path)
    assert len(library["sfx"]) == len(BUILTIN_SFX)
    assert len(library["bgm"]) == len(BUILTIN_BGM)

    try:
        ffmpeg = media_executable("ffmpeg")
        ffprobe = media_executable("ffprobe")
    except RuntimeError as exc:
        pytest.skip(str(exc))

    # Build a 1.6s fixture with video + spoken-like tone in the middle so sidechaincompress engages.
    source = tmp_path / "voice_fixture.mp4"
    run_process(
        [
            ffmpeg, "-v", "error",
            "-f", "lavfi", "-i", "color=c=#1c2436:s=640x360:r=24:d=1.6",
            "-f", "lavfi", "-i", "sine=frequency=240:sample_rate=44100:duration=1.6",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            str(source),
        ],
        "Failed to generate audio fixture",
    )

    out_ducked = tmp_path / "out_ducked_sfx.mp4"
    plan = ClipEditPlan.model_validate({
        "clip_id": "v2_02_ducking",
        "project_id": "proj_audio",
        "source_start": 0.0,
        "source_end": 1.5,
        "title": "Audio Ducking & SFX Test",
        "hook_overlay": {"enabled": True, "text": "TES AUDIO", "duration_sec": 1.0},
        "viral_score": {"overall": 92},
        "content_type": "podcast",
        "layout": {"mode": "blur_fill", "crop_keyframes": [], "split_regions": None},
        "pacing": {
            "jump_cut_enabled": False,
            "min_silence_sec": 1.1,
            "keep_segments": [{"start": 0.0, "end": 1.5}],
            "punch_in_moments": [],
        },
        "captions": {
            "preset": "bold_viral",
            "safe_zone": "tiktok_reels",
            "words": [
                {"start": 0.1, "end": 0.5, "word": "Halo", "emphasis": "none"},
                {"start": 0.6, "end": 1.2, "word": "Dunia", "emphasis": "alert"},
            ],
        },
        "audio": {
            "normalize_lufs": -14.0,
            "voice_clarity": True,
            "voice_volume": 1.0,
            "bgm_track": "warm_podcast_pad.wav",
            "bgm_volume": 0.16,
            "bgm_ducking": True,
            "sfx_enabled": True,
            "sfx_volume": 0.4,
            "sfx_cues": [
                {"t": 0.05, "name": "whoosh", "volume": 0.35},
                {"t": 0.60, "name": "ding", "volume": 0.30},
            ],
        },
    })
    render_plan(source, plan, out_ducked, source_offset=0.0, data_dir=tmp_path)
    assert out_ducked.is_file() and out_ducked.stat().st_size > 0

    probe = run_process(
        [
            ffprobe, "-v", "error", "-show_streams", "-of", "json", str(out_ducked),
        ],
        "Failed to probe rendered audio output",
    )
    streams = json.loads(probe)["streams"]
    audio_streams = [s for s in streams if s.get("codec_type") == "audio"]
    assert len(audio_streams) == 1
    assert int(audio_streams[0]["channels"]) == 2
    assert float(audio_streams[0]["duration"]) >= 1.2

    # Also verify non-ducked BGM + SFX disabled path renders cleanly.
    out_noduck = tmp_path / "out_noduck.mp4"
    plan_noduck = plan.model_copy(
        update={
            "audio": plan.audio.model_copy(
                update={"bgm_ducking": False, "sfx_enabled": False, "bgm_volume": 0.10}
            )
        }
    )
    render_plan(source, plan_noduck, out_noduck, source_offset=0.0, data_dir=tmp_path)
    assert out_noduck.is_file() and out_noduck.stat().st_size > 0


def test_v2_03_active_speaker_switch_3_speakers_hold_time_and_crosstalk(tmp_path):
    from app.pipeline.render import _build_layout_filter
    from app.pipeline.subtitles_ass import build_kinetic_ass
    from app.pipeline.vision import detect_active_speaker_switch, resolve_layout_from_samples

    # Simulate a 3-person podcast table sampled at 5 fps (dt = 0.2s) over 11.0s:
    # - 0.0..2.6s: Speaker 1 (cx=0.20) speaking; brief 0.4s laugh by Speaker 2 at 0.8..1.0s must NOT cut.
    # - 2.6..5.4s: Speaker 2 (cx=0.50) takes over -> camera must cut cleanly to cx=0.50.
    # - 5.4..7.6s: Crosstalk between Speaker 1 (0.20) & Speaker 3 (0.80) -> split_windows + split_regions.
    # - 7.6..11.0s: Speaker 3 (0.80) finishes solo -> camera cuts to cx=0.80.
    samples: list[FrameSample] = []
    for i in range(56):
        t = round(i * 0.2, 2)
        l1, l2, l3 = 0.01, 0.01, 0.01
        if t < 2.6:
            l1 = 0.28
            if 0.8 <= t <= 1.0:
                l2 = 0.36  # brief interruption within hold_sec=1.6s -> must be ignored!
        elif t < 5.4:
            l2 = 0.30
        elif t < 7.6:
            l1 = 0.26
            l3 = 0.24
        else:
            l3 = 0.29
        samples.append(
            FrameSample(
                t=t,
                faces=[
                    FaceBox(cx=0.20, cy=0.36, w=0.08, h=0.13, lip_activity=l1),
                    FaceBox(cx=0.50, cy=0.36, w=0.08, h=0.13, lip_activity=l2),
                    FaceBox(cx=0.80, cy=0.36, w=0.08, h=0.13, lip_activity=l3),
                ],
                audio_active=True,
            )
        )

    layout = detect_active_speaker_switch(samples)
    assert layout is not None
    assert layout["mode"] == "podcast_auto_switch"

    kfs = layout["crop_keyframes"]
    assert kfs[0]["cx"] == pytest.approx(0.20, abs=0.02)
    # Must NOT have cut early during the 0.8..1.0s brief interruption
    assert not any(0.2 < kf["t"] < 2.0 and abs(kf["cx"] - 0.50) < 0.08 for kf in kfs)
    # Must cut to Speaker 2 (0.50) after 2.6s and to Speaker 3 (0.80) after 7.6s
    assert any(2.4 <= kf["t"] <= 4.2 and abs(kf["cx"] - 0.50) < 0.03 for kf in kfs)
    assert any(7.2 <= kf["t"] <= 9.6 and abs(kf["cx"] - 0.80) < 0.03 for kf in kfs)

    # Crosstalk window detected cleanly between ~5.4s and ~7.6s, pairing Speaker 1 & Speaker 3!
    windows = layout["split_windows"]
    assert windows and len(windows) == 1
    assert 5.0 <= windows[0]["start"] <= 6.0
    assert 7.0 <= windows[0]["end"] <= 8.2
    regions = layout["split_regions"]
    assert regions is not None and len(regions) == 2
    assert regions[0]["cx"] == pytest.approx(0.20, abs=0.05)
    assert regions[1]["cx"] == pytest.approx(0.80, abs=0.05)

    # 3-speaker table with lip activity auto-promotes even when preferred_mode="solo_face_track".
    auto_promoted = resolve_layout_from_samples(samples, preferred_mode="solo_face_track")
    assert auto_promoted["mode"] == "podcast_auto_switch"

    # Hard-cut FFmpeg filter uses step cuts (no linear slope interpolation) and enables crosstalk split overlay.
    filter_expr = _build_layout_filter(
        "[0:v]", "podcast_auto_switch", kfs, regions, [], "[v_out]", split_windows=windows,
    )
    assert "overlay=0:0:enable='between(t," in filter_expr
    assert "*(t-" not in filter_expr

    # Subtitles stay lower-third (Default) on solo shots and auto-center (SplitCenter) during crosstalk.
    ass = build_kinetic_ass(
        [
            {"start": 1.0, "end": 1.8, "word": "PembicaraSatu", "emphasis": "none"},
            {"start": 6.2, "end": 6.8, "word": "DebatBareng", "emphasis": "alert"},
        ],
        clip_duration=10.0,
        layout_mode="podcast_auto_switch",
        split_windows=windows,
    )
    assert ",Default,,0,0,0,," in ass
    assert ",SplitCenter,,0,0,0,," in ass

    # Real FFmpeg render check for podcast_auto_switch (both with crosstalk split and pure solo auto-switch).
    try:
        ffmpeg = media_executable("ffmpeg")
    except RuntimeError as exc:
        pytest.skip(str(exc))

    source = tmp_path / "podcast_3p.mp4"
    run_process(
        [
            ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=#1b263b:s=640x360:r=24:d=2.2",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(source),
        ],
        "Failed to generate 3-person podcast fixture",
    )
    for tag, win_list in (
        ("crosstalk", [{"start": 0.9, "end": 1.5}]),
        ("pure_switch", []),
    ):
        out = tmp_path / f"auto_switch_{tag}.mp4"
        plan = ClipEditPlan.model_validate({
            "clip_id": f"v2_03_{tag}",
            "project_id": "proj_asd",
            "source_start": 0.0,
            "source_end": 2.0,
            "title": "Auto Switch Test",
            "hook_overlay": {"enabled": False, "text": "", "duration_sec": 0.0},
            "viral_score": {"overall": 94},
            "content_type": "podcast",
            "layout": {
                "mode": "podcast_auto_switch",
                "crop_keyframes": [
                    {"t": 0.0, "cx": 0.20, "cy": 0.38, "scale": 1.25},
                    {"t": 0.8, "cx": 0.80, "cy": 0.38, "scale": 1.25},
                ],
                "split_regions": regions,
                "split_windows": win_list,
            },
            "pacing": {
                "jump_cut_enabled": False,
                "min_silence_sec": 1.1,
                "keep_segments": [{"start": 0.0, "end": 2.0}],
                "punch_in_moments": [],
            },
            "captions": {"preset": "bold_viral", "safe_zone": "tiktok_reels", "words": []},
            "audio": {"normalize_lufs": None, "voice_clarity": False},
        })
        render_plan(source, plan, out, source_offset=0.0)
        assert out.is_file() and out.stat().st_size > 0


def test_v2_04_adaptive_concurrency_and_zero_remotion_overhead_in_default_mode(tmp_path, monkeypatch):
    from pathlib import Path
    from app.pipeline import remotion, render as render_mod

    # Adaptive concurrency scales safely from 8GB laptops up to high-spec homeservers.
    assert remotion.compute_adaptive_concurrency(8, 7.3, 3.2) == (2, 256)
    assert remotion.compute_adaptive_concurrency(8, 7.3, 1.5) == (1, 256)
    assert remotion.compute_adaptive_concurrency(8, 16.0, 10.0) == (4, 512)
    assert remotion.compute_adaptive_concurrency(16, 32.0, 24.0) == (8, 1024)
    assert remotion.compute_adaptive_concurrency(4, 32.0, 24.0, env_override="3") == (3, 1024)

    try:
        ffmpeg = media_executable("ffmpeg")
    except RuntimeError as exc:
        pytest.skip(str(exc))

    source = tmp_path / "default_src.mp4"
    out = tmp_path / "default_out.mp4"
    run_process(
        [
            ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=c=#111827:s=320x180:r=24:d=0.6",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(source),
        ],
        "Failed to generate default mode fixture",
    )
    plan = ClipEditPlan.model_validate({
        "clip_id": "v2_04_default",
        "project_id": "proj_remotion",
        "source_start": 0.0,
        "source_end": 0.5,
        "title": "Default FFmpeg Mode",
        "hook_overlay": {"enabled": False, "text": "", "duration_sec": 0.0},
        "viral_score": {"overall": 85},
        "content_type": "talking_head",
        "layout": {"mode": "blur_fill", "crop_keyframes": [], "split_regions": None},
        "pacing": {
            "jump_cut_enabled": False,
            "min_silence_sec": 1.1,
            "keep_segments": [{"start": 0.0, "end": 0.5}],
            "punch_in_moments": [],
        },
        "captions": {"preset": "bold_viral", "safe_zone": "tiktok_reels", "words": []},
        "audio": {"normalize_lufs": None, "voice_clarity": False},
    })

    # Verify default FFmpeg mode never loads or invokes Remotion at module top-level or runtime.
    assert "render_with_remotion" not in vars(render_mod)
    monkeypatch.setattr(
        remotion,
        "render_with_remotion",
        lambda *args, **kwargs: pytest.fail("Remotion must not run in default ffmpeg mode"),
    )
    render_plan(source, plan, out, source_offset=0.0)
    assert out.is_file() and out.stat().st_size > 0

    # Verify Remotion path invokes render_with_remotion with remapped timeline & cleans up temp files.
    remotion_calls = []

    def fake_remotion(
        base_video,
        rem_plan,
        rem_out,
        *,
        timeline_duration,
        timeline_words,
        timeline_punches,
        timeline_split_windows,
        timeline_sfx_cues,
    ):
        remotion_calls.append((timeline_duration, len(timeline_words)))
        Path(rem_out).write_bytes(Path(base_video).read_bytes())

    monkeypatch.setattr(remotion, "render_with_remotion", fake_remotion)
    out_dir = tmp_path / "mock_rem_out"
    out_rem_mock = out_dir / "remotion_mock_out.mp4"
    render_plan(source, plan, out_rem_mock, source_offset=0.0, render_engine="remotion")
    assert remotion_calls == [(0.5, 0)]
    assert [p.name for p in out_dir.glob("*.mp4")] == ["remotion_mock_out.mp4"]
    assert out_rem_mock.stat().st_size > 0


def test_v2_04_same_clip_edit_plan_renders_with_ffmpeg_and_remotion(tmp_path):
    from app.pipeline.remotion import get_remotion_status

    try:
        ffmpeg = media_executable("ffmpeg")
        ffprobe = media_executable("ffprobe")
    except RuntimeError as exc:
        pytest.skip(str(exc))

    if not get_remotion_status()["remotion_ready"]:
        pytest.skip("renderer-remotion dependencies or Node.js unavailable")

    source = tmp_path / "remotion_src.mp4"
    run_process(
        [
            ffmpeg, "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=2.0",
            "-f", "lavfi", "-i", "sine=frequency=320:sample_rate=44100:duration=2.0",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            str(source),
        ],
        "Failed to generate Remotion comparison fixture",
    )

    plan = ClipEditPlan.model_validate({
        "clip_id": "v2_04_parity",
        "project_id": "proj_v2_04",
        "source_start": 0.0,
        "source_end": 1.8,
        "title": "Strategi Podcast Viral",
        "category": "education",
        "hook_overlay": {"enabled": True, "text": "RAHASIA PODCAST", "duration_sec": 1.2},
        "viral_score": {"overall": 94},
        "content_type": "podcast",
        "layout": {"mode": "blur_fill", "crop_keyframes": [], "split_regions": None},
        "pacing": {
            "jump_cut_enabled": True,
            "min_silence_sec": 0.5,
            "keep_segments": [
                {"start": 0.0, "end": 0.6},
                {"start": 1.2, "end": 1.8},
            ],
            "punch_in_moments": [0.4],
        },
        "captions": {
            "preset": "bold_viral",
            "safe_zone": "tiktok_reels",
            "color_theme": "warm_studio",
            "words": [
                {"start": 0.1, "end": 0.5, "word": "Ini", "emphasis": "none"},
                {"start": 1.3, "end": 1.7, "word": "mantap!", "emphasis": "alert"},
            ],
        },
        "audio": {
            "normalize_lufs": -14.0,
            "voice_clarity": True,
            "bgm_track": "warm_podcast_pad.wav",
            "bgm_volume": 0.14,
            "bgm_ducking": True,
            "sfx_enabled": True,
            "sfx_volume": 0.35,
            "sfx_cues": [{"t": 0.05, "name": "whoosh", "volume": 0.35}],
        },
        "branding": {
            "watermark_text": "@poinnyaginii",
            "watermark_position": "top_center",
            "source_credit_text": "Cr: YT / Cliper",
        },
    })

    out_dir = tmp_path / "outputs"
    out_ffmpeg = out_dir / "clip_ffmpeg.mp4"
    out_remotion = out_dir / "clip_remotion.mp4"

    render_plan(source, plan, out_ffmpeg, source_offset=0.0, data_dir=tmp_path, render_engine="ffmpeg")
    render_plan(source, plan, out_remotion, source_offset=0.0, data_dir=tmp_path, render_engine="remotion")

    assert sorted(p.name for p in out_dir.glob("*.mp4")) == ["clip_ffmpeg.mp4", "clip_remotion.mp4"]

    for rendered in (out_ffmpeg, out_remotion):
        assert rendered.is_file() and rendered.stat().st_size > 15_000
        streams = json.loads(
            run_process(
                [ffprobe, "-v", "error", "-show_streams", "-of", "json", str(rendered)],
                "Failed to probe output",
            )
        )["streams"]
        video_stream = next(s for s in streams if s.get("codec_type") == "video")
        audio_stream = next(s for s in streams if s.get("codec_type") == "audio")
        assert (video_stream["width"], video_stream["height"]) == (1080, 1920)
        assert float(video_stream["duration"]) == pytest.approx(1.2, abs=0.25)
        assert int(audio_stream["channels"]) == 2
        assert float(audio_stream["duration"]) == pytest.approx(1.2, abs=0.25)
        assert abs(float(video_stream["duration"]) - float(audio_stream["duration"])) < 0.2

    # Regression for V2-04 freeze bug: padded source (4.5s) + non-jump-cut + BGM/SFX
    # must strictly trim BOTH video and audio to clip_duration (1.4s), never overrun into padded tail.
    padded_src = tmp_path / "padded_src.mp4"
    run_process(
        [
            ffmpeg, "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=640x360:rate=30:duration=4.5",
            "-f", "lavfi", "-i", "sine=frequency=320:sample_rate=44100:duration=4.5",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "128k",
            str(padded_src),
        ],
        "Failed to generate padded non-jump-cut fixture",
    )
    padded_plan = ClipEditPlan.model_validate({
        **plan.model_dump(),
        "source_start": 0.5,
        "source_end": 1.9,
        "pacing": {
            **plan.pacing.model_dump(),
            "jump_cut_enabled": False,
            "keep_segments": [{"start": 0.5, "end": 1.9}],
        },
        "captions": {
            **plan.captions.model_dump(),
            "words": [
                {"start": 0.1, "end": 0.6, "word": "Pendek", "emphasis": "none"},
                {"start": 0.7, "end": 1.3, "word": "stabil!", "emphasis": "alert"},
            ],
        },
    })
    padded_ff = out_dir / "padded_ffmpeg.mp4"
    padded_rem = out_dir / "padded_remotion.mp4"
    render_plan(padded_src, padded_plan, padded_ff, source_offset=0.0, data_dir=tmp_path, render_engine="ffmpeg")
    render_plan(padded_src, padded_plan, padded_rem, source_offset=0.0, data_dir=tmp_path, render_engine="remotion")
    for rendered in (padded_ff, padded_rem):
        streams = json.loads(
            run_process(
                [ffprobe, "-v", "error", "-show_streams", "-of", "json", str(rendered)],
                "Failed to probe padded output",
            )
        )["streams"]
        video_stream = next(s for s in streams if s.get("codec_type") == "video")
        audio_stream = next(s for s in streams if s.get("codec_type") == "audio")
        assert float(video_stream["duration"]) == pytest.approx(1.4, abs=0.2)
        assert float(audio_stream["duration"]) == pytest.approx(1.4, abs=0.2)
        assert abs(float(video_stream["duration"]) - float(audio_stream["duration"])) < 0.2


def test_v2_04_transcript_speech_gap_detection_and_repair(tmp_path, monkeypatch):
    from app import pipeline
    from app.pipeline.transcribe import find_transcript_speech_gaps
    from app.projects import _fill_transcript_speech_gaps

    # Simulate Groq Whisper dropping a 28.5s window (22.86..51.42) while speech is audible.
    gapped_words = [
        *({"start": round(0.5 + i * 2.0, 2), "end": round(1.5 + i * 2.0, 2), "word": f"awal{i}"} for i in range(11)),
        {"start": 22.0, "end": 22.86, "word": "Owee!"},
        {"start": 51.42, "end": 52.0, "word": "lapangan"},
        *({"start": round(52.5 + i * 2.0, 2), "end": round(53.5 + i * 2.0, 2), "word": f"akhir{i}"} for i in range(5)),
    ]
    audible = [
        {"start": 0.2, "end": 23.0},
        {"start": 23.5, "end": 51.0},  # active speech during dropped Whisper window!
        {"start": 51.2, "end": 61.8},
    ]
    gaps = find_transcript_speech_gaps(gapped_words, 62.0, audible_intervals=audible)
    assert gaps == [(22.86, 51.42)]

    # Genuine silence in the same range must NOT be flagged as a missing transcript window.
    silent_audible = [{"start": 0.2, "end": 23.0}, {"start": 51.2, "end": 61.8}]
    assert find_transcript_speech_gaps(gapped_words, 62.0, audible_intervals=silent_audible) == []

    # Verify _fill_transcript_speech_gaps slices only the missing window and merges recovered words cleanly.
    sliced = []

    def fake_slice(src, s, e, dest):
        sliced.append((round(s, 2), round(e, 2), dest.name))
        dest.write_bytes(b"ID3gap")

    def fake_groq(mp3, *, api_key, model="whisper-large-v3-turbo", prompt=None):
        assert model == "whisper-large-v3"
        # Return >= min_words_for_clip(~29s) = 11 words spanning the missing window
        return [
            {"start": 1.0 + i * 2.0, "end": 1.8 + i * 2.0, "word": f"pulih{i}"}
            for i in range(13)
        ]

    monkeypatch.setattr(pipeline, "slice_audio_window", fake_slice)
    monkeypatch.setattr(pipeline, "transcribe_groq", fake_groq)

    wav = tmp_path / "audio.wav"
    wav.write_bytes(b"RIFFmock")
    repaired = _fill_transcript_speech_gaps(
        wav,
        tmp_path,
        gapped_words,
        clip_duration=62.0,
        audible_intervals=audible,
        focus_start=0.0,
        focus_end=62.0,
        groq_api_key="gsk-test",
    )
    assert len(sliced) == 1
    assert sliced[0][0] == pytest.approx(22.51, abs=0.05)
    assert sliced[0][1] == pytest.approx(51.77, abs=0.05)
    repaired_texts = [w["word"] for w in repaired]
    assert "Owee!" in repaired_texts and "lapangan" in repaired_texts
    assert "pulih0" in repaired_texts and "pulih12" in repaired_texts
    assert find_transcript_speech_gaps(repaired, 62.0, audible_intervals=audible) == []


def test_auto_clip_thumbnail_generation_and_endpoint(tmp_path):
    import cv2
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.models import ClipEditPlan
    from app.pipeline.process import media_executable, run_process
    from app.pipeline.thumbnail import generate_clip_thumbnail

    clip_mp4 = tmp_path / "sample_clip.mp4"
    run_process([
        media_executable("ffmpeg"), "-y",
        "-f", "lavfi", "-i", "testsrc2=size=540x960:rate=24:duration=2.5",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        str(clip_mp4),
    ], "create sample mp4")

    plan = ClipEditPlan.model_validate({
        "clip_id": "clip_thumb_1",
        "project_id": "proj_thumb_1",
        "source_start": 0.0,
        "source_end": 2.5,
        "title": "Cara Kerja Cerdas Biar Gak Burnout",
        "category": "education",
        "hook_overlay": {"enabled": True, "text": "STOP KERJA ASAL CAPEK", "duration_sec": 1.0},
        "viral_score": {"overall": 94},
        "content_type": "podcast",
        "layout": {"mode": "solo_face_track", "crop_keyframes": []},
        "pacing": {
            "jump_cut_enabled": False,
            "min_silence_sec": 1.1,
            "keep_segments": [{"start": 0.0, "end": 2.5}],
            "punch_in_moments": [],
        },
        "captions": {
            "preset": "bold_viral",
            "safe_zone": "tiktok_reels",
            "color_theme": "warm_studio",
            "words": [],
        },
        "audio": {"normalize_lufs": -14.0, "voice_clarity": True},
        "branding": {
            "watermark_text": "@poinnyaginii",
            "watermark_position": "top_center",
            "source_credit_text": None,
        },
    })

    out_jpg = tmp_path / "cover.jpg"
    generate_clip_thumbnail(clip_mp4, plan, out_jpg)
    assert out_jpg.is_file()
    raw = out_jpg.read_bytes()
    assert raw[:3] == b"\xff\xd8\xff"
    img = cv2.imread(str(out_jpg))
    assert img is not None
    assert img.shape == (1920, 1080, 3)

    # Also test POST /api/clips/{clip_id}/thumbnail/auto endpoint end-to-end
    app = create_app(tmp_path, run_worker=False)
    project_dir = tmp_path / "projects" / "proj_thumb_1"
    project_dir.mkdir(parents=True, exist_ok=True)
    stored_mp4 = project_dir / "clip_thumb_1.mp4"
    stored_mp4.write_bytes(clip_mp4.read_bytes())

    with TestClient(app) as client:
        with app.state.db.connect() as conn:
            conn.execute(
                """INSERT INTO projects (id, source_url, title, duration, status, mode)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                ("proj_thumb_1", "https://www.youtube.com/watch?v=dQw4w9WgXcQ", "Test", 60.0, "ready", "auto"),
            )
            conn.execute(
                """INSERT INTO jobs (id, project_id, status, action, stage, progress)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                ("job_thumb_1", "proj_thumb_1", "ready", "full", "ready", 100),
            )
            conn.execute(
                """INSERT INTO clips (id, project_id, plan_json, output_path)
                   VALUES (?, ?, ?, ?)""",
                ("clip_thumb_1", "proj_thumb_1", plan.model_dump_json(), str(stored_mp4)),
            )
        res = client.post("/api/clips/clip_thumb_1/thumbnail/auto")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["clip"]["thumbnail_url"] and "?v=" in body["clip"]["thumbnail_url"]
        thumb_res = client.get("/api/projects/proj_thumb_1/clips/clip_thumb_1/thumbnail")
        assert thumb_res.status_code == 200
        assert thumb_res.content[:3] == b"\xff\xd8\xff"
