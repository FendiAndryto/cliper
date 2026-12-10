# V1-06: FFmpeg Pro Render Engine (Subtitles, Jump-Cut, Zoom & Audio Mastering)

- **Milestone**: V1 (MVP)
- **Status**: `done`
- **Label**: `ready-for-agent`
- **Depends On**: `V1-05`

## Goal
Merender `ClipEditPlan` JSON menjadi video vertikal MP4 (`1080x1920`, 30fps) berkualitas profesional dengan cepat dan hemat RAM menggunakan FFmpeg.

## Scope
1. **Deep Module `backend/app/pipeline/subtitles_ass.py`**:
   - Mengonversi `captions.words` (termasuk `emphasis` dari Gemini) menjadi file `.ass` (Advanced SubStation Alpha) dengan animasi kinetic:
     - Grouping otomatis 2–4 kata per baris (tidak pernah meluber keluar safe zone).
     - Efek active-word highlight + pop-in scale (`\t(\fscx...\fscy...)`) dan pewarnaan keyword (`highlight`, `alert`).
     - 3 preset profesional: `bold_viral`, `clean_editorial`, `minimal_cinematic`.
     - Posisi vertikal mengikuti `safe_zone` (`tiktok_reels` / `youtube_shorts`).
     - Render `hook_overlay` banner/title card bersih di 2–3 detik pertama jika diaktifkan.
2. **Deep Module `backend/app/pipeline/render.py`**:
   - **Smart Jump-Cut**: Menggunakan `pacing.keep_segments` untuk memotong jeda hening dengan *audio crossfade* sangat singkat (`15–25ms`) agar tidak terdengar bunyi "klik/pop" antar potongan, serta me-remap timestamp subtitle & keyframes secara otomatis!
   - **Framing & Punch-in Zoom**:
     - Menyusun FFmpeg `filter_complex` sesuai `layout.mode` (`solo_face_track` dynamic crop + subtle punch-in zoom `1.0x → 1.08x`, `podcast_split` vstack, `gaming_webcam` vstack, `blur_fill` gblur overlay).
   - **Audio Mastering**:
     - Chain filter audio: highpass ringan (`80Hz`), kompresi/clarity suara (`acompressor`), dan loudness normalization (`loudnorm=I=-14:TP=-1.5:LRA=11`).
   - **Hardware-Aware Encoding**:
     - Auto-probe AMD `h264_amf` saat startup; fallback otomatis ke `libx264 -preset fast -crf 20` (`yuv420p`, `+faststart`) untuk kompatibilitas universal di HP/TikTok/Reels/Shorts.
   - Emit progress render real-time (`0–100%`) ke job queue.

## Acceptance Criteria
- [ ] Export menghasilkan file MP4 valid `1080x1920`, audio AAC stereo dinormalisasi mendekati `-14 LUFS`, bisa diputar mulus di browser dan HP.
- [ ] Saat `jump_cut_enabled = true`, jeda hening terpotong mulus tanpa audio pop dan subtitle tetap 100% sinkron dengan suara.
- [ ] Keempat mode layout (`solo_face_track`, `podcast_split`, `gaming_webcam`, `blur_fill`) dan ketiga preset subtitle (`bold_viral`, `clean_editorial`, `minimal_cinematic`) ter-render rapi dalam safe zone.
- [ ] Unit test memverifikasi timestamp remapping saat jump-cut, validitas sintaks `.ass`, dan generasi command FFmpeg.
