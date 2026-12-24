"""Satu tahap pipeline Vercel dalam proses terpisah dan direktori sementara."""

import json
import os
import shutil
import sys
from pathlib import Path


def run(phase, index):
    if phase == "scrape":
        from modules import scraper
        targets = [(location, target) for location, group in scraper.PELABUHAN.items() for target in group]
        location, target = targets[index]
        scraper.PELABUHAN = {location: [target]}
        return scraper.run_scraper(lambda _message: None, log_run=False)
    if phase == "preprocess":
        import pandas as pd
        from cloud_scheduler import AUDIT, BUILD_AUDIT, BUILD_PROCESSED, CACHE, PREPROCESS_BATCH_ROWS, PROCESSED, RAW
        from modules.preprocessing import run_preprocessing_job

        raw = pd.read_csv(RAW)
        batch = raw.iloc[index:index + PREPROCESS_BATCH_ROWS]
        if batch.empty:
            return False, f"Tidak ada baris pada rentang {index}:{index + PREPROCESS_BATCH_ROWS}."
        root = Path("data/cloud_batch")
        source = root / "input.csv"
        output_dir = root / "output"
        source.parent.mkdir(parents=True, exist_ok=True)
        batch.to_csv(source, index=False, encoding="utf-8-sig")
        cache = Path(CACHE)
        if cache.is_file():
            output_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(cache, output_dir / cache.name)
        success, message = run_preprocessing_job(
            raw_path=str(source), out_dir=str(output_dir), log_run=False,
        )
        empty_after_cleaning = not success and str(message).startswith("Tidak ada ulasan tersisa.")
        if not success and not empty_after_cleaning:
            return False, message
        processed = output_dir / "review_processed(fix).csv"
        build_processed = Path(BUILD_PROCESSED)
        build_audit = Path(BUILD_AUDIT)
        if index > 0 and not build_processed.exists() and Path(PROCESSED).is_file():
            build_processed.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(PROCESSED, build_processed)
        if index > 0 and not build_audit.exists() and Path(AUDIT).is_file():
            build_audit.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(AUDIT, build_audit)
        if processed.is_file():
            build_processed.parent.mkdir(parents=True, exist_ok=True)
            new_rows = pd.read_csv(processed)
            if build_processed.is_file():
                new_rows = pd.concat([pd.read_csv(build_processed), new_rows], ignore_index=True, sort=False)
            new_rows.to_csv(build_processed, index=False, encoding="utf-8-sig")
        audit = output_dir / "audit_dropped_rows.csv"
        if audit.is_file():
            prior = pd.read_csv(build_audit) if build_audit.is_file() else pd.DataFrame()
            dropped = pd.concat([prior, pd.read_csv(audit)], ignore_index=True, sort=False)
            build_audit.parent.mkdir(parents=True, exist_ok=True)
            dropped.to_csv(build_audit, index=False, encoding="utf-8-sig")
        updated_cache = output_dir / cache.name
        if updated_cache.is_file():
            cache.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(updated_cache, cache)
        return True, f"Preprocessing baris {index + 1}-{index + len(batch)} selesai."
    if phase == "analysis":
        from modules.predict import run_analysis_job
        return run_analysis_job()
    return False, "Tahap tidak dikenal."


if __name__ == "__main__":
    try:
        success, message = run(sys.argv[1], int(sys.argv[2]))
    except Exception as exc:
        success, message = False, f"{type(exc).__name__}: {exc}"
    print("PBL_WORKER_RESULT=" + json.dumps({"success": bool(success), "message": str(message)}, ensure_ascii=False), flush=True)
    sys.exit(0 if success else 1)
