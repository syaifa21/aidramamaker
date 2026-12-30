@echo off
setlocal enabledelayedexpansion
chcp 65001 >nul
title AI Video Series Studio — Launcher

cd /d "%~dp0"

echo ============================================================
echo   Multi-Agent AI Video Series Studio (Windows Desktop)
echo ============================================================
echo.

:: 1. Cari Python 3.11+ (prioritaskan py launcher, lalu python)
set "PYTHON_CMD="
where py >nul 2>&1
if %errorlevel%==0 (
    py -3 --version >nul 2>&1
    if %errorlevel%==0 set "PYTHON_CMD=py -3"
)
if not defined PYTHON_CMD (
    where python >nul 2>&1
    if %errorlevel%==0 (
        python --version >nul 2>&1
        if %errorlevel%==0 set "PYTHON_CMD=python"
    )
)

if not defined PYTHON_CMD (
    echo [ERROR] Python 3.11+ belum terpasang atau tidak ditemukan di PATH.
    echo         Silakan install dari https://www.python.org/downloads/
    echo         dan pastikan mencentang "Add Python to PATH".
    echo.
    pause
    exit /b 1
)

:: 2. Buat virtual environment (.venv) jika belum ada
set "VENV_PY=%~dp0.venv\Scripts\python.exe"
set "NEED_INSTALL=0"

if not exist "%VENV_PY%" (
    echo [1/4] Membuat virtual environment ^(.venv^)...
    %PYTHON_CMD% -m venv ".venv"
    if errorlevel 1 (
        echo [ERROR] Gagal membuat virtual environment .venv.
        pause
        exit /b 1
    )
    set "NEED_INSTALL=1"
)

:: 3. Pastikan dependensi terpasang
if "!NEED_INSTALL!"=="0" (
    "%VENV_PY%" -c "import customtkinter, PIL, pydantic, dotenv, requests, google.genai" >nul 2>&1
    if errorlevel 1 set "NEED_INSTALL=1"
)

if "!NEED_INSTALL!"=="1" (
    echo [2/4] Menginstall dependensi dari requirements.txt...
    "%VENV_PY%" -m pip install --upgrade pip >nul 2>&1
    "%VENV_PY%" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo [ERROR] Gagal menginstall dependensi. Periksa koneksi internet Anda.
        pause
        exit /b 1
    )
) else (
    echo [2/4] Dependensi Python sudah siap.
)

:: 4. Salin .env.example ke .env otomatis jika belum ada (default MOCK_MODE=True)
if not exist ".env" (
    if exist ".env.example" (
        echo [3/4] Membuat file .env dari .env.example ^(MOCK_MODE=True^)...
        copy /Y ".env.example" ".env" >nul
    )
) else (
    echo [3/4] Konfigurasi .env ditemukan.
)

:: 5. Cek ketersediaan FFmpeg (peringatan non-blocking)
where ffmpeg >nul 2>&1
if errorlevel 1 (
    echo [PERINGATAN] FFmpeg belum terdeteksi di PATH Windows.
    echo              Fitur render video membutuhkan FFmpeg.
    echo              Install cepat via PowerShell: winget install Gyan.FFmpeg
    echo.
)

:: 6. Jalankan aplikasi desktop
echo [4/4] Membuka AI Video Series Studio...
echo.
"%VENV_PY%" main.py
set "APP_EXIT=%errorlevel%"

if not "%APP_EXIT%"=="0" (
    echo.
    echo [ERROR] Aplikasi berhenti dengan kode error %APP_EXIT%.
    pause
    exit /b %APP_EXIT%
)

endlocal
exit /b 0
