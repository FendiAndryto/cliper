# Cliper

Tempel URL video YouTube publik untuk membuat hingga tiga klip MP4 vertikal dengan subtitle.

Cliper memeriksa metadata video, lalu Gemini menganalisis URL YouTube secara langsung untuk memilih momen. Cliper hanya mengambil rentang video yang terpilih, membuat subtitle dari audio tiap segmen dengan Whisper lokal, dan merendernya menjadi MP4.

## Setup di Device Baru (Windows)

Pastikan sudah terpasang:
- **Git** (`winget install Git.Git`)
- **uv** (`winget install astral-sh.uv`)
- **Node.js LTS** (`winget install OpenJS.NodeJS.LTS`)
- **FFmpeg** dengan `ffprobe` serta filter `subtitles` (`libass`) (`winget install Gyan.FFmpeg`). Jika berada di folder khusus, set `CLIPER_FFMPEG` dan `CLIPER_FFPROBE` ke path lengkap kedua executable.

Clone dan jalankan dengan launcher satu perintah (otomatis install dependency frontend, Remotion renderer, dan Python):

```powershell
git clone https://github.com/FendiAndryto/cliper.git
cd cliper
.\run.ps1
```

Untuk update kode di kemudian hari:

```powershell
git pull
.\run.ps1 -RebuildFrontend
```

### macOS / Linux

```bash
git clone https://github.com/FendiAndryto/cliper.git
cd cliper
chmod +x run.sh
./run.sh
```

Atau jalankan manual:

```powershell
npm.cmd --prefix frontend ci
npm.cmd --prefix frontend run build
npm.cmd --prefix renderer-remotion ci
uv sync --project backend
uv run --project backend uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```

Buka `http://127.0.0.1:8000`, masukkan API key Gemini di **Pengaturan**, lalu tempel URL dan klik **Buat Klip**. Model default adalah `gemini-2.5-flash` dan bisa diganti di Pengaturan. Whisper lokal mengunduh model `base` saat pertama kali digunakan. Proyek, pengaturan, dan hasil render tersimpan di `data/` secara default. Jalankan satu proses server per folder data agar antrean tetap serial.

## Verifikasi

```powershell
Set-Location backend
uv run pytest
```
