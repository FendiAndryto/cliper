# V2-01: Auto B-Roll & Stock Footage Insertion

- **Milestone**: V2 (Pro Polish)
- **Status**: `backlog`
- **Label**: `needs-triage`
- **Depends On**: `V1-06`, `V1-08`

## Goal
Menyisipkan klip visual B-Roll secara otomatis pada momen deskriptif atau storytelling agar visual tetap dinamis dan menarik perhatian penonton.

## Scope
- Gemini mengidentifikasi 1–3 segmen pendek (2–4 detik) dalam klip yang cocok diberi visual pendukung beserta query pencarian bahasa Inggris.
- Integrasi API stock video gratis (Pexels / Pixabay) dengan cache lokal di `data/assets/broll/`.
- Skema `ClipEditPlan.broll_overlays[]` mendukung mode full-screen cut maupun picture-in-picture card dengan transisi fade/slide.
- User dapat mengganti, menghapus, atau mengunggah B-Roll sendiri langsung dari Web Clip Editor.

## Acceptance Criteria
- [ ] Gemini menghasilkan saran B-Roll otomatis dan mengambil preview kandidat dari Pexels/Pixabay.
- [ ] B-Roll tampil di preview editor dan ter-render sinkron tanpa mengganggu audio utama atau subtitle.
