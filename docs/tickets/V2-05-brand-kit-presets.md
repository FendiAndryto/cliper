# V2-05: Custom Brand Kit & Reusable Templates

- **Milestone**: V2 (Pro Polish)
- **Status**: `backlog`
- **Label**: `needs-triage`
- **Depends On**: `V1-06`, `V1-08`

## Goal
Memungkinkan pengguna menyimpan identitas visual konsisten untuk channel atau klien tertentu (font kustom, watermark logo, palet warna subtitle, intro/outro card).

## Scope
- Upload file font `.ttf`/`.otf` dan logo `.png` (dengan pengaturan posisi, ukuran, dan opacity).
- Simpan konfigurasi *Brand Kit* di SQLite (font, warna primer/aksen/alert, default layout, default hook style, watermark).
- Pilih Brand Kit saat membuat project baru atau saat mengedit klip di Web Studio.

## Acceptance Criteria
- [ ] Font kustom dan watermark PNG tampil di preview editor dan ter-embed dengan benar oleh FFmpeg saat export.
- [ ] User dapat membuat, mengedit, dan menerapkan beberapa Brand Kit berbeda.
