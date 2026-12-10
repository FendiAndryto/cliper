# V2-03: Multi-Speaker Active Speaker Detection & Lip Tracking

- **Milestone**: V2 (Pro Polish)
- **Status**: `done`
- **Label**: `ready-for-agent`
- **Depends On**: `V1-05`

## Goal
Meningkatkan akurasi framing untuk podcast 2–4 orang dengan mendeteksi siapa yang benar-benar sedang berbicara di tiap detik, lalu melakukan *auto-cut* kamera antar pembicara secara natural.

## Scope
- Deteksi pergerakan mulut (*lip-movement variance* via MediaPipe Face Mesh ringan) dikombinasikan dengan audio activity / opsional speaker diarization.
- Mode layout baru `podcast_auto_switch`: kamera otomatis memotong (cut tegas, bukan panning lambat) ke wajah pembicara aktif dengan *minimum hold time* (~1.5–2 detik) agar tidak berkedip cepat saat tawa/interupsi singkat.
- Fallback otomatis ke *split-screen* ketika dua pembicara berbicara bersamaan (debat/crosstalk).

## Acceptance Criteria
- [x] Pada video podcast 2–3 orang, kamera berpindah akurat ke pembicara aktif dan otomatis menjadi split-screen saat crosstalk.
- [x] Tetap beroperasi dalam batas RAM laptop (diproses khusus rentang klip).
