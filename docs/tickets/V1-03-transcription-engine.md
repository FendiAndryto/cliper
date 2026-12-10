# V1-03: Pluggable Word-Level Transcription & Silence Detection

- **Milestone**: V1 (MVP)
- **Status**: `done`
- **Label**: `ready-for-agent`
- **Depends On**: `V1-02`

## Goal
Menghasilkan transkrip dengan **word-level timestamps** yang presisi tinggi (syarat wajib untuk subtitle karaoke dan jump-cut akurat) secara hemat RAM di laptop 8 GB, serta mendukung provider lokal maupun cloud cepat.

## Scope
1. **Deep Module `backend/app/pipeline/transcribe.py`**:
   - Antarmuka seragam `TranscriptResult` (bahasa terdeteksi, daftar segmen, daftar kata dengan `word`, `start`, `end`, `confidence`, dan daftar jeda hening `silence_gaps`).
   - **Provider 1 (Default — Local `faster-whisper` Subprocess)**:
     - Menjalankan `faster-whisper` (`compute_type="int8"`, default model `base` atau `small` dengan `word_timestamps=True` + VAD filter) di **subprocess terpisah** agar 100% RAM (~300 MB) langsung kembali ke OS begitu selesai.
   - **Provider 2 (Opsional — Groq Whisper API)**:
     - Menggunakan endpoint Groq `whisper-large-v3-turbo` (`timestamp_granularities=["word", "segment"]`) dengan chunking otomatis jika ukuran file audio melebihi batas upload API (misal > 24 MB).
2. **Silence & Audio Energy Analysis**:
   - Deteksi interval hening (`silence_gaps`) dan kurva energi RMS audio per detik (sinyal tawa/teriakan/hype) menggunakan FFmpeg/NumPy ringan untuk membantu seleksi momen & auto jump-cut.
3. **Caching**:
   - Simpan hasil ke `data/projects/{id}/transcript.json` agar re-run analisis Gemini tidak perlu mengulang transkripsi.

## Acceptance Criteria
- [x] Provider lokal `faster-whisper` menghasilkan `transcript.json` dengan word-level timestamp yang akurat dan proses subprocess keluar bersih (RAM kembali turun).
- [x] Provider Groq Whisper aktif otomatis bila dipilih di Settings dan Groq API key tersedia, termasuk pemecahan audio otomatis untuk video panjang.
- [x] `transcript.json` memuat `words[]`, `segments[]`, `silence_gaps[]`, dan `audio_energy[]`.
- [x] Jika `transcript.json` sudah ada untuk project tersebut, tahap transkripsi di-skip (idempotent) kecuali diminta re-transcribe.
- [x] Unit test memverifikasi format output, chunk stitching timestamp offset, dan deteksi silence gap.
