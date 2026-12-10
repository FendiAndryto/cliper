# V1-01: Project Bootstrap, Environment & Settings Foundation

- **Milestone**: V1 (MVP)
- **Status**: `done`
- **Label**: `ready-for-agent`
- **Depends On**: —

## Goal
Menyiapkan pondasi monorepo (`backend/` + `frontend/`), runtime Python 3.12 via `uv`, toolchain media (`ffmpeg`, `yt-dlp`), database SQLite, serta sistem konfigurasi API key (Gemini & opsional Groq) agar seluruh modul V1 punya fondasi yang stabil dan siap diuji.

## Scope
1. **Backend (`backend/`)**:
   - Inisialisasi project Python 3.12 menggunakan `uv` (`pyproject.toml`, FastAPI, Uvicorn, Pydantic v2, SQLite/SQLModel atau `aiosqlite`, `pytest`).
   - Definisikan schema SQLite awal: `projects`, `clips`, `jobs`, `settings`.
   - Definisikan Pydantic domain models inti (`ClipEditPlan`, `ProjectStatus`, `JobStage`, `AppSettings`).
   - Buat serial background job runner (`concurrency = 1`) dengan status tracking & SSE/polling endpoint (`/api/jobs/{job_id}`).
   - Buat Settings API (`GET /api/settings`, `PUT /api/settings`) untuk menyimpan Gemini API key, model Gemini pilihan, transcription provider (`local_whisper` / `groq`), dan optional Groq API key (disimpan lokal di SQLite/config, tidak pernah dikembalikan raw penuh di response).
   - Buat health-check endpoint (`/api/health`) yang mengecek ketersediaan `ffmpeg`, `ffprobe`, `yt-dlp`, serta mendeteksi apakah encoder `h264_amf` tersedia.
2. **Frontend (`frontend/`)**:
   - Inisialisasi Vite + React + TypeScript + Tailwind CSS dengan token warna *Modern Dark Studio* dari `docs/SPEC.md`.
   - Konfigurasi proxy dev `/api` ke FastAPI (`localhost:8000`) dan build statis agar FastAPI bisa serve `frontend/dist` di mode self-hosted.
3. **Environment & Hygiene**:
   - Tambahkan `.gitignore` (`data/`, `.venv/`, `node_modules/`, `.env`, dll.).
   - Pastikan `ffmpeg` dan `yt-dlp` tersedia di environment lokal atau terdokumentasi cara instalasi 1-perintah.

## Acceptance Criteria
- [x] `GET /api/health` merespons 200 dengan status `ffmpeg`, `ffprobe`, `yt-dlp`, dan detected video encoder (`h264_amf` atau `libx264`).
- [x] `PUT /api/settings` menyimpan konfigurasi dan `GET /api/settings` mengembalikan status configured (masked key).
- [x] `uv run pytest` lulus untuk test database, domain schema `ClipEditPlan`, dan Settings API.
- [x] Frontend build (`npm run build`) sukses tanpa error TypeScript (`tsc --noEmit`) dan dapat diakses langsung dari backend.
