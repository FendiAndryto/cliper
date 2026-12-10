from collections.abc import Callable
import ctypes
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading

from ..models import ClipEditPlan
from .process import MediaToolUnavailable


class RemotionRenderError(RuntimeError):
    pass


_PROGRESS_RE = re.compile(r"^CLIPER_PROGRESS\s+(\d+)\s+(\S+)")


def compute_remotion_timeout(timeline_duration: float, base_timeout_sec: int = 900) -> int:
    """Scale subprocess timeout proportionally with clip length so 2–3 minute clips never die mid-render."""
    dur = max(0.0, float(timeline_duration))
    return max(int(base_timeout_sec), int(round(dur * 20.0)) + 300)


def _kill_process_tree(proc: subprocess.Popen) -> None:
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=10,
                check=False,
            )
            return
        except Exception:
            pass
    try:
        proc.kill()
    except OSError:
        pass


_ROOT_DIR = Path(__file__).resolve().parents[3]
REMOTION_DIR = _ROOT_DIR / "renderer-remotion"

_WINDOWS_BROWSER_CANDIDATES = (
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
    Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
)

_MAC_BROWSER_CANDIDATES = (
    Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
    Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
)

_LINUX_BROWSER_NAMES = (
    "chromium",
    "chromium-browser",
    "google-chrome",
    "google-chrome-stable",
    "microsoft-edge",
)


def _query_memory_gb() -> tuple[float, float]:
    """Return (total_ram_gb, available_ram_gb) without external dependencies."""
    if sys.platform == "win32":
        try:
            class _MemoryStatusEx(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = _MemoryStatusEx()
            stat.dwLength = ctypes.sizeof(_MemoryStatusEx)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):  # type: ignore[attr-defined]
                gb = 1024 ** 3
                return round(stat.ullTotalPhys / gb, 2), round(stat.ullAvailPhys / gb, 2)
        except Exception:
            pass

    meminfo = Path("/proc/meminfo")
    if meminfo.is_file():
        try:
            values: dict[str, int] = {}
            for line in meminfo.read_text(encoding="utf-8").splitlines():
                if ":" not in line:
                    continue
                key, rest = line.split(":", 1)
                parts = rest.strip().split()
                if parts and parts[0].isdigit():
                    values[key] = int(parts[0])
            total_kb = values.get("MemTotal")
            avail_kb = values.get("MemAvailable", values.get("MemFree"))
            if total_kb and avail_kb is not None:
                kb_per_gb = 1024 ** 2
                return round(total_kb / kb_per_gb, 2), round(avail_kb / kb_per_gb, 2)
        except OSError:
            pass

    if sys.platform == "darwin":
        try:
            total_bytes = int(subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, timeout=2).strip())
            total_gb = round(total_bytes / (1024 ** 3), 2)
            return total_gb, round(total_gb * 0.5, 2)
        except Exception:
            pass

    return 8.0, 4.0


def compute_adaptive_concurrency(
    cpu_count: int,
    total_ram_gb: float,
    avail_ram_gb: float,
    *,
    env_override: str | None = None,
) -> tuple[int, int]:
    """Compute (concurrency, offthread_cache_mb) matched to CPU cores and RAM headroom."""
    safe_cpus = max(1, int(cpu_count))
    if env_override:
        try:
            forced = max(1, min(16, int(env_override)))
            cache_mb = 1024 if total_ram_gb >= 20 else (512 if total_ram_gb >= 10 else 256)
            return forced, cache_mb
        except ValueError:
            pass

    if total_ram_gb < 10.0:
        target = 1 if avail_ram_gb < 2.2 else min(2, safe_cpus)
        cache_mb = 256
    elif total_ram_gb < 20.0:
        target = min(4, max(2, safe_cpus // 2))
        cache_mb = 512
    else:
        target = min(8, max(2, int(safe_cpus * 0.75)))
        cache_mb = 1024

    ram_cap = max(1, int(avail_ram_gb / 0.7))
    concurrency = max(1, min(target, ram_cap, safe_cpus, 8))
    return concurrency, cache_mb


def detect_host_resources() -> dict:
    cpu_count = max(1, os.cpu_count() or 2)
    total_ram_gb, avail_ram_gb = _query_memory_gb()
    concurrency, cache_mb = compute_adaptive_concurrency(
        cpu_count,
        total_ram_gb,
        avail_ram_gb,
        env_override=os.environ.get("CLIPER_REMOTION_CONCURRENCY"),
    )
    return {
        "platform": platform.system().lower(),
        "cpu_count": cpu_count,
        "total_ram_gb": total_ram_gb,
        "avail_ram_gb": avail_ram_gb,
        "recommended_concurrency": concurrency,
        "offthread_cache_mb": cache_mb,
    }


def find_node_executable() -> str | None:
    override = os.environ.get("CLIPER_NODE")
    return shutil.which(override or "node")


def find_remotion_browser() -> str | None:
    override = os.environ.get("CLIPER_REMOTION_BROWSER")
    if override:
        path = Path(override)
        if path.is_file():
            return str(path.resolve())
        resolved = shutil.which(override)
        if resolved:
            return resolved

    if sys.platform == "win32":
        for candidate in _WINDOWS_BROWSER_CANDIDATES:
            if candidate.is_file():
                return str(candidate)
    elif sys.platform == "darwin":
        for candidate in _MAC_BROWSER_CANDIDATES:
            if candidate.is_file():
                return str(candidate)
    else:
        for name in _LINUX_BROWSER_NAMES:
            resolved = shutil.which(name)
            if resolved:
                return resolved
    return None


def get_remotion_status(renderer_dir: Path | None = None) -> dict:
    """Inspect whether Remotion Studio renderer is ready without spawning Node or Chromium."""
    root = renderer_dir or REMOTION_DIR
    node_path = find_node_executable()
    render_script = root / "render.mjs"
    remotion_pkg = root / "node_modules" / "@remotion" / "renderer"
    package_ready = render_script.is_file() and remotion_pkg.is_dir()
    browser_path = find_remotion_browser()
    return {
        "node_available": node_path is not None,
        "package_ready": package_ready,
        "remotion_ready": (node_path is not None) and package_ready,
        "browser_available": browser_path is not None,
        "browser_path": browser_path,
        "resources": detect_host_resources(),
    }


def render_with_remotion(
    base_video_path: str | Path,
    plan: ClipEditPlan,
    output_path: str | Path,
    *,
    timeline_duration: float,
    timeline_words: list[dict],
    timeline_punches: list[float],
    timeline_split_windows: list[dict] | None,
    timeline_sfx_cues: list[dict],
    fps: int = 30,
    timeout_sec: int = 900,
    renderer_dir: Path | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> None:
    """Render spring-physics motion graphics & kinetic subtitles over a framed base MP4 via Remotion."""
    root = (renderer_dir or REMOTION_DIR).resolve()
    node = find_node_executable()
    if not node:
        raise MediaToolUnavailable("Node.js tidak ditemukan. Pasang Node.js untuk menggunakan Remotion Studio.")

    render_script = root / "render.mjs"
    if not render_script.is_file() or not (root / "node_modules" / "@remotion" / "renderer").is_dir():
        raise MediaToolUnavailable(
            "Paket renderer-remotion belum terpasang. Jalankan 'npm install' di folder renderer-remotion/."
        )

    source = Path(base_video_path).resolve()
    destination = Path(output_path).resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    resources = detect_host_resources()
    browser_path = find_remotion_browser()
    effective_timeout = compute_remotion_timeout(timeline_duration, timeout_sec)

    payload = {
        "plan": plan.model_dump(),
        "timelineDurationSec": round(float(timeline_duration), 4),
        "timelineWords": timeline_words,
        "timelinePunches": timeline_punches,
        "timelineSplitWindows": timeline_split_windows,
        "timelineSfxCues": timeline_sfx_cues,
    }

    with TemporaryDirectory(prefix="remotion-", dir=destination.parent) as scratch_dir:
        scratch = Path(scratch_dir)
        plan_json = scratch / "plan.json"
        tmp_out = scratch / "remotion_out.mp4"
        plan_json.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

        command = [
            node,
            str(render_script),
            "--plan", str(plan_json),
            "--video", str(source),
            "--output", str(tmp_out),
            "--concurrency", str(resources["recommended_concurrency"]),
            "--cache-mb", str(resources["offthread_cache_mb"]),
            "--fps", str(fps),
        ]
        if browser_path:
            command.extend(["--browser", browser_path])

        timed_out = False
        output_lines: list[str] = []
        proc = subprocess.Popen(
            command,
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
        )

        def on_timeout() -> None:
            nonlocal timed_out
            timed_out = True
            _kill_process_tree(proc)

        timer = threading.Timer(effective_timeout, on_timeout)
        timer.daemon = True
        timer.start()
        try:
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                line = raw_line.strip()
                if not line:
                    continue
                match = _PROGRESS_RE.match(line)
                if match:
                    if on_progress:
                        on_progress(f"Remotion Studio {match.group(1)}% ({match.group(2)} frame)")
                    continue
                output_lines.append(line)
                if len(output_lines) > 80:
                    output_lines = output_lines[-80:]
            proc.wait()
        finally:
            timer.cancel()
            if proc.poll() is None:
                _kill_process_tree(proc)
                proc.wait()

        if timed_out:
            raise RemotionRenderError(
                f"Remotion Studio melebihi batas waktu ({effective_timeout // 60} menit) untuk klip berdurasi "
                f"{timeline_duration:.0f} detik. Untuk klip panjang (>90d), coba pilih engine FFmpeg Fast yang jauh lebih cepat."
            )
        if proc.returncode != 0 or not tmp_out.is_file() or tmp_out.stat().st_size == 0:
            detail = "\n".join(output_lines).strip()
            snippet = detail[-300:] if detail else f"kode {proc.returncode}"
            raise RemotionRenderError(
                f"Remotion Studio gagal merender ({snippet}). "
                "Coba pilih engine FFmpeg Fast jika RAM/CPU sedang penuh."
            )
        tmp_out.replace(destination)
