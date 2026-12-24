"""Integrasi penjadwal Vercel dan penyimpanan hasil di PostgreSQL."""

import json
import hashlib
import csv
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone


PROJECT_ROOT = Path(__file__).resolve().parent
STATE = "data/scheduler_state.json"
PROGRESS = "data/scheduler_progress.json"
RAW = "data/raw/review_pelabuhan(fix).csv"
MODEL = "data/models/svm_pipeline.pkl"
PROCESSED = "data/processed/review_processed(fix).csv"
PREDICTED = "data/processed/review_predicted(fix).csv"
RECAP = "data/processed/rekap_sentimen_pelabuhan(fix).csv"
AUDIT = "data/processed/audit_dropped_rows.csv"
CACHE = "data/processed/.translate_cache.json"
PREPROCESS_BATCH_ROWS = 100
BUILD_PROCESSED = "data/processed/.scheduler_build_review_processed.csv"
BUILD_AUDIT = "data/processed/.scheduler_build_audit_dropped_rows.csv"
BUILD_FILES = (BUILD_PROCESSED, BUILD_AUDIT)
FILES = (
    STATE, PROGRESS, RAW, PROCESSED, PREDICTED, RECAP, AUDIT, CACHE,
    BUILD_PROCESSED, BUILD_AUDIT,
    "data/run_log.csv",
)
WEB_FILES = (RAW, PREDICTED, PROCESSED)
JAKARTA = timezone(timedelta(hours=7))


def is_vercel_production():
    return os.environ.get("VERCEL") == "1" and os.environ.get("VERCEL_ENV") == "production"


def _connect():
    url = os.environ.get("DATABASE_URL", "").strip()
    if not url:
        raise RuntimeError("DATABASE_URL belum diatur untuk penyimpanan jadwal.")
    import psycopg
    return psycopg.connect(url, autocommit=True, connect_timeout=10)


def _ensure_table(conn):
    # Pembuatan tabel pertama kali diserialkan antar eksekusi.
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(710346102)")
        conn.execute("""CREATE TABLE IF NOT EXISTS pbl_scheduler_files (
            name text PRIMARY KEY, contents bytea NOT NULL,
            modified_at double precision NOT NULL
        )""")


def read_dashboard_files():
    """Ambil hasil tersimpan untuk dashboard, atau gunakan berkas bawaan sebelum run pertama."""
    if not os.environ.get("DATABASE_URL", "").strip():
        return {}
    with _connect() as conn:
        exists = conn.execute("SELECT to_regclass('pbl_scheduler_files')").fetchone()[0]
        if not exists:
            return {}
        rows = conn.execute(
            "SELECT name, contents FROM pbl_scheduler_files WHERE name = ANY(%s)",
            (list(WEB_FILES),),
        ).fetchall()
    return {name: bytes(contents) for name, contents in rows}


def _restore_files(conn, work):
    rows = conn.execute("SELECT name, contents, modified_at FROM pbl_scheduler_files").fetchall()
    stored = {name: (bytes(contents), modified_at) for name, contents, modified_at in rows
              if name in FILES}
    for name in (*FILES, MODEL):
        destination = work / name
        if name in stored:
            contents, modified_at = stored[name]
        else:
            source = PROJECT_ROOT / name
            if not source.is_file():
                continue
            contents, modified_at = source.read_bytes(), source.stat().st_mtime
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(contents)
        os.utime(destination, (modified_at, modified_at))


def _read_json(conn, name):
    row = conn.execute("SELECT contents FROM pbl_scheduler_files WHERE name = %s", (name,)).fetchone()
    source = PROJECT_ROOT / name
    try:
        contents = bytes(row[0]) if row else source.read_bytes() if source.is_file() else b"{}"
        state = json.loads(contents)
        return state if isinstance(state, dict) else {}
    except ValueError:
        return {}


def _save_files(conn, work, names):
    for name in names:
        path = work / name
        if path.is_file():
            conn.execute("""INSERT INTO pbl_scheduler_files (name, contents, modified_at)
                VALUES (%s, %s, %s) ON CONFLICT (name) DO UPDATE
                SET contents = EXCLUDED.contents, modified_at = EXCLUDED.modified_at""",
                (name, path.read_bytes(), path.stat().st_mtime))


def _write_json(work, name, data):
    path = work / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def _work_json(work, name):
    try:
        result = json.loads((work / name).read_text(encoding="utf-8"))
        return result if isinstance(result, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def _record_result(work, success, message, count=0):
    state = _work_json(work, STATE)
    state.update(terakhir_percobaan=datetime.now(JAKARTA).strftime("%Y-%m-%d %H:%M:%S"),
                 sukses=success, hasil_terakhir=message, ulasan_baru=count)
    if success:
        state["terakhir_dijalankan"] = state["terakhir_percobaan"]
        state["baris_terproses"] = _review_count(work)
    _write_json(work, STATE, state)


def _raw_digest(work):
    path = work / RAW
    return hashlib.sha256(path.read_bytes()).digest() if path.is_file() else None


def _review_count(work):
    try:
        with (work / RAW).open(encoding="utf-8-sig", newline="") as f:
            return max(0, sum(1 for _ in csv.reader(f)) - 1)
    except FileNotFoundError:
        return 0


def _run_step(work, env, phase, index, timeout):
    try:
        result = subprocess.run(
            [sys.executable, "-m", "cloud_worker", phase, str(index)],
            cwd=work, env=env, capture_output=True, text=True,
            encoding="utf-8", errors="replace", timeout=timeout, check=False,
        )
    except subprocess.TimeoutExpired:
        return False, "Tahap melewati batas waktu eksekusi."
    for line in reversed(result.stdout.splitlines()):
        if line.startswith("PBL_WORKER_RESULT="):
            data = json.loads(line.partition("=")[2])
            return bool(data["success"]) and result.returncode == 0, str(data["message"])[:700]
    message = (result.stderr or result.stdout).strip().splitlines()
    return False, (message[-1][:700] if message else "Tahap berhenti tanpa pesan.")


def _advance(work):
    from modules.scheduler import _parse_waktu, _sudah_waktunya
    from modules.scraper import PELABUHAN

    state = _work_json(work, STATE)
    progress = _work_json(work, PROGRESS)
    saved = set()
    now = datetime.now(JAKARTA).replace(tzinfo=None)
    if not progress.get("aktif"):
        if not _sudah_waktunya(now, state):
            return True, "Belum waktunya.", saved
        raw_path, predicted_path, processed_path = work / RAW, work / PREDICTED, work / PROCESSED
        process_needed = (not processed_path.is_file() or
                          (predicted_path.is_file() and raw_path.is_file() and
                           raw_path.stat().st_mtime > predicted_path.stat().st_mtime))
        progress = {
            "aktif": True, "fase": "scrape", "target": 0,
            "daftar": [target["url"] for targets in PELABUHAN.values() for target in targets],
            "perlu_proses": process_needed,
            "perlu_analisis": not predicted_path.is_file() or process_needed,
            "jumlah_awal": _review_count(work),
            "baris_terproses_awal": state.get("baris_terproses", _review_count(work) if not process_needed else 0),
        }
    elif state.get("sukses") is False:
        last_attempt = _parse_waktu(state.get("terakhir_percobaan"))
        if last_attempt and now - last_attempt < timedelta(hours=6):
            return True, "Menunggu jeda percobaan ulang.", saved

    targets = [target["url"] for group in PELABUHAN.values() for target in group]
    if progress.get("daftar") != targets:
        return False, "Daftar target berubah saat pembaruan berlangsung. Periksa checkpoint.", saved
    if not (work / MODEL).is_file():
        _write_json(work, PROGRESS, progress)
        _record_result(work, False, "Model svm_pipeline.pkl tidak ditemukan.")
        return False, "Model svm_pipeline.pkl tidak ditemukan.", {STATE, PROGRESS}

    env = os.environ.copy()
    env["PYTHONPATH"] = str(PROJECT_ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONUTF8"] = "1"
    env["TZ"] = "Asia/Jakarta"
    deadline = time.monotonic() + 210
    completed_step = False
    while True:
        remaining = deadline - time.monotonic()
        if completed_step and remaining < 180:
            break
        phase = progress["fase"]
        index = progress["target"] if phase == "scrape" else progress.get("preprocess_row", 0)
        mutable = (RAW,) if phase == "scrape" else ((BUILD_PROCESSED, BUILD_AUDIT, CACHE)
                                                     if phase == "preprocess" else ())
        previous = {name: ((work/name).read_bytes(), (work/name).stat().st_mtime)
                    if (work/name).is_file() else None for name in mutable}
        before = _raw_digest(work) if phase == "scrape" else None
        success, message = _run_step(work, env, phase, index, max(1, remaining - 2))
        if not success:
            for name, old in previous.items():
                path = work / name
                if old:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(old[0])
                    os.utime(path, (old[1], old[1]))
                elif path.exists():
                    path.unlink()
            _write_json(work, PROGRESS, progress)
            _record_result(work, False, f"{phase} gagal: {message}")
            return False, f"{phase} gagal: {message}", saved | {STATE, PROGRESS}
        completed_step = True
        if phase == "scrape":
            saved.add(RAW)
            progress["perlu_proses"] |= before != _raw_digest(work)
            progress["target"] += 1
            if progress["target"] >= len(targets):
                if progress["perlu_proses"]:
                    progress["fase"] = "preprocess"
                    progress["preprocess_row"] = progress["baris_terproses_awal"]
                    progress["preprocess_end"] = _review_count(work)
                else:
                    progress["fase"] = "analysis" if progress["perlu_analisis"] else "done"
        elif phase == "preprocess":
            saved.update((BUILD_PROCESSED, BUILD_AUDIT, CACHE))
            progress["preprocess_row"] += min(PREPROCESS_BATCH_ROWS,
                                                max(0, progress["preprocess_end"] - index))
            if progress["preprocess_row"] >= progress["preprocess_end"]:
                for build, final in ((BUILD_PROCESSED, PROCESSED), (BUILD_AUDIT, AUDIT)):
                    source = work / build
                    if source.is_file():
                        (work / final).parent.mkdir(parents=True, exist_ok=True)
                        os.replace(source, work / final)
                        saved.discard(build)
                        saved.add(final)
                progress["fase"] = "analysis"
        elif phase == "analysis":
            saved.update((PREDICTED, RECAP))
            progress["fase"] = "done"
        if progress["fase"] == "done":
            progress["aktif"] = False
            _write_json(work, PROGRESS, progress)
            count = max(0, _review_count(work) - progress["jumlah_awal"])
            _record_result(work, True, "Pembaruan selesai.", count)
            return True, "Pembaruan selesai.", saved | {STATE, PROGRESS}
        _write_json(work, PROGRESS, progress)
    return True, f"Checkpoint tersimpan. Tahap {progress['fase']}, target {progress['target']}.", saved | {PROGRESS}


def run_scheduled_update():
    """Jalankan scheduler pada direktori sementara dan simpan hasil secara atomik di basis data."""
    if not is_vercel_production():
        return True, "Penjadwalan hanya aktif di produksi Vercel."
    if not os.environ.get("DATABASE_URL", "").strip():
        return False, "DATABASE_URL belum diatur untuk penyimpanan jadwal."

    with _connect() as conn:
        _ensure_table(conn)
        with conn.transaction():
            locked = conn.execute("SELECT pg_try_advisory_xact_lock(710346103)").fetchone()[0]
            if not locked:
                return True, "Pembaruan lain sedang berjalan."
            from modules.scheduler import _parse_waktu, _sudah_waktunya
            now = datetime.now(JAKARTA).replace(tzinfo=None)
            state, progress = _read_json(conn, STATE), _read_json(conn, PROGRESS)
            if not progress.get("aktif") and not _sudah_waktunya(now, state):
                return True, "Belum waktunya."
            last_attempt = _parse_waktu(state.get("terakhir_percobaan"))
            if progress.get("aktif") and state.get("sukses") is False and last_attempt and now - last_attempt < timedelta(hours=6):
                return True, "Menunggu jeda percobaan ulang."
            with tempfile.TemporaryDirectory(prefix="pbl-scheduler-") as directory:
                work = Path(directory)
                _restore_files(conn, work)
                if not progress.get("aktif"):
                    conn.execute("DELETE FROM pbl_scheduler_files WHERE name = ANY(%s)", (list(BUILD_FILES),))
                    for name in BUILD_FILES:
                        path = work / name
                        if path.exists(): path.unlink()
                success, message, saved = _advance(work)
                _save_files(conn, work, saved)
                return success, message
