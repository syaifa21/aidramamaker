---
name: animasi-cozy
description: Membuat video animasi 3D pendek bergaya clay dari naskah dan file suara, dengan karakter buatan sendiri (contoh bawaan Labu dan Pak Darmo). Pakai skill ini saat pengguna mengetik /animasi-cozy, atau minta lembar karakter 3D, ide cerita dan naskah animasi, arahan suara untuk Google AI Studio, cek frame, render MP4, atau revisi satu adegan animasi 3D.
---

# Animasi Cozy

Naskah + suara masuk, video animasi 3D (MP4) keluar. Jawab dengan bahasa Indonesia yang santai, tanpa istilah teknis.

## Aturan utama

1. **Gaya:** boneka clay, cahaya hangat, karakter orisinal. Jangan meniru karakter atau merek yang sudah ada.
2. **Ukuran:** MP4 16:9, 1080p, 30 fps, 60 sampai 80 detik. Versi 9:16 dibuat dari naskah yang sama.
3. **Adegan:** satu dialog = satu adegan. Panjang adegan mengikuti panjang suaranya.
4. **Mulut:** terbuka mengikuti volume suara. Kamera selalu bergerak pelan.
5. **Karakter:** semua ciri ada di `lembar-karakter.json`. Lembar yang sama = karakter yang sama di setiap video.
6. **Cek dulu:** kirim 3 gambar contoh dan tunggu "oke" sebelum render penuh.

## Langkah kerja

Semua perintah: `python3 skrip/cozy.py ...` dari folder skill ini. `PROYEK` adalah satu folder kerja per video.

1. **Siapkan.** Jalankan `cek`. Kalau ada alat yang kurang, jelaskan singkat, minta izin, lalu `cek --pasang`. Buat proyek dengan `contoh PROYEK`.
2. **Karakter.** Pakai lembar yang diberikan pengguna. Kalau bentuknya masih tulisan biasa, ubah dulu ke format di `panduan/karakter.md`. Jalankan `lembar PROYEK`, lihat gambarnya, lalu kirim gambar, `pratinjau.html`, dan `lembar-karakter.json` untuk disimpan pengguna.
3. **Cerita.** Beri 5 ide lucu khas Indonesia, maksimal 2 karakter, ada twist di akhir. Setelah dipilih, tulis `naskah.json` sesuai `panduan/naskah.md`, dan tampilkan naskahnya dalam tabel.
4. **Suara.** Beri teks siap salin untuk Google AI Studio beserta gaya suaranya (lihat `panduan/suara.md`). Pengguna mengunggah satu file per dialog (`01-labu.wav`, `02-darmo.wav`), atau satu rekaman berisi semua dialog yang dipecah dengan `potong PROYEK rekaman.wav`.
5. **Cek gambar.** `frame PROYEK 1 3 akhir`. Lihat sendiri setiap gambar, perbaiki yang janggal, baru kirim ke pengguna bersama perkiraan lama render. Tunggu persetujuan.
6. **Render.** `render PROYEK`. Kalau muncul "BELUM SELESAI", jalankan perintah yang sama lagi sampai "SELESAI". Kabari persentasenya. Kalau perkiraannya lebih dari 15 menit, tawarkan `--hemat`.
7. **Kirim** MP4-nya. Sarankan musik dan subtitle ditambahkan di CapCut.

## Kalau pengguna bilang...

- **"Lanjutkan"**: jalankan `render PROYEK` lagi. Bagian yang sudah jadi tidak diulang.
- **"Ubah adegan 3 saja"**: ubah hanya adegan itu di `naskah.json`, misalnya `"ubah": {"labu": {"skala": 0.8, "nyala": 1.6}}`. Cek dengan `frame PROYEK 3`, lalu `render PROYEK`. Adegan lain dipakai ulang. Jangan ubah lembar karakter untuk revisi satu adegan, karena itu mengubah semua adegan.
- **"Buat versi Shorts"**: `render PROYEK --ukuran 9:16`.
- **Ada yang gagal**: buka `panduan/masalah.md`.

Jangan mengaku sudah selesai sebelum muncul "SELESAI" dan kamu sudah melihat beberapa gambar dari hasilnya.
