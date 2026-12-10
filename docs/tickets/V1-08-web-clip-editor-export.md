# V1-08: Web Studio — Interactive 9:16 Clip Editor & MP4 Export

- **Milestone**: V1 (MVP)
- **Status**: `done`
- **Label**: `ready-for-agent`
- **Depends On**: `V1-06`, `V1-07`

## Goal
Menyediakan studio editor interaktif di browser agar user dapat melihat preview 9:16 secara real-time, menyempurnakan subtitle/potongan/layout/preset sesuai selera, lalu mengekspor video final MP4.

## Scope
1. **Synced 9:16 Live Preview Player**:
   - Memutar segmen video sumber secara mulus (`HTML5 <video>`) dengan simulasi real-time:
     - Layout framing aktif (`solo_face_track`, `podcast_split`, `gaming_webcam`, `blur_fill`) + punch-in zoom.
     - Live kinetic captions mengikuti preset (`bold_viral`, `clean_editorial`, `minimal_cinematic`) dan warna keyword highlight.
     - Preview *Hook Title Card* di 2–3 detik pertama.
     - Toggle **Safe Zone Overlay** (menampilkan garis panduan UI TikTok/Reels & YouTube Shorts).
   - Keyboard shortcuts: `Space` (play/pause), `J/L` (-/+ 2s), `S` (toggle safe zone).
2. **Interactive Controls Panel**:
   - **Style & Layout Tab**: Pilih preset subtitle, ganti layout mode (termasuk slider/kotak penyesuaian area webcam untuk `gaming_webcam`), toggle Jump-Cut, Punch-in Zoom, Hook Banner, dan Audio Mastering (`-14 LUFS`).
   - **Transcript & Subtitle Editor Tab**: Edit typo kata langsung di teks, klik kata untuk mengganti status emphasis (`none` / `highlight` / `alert`), dan geser trim `start` / `end` klip.
3. **Persistence & Export Flow**:
   - Auto-save / tombol **Save Plan** ke `PUT /api/clips/{clip_id}/plan` (langsung mengupdate `ClipEditPlan` di SQLite).
   - Tombol **Export MP4** memicu `POST /api/clips/{clip_id}/export`, menampilkan progress bar render real-time, lalu menampilkan tombol **Download MP4** + preview file hasil render.

## Acceptance Criteria
- [x] Preview player menampilkan simulasi layout, hook banner, dan subtitle yang sinkron dengan audio pada 60fps tanpa lag di laptop target.
- [x] Perubahan preset subtitle, edit kata/emphasis, perubahan layout, dan trim tersimpan ke backend dan benar-benar tercermin di hasil MP4 yang dirender.
- [x] Safe Zone overlay dapat diaktifkan/nonaktifkan untuk memverifikasi posisi subtitle tidak terhalang UI platform short-form.
- [x] Alur end-to-end (Paste URL → Analyze → Edit di Studio → Export MP4 → Download) berjalan mulus dari awal sampai akhir.
