# Kalau ada masalah

| Yang terjadi | Yang dilakukan |
| --- | --- |
| "Alat belum lengkap" | Minta izin, lalu `cek --pasang`. Ini mengunduh ffmpeg dari PyPI atau Chromium (sekitar 76 MB) dari npm. |
| Unduhan gagal | Pengguna membuka Settings > Capabilities, lalu menyalakan izin jaringan. Di akun kantor, adminnya yang mengatur. |
| "BELUM SELESAI" | Normal. Jalankan perintah yang sama lagi. |
| Perintah diputus di tengah | Jalankan lagi dengan `--batas 60` supaya tiap jalan lebih pendek. |
| Render terlalu lama | `--hemat`: 15 gambar per detik dari 720p yang dibesarkan ke 1080p. Gerakannya sedikit patah seperti stop motion. |
| Batas pemakaian habis | Setelah batasnya kembali, ketik "lanjutkan" di chat yang sama. Kalau file kerjanya ternyata hilang, unggah lagi naskah, lembar karakter, dan suara. |
| Render satu per satu | `render PROYEK --adegan 3`, ulangi per adegan. Setelah semua ada, `render PROYEK` menggabungkannya. |
| Mulut tidak pas | Pastikan file suara tidak berisi musik, dan nama filenya sesuai urutan dialog. |
| Karakter terpotong di tepi | Ganti `kamera` ke `lebar`, atau dekatkan nilai `x` ke 0. |
