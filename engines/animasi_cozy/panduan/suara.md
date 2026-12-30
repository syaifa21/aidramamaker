# Suara dari Google AI Studio

Tulis untuk pengguna, siap salin:

1. **Gaya suara** tiap karakter, ambil dari `suara.gaya` di lembar karakter.
2. **Nama suara** yang disarankan, ambil dari `suara.saran`. Minta pengguna mendengarkan dulu, karena daftar suara bisa berubah.
3. **Teks dialog** sesuai cara di bawah.

## Cara A: satu file per dialog (paling aman)

Satu dialog sekali buat, lalu simpan dengan nama berurutan: `01-labu.wav`, `02-darmo.wav`. Nama file harus sama dengan isian `suara` di naskah.

## Cara B: dua pembicara sekali jalan (lebih cepat)

Hasilnya satu file panjang, jadi perlu dipecah.

```
Bacakan dialog ini. Beri jeda hening sekitar satu detik di antara pembicara.
Labu: Pak Darmo, kopinya kok gelap banget?
Pak Darmo: Lah, namanya juga kopi hitam, Le.
```

Setelah diunggah, jalankan `potong PROYEK rekaman.wav`. Pemecahan menebak batas dialog dari jeda dan panjang kalimat, jadi minta pengguna mendengarkan tiap potongan. Kalau ada yang tertukar, pakai cara A untuk dialog itu.

Belum ada suara tapi ingin melihat gambarnya dulu? `frame` tetap jalan tanpa suara. Untuk uji gerak mulut, pakai `suara-contoh PROYEK`.
