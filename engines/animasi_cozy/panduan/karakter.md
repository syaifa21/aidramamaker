# Format lembar-karakter.json

Satu file berisi semua karakter. Cara tercepat membuat karakter baru: salin karakter yang paling mirip, ganti namanya, lalu ubah bagian demi bagian sambil menjalankan `lembar PROYEK`.

Ukuran memakai satuan bebas: Labu setinggi 1.45, Pak Darmo 1.95. Titik nol ada di lantai, tepat di bawah karakter. `[kanan, atas, depan]`.

| Bagian | Isi |
| --- | --- |
| `nama`, `tentang`, `suara` | identitas dan arahan suara |
| `tinggi`, `skala` | tinggi sampai ujung kepala, dan pembesaran |
| `warna` | daftar warna hex bernama, dipakai oleh bagian lain |
| `badan` | daftar bentuk penyusun (lihat bawah) |
| `kepala.poros` | titik leher. Isi hanya kalau kepala terpisah dari badan. Bentuk dengan `"di": "kepala"` ikut menoleh |
| `wajah` | `pusat` dan `radius` bola wajah, lalu `mata`, `alis`, `mulut`, `pipi`. Posisinya dihitung dari pusat wajah |
| `lengan`, `kaki` | posisi, panjang, tebal, warna. Boleh dihapus kalau karakter tidak punya |
| `nyala` | kekuatan cahaya untuk karakter yang punya bahan `cairan` |

## Bentuk di `badan`

- `bola` ukuran `[lebar, tinggi, tebal]`
- `kapsul` ukuran `[jari-jari, panjang]`
- `silinder` ukuran `[jari-jari atas, bawah, tinggi]`
- `kerucut` ukuran `[jari-jari, tinggi]`
- `cincin` ukuran `[jari-jari, tebal]`
- `kotak` ukuran `[lebar, tinggi, tebal]`, `bulat` untuk sudut tumpul
- `putar` memakai `profil`: garis samping `[jarak dari tengah, tinggi]` dari bawah ke atas, seperti membuat vas
- `gelembung` gelembung naik di dalam cairan

Semua bentuk menerima `posisi`, `putar` (derajat), `warna`, dan `bahan`: `clay` (bawaan), `kain`, `batik` (tambah `motif`), `kaca`, `cairan` (bisa menyala), `logam`, `nyala`.

## Setelah lembar jadi, periksa gambarnya

- Mata dan mulut menempel di wajah, tidak tenggelam dan tidak melayang. Kalau meleset, samakan `wajah.pusat` dan `wajah.radius` dengan bola kepalanya.
- Kaki menyentuh lantai, tangan tidak menembus badan.
- Empat ekspresi di baris bawah jelas bedanya.
- Tidak mirip karakter terkenal.
