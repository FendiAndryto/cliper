# V1-02: Video Ingestion Engine (Dukungan URL & Metadata)

- **Milestone**: V1 (MVP)
- **Status**: `done`
- **Label**: `ready-for-agent`
- **Depends On**: `V1-09`

## Goal
Memperluas pipeline URL dari V1-09, mengekstrak metadata penting termasuk *YouTube Most Replayed heatmap* (jika tersedia), serta menyiapkan audio segmen terpilih (`16kHz mono wav`) untuk subtitle.

## Scope
1. **Deep Module `backend/app/pipeline/ingest.py`**:
   - Siapkan audio (`16kHz`, mono, PCM) dari tiap segmen terpilih dengan `ffmpeg` untuk transkripsi subtitle dan analisis energi audio pada segmen.
   - Baca judul, durasi, resolusi, FPS, chapters, thumbnail, dan **heatmap (`Most Replayed`)** YouTube bila tersedia dari metadata `yt-dlp`. Gunakan `ffprobe` untuk memeriksa file lokal yang diperlukan pipeline.
   - Ambil video setelah pemilihan momen, terbatas pada rentang terpilih dengan batas resolusi rasional (default `<= 1080p` MP4/H.264).
   - Emit progress callback real-time (`0–100%`) ke job queue.
2. **Dukungan URL**:
   - Perluas `POST /api/projects/from-url` dari V1-09 untuk URL video Twitch yang didukung dan gunakan pipeline job yang sama.

## Acceptance Criteria
- [x] Membuat project dari link YouTube menyimpan thumbnail dan metadata ke `data/projects/{id}/`. Video (`<= 1080p`) diambil hanya untuk rentang yang dipilih Gemini dan audio untuk subtitle berasal dari tiap segmen.
- [x] Jika video YouTube memiliki data heatmap (`Most Replayed`), data normalized heatmap tersimpan di metadata project.
- [x] Membuat project dari URL video Twitch yang didukung meneruskan audio sumber ke transkripsi dan mengambil video hanya untuk rentang yang dipilih Gemini.
- [x] Error dari URL tidak valid / video private tertangkap rapi sebagai status `failed` dengan pesan error yang ramah pengguna.
- [x] Unit test lulus dengan mock `yt-dlp` / `ffprobe` untuk parsing metadata & heatmap.
