# V1-04: Gemini Moment Detector, Viral Scoring & Edit Intelligence

- **Milestone**: V1 (MVP)
- **Status**: `done`
- **Label**: `ready-for-agent`
- **Depends On**: `V1-03`

## Goal
Menggunakan **Google Gemini API (`google-genai`)** sebagai otak kurasi klip untuk menemukan momen terbaik dari video general-purpose, menilai potensi viral, menentukan gaya visual/layout, membuat Hook Title, serta menandai keyword subtitle.

## Scope
1. **Deep Module `backend/app/pipeline/moment_detector.py`**:
   - Membangun konteks kaya untuk Gemini: transkrip ber-timestamp ringkas + *YouTube Most Replayed* peaks (jika ada) + *audio energy spikes* + chapters/judul video.
   - Untuk video sangat panjang (> 60 menit), lakukan *overlapping window chunking* lalu dedup & re-rank kandidat teratas agar tetap akurat dan hemat token.
   - Gunakan **Gemini Structured Output (JSON Schema)** agar output 100% valid sesuai Pydantic model:
     - `start_sec`, `end_sec` (durasi ideal short-form, default 25–75 detik, bisa dikonfigurasi user).
     - `title`, `hook_text` (maks 5–7 kata punchy untuk 3 detik pertama), `social_caption`.
     - `viral_score`: `overall`, `hook`, `pacing`, `value_or_emotion`, `reasoning`.
     - `content_type`: `talking_head | podcast | gaming | tutorial | reaction | cinematic`.
     - `recommended_layout`: `solo_face_track | podcast_split | gaming_webcam | blur_fill`.
     - `emphasis_words`: daftar kata/frasa dalam segmen beserta tingkat penekanan (`highlight` / `alert`) untuk pewarnaan subtitle dinamis.
     - `punch_in_moments`: timestamp kalimat klimaks/penekanan untuk efek *punch-in zoom*.
2. **Optional Multimodal Verification (Ringan)**:
   - Opsional (toggle di Settings): ekstrak 3–5 frame JPEG resolusi rendah dari setiap klip kandidat lalu kirim ke Gemini untuk memverifikasi `recommended_layout` (misal mendeteksi ada/tidaknya webcam gaming atau 2 pembicara di layar).
3. **Boundary Snapping**:
   - Snap `start_sec` dan `end_sec` ke batas kata/kalimat eksak dari `transcript.json` supaya tidak pernah memotong di tengah kata.

## Acceptance Criteria
- [ ] Gemini mengembalikan N klip (default 5–10 klip terbaik) yang tidak saling tumpang tindih berlebihan, terurut berdasarkan `viral_score.overall`.
- [ ] Setiap batas awal/akhir klip di-snap presisi ke timestamp kata di `transcript.json`.
- [ ] Setiap klip langsung menghasilkan draf `ClipEditPlan` lengkap dengan `emphasis_words`, `hook_overlay`, dan `punch_in_moments` tersimpan di SQLite.
- [ ] Kegagalan API / rate limit ditangani dengan retry exponential backoff dan error message yang jelas.
- [ ] Unit test memverifikasi JSON schema parsing, window deduplication, dan word-boundary snapping.
