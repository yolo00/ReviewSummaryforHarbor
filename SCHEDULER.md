# Penjadwalan pipeline (GitHub Actions + Vercel)

```
GitHub Actions (tiap hari memeriksa, menjalankan tiap 3 hari)
  └─ scraping → preprocessing → analisis sentimen
       └─ commit ke branch data-storage
                └─ dashboard di Vercel membaca CSV terbaru dari branch tersebut
```

## Berkas

| Berkas | Fungsi |
| --- | --- |
| `.github/workflows/pembaruan-data.yml` | Jadwal cron, menjalankan pipeline, commit dan push |
| `modules/github_scheduler.py` | Menyalin data dari/ke `data-storage` dan memeriksa jadwal |
| `modules/scheduler.py` | Urutan pipeline dan status (dipakai juga di komputer lokal) |
| `modules/data_store.py` | Daftar berkas data dan pembacaan data untuk Vercel |
| `vercel.json` | Mencegah deploy saat ada commit ke `data-storage` (harus ada di kedua branch) |

## Menjalankan manual

GitHub → **Actions** → **Pembaruan data ulasan** → **Run workflow**. Centang `paksa`
untuk menjalankan tanpa menunggu 3 hari.

## Bila scraping gagal

- `data/run_log.csv` di `data-storage` mencatat `diagnosa` target gagal pertama.
- Halaman run di tab Actions menyediakan artifact `debug-scraper` berisi screenshot dan HTML.
- Di runner, Chrome berjalan di layar virtual (`xvfb-run`), bukan headless.

## Perilaku jadwal

- Cron berjalan pukul 01.17 WIB. GitHub dapat menundanya.
- Pipeline berjalan bila sudah 3 hari sejak keberhasilan terakhir. Bila gagal,
  dicoba lagi pada jadwal harian berikutnya.
- Status terakhir ada di `data/scheduler_state.json` pada branch `data-storage`.
- Jadwal hanya berjalan dari branch default (`main`). Pada repo publik, GitHub
  menonaktifkan jadwal setelah 60 hari tanpa aktivitas; aktifkan lagi dari tab Actions.

## Model

Pelatihan model tetap manual. Ambil data terbaru, latih, lalu commit model ke `main`:

```
git fetch origin
git checkout origin/data-storage -- data/raw data/processed
```

## Vercel

Production Branch tetap `main`. Tidak perlu database atau variabel tambahan.
`DATA_REPO` dan `DATA_BRANCH` hanya diisi bila repo atau nama branch berubah, dan
repo harus publik agar CSV dapat dibaca tanpa token.
