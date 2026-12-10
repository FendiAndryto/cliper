# V1-07: Web Studio — Project Input, Live Progress & AI Moment Dashboard

- **Milestone**: V1 (MVP)
- **Status**: `done`
- **Label**: `ready-for-agent`
- **Depends On**: `V1-01`, `V1-04`

## Goal
Membangun antarmuka Web Studio utama untuk memasukkan URL video, memantau progres pipeline AI secara real-time, mengelola API key di Settings, dan meninjau daftar klip hasil kurasi Gemini.

## Scope
1. **Navigation & Layout (Modern Dark Studio)**:
   - Sidebar / header minimalis: Daftar Project tersimpan, tombol **New Project**, status sistem (FFmpeg/encoder badge), dan tombol **Settings**.
2. **New Project Modal / Hero View**:
   - Form **Paste Video URL** (YouTube dan Twitch) dengan tombol **Buat Klip**.
   - Pengaturan cepat sebelum mulai: Target jumlah klip (misal 5 / 8 / 12), rentang durasi klip (`30–60s` default), dan bahasa (Auto / ID / EN).
3. **Live Pipeline Stepper (Real-time SSE/Polling)**:
   - Menampilkan progres *Cek video → Analisis video → Buat klip & subtitle → Hasil siap* untuk YouTube dengan persentase, estimasi/status aktif, dan tombol retry/hapus jika gagal. Framing dan transkripsi subtitle bekerja pada segmen terpilih.
4. **AI Moment Discovery Dashboard**:
   - Grid/List kartu klip hasil Gemini terurut berdasarkan **Viral Score**:
     - Thumbnail klip, durasi, badge **Viral Score** (breakdown: Hook, Pacing, Value), badge tipe konten & layout otomatis.
     - Ringkasan alasan Gemini (*"Why this clip works"*) + tombol copy judul & caption sosmed.
     - Tombol **Open in Editor** dan **Quick Export**.
5. **Settings Drawer / Modal**:
   - Input & validasi **Gemini API Key**, pemilihan model Gemini, pemilihan provider transkripsi (`Local faster-whisper` vs `Groq Whisper`) + input opsional Groq API Key, serta toggle *Multimodal Frame Check*.

## Acceptance Criteria
- [x] User dapat membuat project dari URL video dan memantau progres tanpa refresh halaman, dari pemeriksaan metadata hingga pembuatan klip dan subtitle.
- [x] Daftar klip menampilkan Viral Score breakdown, reasoning, dan tombol aksi dengan kontras WCAG AA dan layout responsif.
- [x] Settings menyimpan konfigurasi dengan feedback jelas (loading, sukses, error) dan menandakan bila Gemini API key belum diatur.
- [x] TypeScript strict (`tsc --noEmit`) dan frontend build lulus bersih.
