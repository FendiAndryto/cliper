import os
import shutil
import subprocess
from pathlib import Path


class MediaToolUnavailable(RuntimeError):
    pass


_ROOT_DIR = Path(__file__).resolve().parents[3]
_TOOLS_BIN_PATTERNS = {
    "ffmpeg": (
        ".tools/node_modules/@ffmpeg-installer/*/ffmpeg.exe",
        ".tools/node_modules/@ffmpeg-installer/*/ffmpeg",
    ),
    "ffprobe": (
        ".tools/node_modules/@ffprobe-installer/*/ffprobe.exe",
        ".tools/node_modules/@ffprobe-installer/*/ffprobe",
    ),
}


def find_media_executable(name: str) -> str | None:
    override = os.getenv(f"CLIPER_{name.upper()}")
    executable = shutil.which(override or name)
    if not executable and name == "ffprobe" and not override:
        ffmpeg = shutil.which(os.getenv("CLIPER_FFMPEG") or "ffmpeg")
        if ffmpeg:
            executable = shutil.which(str(Path(ffmpeg).with_name(name)))
    if not executable and not override:
        for pattern in _TOOLS_BIN_PATTERNS.get(name, ()):
            matches = sorted(_ROOT_DIR.glob(pattern))
            if matches and matches[0].is_file():
                executable = str(matches[0])
                break
    return str(Path(executable).resolve()) if executable else None


def media_executable(name: str) -> str:
    executable = find_media_executable(name)
    if not executable:
        raise MediaToolUnavailable(f"{name} tidak ditemukan. Atur CLIPER_{name.upper()} atau PATH.")
    return executable


def run_process(command: list[str], description: str, *, cwd: Path | None = None) -> str:
    result = subprocess.run(
        command, cwd=cwd, stdin=subprocess.DEVNULL, capture_output=True,
        encoding="utf-8", errors="replace", check=False,
    )
    if result.returncode:
        detail = result.stderr.strip() or result.stdout.strip()
        raise RuntimeError(f"{description} ({result.returncode}). {detail[-1500:]}")
    return result.stdout
