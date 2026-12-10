# V1-05: Smart Reframing & Clip-Only Computer Vision

- **Milestone**: V1 (MVP)
- **Status**: `done`
- **Label**: `ready-for-agent`
- **Depends On**: `V1-04`

## Goal
Mengubah rasio video `16:9` menjadi vertikal `9:16` secara profesional untuk berbagai jenis konten (general-purpose) menggunakan Computer Vision yang sangat ringan di CPU.

## Scope
1. **Deep Module `backend/app/pipeline/vision.py`**:
   - **Clip-Only Processing**: Hanya membaca frame pada rentang `[source_start, source_end]` dari klip terpilih (bukan seluruh video sumber) dengan sampling ~3 FPS.
   - Deteksi wajah ringan menggunakan **OpenCV YuNet (ONNX)** (atau MediaPipe Face Detection), ukuran model kecil (~250 KB), bebas PyTorch.
   - Deteksi scene cut ringan (perbedaan histogram antar frame) agar kamera langsung *snap* saat perpindahan kamera/cut video asli, tanpa efek geser lambat menyeberangi cut.
2. **4 Layout Modes (`ClipEditPlan.layout`)**:
   - `solo_face_track`: Menghitung `crop_keyframes` (`cx`, `cy`, `scale`) mengikuti wajah dominan dengan **EMA smoothing + deadzone** (kamera diam tenang jika pergerakan kecil, bergerak mulus saat subjek bergeser).
   - `podcast_split`: Mendeteksi 2 klaster wajah (kiri & kanan) → menghasilkan dua `split_regions` (`top`, `bottom`) berasio 50:50.
   - `gaming_webcam`: Mendeteksi wajah di sudut layar (pojok kiri/kanan atas/bawah) → menetapkan region webcam untuk bagian atas (35–40%) dan fokus tengah layar/gameplay untuk bagian bawah (60–65%).
   - `blur_fill`: Menyimpan framing penuh `16:9` di tengah dengan latar belakang *gaussian blur* `9:16`.
3. **Auto-Fallback**:
   - Jika `solo_face_track` tidak menemukan wajah pada > 70% frame, fallback otomatis ke `blur_fill` (atau center crop) agar hasil tidak pernah memotong objek penting secara acak.

## Acceptance Criteria
- [ ] Proses analisis vision untuk klip 45 detik selesai dalam < 10 detik di CPU Ryzen 3 dengan RAM < 200 MB.
- [ ] Mode `solo_face_track` menghasilkan `crop_keyframes` halus (tidak jittery) dan langsung snap pada perpindahan scene.
- [ ] Mode `podcast_split`, `gaming_webcam`, dan `blur_fill` menghasilkan koordinat region yang valid (`0.0–1.0` normalized) dan bisa di-override manual oleh user dari Web Editor.
- [ ] Unit test memverifikasi smoothing/deadzone math, scene-cut snapping, dan fallback ke `blur_fill` saat wajah tidak terdeteksi.
