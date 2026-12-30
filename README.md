# Multi-Agent AI Video Series Studio (Windows Native Desktop)

Aplikasi desktop native Windows berbasis **Python + CustomTkinter** (tanpa browser/web server) untuk memproduksi serial video AI secara multi-agent dengan fitur utama **Talent Bank (Database Aktor Permanen)**.

## Fitur Utama
- **Talent Bank Permanen (`talent_bank/{actor_id}/`)**: Simpan profil aktor (`profile.json`), referensi wajah utama (`front.png`), referensi tubuh/outfit (`full_body.png`), `visual_anchor`, `default_outfit`, dan `voice_id` satu kali lalu pakai ulang lintas serial & episode.
- **Tema Tersimpan (Preset) & 7 Pilihan Style Visual**:
  - Tema bawaan di `database.db`: **Presenter AI**, **Drama AI**, **Info Fakta Unik AI**, **Review & Promosi AI**, **Misteri & Horor AI** + tombol **Auto-Generate Ide & Prompt** & tema kustom.
  - 7 Style Visual siap pakai (bisa digabung dengan tema mana saja): **Realistis Manusia**, **2D Realistis**, **2D Kartun Komik**, **2D Kartun Nusantara (Chibi Diorama)**, **2D Chibi Flat (Minimalis)**, **2D Lego**, dan **2D Roblox**.
- **Pipeline Multi-Agent + Auto-QC Critic & Paralel (Cukup 1 API Key)**:
  1. **Agent 1 — Showrunner (`agents/showrunner.py`)**: Prompt padat tanpa duplikasi skema JSON + `thinking_level="low"`, *hook 3 detik pertama*, & pilihan **Audio Mode per scene** (`TTS Voiceover` vs `Native Lip-Sync`).
  2. **Agent 2 — Director (`agents/director.py`)**: Mode **Hemat Token (0 Token LLM by default, `DIRECTOR_USE_LLM=False`)** yang menyusun `image_prompt` & `video_prompt` dengan injeksi `visual_anchor`, `default_outfit`, style visual, dan mode audio.
  3. **Agent 3 — Producer (`agents/producer.py`) + Agent Critic Auto-QC (`agents/critic.py`)**:
     - Eksekusi paralel aman (`PRODUCER_MAX_WORKERS=2`), **Auto-Retry exponential backoff** di semua agent LIVE, **Resume Mode (`skip_existing`)**, dan pembersihan otomatis file sementara Gemini Files API.
     - **Agent Critic Auto-QC**: Menilai setiap First-Frame (`1–5`) untuk kemiripan wajah, anatomi & style, lalu otomatis meregenerasi frame yang skornya `< 4` sebelum membuang kredit Video I2V.
  4. **FFmpeg Social Export (`core/video_editor.py`) + Agent 4 Social Packager (`agents/social_packager.py`)**:
     - **Subtitle ASS Safe-Zone** dengan 2 gaya viral: **Putih Tebal Viral** (2–3 kata, outline tebal) & **Kuning Reels Pop** (3–5 kata) + file `.srt` YouTube CC.
     - **Mode Maskot PiP Komentator**: Overlay karakter Talent Bank (atau PNG transparan kustom) di pojok kanan bawah Safe Zone lengkap dengan animasi mengayun halus (*breathing bounce*).
     - **Before/After Split-Screen Showcase (`final_split_showcase.mp4` 9:16)**: Atas = First-Frame statis (`GAMBAR DIAM`), Bawah = Video I2V bergerak (`JADINYA`) — siap viral untuk TikTok/Reels/Shorts!
     - **BGM Auto-Ducking (`sidechaincompress`)** bebas hak cipta per tema + **Loudness Normalization `-14 LUFS`**, **Transisi `xfade`**, **Watermark Channel**, dan **Dual-Format Export** (`16:9` + `9:16`).
     - **Auto Social Pack (`social_pack.json`) + 2 Thumbnail Gaya Editorial Majalah (`thumbnail_16x9.png` & `cover_9x16.png`)**, tombol **1-Klik Copy**, dan pengingat **AI Disclosure**.
- **Riwayat Proyek SQLite (`database.db`)**: Pantau seluruh episode, muat ulang proyek ke studio, buka folder, atau putar langsung video Utama, Dual-Format (`9:16`/`16:9`), dan Split-Screen di Windows Player.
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
