import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from modules import data_store, github_scheduler, scheduler

FMT = scheduler.FORMAT_WAKTU
RAW = "data/raw/review_pelabuhan(fix).csv"


class JadwalTest(unittest.TestCase):
    def test_jatuh_tempo_tiga_hari_dengan_toleransi(self):
        now = datetime(2026, 12, 28, 1, 20)

        def due(selisih):
            state = {"terakhir_dijalankan": (now - selisih).strftime(FMT)}
            return scheduler._sudah_waktunya(now, state, github_scheduler.TOLERANSI)

        self.assertFalse(due(timedelta(days=2)))
        self.assertTrue(due(timedelta(days=2, hours=23)))

    def test_belum_waktunya_tidak_menjalankan_pipeline(self):
        with patch.object(scheduler, "_sudah_waktunya", return_value=False), \
             patch.object(scheduler, "jalankan_pembaruan") as run, \
             patch.object(github_scheduler.os, "chdir"):
            self.assertEqual(github_scheduler.jalankan(), 0)
            run.assert_not_called()

    def test_gagal_menghasilkan_exit_code_1(self):
        with patch.object(scheduler, "jalankan_pembaruan", return_value=(False, "x")), \
             patch.object(github_scheduler.os, "chdir"):
            self.assertEqual(github_scheduler.jalankan(paksa=True), 1)


class ProsesUlangTest(unittest.TestCase):
    def test_sidik_menentukan_perlu_diproses(self):
        with tempfile.TemporaryDirectory() as d:
            raw, pred = Path(d, "raw.csv"), Path(d, "pred.csv")
            raw.write_text("a")
            pred.write_text("b")
            with patch.object(scheduler, "RAW_CSV_PATH", str(raw)), \
                 patch.object(scheduler, "PREDICTED_CSV_PATH", str(pred)):
                sidik = scheduler._sidik(str(raw))
                with patch.object(scheduler, "_baca_state", return_value={"sidik_raw": sidik}):
                    self.assertFalse(scheduler._perlu_diproses(0))
                    raw.write_text("a, ulasan baru")
                    self.assertTrue(scheduler._perlu_diproses(0))


class DataStorageTest(unittest.TestCase):
    def test_simpan_dan_pulihkan(self):
        with tempfile.TemporaryDirectory() as a, tempfile.TemporaryDirectory() as b:
            root, data = Path(a), Path(b)
            (root / RAW).parent.mkdir(parents=True)
            (root / RAW).write_text("baru")
            (root / "vercel.json").write_text("{}")
            with patch.object(github_scheduler, "ROOT", root):
                self.assertEqual(github_scheduler.simpan(data), 2)
                (root / RAW).write_text("lama")
                self.assertEqual(github_scheduler.pulihkan(data), 1)
            self.assertEqual((root / RAW).read_text(), "baru")

    def test_unduh_gagal_memakai_cache(self):
        with tempfile.TemporaryDirectory() as d, \
             patch.object(data_store, "CACHE_DIR", Path(d)), \
             patch.object(data_store, "_terakhir_dicek", {}), \
             patch.object(data_store, "TTL_DETIK", 0):
            with patch.object(data_store, "_unduh", side_effect=OSError("offline")):
                self.assertIsNone(data_store.ambil(RAW))
            with patch.object(data_store, "_unduh", return_value=b"isi"):
                path = data_store.ambil(RAW)
            with patch.object(data_store, "_unduh", side_effect=OSError("offline")):
                self.assertEqual(data_store.ambil(RAW), path)
            self.assertEqual(Path(path).read_bytes(), b"isi")


if __name__ == "__main__":
    unittest.main()
