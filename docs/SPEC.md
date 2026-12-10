# Cliper Engine — Product & Technical Specification

> **Status**: Approved for V1 Implementation  
> **Deployment Mode**: Self-Hosted Single-User Web Studio (Local-First)  
> **Primary AI Engine**: Google Gemini API (`google-genai`)

---

## 1. Vision & Product Goal

**Cliper** adalah self-hosted AI video clipping engine yang mengubah video panjang (general-purpose: podcast, gaming, talking head, edukasi, reaction, livestream) dari URL menjadi klip vertikal `9:16` siap tayang dengan standar editing profesional yang dioptimalkan untuk retensi penonton.

### Alur Utama Pengguna
1. **Input**: Tempel URL video lalu klik **Buat Klip**. Demo pertama mendukung URL video YouTube publik. V1-02 memperluas dukungan URL dan metadata di pipeline yang sama.
2. **Analisis dan render otomatis**: Engine memeriksa metadata video, lalu **Gemini** menganalisis URL YouTube secara langsung untuk memilih momen terbaik. Untuk tiap rentang terpilih, engine mengambil segmen video, membuat subtitle *word-level* dengan Whisper, lalu merender MP4 `1080x1920`. Engine mengerjakan hingga tiga klip secara serial. Jika pengambilan segmen gagal, job melaporkan kegagalan pada tahap **Buat klip & subtitle**.
3. **Hasil**: Pengguna bisa memutar dan mengunduh MP4. Demo pertama memakai satu preset subtitle dan framing dasar. [V1-09](./tickets/V1-09-buat-klip-end-to-end.md) mendefinisikan acceptance criteria demo.
4. **Edit dan render ulang**: Pengguna dapat membuka klip di Web Studio, mengubah subtitle, preset, layout, atau trim, lalu merender MP4 baru. Tiket lanjutan V1 menambahkan preview *Safe Zone*, *smart reframing*, *jump-cut*, *punch-in zoom*, *kinetic subtitles*, dan *audio mastering* (`-14 LUFS`).

---

## 2. Hardware Constraints & Performance Budget

Arsitektur dirancang khusus agar berjalan lancar dan stabil di mesin lokal pengguna:
- **Target Hardware**: AMD Ryzen 3 7320U (4C/8T), **7.3 GB RAM** usable, integrated AMD Radeon Graphics (non-CUDA).
- **Memory Guardrails**:
  - Hindari dev server berat (Next.js) dan headless browser render (Remotion) di V1.
  - Jalankan proses berat (transkripsi lokal `faster-whisper`) di **isolated subprocess** sehingga RAM langsung kembali ke OS setelah selesai.
  - Jalankan job queue secara **serial (`concurrency = 1`)** untuk mencegah lonjakan RAM/swap thrashing.
- **CPU Optimization**:
  - Computer Vision (face tracking) **hanya dijalankan pada rentang klip terpilih** (30–90 detik), bukan seluruh video sumber (1–3 jam).
  - Sampling face detection di ~3 FPS diikuti interpolasi + smoothing (EMA / deadzone) ke 30 FPS.
  - Render menggunakan FFmpeg dengan deteksi otomatis hardware encoder AMD (`h264_amf`), fallback aman ke `libx264 -preset fast`.

---

## 3. System Architecture

```mermaid
flowchart LR
    UI["Web Studio (React + Vite + TS)"] <-->|REST API + SSE Progress| API["FastAPI Backend (Python 3.12)"]
    API --> DB[(SQLite DB)]
    API --> Q["Serial Job Worker (concurrency=1)"]
    Q --> ING["1. Video Metadata (yt-dlp)"]
    ING --> GEM["2. Analyze YouTube URL (Gemini API)"]
    GEM --> SEG["3. Fetch selected video ranges (yt-dlp + FFmpeg)"]
    SEG --> TR["4. Transcribe selected segments (faster-whisper subprocess)"]
    TR --> CV["5. Clip Vision & Framing (OpenCV YuNet / MediaPipe)"]
    CV --> PLAN["ClipEditPlan JSON"]
    PLAN --> UI
    PLAN --> REN["6. Pro Render Engine (FFmpeg + ASS + Loudnorm)"]
    REN --> MP4["Output MP4 (1080x1920)"]
```

### Tech Stack
| Layer | Technology | Rationale |
|---|---|---|
| **Frontend** | React 19, Vite, TypeScript, Tailwind CSS | Ultra-ringan (<150 MB RAM), start <1s, build statis bisa diserve langsung oleh FastAPI |
| **Backend** | Python 3.12 (`uv`), FastAPI, Pydantic v2, SQLite | Ekosistem media/AI terbaik, strict typing, zero external DB setup |
| **Ingestion** | `yt-dlp`, `FFmpeg` / `ffprobe` | Mendukung URL YouTube (+ *Most Replayed* heatmap) dan Twitch |
| **Transcription** | `faster-whisper` (`int8` subprocess) + optional Groq Whisper API | Timestamp subtitle per kata dari audio segmen terpilih |
| **AI Intelligence** | Google Gemini API (`google-genai`, structured JSON output) | Menganalisis URL YouTube untuk memilih momen beserta rentang waktu dan skor |
| **Computer Vision** | OpenCV YuNet (ONNX) / MediaPipe | Deteksi wajah cepat di CPU (~50–100 MB RAM) tanpa PyTorch |
| **Render Engine** | FFmpeg (`filter_complex`, `.ass` subtitles, `loudnorm`, `h264_amf`/`libx264`) | Cepat (15–40s per klip), RAM rendah (<400 MB), hasil broadcast-ready |

---

## 4. Core Domain Contract: `ClipEditPlan` JSON

Satu skema JSON menjadi **Single Source of Truth** antara pipeline Python, interactive Web Studio preview, dan FFmpeg Render Engine:

```json
{
  "clip_id": "clip_01",
  "project_id": "proj_01",
  "source_start": 412.4,
  "source_end": 468.9,
  "title": "Kenapa 90% Pemula Gagal di 3 Bulan Pertama",
  "hook_overlay": {
    "enabled": true,
    "text": "KESALAHAN TERBESAR PEMULA",
    "duration_sec": 3.0
  },
  "viral_score": {
    "overall": 91,
    "hook": 94,
    "pacing": 88,
    "value_or_emotion": 91,
    "reasoning": "Langsung membuka dengan klaim kontradiktif lalu memberi contoh konkret."
  },
  "content_type": "talking_head",
  "layout": {
    "mode": "solo_face_track",
    "crop_keyframes": [
      { "t": 0.0, "cx": 0.52, "cy": 0.45, "scale": 1.0 },
      { "t": 4.2, "cx": 0.50, "cy": 0.45, "scale": 1.08 }
    ],
    "split_regions": null
  },
  "pacing": {
    "jump_cut_enabled": true,
    "min_silence_sec": 0.45,
    "keep_segments": [
      { "start": 412.4, "end": 420.1 },
      { "start": 420.8, "end": 468.9 }
    ],
    "punch_in_moments": [4.2, 16.8, 31.5]
  },
  "captions": {
    "preset": "bold_viral",
    "safe_zone": "tiktok_reels",
    "words": [
      { "word": "Kebanyakan", "start": 0.0, "end": 0.42, "emphasis": "none" },
      { "word": "gagal", "start": 0.43, "end": 0.78, "emphasis": "alert" }
    ]
  },
  "audio": {
    "normalize_lufs": -14.0,
    "voice_clarity": true
  }
}
```

### Layout Modes (General-Purpose)
1. `solo_face_track` — Tracking wajah tunggal dengan smoothing + deadzone (talking head / vlog / solo podcast).
2. `podcast_split` — Split-screen 50:50 atas-bawah untuk 2 pembicara.
3. `gaming_webcam` — Crop webcam di atas (35–40%) + gameplay/layar utama di bawah (60–65%), posisi webcam dapat disesuaikan di editor.
4. `blur_fill` — Video asli 16:9 utuh di tengah dengan background *gaussian blur* vertikal (cocok untuk presentasi, cinematic, atau demo layar tanpa wajah).

### Subtitle Style Presets (V1)
1. `bold_viral` — Font tebal uppercase/title-case (2–4 kata per grup), active word pop-in, keyword emphasis warna aksen (kuning/hijau/merah), stroke tegas + drop shadow.
2. `clean_editorial` — Sans-serif modern bersih, subtle dark pill/backdrop, animasi halus, cocok untuk edukasi/bisnis.
3. `minimal_cinematic` — Tipografi elegan dengan letter-spacing lega, kontras lembut, cocok untuk storytelling.

---

## 5. UI/UX Design Direction

- **Design Archetype**: **Modern Dark Video Studio** (terinspirasi CapCut Web / Descript / Linear) agar fokus mata tertuju pada preview video.
- **Color Palette (Semantic Tokens)**:
  - `--bg-canvas`: `#0B0D12` (deep obsidian)
  - `--bg-surface`: `#131722` (elevated card/panel)
  - `--bg-elevated`: `#1B2130` (hover / active panel)
  - `--border-subtle`: `#262E42`
  - `--text-primary`: `#F3F5F9` (contrast > 13:1)
  - `--text-muted`: `#94A3B8` (contrast > 5.5:1)
  - `--accent-primary`: `#6366F1` (indigo studio)
  - `--accent-viral`: `#10B981` (emerald high-score badge)
  - `--accent-warn`: `#F59E0B` (amber highlight)
- **Typography**: `Plus Jakarta Sans` / `Inter` untuk UI, `JetBrains Mono` untuk timecode & metrik.
- **Interaction & Accessibility**:
  - Preview player `9:16` dengan toggle **Safe Zone Overlay** (menampilkan zona tombol UI TikTok/Reels/Shorts).
  - Keyboard shortcuts dasar di editor (`Space` play/pause, `J/L` seek, `S` toggle safe zone).
  - Transisi mikro 150–250ms, focus ring terlihat jelas, hormati `prefers-reduced-motion`.

---

## 6. Repository Directory Layout

```text
cliper/
├── docs/
│   ├── SPEC.md                 # Dokumen spesifikasi utama ini
│   ├── TICKETS.md              # Master tracking board V1 & V2
│   ├── adr/                    # Architecture Decision Records
│   ├── agents/                 # Konfigurasi tracker untuk agent
│   └── tickets/                # Detail ticket per item (V1-xx, V2-xx)
├── backend/                    # Python 3.12 (uv) + FastAPI + Pipeline Engine
│   ├── pyproject.toml
│   ├── app/
│   │   ├── api/                # REST routes & SSE progress stream
│   │   ├── core/               # Config, SQLite DB, Job Queue
│   │   ├── domain/             # Pydantic schemas (ClipEditPlan, models)
│   │   └── pipeline/           # Deep modules: ingest, transcribe, gemini, vision, render
│   └── tests/
├── frontend/                   # React + Vite + TypeScript + Tailwind
│   ├── package.json
│   └── src/
│       ├── api/                # Typed API client & SSE hooks
│       ├── domain/             # Shared TS types matching ClipEditPlan
│       ├── features/           # Projects, MomentDashboard, ClipEditor, Settings
│       └── components/         # Reusable Studio UI primitives
└── data/                       # Runtime local storage (gitignored): sqlite, sources, exports
```
