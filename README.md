# Multi-Agent AI Video Series Studio (Windows Native Desktop)

Aplikasi desktop native Windows berbasis **Python + CustomTkinter** (tanpa browser/web server) untuk memproduksi serial video AI secara multi-agent dengan fitur utama **Talent Bank (Database Aktor Permanen)**.

## Fitur Utama
- **Talent Bank Permanen (`talent_bank/{actor_id}/`)**: Simpan profil aktor (`profile.json`), referensi wajah utama (`front.png`), referensi tubuh/outfit (`full_body.png`), `visual_anchor`, `default_outfit`, dan `voice_id` satu kali lalu pakai ulang lintas serial & episode.
- **Tema Tersimpan (Preset) & Auto-Generate Prompt (`database.db`)**: Tersedia tema bawaan siap pakai (**Presenter AI**, **Drama AI**, **Info Fakta Unik AI**, **Review & Promosi AI**, **Misteri & Horor AI**) plus tombol **Auto-Generate Ide & Prompt** per tema dan simpan/hapus tema kustom.
- **Pipeline Multi-Agent 4 Tahap + Hemat Token & Paralel (Cukup 1 API Key)**:
  1. **Agent 1 — Showrunner (`agents/showrunner.py`)**: Prompt padat tanpa duplikasi skema JSON + `thinking_level="low"`, memaksa *hook 3 detik pertama* & pilihan **Audio Mode per scene** (`TTS Voiceover` vs `Native Lip-Sync`).
  2. **Agent 2 — Director (`agents/director.py`)**: Mode **Hemat Token (0 Token LLM by default, `DIRECTOR_USE_LLM=False`)** yang menyusun `image_prompt` & `video_prompt` secara deterministik dengan injeksi `visual_anchor`, `default_outfit`, arahan tema, dan mode audio.
  3. **Agent 3 — Producer (`agents/producer.py`)**: Eksekusi paralel aman (`PRODUCER_MAX_WORKERS=2`), **Auto-Retry (exponential backoff untuk 429)**, serta **Resume Mode (`skip_existing`)** agar tidak membayar ulang scene yang sudah jadi.
  4. **FFmpeg Social Export (`core/video_editor.py`) + Agent 4 Social Packager (`agents/social_packager.py`)**:
     - **Subtitle ASS Safe-Zone gaya Reels/TikTok** (potongan 3–5 kata, aman dari tombol UI bawah/kanan) + file `.srt` untuk YouTube CC.
     - **BGM Auto-Ducking (`sidechaincompress`)** bebas hak cipta per tema (atau file kustom di `assets/bgm/`) + **Loudness Normalization `-14 LUFS`**.
     - **Transisi Halus (`xfade` + `acrossfade`)**, **Watermark Channel**, dan **Dual-Format Export** (`16:9` YouTube + `9:16` TikTok/IG Reels/FB Reels/YT Shorts sekaligus).
     - **Auto Social Pack (`social_pack.json`) + 2 Thumbnail (`thumbnail_16x9.png` & `cover_9x16.png`)**, tombol **1-Klik Copy** untuk YouTube/TikTok/IG/FB, dan pengingat kepatuhan label **AI Disclosure**.
- **Riwayat Proyek SQLite (`database.db`)**: Pantau seluruh episode, muat ulang proyek ke studio, buka folder proyek, atau putar langsung `final_output.mp4` di pemutar video bawaan Windows.
- **Mode Pengembangan `MOCK_MODE=True`**: Uji seluruh alur gratis tanpa saldo API.

## Prasyarat (Windows 10/11)
1. **Python 3.11+** (centang *Add Python to PATH* saat instalasi).
2. **FFmpeg** tersedia di `PATH` Windows:
   ```powershell
   winget install Gyan.FFmpeg
   ```
   Verifikasi di PowerShell baru:
   ```powershell
   ffmpeg -version
   ```

## Instalasi & Menjalankan Aplikasi

### Cara Cepat (Rekomendasi)
Cukup klik dua kali **`start.bat`** (atau jalankan `.\start.bat` di PowerShell/CMD). Script ini otomatis:
1. Membuat virtual environment `.venv` bila belum ada.
2. Menginstall dependensi dari `requirements.txt`.
3. Menyalin `.env.example` menjadi `.env` (default `MOCK_MODE=True`).
4. Memeriksa `ffmpeg` lalu membuka aplikasi desktop.

### Cara Manual (PowerShell)
```powershell
# 1. Buat & aktifkan virtual environment
python -m venv .venv
.\.venv\Scripts\Activate.ps1

# 2. Install dependensi
pip install -r requirements.txt

# 3. Salin konfigurasi lingkungan (default MOCK_MODE=True)
copy .env.example .env

# 4. Jalankan aplikasi desktop
python main.py
```

## Beralih ke Mode Live API
Edit file `.env`:
```env
MOCK_MODE=False
GEMINI_API_KEY=your_gemini_api_key_here
```
Model default yang digunakan melalui SDK `google-genai` (Interactions API):
- Showrunner & Director: `gemini-helium`
- First-Frame Image Gen (dengan foto referensi aktor): `gemini-nano-banana-2.1` (atau `gemini-nano-banana-3` pada paid tier)
- Image-to-Video (I2V): `gemini-omni-1.2-flash`
- Text-to-Speech: `gemini-3.8-flash-tts` (atau isi `ELEVENLABS_API_KEY` untuk Voice ID ElevenLabs)

## Menjalankan Pengujian Otomatis
```powershell
python -m unittest discover -s tests -v
```
