# V2-06: Batch Export, Social Copy Pack & Direct Publish

- **Milestone**: V2 (Workflow Automation)
- **Status**: `backlog`
- **Label**: `needs-triage`
- **Depends On**: `V1-08`

## Goal
Mempercepat produksi konten harian dengan ekspor massal sekali klik, paket copywriting siap unggah (judul, deskripsi, hashtag per platform), dan integrasi upload langsung ke platform short-form.

## Scope
- **Batch Export**: Centang beberapa klip di Dashboard → antrekan render berurutan (`concurrency = 1`) lalu unduh sebagai ZIP atau simpan ke folder output terstruktur.
- **Social Copy Generator (Gemini)**: Variasi judul/caption/hashtag terpisah khusus gaya YouTube Shorts, TikTok, dan Instagram Reels.
- **Direct Publish (Opsional OAuth)**: Upload draft/scheduled ke YouTube Shorts API (dan evaluasi TikTok Content Posting API).

## Acceptance Criteria
- [ ] Batch export merender semua klip terpilih secara serial tanpa melebihi batas RAM dan melaporkan progres keseluruhan.
- [ ] Setiap klip yang diekspor dilengkapi file metadata/caption siap salin per platform.
