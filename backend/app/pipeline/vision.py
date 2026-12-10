from dataclasses import dataclass
from pathlib import Path

from .types import LayoutMode, VideoColorTheme

_YUNET_MODEL = Path(__file__).resolve().parent / "models" / "face_detection_yunet_2023mar.onnx"


@dataclass(frozen=True)
class FaceBox:
    cx: float  # normalized [0, 1]
    cy: float  # normalized [0, 1]
    w: float   # normalized [0, 1]
    h: float   # normalized [0, 1]
    lip_activity: float = 0.0  # head-motion compensated mouth variance score (>= 0)

    @property
    def area(self) -> float:
        return self.w * self.h


@dataclass(frozen=True)
class FrameSample:
    t: float
    faces: list[FaceBox]
    scene_cut: bool = False
    audio_active: bool = True


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _median(values: list[float], default: float) -> float:
    if not values:
        return default
    ordered = sorted(values)
    mid = len(ordered) // 2
    if len(ordered) % 2 == 1:
        return ordered[mid]
    return (ordered[mid - 1] + ordered[mid]) / 2.0


def _solo_zoom_for_face(face: FaceBox | None) -> float:
    """Gentle digital zoom (1.0x-1.35x) only when a solo speaker sits far from the camera."""
    if face is None or face.h >= 0.16:
        return 1.0
    return round(clamp(0.18 / max(face.h, 0.08), 1.0, 1.35), 3)


def smooth_face_track(
    samples: list[FrameSample],
    *,
    deadzone: float = 0.04,
    alpha: float = 0.32,
    min_delta_emit: float = 0.02,
    switch_hold_frames: int = 5,
) -> list[dict[str, float]]:
    """Build smooth, anti-ping-pong camera crop keyframes with speaker lock, scene-cut snap & gentle zoom."""
    if not samples:
        return [{"t": 0.0, "cx": 0.5, "cy": 0.45, "scale": 1.0}]

    first_face = next((max(s.faces, key=lambda f: f.area) for s in samples if s.faces), None)
    cur_cx = clamp(first_face.cx, 0.16, 0.84) if first_face else 0.5
    cur_scale = _solo_zoom_for_face(first_face)
    cy_offset = (first_face.h * 0.25) if (first_face and cur_scale > 1.05) else 0.0
    cur_cy = clamp(first_face.cy + cy_offset, 0.25, 0.75) if first_face else 0.45

    keyframes: list[dict[str, float]] = [
        {"t": round(samples[0].t, 3), "cx": round(cur_cx, 4), "cy": round(cur_cy, 4), "scale": cur_scale}
    ]
    challenger_streak = 0
    prev_face_count = len(samples[0].faces)

    for sample in samples[1:]:
        if not sample.faces:
            challenger_streak = 0
            prev_face_count = 0
            continue

        largest = max(sample.faces, key=lambda f: f.area)
        camera_cut_to_solo = (
            len(sample.faces) == 1
            and prev_face_count >= 2
            and abs(clamp(largest.cx, 0.16, 0.84) - cur_cx) >= 0.20
        )
        if sample.scene_cut or camera_cut_to_solo:
            cur_cx = clamp(largest.cx, 0.16, 0.84)
            cur_scale = _solo_zoom_for_face(largest)
            cy_offset = (largest.h * 0.25) if cur_scale > 1.05 else 0.0
            cur_cy = clamp(largest.cy + cy_offset, 0.25, 0.75)
            challenger_streak = 0
            prev_face_count = len(sample.faces)
            keyframes.append({
                "t": round(sample.t, 3),
                "cx": round(cur_cx, 4),
                "cy": round(cur_cy, 4),
                "scale": cur_scale,
            })
            continue

        # Lock onto the face closest to the current camera center to prevent 2-person ping-pong.
        nearest = min(sample.faces, key=lambda f: abs(f.cx - cur_cx))
        chosen = nearest

        if largest is not nearest and largest.area >= nearest.area * 1.55:
            challenger_streak += 1
            if challenger_streak >= switch_hold_frames:
                chosen = largest
                challenger_streak = 0
        else:
            challenger_streak = 0
        prev_face_count = len(sample.faces)

        target_scale = _solo_zoom_for_face(chosen)
        cur_scale = round(cur_scale + 0.25 * (target_scale - cur_scale), 3)
        cy_offset = (chosen.h * 0.25) if cur_scale > 1.05 else 0.0
        target_cx = clamp(chosen.cx, 0.16, 0.84)
        target_cy = clamp(chosen.cy + cy_offset, 0.25, 0.75)

        if abs(target_cx - cur_cx) < deadzone and abs(target_cy - cur_cy) < deadzone:
            continue

        cur_cx = cur_cx + alpha * (target_cx - cur_cx)
        cur_cy = cur_cy + alpha * (target_cy - cur_cy)

        last = keyframes[-1]
        if abs(cur_cx - last["cx"]) >= min_delta_emit or abs(cur_cy - last["cy"]) >= min_delta_emit:
            keyframes.append({
                "t": round(sample.t, 3),
                "cx": round(cur_cx, 4),
                "cy": round(cur_cy, 4),
                "scale": cur_scale,
            })

    return keyframes


def _find_simultaneous_pair(sample: FrameSample) -> tuple[FaceBox, FaceBox] | None:
    left = [f for f in sample.faces if f.cx < 0.46]
    right = [f for f in sample.faces if f.cx > 0.54]
    if not left or not right:
        return None
    best_left = max(left, key=lambda f: f.area)
    best_right = max(right, key=lambda f: f.area)
    if (best_right.cx - best_left.cx) >= 0.24:
        return best_left, best_right
    return None


def detect_podcast_split(
    samples: list[FrameSample],
    *,
    require_simultaneous: bool = True,
) -> list[dict] | None:
    """Detect two consistent side-by-side speakers (left + right) for 50:50 split-screen."""
    if not samples:
        return None

    left_faces: list[FaceBox] = []
    right_faces: list[FaceBox] = []
    sim_left: list[FaceBox] = []
    sim_right: list[FaceBox] = []

    for sample in samples:
        left = [f for f in sample.faces if f.cx < 0.46]
        right = [f for f in sample.faces if f.cx > 0.54]
        if left:
            left_faces.append(max(left, key=lambda f: f.area))
        if right:
            right_faces.append(max(right, key=lambda f: f.area))
        pair = _find_simultaneous_pair(sample)
        if pair:
            sim_left.append(pair[0])
            sim_right.append(pair[1])

    min_hits = max(2, int(len(samples) * 0.2))
    min_sim_hits = max(2, int(len(samples) * 0.15))
    if require_simultaneous:
        if len(sim_left) < min_sim_hits:
            return None
        chosen_left, chosen_right = sim_left, sim_right
    else:
        if len(left_faces) < min_hits or len(right_faces) < min_hits:
            return None
        chosen_left, chosen_right = left_faces, right_faces

    left_cx = clamp(_median([f.cx for f in chosen_left], 0.26), 0.14, 0.44)
    right_cx = clamp(_median([f.cx for f in chosen_right], 0.74), 0.56, 0.86)
    left_fh = _median([f.h for f in chosen_left], 0.16)
    right_fh = _median([f.h for f in chosen_right], 0.16)
    left_fw = _median([f.w for f in chosen_left], 0.10)
    right_fw = _median([f.w for f in chosen_right], 0.10)

    # Shift framing center slightly below face center for natural head-and-shoulders composition.
    left_cy = clamp(_median([f.cy for f in chosen_left], 0.42) + left_fh * 0.35, 0.25, 0.75)
    right_cy = clamp(_median([f.cy for f in chosen_right], 0.42) + right_fh * 0.35, 0.25, 0.75)

    # Size each panel crop adaptively from actual face width so distant wide-shot speakers zoom in cleanly.
    split_mid = clamp((left_cx + right_cx) / 2.0, 0.35, 0.65)
    left_wr = min(clamp(left_fw / 0.22, 0.24, 0.48), max(0.24, split_mid - 0.01))
    right_wr = min(clamp(right_fw / 0.22, 0.24, 0.48), max(0.24, (1.0 - split_mid) - 0.01))

    return [
        {"slot": "top", "cx": round(left_cx, 4), "cy": round(left_cy, 4), "width_ratio": round(left_wr, 3)},
        {"slot": "bottom", "cx": round(right_cx, 4), "cy": round(right_cy, 4), "width_ratio": round(right_wr, 3)},
    ]


def detect_split_windows(samples: list[FrameSample]) -> list[dict[str, float]] | None:
    """Return clip-relative [start, end] intervals where 2 speakers are simultaneously framed.

    Returns None when the entire clip is consistently a 2-person wide shot (static split),
    a non-empty list when the clip switches between 2-person wide shots and 1-person close-ups,
    or [] when no stable split window survives de-flickering.
    """
    if not samples:
        return []

    raw_flags = [_find_simultaneous_pair(s) is not None for s in samples]
    # Group contiguous frames between scene cuts into shots so smoothing respects hard cuts.
    shot_bounds: list[tuple[int, int]] = []
    shot_start = 0
    for idx in range(1, len(samples)):
        if samples[idx].scene_cut:
            shot_bounds.append((shot_start, idx))
            shot_start = idx
    shot_bounds.append((shot_start, len(samples)))

    smoothed = list(raw_flags)
    for lo, hi in shot_bounds:
        length = hi - lo
        ratio = sum(raw_flags[lo:hi]) / length
        # Unify continuous camera shots where one speaker briefly turns away or laughs behind a hand.
        if length <= 6 or ratio >= 0.55 or ratio <= 0.30:
            label = ratio >= 0.50
            for idx in range(lo, hi):
                smoothed[idx] = label
            continue
        for idx in range(lo, hi):
            w_lo = max(lo, idx - 3)
            w_hi = min(hi, idx + 4)
            window = raw_flags[w_lo:w_hi]
            smoothed[idx] = sum(window) * 2 >= len(window)

    step_dt = (
        (samples[-1].t - samples[0].t) / max(1, len(samples) - 1)
        if len(samples) > 1
        else 0.35
    )
    step_dt = max(0.1, min(1.0, step_dt))
    total_dur = max(step_dt, (samples[-1].t - samples[0].t) + step_dt)

    cut_times = [s.t for s in samples if s.scene_cut]

    def has_cut_between(t_start: float, t_end: float) -> bool:
        return any(t_start < ct < t_end for ct in cut_times)

    runs: list[list[float]] = []
    idx = 0
    while idx < len(samples):
        if not smoothed[idx]:
            idx += 1
            continue
        start_t = 0.0 if idx == 0 else max(0.0, samples[idx].t)
        end_idx = idx
        while end_idx + 1 < len(samples) and smoothed[end_idx + 1]:
            end_idx += 1
        end_t = samples[end_idx + 1].t if end_idx + 1 < len(samples) else samples[end_idx].t + step_dt
        if runs:
            gap = start_t - runs[-1][1]
            # Merge short detection dropouts inside the same shot (up to 2.2s) without bridging real camera cuts.
            if gap < 1.0 or (gap < 2.2 and not has_cut_between(runs[-1][1], start_t)):
                runs[-1][1] = max(runs[-1][1], end_t)
                idx = end_idx + 1
                continue
        runs.append([start_t, end_t])
        idx = end_idx + 1

    min_window_sec = 2.0 if total_dur >= 8.0 else (1.0 if total_dur >= 3.0 else 0.3)
    filtered = [[round(s, 3), round(e, 3)] for s, e in runs if (e - s) >= min_window_sec]
    if not filtered:
        return []
    split_total = sum(e - s for s, e in filtered)
    if len(filtered) == 1 and split_total >= total_dur * 0.88:
        return None
    return [{"start": s, "end": e} for s, e in filtered]


def detect_gaming_webcam(samples: list[FrameSample]) -> list[dict] | None:
    """Detect a consistent small corner facecam for gaming/reaction layout."""
    if not samples:
        return None
    corner_faces: list[FaceBox] = []
    for sample in samples:
        for face in sample.faces:
            in_x_corner = face.cx <= 0.30 or face.cx >= 0.70
            in_y_corner = face.cy <= 0.38 or face.cy >= 0.62
            is_small_cam = face.w <= 0.26
            if in_x_corner and in_y_corner and is_small_cam:
                corner_faces.append(face)
                break

    min_hits = max(2, int(len(samples) * 0.2))
    if len(corner_faces) < min_hits:
        return None

    cam_cx = clamp(sum(f.cx for f in corner_faces) / len(corner_faces), 0.14, 0.86)
    cam_cy = clamp(sum(f.cy for f in corner_faces) / len(corner_faces), 0.16, 0.84)
    return [
        {"slot": "webcam", "cx": round(cam_cx, 4), "cy": round(cam_cy, 4), "width_ratio": 0.30},
        {"slot": "content", "cx": 0.5, "cy": 0.5, "width_ratio": 0.72},
    ]


def _build_split_regions_from_faces(
    left_faces: list[FaceBox],
    right_faces: list[FaceBox],
) -> list[dict]:
    left_cx = clamp(_median([f.cx for f in left_faces], 0.26), 0.14, 0.48)
    right_cx = clamp(_median([f.cx for f in right_faces], 0.74), 0.52, 0.86)
    if right_cx - left_cx < 0.14:
        left_cx = clamp(left_cx - 0.06, 0.14, 0.44)
        right_cx = clamp(right_cx + 0.06, 0.56, 0.86)
    left_fh = _median([f.h for f in left_faces], 0.16)
    right_fh = _median([f.h for f in right_faces], 0.16)
    left_fw = _median([f.w for f in left_faces], 0.10)
    right_fw = _median([f.w for f in right_faces], 0.10)

    # Shift framing center slightly below face center for natural head-and-shoulders composition.
    left_cy = clamp(_median([f.cy for f in left_faces], 0.42) + left_fh * 0.35, 0.25, 0.75)
    right_cy = clamp(_median([f.cy for f in right_faces], 0.42) + right_fh * 0.35, 0.25, 0.75)

    # Size each panel crop adaptively from actual face width so distant wide-shot speakers zoom in cleanly.
    split_mid = clamp((left_cx + right_cx) / 2.0, 0.35, 0.65)
    left_wr = min(clamp(left_fw / 0.22, 0.24, 0.48), max(0.24, split_mid - 0.01))
    right_wr = min(clamp(right_fw / 0.22, 0.24, 0.48), max(0.24, (1.0 - split_mid) - 0.01))

    return [
        {"slot": "top", "cx": round(left_cx, 4), "cy": round(left_cy, 4), "width_ratio": round(left_wr, 3)},
        {"slot": "bottom", "cx": round(right_cx, 4), "cy": round(right_cy, 4), "width_ratio": round(right_wr, 3)},
    ]


def cluster_speaker_slots(
    samples: list[FrameSample],
    *,
    merge_radius: float = 0.14,
    max_speakers: int = 4,
) -> list[dict[str, float]]:
    """Cluster persistent speaker horizontal positions (2-4 people) sorted left-to-right."""
    clusters: list[list[FaceBox]] = []
    for sample in samples:
        for face in sample.faces:
            best_idx = None
            best_dist = merge_radius
            for idx, members in enumerate(clusters):
                centroid = sum(m.cx for m in members) / len(members)
                dist = abs(face.cx - centroid)
                if dist < best_dist:
                    best_dist = dist
                    best_idx = idx
            if best_idx is None:
                clusters.append([face])
            else:
                clusters[best_idx].append(face)

    min_hits = max(2, int(len(samples) * 0.12))
    persistent = [c for c in clusters if len(c) >= min_hits]
    persistent.sort(key=len, reverse=True)
    persistent = persistent[:max_speakers]
    persistent.sort(key=lambda c: _median([f.cx for f in c], 0.5))

    slots: list[dict[str, float]] = []
    for members in persistent:
        med_h = _median([f.h for f in members], 0.16)
        med_w = _median([f.w for f in members], 0.10)
        med_cx = clamp(_median([f.cx for f in members], 0.5), 0.14, 0.86)
        med_cy = clamp(_median([f.cy for f in members], 0.42), 0.22, 0.78)
        slots.append({
            "cx": med_cx,
            "cy": med_cy,
            "w": med_w,
            "h": med_h,
            "hits": float(len(members)),
        })
    return slots


def _speaker_keyframe(t: float, face: FaceBox) -> dict[str, float]:
    scale = _solo_zoom_for_face(face)
    cy_offset = (face.h * 0.25) if scale > 1.05 else 0.0
    return {
        "t": round(t, 3),
        "cx": round(clamp(face.cx, 0.16, 0.84), 4),
        "cy": round(clamp(face.cy + cy_offset, 0.25, 0.75), 4),
        "scale": scale,
    }


def detect_active_speaker_switch(
    samples: list[FrameSample],
    *,
    hold_sec: float = 1.6,
    crosstalk_sec: float = 0.9,
    active_threshold: float = 0.06,
    margin_ratio: float = 1.35,
    confirm_sec: float = 0.30,
) -> dict | None:
    """Detect active speaker cuts (2-4 speakers) with minimum hold time & crosstalk split-screen fallback."""
    if len(samples) < 2:
        return None

    slots = cluster_speaker_slots(samples)
    if len(slots) < 2:
        return None

    num_slots = len(slots)
    slot_faces_per_frame: list[dict[int, FaceBox]] = []
    slot_all_faces: list[list[FaceBox]] = [[] for _ in range(num_slots)]

    # 1-to-1 greedy assignment of visible faces to speaker slots on each sampled frame.
    for sample in samples:
        pairs: list[tuple[float, int, FaceBox]] = []
        for face in sample.faces:
            for slot_idx, slot in enumerate(slots):
                dist = abs(face.cx - slot["cx"])
                if dist <= 0.16:
                    pairs.append((dist, slot_idx, face))
        pairs.sort(key=lambda item: item[0])
        assigned: dict[int, FaceBox] = {}
        used_faces: set[int] = set()
        for _, slot_idx, face in pairs:
            fid = id(face)
            if slot_idx in assigned or fid in used_faces:
                continue
            assigned[slot_idx] = face
            used_faces.add(fid)
            slot_all_faces[slot_idx].append(face)
        slot_faces_per_frame.append(assigned)

    # Group contiguous frames between scene cuts so rolling lip-energy smoothing never crosses hard cuts.
    shot_ids: list[int] = []
    cur_shot = 0
    for idx, sample in enumerate(samples):
        if idx > 0 and sample.scene_cut:
            cur_shot += 1
        shot_ids.append(cur_shot)

    # Smooth lip activity over a +/- 0.35s window inside the same shot.
    smoothed_scores: list[dict[int, float]] = []
    for idx, sample in enumerate(samples):
        cur_s = shot_ids[idx]
        scores: dict[int, float] = {}
        for slot_idx in slot_faces_per_frame[idx]:
            vals: list[float] = []
            for j in range(max(0, idx - 3), min(len(samples), idx + 4)):
                if shot_ids[j] != cur_s or abs(samples[j].t - sample.t) > 0.40:
                    continue
                if slot_idx in slot_faces_per_frame[j]:
                    vals.append(slot_faces_per_frame[j][slot_idx].lip_activity)
            scores[slot_idx] = sum(vals) / len(vals) if vals else 0.0
        smoothed_scores.append(scores)

    # Pick the initial active speaker (first clear speaker in opening 3s, else highest total lip energy, else slot 0).
    total_energy = [0.0] * num_slots
    for scores in smoothed_scores:
        for slot_idx, val in scores.items():
            total_energy[slot_idx] += val
    initial_slot = max(range(num_slots), key=lambda k: (total_energy[k], slots[k]["hits"]))
    for idx, sample in enumerate(samples):
        if sample.t > 3.0:
            break
        scores = smoothed_scores[idx]
        if not sample.audio_active or not scores:
            continue
        ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
        if len(ranked) == 1:
            initial_slot = ranked[0][0]
            break
        if ranked[0][1] >= active_threshold and ranked[0][1] >= ranked[1][1] * margin_ratio:
            initial_slot = ranked[0][0]
            break

    # Walk frames: emit crisp hard-cut keyframes with minimum hold time + flag crosstalk frames.
    step_dt = (
        (samples[-1].t - samples[0].t) / max(1, len(samples) - 1)
        if len(samples) > 1
        else 0.2
    )
    step_dt = clamp(step_dt, 0.08, 0.8)

    def _slot_fallback_face(slot_idx: int) -> FaceBox:
        s = slots[slot_idx]
        return FaceBox(cx=s["cx"], cy=s["cy"], w=s["w"], h=s["h"])

    active_slot = initial_slot
    last_cut_t = samples[0].t
    challenger_slot: int | None = None
    challenger_since: float = samples[0].t

    first_face = slot_faces_per_frame[0].get(active_slot) or _slot_fallback_face(active_slot)
    keyframes: list[dict[str, float]] = [_speaker_keyframe(samples[0].t, first_face)]

    crosstalk_flags: list[bool] = [False] * len(samples)
    crosstalk_pair_votes: dict[tuple[int, int], int] = {}

    for idx, sample in enumerate(samples):
        assigned = slot_faces_per_frame[idx]
        scores = smoothed_scores[idx]
        if not assigned:
            continue

        ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
        # Crosstalk check: >=2 visible speakers both actively talking while audio is active.
        if (
            sample.audio_active
            and len(ranked) >= 2
            and ranked[0][1] >= active_threshold
            and ranked[1][1] >= max(active_threshold, ranked[0][1] * 0.65)
        ):
            crosstalk_flags[idx] = True
            pair = tuple(sorted((ranked[0][0], ranked[1][0])))
            crosstalk_pair_votes[pair] = crosstalk_pair_votes.get(pair, 0) + 1

        # Determine solo candidate speaker for this frame.
        candidate = active_slot
        if len(assigned) == 1:
            candidate = next(iter(assigned))
        elif sample.audio_active and ranked:
            top_slot, top_score = ranked[0]
            second_score = ranked[1][1] if len(ranked) > 1 else 0.0
            if top_score >= active_threshold and top_score >= second_score * margin_ratio:
                candidate = top_slot
            elif active_slot not in assigned:
                candidate = max(assigned, key=lambda k: assigned[k].area)
        elif active_slot not in assigned:
            candidate = max(assigned, key=lambda k: assigned[k].area)

        if candidate == active_slot:
            challenger_slot = None
            # Only update current speaker framing if they shifted substantially (> 0.09) without causing drift.
            cur_face = assigned.get(active_slot)
            if cur_face is not None and abs(clamp(cur_face.cx, 0.16, 0.84) - keyframes[-1]["cx"]) >= 0.09:
                if sample.t - keyframes[-1]["t"] >= 0.8:
                    keyframes.append(_speaker_keyframe(sample.t, cur_face))
            continue

        # Immediate cut on hard camera scene cut or when previous speaker left the frame.
        if sample.scene_cut or active_slot not in assigned:
            active_slot = candidate
            last_cut_t = sample.t
            challenger_slot = None
            target_face = assigned.get(active_slot) or _slot_fallback_face(active_slot)
            keyframes.append(_speaker_keyframe(sample.t, target_face))
            continue

        # Track challenger consistency so 1-frame laughs/blinks don't trigger camera cuts.
        if challenger_slot != candidate:
            challenger_slot = candidate
            challenger_since = sample.t

        held_enough = (sample.t - last_cut_t) >= hold_sec
        confirmed_enough = (sample.t - challenger_since) >= max(0.0, confirm_sec - 1e-4)
        if held_enough and confirmed_enough:
            active_slot = candidate
            last_cut_t = sample.t
            challenger_slot = None
            target_face = assigned.get(active_slot) or _slot_fallback_face(active_slot)
            keyframes.append(_speaker_keyframe(sample.t, target_face))

    # Extract debounced crosstalk split-screen windows.
    crosstalk_runs: list[list[float]] = []
    idx = 0
    while idx < len(samples):
        if not crosstalk_flags[idx]:
            idx += 1
            continue
        start_t = samples[idx].t
        end_idx = idx
        while end_idx + 1 < len(samples) and crosstalk_flags[end_idx + 1]:
            end_idx += 1
        end_t = samples[end_idx + 1].t if end_idx + 1 < len(samples) else samples[end_idx].t + step_dt
        if crosstalk_runs and (start_t - crosstalk_runs[-1][1]) < 0.55:
            crosstalk_runs[-1][1] = max(crosstalk_runs[-1][1], end_t)
        else:
            crosstalk_runs.append([start_t, end_t])
        idx = end_idx + 1

    crosstalk_windows = [
        {"start": round(s, 3), "end": round(e, 3)}
        for s, e in crosstalk_runs
        if (e - s) >= crosstalk_sec
    ]

    # Pick the best 2 speakers for crosstalk split-screen regions (leftmost on top, rightmost on bottom).
    if crosstalk_pair_votes:
        best_pair = max(crosstalk_pair_votes.items(), key=lambda kv: kv[1])[0]
        left_idx, right_idx = best_pair[0], best_pair[1]
    else:
        top_two = sorted(
            sorted(range(num_slots), key=lambda k: (total_energy[k], slots[k]["hits"]), reverse=True)[:2]
        )
        left_idx, right_idx = top_two[0], top_two[1]

    left_list = slot_all_faces[left_idx] or [_slot_fallback_face(left_idx)]
    right_list = slot_all_faces[right_idx] or [_slot_fallback_face(right_idx)]
    split_regions = _build_split_regions_from_faces(left_list, right_list)

    return {
        "mode": "podcast_auto_switch",
        "crop_keyframes": keyframes,
        "split_regions": split_regions,
        "split_windows": crosstalk_windows,
    }


def _build_split_layout(samples: list[FrameSample], split_regions: list[dict]) -> dict | None:
    windows = detect_split_windows(samples)
    if windows == []:
        return None
    if windows is None:
        return {
            "mode": "podcast_split",
            "crop_keyframes": [],
            "split_regions": split_regions,
            "split_windows": None,
        }
    # Build solo fallback keyframes ONLY from non-split single-speaker shots so the solo camera
    # never drifts toward the 0.17 / 0.84 edges of wide 2-shot frames.
    solo_samples = [
        sample for sample in samples
        if not any(w["start"] <= sample.t <= w["end"] for w in windows)
    ]
    return {
        "mode": "podcast_split",
        "crop_keyframes": smooth_face_track(solo_samples or samples),
        "split_regions": split_regions,
        "split_windows": windows,
    }


def resolve_layout_from_samples(
    samples: list[FrameSample],
    preferred_mode: LayoutMode = "solo_face_track",
) -> dict:
    """Select concrete ClipLayout coordinates from sampled face detections with safe fallbacks."""
    if preferred_mode == "blur_fill" or not samples:
        return {"mode": "blur_fill", "crop_keyframes": [], "split_regions": None}

    face_ratio = sum(1 for s in samples if s.faces) / len(samples)

    if preferred_mode == "podcast_auto_switch":
        switched = detect_active_speaker_switch(samples)
        if switched:
            return switched
        if face_ratio >= 0.25:
            return {
                "mode": "solo_face_track",
                "crop_keyframes": smooth_face_track(samples),
                "split_regions": None,
            }
        return {"mode": "blur_fill", "crop_keyframes": [], "split_regions": None}

    if preferred_mode == "podcast_split":
        split = detect_podcast_split(samples, require_simultaneous=True)
        if split:
            layout = _build_split_layout(samples, split)
            if layout:
                return layout
        if face_ratio >= 0.25:
            return {
                "mode": "solo_face_track",
                "crop_keyframes": smooth_face_track(samples),
                "split_regions": None,
            }
        return {"mode": "blur_fill", "crop_keyframes": [], "split_regions": None}

    if preferred_mode == "gaming_webcam":
        webcam = detect_gaming_webcam(samples)
        if webcam:
            return {"mode": "gaming_webcam", "crop_keyframes": [], "split_regions": webcam}
        return {"mode": "blur_fill", "crop_keyframes": [], "split_regions": None}

    # For 3-4 person podcast tables where 2-panel split would crop someone out, auto-promote
    # to podcast_auto_switch whenever active lip-movement data is available.
    has_lip_signal = any(face.lip_activity > 0.0 for s in samples for face in s.faces)
    if has_lip_signal and len(cluster_speaker_slots(samples)) >= 3:
        switched = detect_active_speaker_switch(samples)
        if switched:
            return switched

    # Even if Gemini guessed solo_face_track, auto-promote wide 2-person shots to shot-aware podcast_split
    # so wide 2-shots split cleanly while 1-person close-ups stay full-screen solo_face_track!
    simultaneous_split = detect_podcast_split(samples, require_simultaneous=True)
    if simultaneous_split:
        layout = _build_split_layout(samples, simultaneous_split)
        if layout:
            return layout

    if face_ratio < 0.25:
        return {"mode": "blur_fill", "crop_keyframes": [], "split_regions": None}

    return {
        "mode": "solo_face_track",
        "crop_keyframes": smooth_face_track(samples),
        "split_regions": None,
    }


def classify_color_theme(avg_b: float, avg_g: float, avg_r: float, avg_luma: float) -> VideoColorTheme:
    """Classify sampled video BGR/luminance averages into a harmonious subtitle color theme."""
    if avg_luma >= 155.0:
        return "bright_daylight"
    if (avg_r - avg_b) >= 14.0:
        return "warm_studio"
    if (avg_b - avg_r) >= 14.0:
        return "cool_studio"
    return "neutral_dark"


def _extract_normalized_patch(gray, x0: float, y0: float, x1: float, y1: float, size: tuple[int, int] = (24, 16)):
    import cv2
    import numpy as np

    h, w = gray.shape[:2]
    ix0 = max(0, min(w - 1, int(round(x0))))
    iy0 = max(0, min(h - 1, int(round(y0))))
    ix1 = max(ix0 + 1, min(w, int(round(x1))))
    iy1 = max(iy0 + 1, min(h, int(round(y1))))
    if (ix1 - ix0) < 3 or (iy1 - iy0) < 3:
        return None
    crop = gray[iy0:iy1, ix0:ix1]
    resized = cv2.resize(crop, size, interpolation=cv2.INTER_AREA).astype(np.float32)
    mean = float(resized.mean())
    std = float(resized.std())
    return (resized - mean) / max(std, 12.0)


def _extract_face_patches(
    gray,
    x: float,
    y: float,
    fw: float,
    fh: float,
    mouth_corners: tuple[float, float, float, float] | None = None,
):
    if mouth_corners is not None:
        rmx, rmy, lmx, lmy = mouth_corners
        mcx = (rmx + lmx) / 2.0
        mcy = (rmy + lmy) / 2.0
        mspan = ((lmx - rmx) ** 2 + (lmy - rmy) ** 2) ** 0.5
        mw = max(mspan * 1.6, fw * 0.42)
        mh = max(mspan * 0.95, fh * 0.24)
        mouth = _extract_normalized_patch(gray, mcx - mw / 2.0, mcy - mh / 2.0, mcx + mw / 2.0, mcy + mh / 2.0)
    else:
        mouth = _extract_normalized_patch(gray, x + fw * 0.28, y + fh * 0.62, x + fw * 0.72, y + fh * 0.88)
    upper = _extract_normalized_patch(gray, x + fw * 0.22, y + fh * 0.16, x + fw * 0.78, y + fh * 0.48)
    return mouth, upper


def _is_audio_active_at(rel_t: float, audible_intervals: list[dict[str, float]] | None) -> bool:
    if not audible_intervals:
        return True
    return any((iv["start"] - 0.15) <= rel_t <= (iv["end"] + 0.15) for iv in audible_intervals)


def _sample_video_faces(
    video_path: Path,
    *,
    sample_fps: float = 3.0,
    start_offset: float = 0.0,
    end_offset: float | None = None,
    audible_intervals: list[dict[str, float]] | None = None,
) -> tuple[list[FrameSample], VideoColorTheme]:
    import cv2
    import numpy as np

    if hasattr(cv2, "utils") and hasattr(cv2.utils, "logging"):
        cv2.utils.logging.setLogLevel(cv2.utils.logging.LOG_LEVEL_ERROR)

    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        return [], "neutral_dark"

    use_yunet = _YUNET_MODEL.is_file() and hasattr(cv2, "FaceDetectorYN")
    yunet = None
    haar = None
    if not use_yunet:
        cascade_path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        if not cascade_path.is_file():
            cap.release()
            return [], "neutral_dark"
        haar = cv2.CascadeClassifier(str(cascade_path))
        if haar.empty():
            cap.release()
            return [], "neutral_dark"

    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    if fps <= 0 or fps > 240:
        fps = 30.0
    step = max(1, int(round(fps / max(0.5, sample_fps))))

    samples: list[FrameSample] = []
    sum_b = sum_g = sum_r = sum_luma = 0.0
    color_frames = 0
    prev_hist = None
    prev_face_patches: list[tuple[float, float, float, object, object]] = []
    frame_index = 0

    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                break
            frame_t = frame_index / fps
            if end_offset is not None and frame_t > end_offset + 1e-4:
                break
            if frame_t < start_offset - 1e-4 or frame_index % step != 0:
                frame_index += 1
                continue

            h, w = frame.shape[:2]
            if w <= 0 or h <= 0:
                frame_index += 1
                continue

            scale = min(1.0, 360.0 / w)
            small = cv2.resize(frame, (max(1, int(w * scale)), max(1, int(h * scale)))) if scale < 1.0 else frame
            sh, sw = small.shape[:2]
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            mean_bgr = small.mean(axis=(0, 1))
            sum_b += float(mean_bgr[0])
            sum_g += float(mean_bgr[1])
            sum_r += float(mean_bgr[2])
            sum_luma += float(gray.mean())
            color_frames += 1

            hist = cv2.calcHist([gray], [0], None, [32], [0, 256])
            cv2.normalize(hist, hist)
            scene_cut = False
            if prev_hist is not None:
                corr = float(cv2.compareHist(prev_hist, hist, cv2.HISTCMP_CORREL))
                scene_cut = corr < 0.65
            prev_hist = hist
            if scene_cut:
                prev_face_patches = []

            raw_detections: list[tuple[float, float, float, float, tuple[float, float, float, float] | None]] = []
            if use_yunet:
                if yunet is None:
                    yunet = cv2.FaceDetectorYN.create(
                        str(_YUNET_MODEL), "", (sw, sh), score_threshold=0.6, nms_threshold=0.3,
                    )
                else:
                    yunet.setInputSize((sw, sh))
                _, detections = yunet.detect(small)
                if detections is not None:
                    for det in detections:
                        x, y, fw, fh = float(det[0]), float(det[1]), float(det[2]), float(det[3])
                        if fw > 0 and fh > 0:
                            corners = None
                            if len(det) >= 14:
                                rmx, rmy, lmx, lmy = float(det[10]), float(det[11]), float(det[12]), float(det[13])
                                if x <= rmx <= x + fw and x <= lmx <= x + fw and y <= rmy <= y + fh and y <= lmy <= y + fh:
                                    corners = (rmx, rmy, lmx, lmy)
                            raw_detections.append((x, y, fw, fh, corners))
            elif haar is not None:
                raw_faces = haar.detectMultiScale(
                    gray,
                    scaleFactor=1.15,
                    minNeighbors=4,
                    minSize=(max(18, int(sw * 0.06)), max(18, int(sh * 0.06))),
                )
                for (x, y, fw, fh) in raw_faces:
                    raw_detections.append((float(x), float(y), float(fw), float(fh), None))

            faces: list[FaceBox] = []
            cur_face_patches: list[tuple[float, float, float, object, object]] = []
            for x, y, fw, fh, corners in raw_detections:
                cx = clamp((x + fw / 2.0) / sw, 0.0, 1.0)
                cy = clamp((y + fh / 2.0) / sh, 0.0, 1.0)
                nw = clamp(fw / sw, 0.0, 1.0)
                nh = clamp(fh / sh, 0.0, 1.0)

                mouth_p, upper_p = _extract_face_patches(gray, x, y, fw, fh, corners)
                lip_score = 0.0
                if mouth_p is not None and prev_face_patches:
                    max_dist = max(0.12, nw * 1.35)
                    best_prev = min(
                        prev_face_patches,
                        key=lambda item: ((item[0] - cx) ** 2 + (item[1] - cy) ** 2) ** 0.5,
                    )
                    dist = ((best_prev[0] - cx) ** 2 + (best_prev[1] - cy) ** 2) ** 0.5
                    if dist <= max_dist and best_prev[3] is not None:
                        mouth_diff = float(np.mean(np.abs(mouth_p - best_prev[3])))
                        upper_diff = (
                            float(np.mean(np.abs(upper_p - best_prev[4])))
                            if (upper_p is not None and best_prev[4] is not None)
                            else 0.0
                        )
                        # Subtract rigid head/nodding movement captured in the upper face.
                        lip_score = round(max(0.0, mouth_diff - 0.65 * upper_diff), 4)

                cur_face_patches.append((cx, cy, nw, mouth_p, upper_p))
                faces.append(FaceBox(cx=cx, cy=cy, w=nw, h=nh, lip_activity=lip_score))

            prev_face_patches = cur_face_patches
            rel_t = max(0.0, frame_t - start_offset)
            samples.append(
                FrameSample(
                    t=rel_t,
                    faces=faces,
                    scene_cut=scene_cut,
                    audio_active=_is_audio_active_at(rel_t, audible_intervals),
                )
            )
            frame_index += 1
    finally:
        cap.release()

    theme: VideoColorTheme = (
        classify_color_theme(
            sum_b / color_frames,
            sum_g / color_frames,
            sum_r / color_frames,
            sum_luma / color_frames,
        )
        if color_frames > 0
        else "neutral_dark"
    )
    return samples, theme


def analyze_clip_layout(
    video_path: str | Path,
    preferred_mode: LayoutMode = "solo_face_track",
    *,
    sample_fps: float | None = None,
    start_offset: float = 0.0,
    end_offset: float | None = None,
    audible_intervals: list[dict[str, float]] | None = None,
) -> dict:
    """Analyze a downloaded clip segment on CPU and return ClipLayout plus detected color_theme."""
    path = Path(video_path)
    if not path.is_file():
        return {"mode": "blur_fill", "crop_keyframes": [], "split_regions": None, "color_theme": "neutral_dark"}

    effective_fps = sample_fps if sample_fps is not None else (5.0 if preferred_mode == "podcast_auto_switch" else 3.0)
    try:
        samples, color_theme = _sample_video_faces(
            path,
            sample_fps=effective_fps,
            start_offset=start_offset,
            end_offset=end_offset,
            audible_intervals=audible_intervals,
        )
    except Exception:
        return {"mode": "blur_fill", "crop_keyframes": [], "split_regions": None, "color_theme": "neutral_dark"}

    if preferred_mode == "blur_fill":
        return {"mode": "blur_fill", "crop_keyframes": [], "split_regions": None, "color_theme": color_theme}

    layout = resolve_layout_from_samples(samples, preferred_mode=preferred_mode)
    return {**layout, "color_theme": color_theme}
