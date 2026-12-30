# Format naskah.json

```json
{
  "judul": "Kopi Paling Cerah",
  "ukuran": "16:9",
  "latar": "gang",
  "waktu": "sore",
  "panggung": { "labu": { "x": -0.84, "pijakan": 0.42 }, "pak-darmo": { "x": 0.7 } },
  "adegan": [
    {
      "bicara": "labu",
      "suara": "01-labu.wav",
      "dialog": "Pak Darmo, kopinya kok gelap banget?",
      "ekspresi": { "labu": "bingung", "pak-darmo": "netral" },
      "gerak": { "labu": "condong", "pak-darmo": "aduk" },
      "kamera": "lebar"
    }
  ]
}
```

| Isian | Pilihan |
| --- | --- |
| `latar` | `gang` (kampung dan gerobak kopi), `studio` (polos) |
| `waktu` | `pagi`, `sore`, `malam` |
| `panggung` | `x` posisi kiri (minus) atau kanan (plus), `pijakan` tinggi kotak kayu untuk karakter pendek |
| `ekspresi` | `netral`, `senang`, `kaget`, `sedih`, `marah`, `bingung` |
| `gerak` | `diam`, `angguk`, `geleng`, `lompat`, `goyang`, `lambai`, `tunjuk`, `aduk`, `garuk`, `angkat-bahu`, `condong`, `mundur` |
| `kamera` | `lebar`, `berdua`, `dekat:labu`, `dekat:pak-darmo` |
| `gerak_kamera` | `dorong` (bawaan), `tarik`, `geser` |
| `pegang` | `{ "pak-darmo": "gelas-kopi" }` |
| `ubah` | perubahan khusus satu adegan: `{ "labu": { "skala": 0.8, "nyala": 1.6 } }` |
| `jeda` | detik hening sebelum dan sesudah dialog, bawaan `[0.2, 0.4]` |

Adegan tanpa dialog: kosongkan `bicara` dan isi `"durasi": 2`.

## Resep cerita 60 sampai 80 detik

- 10 sampai 16 dialog, masing-masing 6 sampai 14 kata.
- Buka dengan pertanyaan atau kejadian aneh, naikkan masalahnya tiga kali, tutup dengan twist.
- Selang-seling kamera: buka `lebar`, reaksi `dekat:...`, sisanya `berdua`.
- Beri reaksi ke pendengar juga, bukan hanya ke yang bicara.
- Jangan pakai gerakan yang sama di dua adegan berurutan untuk karakter yang sama.
