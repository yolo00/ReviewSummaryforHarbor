"""Akses data hasil pipeline yang disimpan di branch data-storage.

Di Vercel, dashboard membaca CSV terbaru langsung dari GitHub (raw.githubusercontent.com)
sehingga data baru tampil tanpa deploy ulang. Bila GitHub tidak terjangkau, dipakai
salinan cache terakhir, lalu berkas bawaan deployment.

Environment variable (semuanya opsional):
    DATA_REPO     default "yolo00/ReviewSummaryforHarbor" (repo harus publik)
    DATA_BRANCH   default "data-storage"
    DATA_SOURCE   isi "remote" untuk mencoba pembacaan dari GitHub di komputer lokal
"""
import gzip
import os
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from urllib.parse import quote

# Berkas yang dibuat/diubah pipeline dan disimpan di branch data-storage.
BERKAS_DATA = (
    "data/raw/review_pelabuhan(fix).csv",
    "data/processed/review_processed(fix).csv",
    "data/processed/review_predicted(fix).csv",
    "data/processed/rekap_sentimen_pelabuhan(fix).csv",
    "data/processed/audit_dropped_rows.csv",
    "data/processed/.translate_cache.json",
    "data/scheduler_state.json",
    "data/run_log.csv",
)

TTL_DETIK = 300
TIMEOUT_DETIK = 15
CACHE_DIR = Path(tempfile.gettempdir()) / "harbor-data"

_terakhir_dicek = {}
_kunci = threading.Lock()


def aktif():
    return os.environ.get("VERCEL") == "1" or os.environ.get("DATA_SOURCE") == "remote"


def _url(nama):
    repo = os.environ.get("DATA_REPO", "yolo00/ReviewSummaryforHarbor")
    branch = os.environ.get("DATA_BRANCH", "data-storage")
    return f"https://raw.githubusercontent.com/{repo}/{quote(branch)}/{quote(nama)}"


def _unduh(nama):
    request = urllib.request.Request(_url(nama), headers={"Accept-Encoding": "gzip"})
    with urllib.request.urlopen(request, timeout=TIMEOUT_DETIK) as response:
        isi = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            isi = gzip.decompress(isi)
    return isi


def ambil(nama):
    """Path lokal versi terbaru `nama` dari data-storage, atau None bila tidak tersedia."""
    if nama not in BERKAS_DATA:
        return None
    tujuan = CACHE_DIR / nama
    with _kunci:
        dicek = _terakhir_dicek.get(nama)
        if dicek is None or time.monotonic() - dicek >= TTL_DETIK:
            try:
                isi = _unduh(nama)
                tujuan.parent.mkdir(parents=True, exist_ok=True)
                sementara = tujuan.with_name(tujuan.name + ".tmp")
                sementara.write_bytes(isi)
                os.replace(sementara, tujuan)
            except (OSError, EOFError) as e:
                print(f"Gagal mengambil {nama} dari data-storage: {e}", file=sys.stderr, flush=True)
            _terakhir_dicek[nama] = time.monotonic()  # kegagalan pun tidak diulang tiap request
    return str(tujuan) if tujuan.is_file() else None
