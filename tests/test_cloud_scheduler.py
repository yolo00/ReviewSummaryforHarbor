import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
import sys
from contextlib import nullcontext
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

import cloud_scheduler as cloud
import cloud_worker
from modules.scheduler import _sudah_waktunya


class FakeConnection:
    def __init__(self):
        self.files = {}
        self.locked = True

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def transaction(self):
        return nullcontext()

    def execute(self, sql, params=None):
        if "DELETE FROM" in sql:
            for key in params[0]:
                self.files.pop(key, None)
            return SimpleNamespace()
        if "pg_try_advisory_xact_lock" in sql:
            return SimpleNamespace(fetchone=lambda: (self.locked,))
        if "SELECT contents" in sql:
            value = self.files.get(params[0])
            return SimpleNamespace(fetchone=lambda: (value[0],) if value else None)
        if "SELECT name, contents, modified_at" in sql:
            return SimpleNamespace(fetchall=lambda: [(k, *v) for k, v in self.files.items()])
        if "INSERT INTO" in sql:
            self.files[params[0]] = params[1:]
            return SimpleNamespace()
        raise AssertionError(sql)


class SchedulerTests(unittest.TestCase):
    def test_preprocessing_batch_and_checkpoint_output(self):
        try:
            import pandas as pd
        except ImportError:
            self.skipTest("pandas tidak tersedia")
        prior_cwd = os.getcwd()
        prior_module = sys.modules.get("modules.preprocessing")
        with tempfile.TemporaryDirectory() as root:
            os.chdir(root)
            raw_path = Path(cloud.RAW)
            raw_path.parent.mkdir(parents=True)
            pd.DataFrame({"review": [str(i) for i in range(251)]}).to_csv(raw_path, index=False)
            def fake_preprocessing(raw_path, out_dir, **_kwargs):
                out = Path(out_dir)
                out.mkdir(parents=True, exist_ok=True)
                pd.read_csv(raw_path).to_csv(out / "review_processed(fix).csv", index=False)
                (out / ".translate_cache.json").write_text("{}", encoding="utf-8")
                return True, "OK"
            sys.modules["modules.preprocessing"] = SimpleNamespace(run_preprocessing_job=fake_preprocessing)
            try:
                self.assertTrue(cloud_worker.run("preprocess", 100)[0])
                result = pd.read_csv(cloud.BUILD_PROCESSED)
                self.assertEqual(len(result), 100)
            finally:
                os.chdir(prior_cwd)
                if prior_module is None:
                    sys.modules.pop("modules.preprocessing", None)
                else:
                    sys.modules["modules.preprocessing"] = prior_module

    def test_local_and_preview_do_not_run(self):
        for env in ({}, {"VERCEL": "1", "VERCEL_ENV": "preview"}):
            with patch.dict(os.environ, env, clear=True), patch.object(cloud, "_connect") as connect:
                self.assertTrue(cloud.run_scheduled_update()[0])
                connect.assert_not_called()

    def test_interval_and_retry(self):
        now = datetime(2026, 12, 24, 12)
        fmt = "%Y-%m-%d %H:%M:%S"
        self.assertFalse(_sudah_waktunya(now, {"terakhir_dijalankan": (now-timedelta(days=2)).strftime(fmt)}))
        self.assertTrue(_sudah_waktunya(now, {"terakhir_dijalankan": (now-timedelta(days=3)).strftime(fmt)}))
        self.assertFalse(_sudah_waktunya(now, {"terakhir_percobaan": (now-timedelta(hours=2)).strftime(fmt)}))

    def test_cloud_run_and_persistence(self):
        conn = FakeConnection()
        env = {"VERCEL": "1", "VERCEL_ENV": "production", "DATABASE_URL": "test"}
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            model = root / cloud.MODEL
            model.parent.mkdir(parents=True)
            model.write_bytes(b"model")
            def run_worker(*args, **kwargs):
                work = Path(kwargs["cwd"])
                phase = args[0][3]
                name = {"scrape": cloud.RAW, "preprocess": cloud.BUILD_PROCESSED, "analysis": cloud.PREDICTED}[phase]
                (work / name).parent.mkdir(parents=True, exist_ok=True)
                (work / name).write_bytes(b"review\nbaru\n")
                return SimpleNamespace(returncode=0, stdout='PBL_WORKER_RESULT={"success":true,"message":"OK"}', stderr="")
            with patch.dict(os.environ, env, clear=True), patch.object(cloud, "PROJECT_ROOT", root), \
                 patch.object(cloud, "_connect", return_value=conn), patch.object(cloud, "_ensure_table"), \
                 patch("modules.scraper.PELABUHAN", {"A": [{"url": "test"}]}), \
                 patch.object(cloud.subprocess, "run", side_effect=run_worker):
                self.assertEqual(cloud.run_scheduled_update(), (True, "Pembaruan selesai."))
        self.assertIn(cloud.STATE, conn.files)
        self.assertEqual(conn.files[cloud.RAW][0], b"review\nbaru\n")
        self.assertFalse(json.loads(conn.files[cloud.PROGRESS][0])["aktif"])
        self.assertTrue(json.loads(conn.files[cloud.STATE][0])["sukses"])

    def test_timeout_preserves_existing_raw(self):
        conn = FakeConnection()
        conn.files[cloud.RAW] = (b"old", 1.0)
        env = {"VERCEL": "1", "VERCEL_ENV": "production", "DATABASE_URL": "test"}
        with tempfile.TemporaryDirectory() as root:
            model = Path(root) / cloud.MODEL
            model.parent.mkdir(parents=True)
            model.write_bytes(b"model")
            with patch.dict(os.environ, env, clear=True), patch.object(cloud, "PROJECT_ROOT", Path(root)), \
                 patch.object(cloud, "_connect", return_value=conn), patch.object(cloud, "_ensure_table"), \
                 patch("modules.scraper.PELABUHAN", {"A": [{"url": "test"}]}), \
                 patch.object(cloud.subprocess, "run", side_effect=subprocess.TimeoutExpired("worker", 210)):
                self.assertFalse(cloud.run_scheduled_update()[0])
        self.assertEqual(conn.files[cloud.RAW][0], b"old")
        self.assertFalse(json.loads(conn.files[cloud.STATE][0])["sukses"])

    def test_checkpoint_resumes_at_next_target(self):
        conn = FakeConnection()
        env = {"VERCEL": "1", "VERCEL_ENV": "production", "DATABASE_URL": "test"}
        calls = []
        with tempfile.TemporaryDirectory() as root:
            model = Path(root) / cloud.MODEL
            model.parent.mkdir(parents=True)
            model.write_bytes(b"model")
            raw = Path(root) / cloud.RAW
            raw.parent.mkdir(parents=True)
            raw.write_bytes(b"review\n")
            def step(work, _env, phase, index, _timeout):
                calls.append((phase, index))
                if phase == "scrape":
                    raw = work / cloud.RAW
                    raw.parent.mkdir(parents=True, exist_ok=True)
                    with raw.open("ab") as f:
                        f.write(b"review\n")
                return True, "OK"
            with patch.dict(os.environ, env, clear=True), patch.object(cloud, "PROJECT_ROOT", Path(root)), \
                 patch.object(cloud, "_connect", return_value=conn), patch.object(cloud, "_ensure_table"), \
                 patch("modules.scraper.PELABUHAN", {"A": [{"url": "a"}, {"url": "b"}]}), \
                 patch.object(cloud, "_run_step", side_effect=step):
                with patch.object(cloud.time, "monotonic", side_effect=[0, 0, 40]):
                    self.assertTrue(cloud.run_scheduled_update()[0])
                self.assertEqual(json.loads(conn.files[cloud.PROGRESS][0])["target"], 1)
                self.assertTrue(cloud.run_scheduled_update()[0])
        self.assertEqual(calls, [("scrape", 0), ("scrape", 1), ("preprocess", 0), ("analysis", 2)])
        self.assertFalse(json.loads(conn.files[cloud.PROGRESS][0])["aktif"])

    def test_existing_lock_skips_worker(self):
        conn = FakeConnection()
        conn.locked = False
        env = {"VERCEL": "1", "VERCEL_ENV": "production", "DATABASE_URL": "test"}
        with patch.dict(os.environ, env, clear=True), patch.object(cloud, "_connect", return_value=conn), \
             patch.object(cloud, "_ensure_table"), patch.object(cloud.subprocess, "run") as run:
            self.assertTrue(cloud.run_scheduled_update()[0])
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
