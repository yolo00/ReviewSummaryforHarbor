"""Penjadwal pipeline untuk GitHub Actions (.github/workflows/pembaruan-data.yml).

Logika pipeline tetap di modules/scheduler.py (scraping, preprocessing, analisis).
Modul ini hanya mengurus hal khusus runner GitHub: data disimpan di branch
data-storage, sehingga harus disalin masuk sebelum pipeline dan disalin keluar
sesudahnya. Commit dan push dilakukan oleh workflow.

    python -m modules.github_scheduler pulihkan --data-dir .data-storage
    python -m modules.github_scheduler jalankan [--paksa]
    python -m modules.github_scheduler simpan --data-dir .data-storage
"""
import argparse
import logging
import os
import shutil
import sys
from datetime import timedelta
from pathlib import Path

from modules import scheduler
from modules.data_store import BERKAS_DATA

ROOT = Path(__file__).resolve().parent.parent
# Cron harian bisa terlambat atau sedikit lebih cepat dari selang waktu penuh.
# Tanpa toleransi, jadwal 3 hari akan sering mundur menjadi 4 hari.
TOLERANSI = timedelta(hours=12)


def _salin(asal, tujuan, daftar):
    jumlah = 0
    for nama in daftar:
        sumber = asal / nama
        if sumber.is_file():
            (tujuan / nama).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(sumber, tujuan / nama)
            jumlah += 1
    return jumlah


def pulihkan(data_dir):
    """Timpa data bawaan branch main dengan data terakhir dari data-storage."""
    return _salin(Path(data_dir), ROOT, BERKAS_DATA)


def simpan(data_dir):
    """Salin hasil pipeline ke data-storage. vercel.json ikut agar push tidak memicu deploy."""
    return _salin(ROOT, Path(data_dir), (*BERKAS_DATA, "vercel.json"))


def jalankan(paksa=False):
    """Return exit code: 0 berhasil atau belum waktunya, 1 gagal."""
    os.chdir(ROOT)  # path pada scheduler bersifat relatif terhadap root proyek
    if not paksa and not scheduler._sudah_waktunya(toleransi=TOLERANSI):
        print("Belum waktunya.")
        return 0
    berhasil, pesan = scheduler.jalankan_pembaruan()
    print(("OK: " if berhasil else "GAGAL: ") + pesan)
    return 0 if berhasil else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description="Penjadwal pipeline di GitHub Actions.")
    parser.add_argument("perintah", choices=("pulihkan", "jalankan", "simpan"))
    parser.add_argument("--data-dir", help="folder checkout branch data-storage")
    parser.add_argument("--paksa", action="store_true", help="abaikan jadwal 3 hari")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

    if args.perintah == "jalankan":
        return jalankan(args.paksa)
    if not args.data_dir or not Path(args.data_dir).is_dir():
        parser.error("--data-dir harus berisi folder checkout data-storage")
    aksi = pulihkan if args.perintah == "pulihkan" else simpan
    print(f"{args.perintah}: {aksi(args.data_dir)} berkas.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
