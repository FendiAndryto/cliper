# V1-10: Fase 2 Quality Fixes (Split-Screen, Groq Subtitle, Durasi Utuh, Jumlah Klip & Warning FFmpeg)

- **Milestone**: V1 (MVP)
- **Status**: `done`
- **Label**: `ready-for-agent`
- **Depends On**: `V1-04`, `V1-05`, `V1-06`

## Context (Temuan dari Uji Live Project `4afc534be5a04c02b672af9ecfba4893`)
Lima masalah terverifikasi dari uji coba live menggunakan Groq + Gemini pada podcast 72 menit (`hev5j-iFmwo`):

1. **Warning `ffmpeg not found` di log `yt-dlp`**:
   - Di `backend/app/pipeline/ingest.py` (`get_video_duration`), `YoutubeDL` tidak diberi `ffmpeg_location` dari `find_media_executable("ffmpeg")`, sehingga `yt-dlp` mencetak `WARNING: ffmpeg not found` saat cek metadata.
2. **Subtitle hilang di klip awal saat memakai Groq Whisper**:
   - Pada klip #1 (15s), Groq hanya mengembalikan 2 kata hallucination (`"Terima kasih."`) dan `projects.py` tidak melakukan fallback/verifikasi karena `used_groq = True`.
3. **Klip terlalu pendek & terpotong sebelum cerita selesai**:
   - Pada podcast 72 menit, Gemini menghasilkan klip `15s` (intro menit ke-0:48), `25s`, dan `25s` (berhenti tepat di kalimat tanya tanpa jawaban).
4. **Jumlah klip masih di-hardcode 3**:
   - `max_clips` masih dikunci ke `3` di backend & belum bisa dipilih dari form UI.
5. **Split-screen menyorot wajah yang sama di panel atas & bawah**:
   - Di `backend/app/pipeline/vision.py`, `preferred_mode == "podcast_split"` memakai `require_simultaneous=False`, sehingga video 1 orang yang bergerak/cut kiri-kanan tetap dipaksa menjadi `podcast_split`.
   - Di `backend/app/pipeline/render.py`, lebar crop masing-masing panel `podcast_split` memakai `ih*1080/958` (~63% lebar layar 16:9), sehingga panel atas & bawah saling tumpang tindih >50% dan menyorot wajah yang sama.

## Scope Perbaikan
1. **Hilangkan Warning FFmpeg (`backend/app/pipeline/ingest.py`)**:
   - Pass `"ffmpeg_location": ffmpeg` (dari `find_media_executable("ffmpeg")`) di `get_video_duration()`.
2. **Hardening Transkripsi Groq (`backend/app/pipeline/transcribe.py`, `backend/app/projects.py`)**:
   - Kirim `"temperature": "0"` ke Groq Whisper dan bersihkan pengulangan dengan `strip_hallucination_loops()`.
   - Tambah validasi kepadatan kata (`min_words`): jika Groq menghasilkan kata terlalu jarang (misal `< 5` kata untuk klip `>= 10s`, atau `< 0.4` kata/detik), anggap tidak lengkap dan otomatis fallback ke Whisper lokal + `retranscribe_segments_with_gemini()`.
   - Jika Whisper lokal juga sangat jarang/kosong pada klip `>= 10s`, jalankan Gemini direct audio transcription sebagai jaring pengaman terakhir agar subtitle tidak kosong.
3. **Durasi Utuh & Anti-Intro (`backend/app/pipeline/analysis.py`)**:
   - Perketat prompt Gemini: wajib menangkap alur lengkap (**setup/pertanyaan → reaksi/penjelasan → punchline/jawaban tuntas**), dilarang berhenti pada kalimat tanya tanpa jawaban, dan lewati intro/bumper awal (60–90 detik pertama) untuk video panjang (`>= 600s`).
   - Target durasi utama **40–85 detik** (maksimal **120 detik** di `is_clip_range` untuk cerita utuh; tolak klip pendek `< 25s` bila durasi sumber `>= 120s`, tetap kompatibel dengan video uji singkat `< 120s`).
   - Minta Gemini mencari hingga **12 kandidat momen** agar pilihan 5–8 klip tetap punya skor tinggi.
4. **Pilihan Jumlah Klip di UI & Backend (`backend/app/db.py`, `backend/app/projects.py`, `frontend/src/api.ts`, `frontend/src/main.tsx`, `frontend/src/styles.css`)**:
   - Tambah kolom `max_clips INTEGER NOT NULL DEFAULT 3` di tabel `projects` (dengan migrasi `ALTER TABLE` aman di `Database.initialize()`).
   - Terima `max_clips: int = Field(default=3, ge=1, le=10)` di `POST /api/projects/from-url` dan teruskan ke `analyze_youtube(..., max_clips=...)` serta loop render `[:max_clips]`.
   - Tambah kontrol pemilih jumlah klip di form utama (**3 / 5 / 8 klip**, default `5` di UI) dengan styling selaras Dark Studio.
5. **Perbaiki Split-Screen Wajah Kembar (`backend/app/pipeline/vision.py`, `backend/app/pipeline/render.py`)**:
   - Wajibkan `require_simultaneous=True` untuk `podcast_split` (2 wajah benar-benar muncul bersamaan di frame yang sama dengan jarak horizontal `>= 0.24`, satu di sisi kiri `cx < 0.46` dan satu di kanan `cx > 0.54`). Jika tidak simultan, otomatis gunakan `solo_face_track`.
   - Di `render.py` (`podcast_split`), batasi lebar crop tiap panel ke maksimal **`48%` lebar layar (`trunc(iw*0.48/2)*2`)** dengan tinggi proporsional `1080:958` (`trunc(crop_w*958/1080/2)*2`), serta kunci crop atas di belahan kiri (`x <= iw*0.50 - ow`) dan crop bawah di belahan kanan (`x >= iw*0.50`) sehingga **0% tumpang tindih** dan masing-masing panel menyorot satu pembicara berbeda secara rapat dan tajam!

## Acceptance Criteria
- [x] `get_video_duration()` tidak lagi memunculkan `WARNING: ffmpeg not found` saat FFmpeg tersedia di `.tools/`.
- [x] Jika Groq mengembalikan hasil terlalu sedikit/hallucination (seperti 2 kata dalam 15 detik), pipeline otomatis fallback ke Whisper lokal + Gemini.
- [x] `is_clip_range` menerima klip hingga 120s dan menolak klip tanggung `< 25s` pada video sumber panjang (`>= 120s`) sambil mempertahankan seluruh test existing lulus.
- [x] User dapat memilih jumlah klip (`3` / `5` / `8`) dari form Web Studio dan backend merender sesuai jumlah pilihan.
- [x] `podcast_split` hanya aktif bila 2 wajah benar-benar simultan di kiri & kanan, dan FFmpeg crop atas/bawah tidak pernah tumpang tindih.
- [x] Seluruh backend `uv run pytest` (termasuk unit test baru untuk 5 poin di atas) dan `npm.cmd --prefix frontend run build` lulus bersih, serta status `V1-10` diperbarui ke `done` di `docs/TICKETS.md`.
