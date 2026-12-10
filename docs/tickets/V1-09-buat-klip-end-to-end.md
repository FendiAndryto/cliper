# V1-09 — Buat Klip dari URL Video hingga MP4 Otomatis

- **Milestone**: V1 (MVP)
- **Status**: `done`
- **Label**: `ready-for-agent`
- **Depends On**: `V1-01`

## Goal

Setelah bootstrap, buktikan satu alur di browser. Pengguna menempel satu URL video YouTube publik, klik **Buat Klip**, lalu mendapat hingga tiga MP4 vertikal yang bisa diputar dan diunduh.

## Scope

1. Validasi URL dan buat project melalui `POST /api/projects/from-url`. Cek metadata dengan `yt-dlp`, lalu kirim URL YouTube publik langsung ke Gemini untuk memilih hingga tiga momen valid dengan skor tertinggi. Untuk tiap momen, ambil segmen video, transkripsikan audio segmen dengan `faster-whisper` lokal, dan render MP4 secara serial dengan FFmpeg. Laporkan kegagalan pengambilan segmen pada tahap **Buat klip & subtitle**. Tampilkan hasil sesuai jumlah momen yang lolos dan tampilkan keadaan kosong bila tidak ada momen yang valid.
2. Gunakan satu preset `1080x1920` dengan framing dasar `blur_fill` dan subtitle. Gunakan koordinat waktu video sumber untuk rentang momen dan waktu mulai dari nol untuk subtitle klip. Batasi waktu subtitle pada durasi klip.
3. Tampilkan progres per tahap di halaman project, dengan tautan pemutaran dan unduhan untuk tiap MP4 yang selesai. Jika job gagal, tampilkan tahap dan pesan kegagalan serta tombol **Coba Lagi** pada project yang sama. Pertahankan hasil yang sudah selesai dan cegah retry menambah duplikat.
4. Jadikan pipeline ini fondasi untuk tiket lanjutan. V1-02 memperluas dukungan URL dan metadata, V1-03 dan V1-04 memperluas transkripsi dan pemilihan momen, V1-05 dan V1-06 memperluas framing dan render, serta V1-07 dan V1-08 memperluas halaman hasil menjadi Web Studio dan editor. Aturan pemetaan waktu setelah jump-cut dan crossfade ditetapkan di V1-06.

## Acceptance Criteria

- [x] Dari browser, satu URL video YouTube publik dengan setidaknya tiga momen valid menghasilkan tepat tiga MP4 dengan satu klik **Buat Klip**. Ketiganya beresolusi `1080x1920` menurut `ffprobe`, bisa diputar dan diunduh, serta dirender satu per satu.
- [x] Sebelum Gemini memilih momen, job hanya mengambil metadata. Gemini menganalisis URL YouTube secara langsung. Setelah analisis, job hanya mengambil media pada rentang terpilih dan memakai audio setiap segmen untuk membuat subtitle. Kegagalan analisis atau pengambilan segmen dilaporkan pada tahap terkait tanpa mengunduh audio atau video sumber penuh.
- [x] Jika hanya ada satu atau dua momen valid, aplikasi menghasilkan sejumlah itu. Jika tidak ada momen valid, aplikasi menjelaskan hasil kosong di halaman project.
- [x] Pada video uji dengan momen yang dimulai di tengah video sumber dan memiliki jeda dalam dialog, subtitle mengikuti audio segmen hingga akhir klip.
- [x] Halaman menunjukkan tahap **Cek video**, **Analisis video**, **Buat klip & subtitle**, dan **Hasil siap**. Uji kegagalan saat render setelah satu hasil tersimpan. **Coba Lagi** melanjutkan project yang sama hingga selesai dengan tepat satu file per klip.
- [x] URL kosong atau tidak valid menampilkan pesan di form. Jika metadata video tidak bisa diakses, job gagal pada tahap **Cek video**.

Diverifikasi end-to-end dengan respons Gemini sungguhan pada video YouTube publik: menghasilkan 3 klip MP4 `1080x1920` valid dengan subtitle sinkron dan tanpa file sementara tersisa.
