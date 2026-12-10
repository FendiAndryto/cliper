# V2-04: Optional Remotion Motion Graphics Renderer

- **Milestone**: V2 (Advanced / High-Spec)
- **Status**: `done`
- **Label**: `ready-for-agent`
- **Depends On**: `V1-06`, `V1-08`

## Goal
Menyediakan backend render opsional berbasis **Remotion (React)** untuk menghasilkan motion graphics, animasi tipografi spring-physics, lower-thirds, dan grafik kompleks ketika aplikasi dijalankan di mesin spek tinggi / homeserver.

## Scope
- Membangun paket `renderer-remotion/` yang membaca skema `ClipEditPlan` JSON yang sama persis dengan FFmpeg renderer V1.
- Menambahkan pilihan render engine di Settings (`FFmpeg Fast [Default]` vs `Remotion Studio`).
- Menjalankan Remotion dengan concurrency adaptif sesuai CPU/RAM host.

## Acceptance Criteria
- [x] `ClipEditPlan` yang sama dapat dirender melalui FFmpeg maupun Remotion tanpa mengubah struktur data.
- [x] Tidak menambah beban RAM sama sekali saat mode default (FFmpeg) digunakan.
