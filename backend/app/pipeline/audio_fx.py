from array import array
import math
from pathlib import Path
import random
import re
import sys
import wave


BUILTIN_SFX: dict[str, str] = {
    "whoosh": "Whoosh (Transisi / Hook)",
    "pop": "Pop (Aksen Halus)",
    "ding": "Ding (Poin Penting)",
    "riser": "Riser (Build-up)",
}

BUILTIN_BGM: dict[str, str] = {
    "warm_podcast_pad.wav": "Warm Podcast Ambient (Bawaan)",
    "soft_focus_pulse.wav": "Soft Focus Underscore (Bawaan)",
}

ALLOWED_BGM_EXTENSIONS = {".mp3", ".wav", ".m4a", ".ogg", ".flac"}
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._ -]+")


def _write_mono_wav(path: Path, samples: list[float], sample_rate: int = 44100) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    pcm = array("h", (max(-32767, min(32767, int(round(s * 32767.0)))) for s in samples))
    if sys.byteorder == "big":
        pcm.byteswap()
    tmp = path.with_suffix(".tmp")
    with wave.open(str(tmp), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    tmp.replace(path)


def _synth_whoosh(sr: int = 44100) -> list[float]:
    dur = 0.36
    n = int(sr * dur)
    rng = random.Random(42)
    lp = 0.0
    out: list[float] = []
    for i in range(n):
        t = i / sr
        p = t / dur
        env = math.sin(math.pi * p) ** 1.7
        # Sweep cutoff smoothly upward then downward for a clean airy swoosh
        cutoff = 0.04 + 0.24 * math.sin(math.pi * p)
        white = rng.uniform(-1.0, 1.0)
        lp = lp + cutoff * (white - lp)
        tone = 0.14 * math.sin(2.0 * math.pi * (140.0 + 360.0 * p) * t)
        out.append((lp * 0.72 + tone) * env * 0.65)
    return out


def _synth_pop(sr: int = 44100) -> list[float]:
    dur = 0.13
    n = int(sr * dur)
    phase = 0.0
    out: list[float] = []
    for i in range(n):
        t = i / sr
        p = t / dur
        freq = 560.0 * ((1.0 - p) ** 1.6) + 150.0
        phase += 2.0 * math.pi * freq / sr
        env = math.exp(-t * 26.0) * min(1.0, i / (sr * 0.004))
        out.append(math.sin(phase) * env * 0.62)
    return out


def _synth_ding(sr: int = 44100) -> list[float]:
    dur = 0.48
    n = int(sr * dur)
    out: list[float] = []
    for i in range(n):
        t = i / sr
        attack = min(1.0, i / (sr * 0.005))
        env = attack * math.exp(-t * 7.5)
        val = (
            0.65 * math.sin(2.0 * math.pi * 1046.5 * t)
            + 0.25 * math.sin(2.0 * math.pi * 1567.98 * t) * math.exp(-t * 4.0)
            + 0.10 * math.sin(2.0 * math.pi * 2093.0 * t) * math.exp(-t * 9.0)
        )
        out.append(val * env * 0.48)
    return out


def _synth_riser(sr: int = 44100) -> list[float]:
    dur = 0.58
    n = int(sr * dur)
    rng = random.Random(99)
    lp = 0.0
    phase = 0.0
    out: list[float] = []
    for i in range(n):
        t = i / sr
        p = t / dur
        env = (p ** 1.8) * (1.0 - max(0.0, (p - 0.90) / 0.10))
        freq = 180.0 + 480.0 * (p ** 2)
        phase += 2.0 * math.pi * freq / sr
        lp = lp + (0.05 + 0.22 * p) * (rng.uniform(-1.0, 1.0) - lp)
        out.append((0.45 * math.sin(phase) + 0.55 * lp) * env * 0.52)
    return out


def _synth_ambient_pad(sr: int = 44100, *, variant: str = "warm") -> list[float]:
    """Generate a seamless 16-second gentle royalty-free ambient underscore loop."""
    dur = 16.0
    n = int(sr * dur)
    chords = (
        [(130.81, 196.00, 246.94, 329.63), (110.00, 164.81, 220.00, 261.63)]
        if variant == "warm"
        else [(146.83, 220.00, 261.63, 349.23), (130.81, 196.00, 246.94, 329.63)]
    )
    out: list[float] = []
    for i in range(n):
        t = i / sr
        chord_idx = int(t // 8.0) % len(chords)
        local_t = t % 8.0
        chord_env = math.sin(math.pi * (local_t / 8.0)) ** 0.35
        pulse = 0.85 + 0.15 * math.sin(2.0 * math.pi * (0.25 if variant == "warm" else 0.5) * t)
        val = 0.0
        for idx, freq in enumerate(chords[chord_idx]):
            weight = 0.34 if idx == 0 else (0.24 if idx == 1 else 0.18)
            val += weight * math.sin(2.0 * math.pi * freq * t)
        # Smooth loop edge crossfade (first/last 0.15s)
        edge = min(1.0, t / 0.15, (dur - t) / 0.15)
        out.append(val * chord_env * pulse * edge * 0.26)
    return out


def sfx_dir(data_dir: Path) -> Path:
    return data_dir / "assets" / "sfx"


def bgm_dir(data_dir: Path) -> Path:
    return data_dir / "assets" / "bgm"


def ensure_builtin_audio_assets(data_dir: Path) -> None:
    """Ensure built-in royalty-free SFX and ambient BGM WAVs exist under data/assets/."""
    sdir = sfx_dir(data_dir)
    synths = {
        "whoosh": _synth_whoosh,
        "pop": _synth_pop,
        "ding": _synth_ding,
        "riser": _synth_riser,
    }
    for name, fn in synths.items():
        target = sdir / f"{name}.wav"
        if not target.is_file():
            _write_mono_wav(target, fn())

    bdir = bgm_dir(data_dir)
    for filename, variant in (
        ("warm_podcast_pad.wav", "warm"),
        ("soft_focus_pulse.wav", "focus"),
    ):
        target = bdir / filename
        if not target.is_file():
            _write_mono_wav(target, _synth_ambient_pad(variant=variant))


def resolve_sfx_path(data_dir: Path, name: str) -> Path | None:
    if name not in BUILTIN_SFX:
        return None
    ensure_builtin_audio_assets(data_dir)
    path = sfx_dir(data_dir) / f"{name}.wav"
    return path if path.is_file() else None


def resolve_bgm_path(data_dir: Path, track_id: str | None) -> Path | None:
    if not track_id or not track_id.strip():
        return None
    clean = Path(track_id).name
    if clean != track_id or Path(clean).suffix.lower() not in ALLOWED_BGM_EXTENSIONS:
        return None
    ensure_builtin_audio_assets(data_dir)
    path = (bgm_dir(data_dir) / clean).resolve()
    root = bgm_dir(data_dir).resolve()
    if path.is_relative_to(root) and path.is_file():
        return path
    return None


def sanitize_bgm_filename(filename: str) -> str:
    raw = Path(filename).name
    ext = Path(raw).suffix.lower()
    if ext not in ALLOWED_BGM_EXTENSIONS:
        raise ValueError("Format BGM harus .mp3, .wav, .m4a, .ogg, atau .flac.")
    stem = _SAFE_NAME.sub("", Path(raw).stem).strip(" ._-")
    stem = re.sub(r"\s+", "_", stem)[:60] or "custom_bgm"
    return f"{stem}{ext}"


def list_audio_library(data_dir: Path) -> dict:
    ensure_builtin_audio_assets(data_dir)
    bgm_items = []
    for path in sorted(bgm_dir(data_dir).iterdir()):
        if not path.is_file() or path.suffix.lower() not in ALLOWED_BGM_EXTENSIONS:
            continue
        is_builtin = path.name in BUILTIN_BGM
        label = BUILTIN_BGM.get(path.name, path.stem.replace("_", " ").strip())
        bgm_items.append({
            "id": path.name,
            "label": label,
            "builtin": is_builtin,
            "url": f"/api/audio/bgm/{path.name}",
        })
    sfx_items = [{"id": name, "label": label} for name, label in BUILTIN_SFX.items()]
    return {"sfx": sfx_items, "bgm": bgm_items}
