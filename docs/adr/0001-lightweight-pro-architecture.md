# ADR-0001: Lightweight-Pro Self-Hosted Architecture for 8GB RAM CPU-Only Hardware

- **Status**: Accepted
- **Date**: 2026-12-08

## Context
The Cliper engine will run self-hosted on a laptop equipped with an **AMD Ryzen 3 7320U (4C/8T)**, **7.3 GB usable RAM**, and **integrated AMD Radeon Graphics** (no NVIDIA CUDA GPU). The application must still deliver a full interactive Web Studio experience and professional-grade vertical short-form edits across general-purpose video sources.

## Decision
1. **Frontend**: Use **React + Vite + TypeScript + Tailwind** instead of Next.js to minimize idle RAM usage (<150 MB vs ~800 MB+) and enable FastAPI to serve the production bundle directly as a single self-hosted app.
2. **Backend & Runtime**: Use **Python 3.12 managed via `uv`** (rather than system Python 3.14) to guarantee prebuilt binary wheels for OpenCV, MediaPipe/ONNX, and `faster-whisper`. Persist state in local **SQLite** with a serial (`concurrency=1`) background job worker.
3. **AI & Transcription Split**:
   - Use **Google Gemini API (`google-genai`)** for semantic moment detection, viral scoring, content-type classification, hook titles, and keyword highlighting.
   - Use **pluggable word-level transcription**: default to local `faster-whisper` (`base`/`small` `int8`) executed inside an **isolated subprocess** (reclaiming 100% RAM immediately after transcription), with an optional **Groq Whisper API** provider in Settings for near-instant cloud transcription.
4. **Vision Scope**: Run lightweight CPU face detection (**OpenCV YuNet / MediaPipe**) strictly on Gemini-selected clip windows (sampled at ~3 FPS and interpolated/smoothed), never across full multi-hour source videos.
5. **Render Engine (V1)**: Use **FFmpeg** (`filter_complex`, `.ass` kinetic subtitles, `loudnorm -14 LUFS`, auto-probed `h264_amf` with `libx264` fallback) driven by a shared `ClipEditPlan` JSON schema, paired with a lightweight HTML5 `<video>` + React/Canvas WYSIWYG preview in the browser. Defer Remotion headless-Chromium rendering to a V2 optional renderer (`V2-04`).

## Consequences
- **Positive**: Smooth operation within an 8 GB RAM envelope, fast clip exports (~15–40s per clip), minimal setup (single Gemini API key works out of the box), and clean separation via the `ClipEditPlan` contract.
- **Trade-offs**: Complex React/CSS motion graphics (3D transitions, arbitrary SVG Lottie-style overlays) are deferred to `V2-04`; V1 achieves professional kinetic typography and rhythm via `.ass` override tags + FFmpeg filter expressions.
