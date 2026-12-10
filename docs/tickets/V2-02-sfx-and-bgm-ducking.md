# V2-02: Auto SFX Library & BGM with Audio Auto-Ducking

- **Milestone**: V2 (Pro Polish)
- **Status**: `done`
- **Label**: `ready-for-agent`
- **Depends On**: `V1-06`, `V1-08`

## Goal
Menambahkan dimensi audio profesional melalui efek suara (SFX) halus pada transisi/hook serta musik latar (BGM) yang otomatis merendah saat pembicara berbicara (*auto-ducking*).

## Scope
- Bundel koleksi SFX lokal bebas royalti (`whoosh`, `pop`, `riser`, `ding`) yang bisa ditempel otomatis pada munculnya *Hook Title*, transisi *punch-in*, atau keyword `alert`.
- Library BGM lokal (plus upload track sendiri) dengan pengaturan volume dan FFmpeg `sidechaincompress` untuk *auto-ducking* terhadap track vokal.
- Kontrol toggle & volume slider terpisah (Voice / BGM / SFX) di Web Clip Editor.

## Acceptance Criteria
- [x] BGM otomatis mengecil saat ada vokal dan naik halus saat jeda, tetap menjaga total loudness di `-14 LUFS`.
- [x] SFX terpasang presisi pada timestamp hook/transisi yang dikonfigurasi di `ClipEditPlan`.
