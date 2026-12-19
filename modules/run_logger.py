"""Pencatatan riwayat eksekusi pipeline (scraping, preprocessing, training).

Satu baris per eksekusi ditambahkan ke  data/run_log.csv  (root folder data).
Kolom: tanggal_waktu, proses, perintah, status, durasi_detik, hasil, pesan
  - hasil : ringkasan hasil dalam JSON (mis. {"f1_macro": 0.71, "baris_keluar": 2700})
  - status: berhasil | gagal | dihentikan

Pakai langsung (tanpa context manager):
    log = RunLog("training", "train SVM")
    ...
    log.finish("berhasil", hasil={"f1_macro": 0.71, "accuracy": 0.74})

Atau dengan context manager (status otomatis 'gagal' bila ada exception dan
'dihentikan' bila Ctrl+C):
    with RunLog("scraping", "scrape Sekupang") as log:
        ...
        log.hasil["jumlah_ulasan"] = 312

Pengaturan lewat environment variable:
    RUN_LOG_DIR=<folder>   ganti folder log (default: data)
    RUN_LOG_DISABLE=1      matikan pencatatan (mis. untuk eksekusi terjadwal)

Pencatatan TIDAK PERNAH menggagalkan proses utama: kalau file log tidak bisa
ditulis (mis. sedang dibuka di Excel), cukup muncul peringatan di stderr.
"""
import csv
import json
import os
import sys
import time
from datetime import datetime

LOG_DIR = os.environ.get("RUN_LOG_DIR", "data")
LOG_FILENAME = "run_log.csv"
COLUMNS = ["tanggal_waktu", "proses", "perintah", "status",
           "durasi_detik", "hasil", "pesan"]
MAX_MESSAGE_CHARS = 2000


def log_disabled():
    return os.environ.get("RUN_LOG_DISABLE", "0") == "1"


def _json_default(obj):
    # numpy / pandas scalar -> tipe Python biasa; lainnya -> string
    if hasattr(obj, "item"):
        try:
            return obj.item()
        except Exception:
            pass
    return str(obj)


class RunLog:
    def __init__(self, proses, perintah, path=None, enabled=True):
        self.proses = str(proses)
        self.perintah = " ".join(str(perintah).split())
        self.path = path or os.path.join(LOG_DIR, LOG_FILENAME)
        self.enabled = bool(enabled) and not log_disabled()
        self.hasil = {}
        self.pesan = ""
        self.started_at = datetime.now()
        self._t0 = time.monotonic()
        self._written = False

    # -- context manager ---------------------------------------------------
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        if exc_type is None:
            self.finish("berhasil", self.hasil, self.pesan)
        elif issubclass(exc_type, KeyboardInterrupt):
            self.finish("dihentikan", self.hasil, self.pesan)
        else:
            self.finish("gagal", self.hasil, f"{exc_type.__name__}: {exc}")
        return False  # exception tetap diteruskan

    # -- tulis satu baris --------------------------------------------------
    def finish(self, status, hasil=None, pesan=""):
        if not self.enabled or self._written:
            return
        self._written = True
        row = {
            "tanggal_waktu": self.started_at.strftime("%Y-%m-%d %H:%M:%S"),
            "proses": self.proses,
            "perintah": self.perintah,
            "status": status,
            "durasi_detik": round(time.monotonic() - self._t0, 1),
            "hasil": json.dumps(hasil or {}, ensure_ascii=False,
                                default=_json_default),
            "pesan": " ".join(str(pesan or "").split())[:MAX_MESSAGE_CHARS],
        }
        try:
            folder = os.path.dirname(self.path)
            if folder:
                os.makedirs(folder, exist_ok=True)
            is_new = (not os.path.isfile(self.path)
                      or os.path.getsize(self.path) == 0)
            # BOM hanya di awal file baru agar Excel membaca UTF-8 dengan benar
            with open(self.path, "a", newline="",
                      encoding="utf-8-sig" if is_new else "utf-8") as f:
                writer = csv.DictWriter(f, fieldnames=COLUMNS)
                if is_new:
                    writer.writeheader()
                writer.writerow(row)
        except Exception as e:
            print(f"⚠️  Gagal menulis log eksekusi ({self.path}): {e}",
                  file=sys.stderr, flush=True)
