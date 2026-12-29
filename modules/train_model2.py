# Train model sentimen FerryPulse (TF-IDF + SVM).
# Prioritas sumber label:
#   1. data/labeled/review_label.csv (hasil label_app.py, dicocokkan lewat SHA-1 ID)
#   2. kolom 'sentimen' di CSV dataset (jika file label manual tidak ada)
#   3. kolom 'rating' HANYA jika --allow-rating-fallback / allow_rating_fallback=True
#
# Contoh menjalankan:
#   python train_model2.py                       # tuning default (standard) + label manual
#   python train_model2.py --grid full --n-jobs -1
#   python train_model2.py --linear-only         # hanya uji kernel linear (aman untuk top_terms.json)
#   python train_model2.py --no-tune             # baseline cepat tanpa GridSearchCV
#   python train_model2.py --allow-rating-fallback --no-tune
#   python train_model2.py --use-rating            # eksperimen: rating sebagai fitur input
import argparse
import hashlib
import os

import joblib
import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics import (
    accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
)
from sklearn.model_selection import GridSearchCV, StratifiedKFold, train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder
from sklearn.svm import SVC

try:
    from modules.check_terms import save_top_terms
    from modules.model_report import save_evaluation
except ModuleNotFoundError:
    from check_terms import save_top_terms
    from model_report import save_evaluation

try:  # pencatatan riwayat eksekusi (modules/run_logger.py), opsional
    from modules.run_logger import RunLog
except ImportError:
    try:
        from run_logger import RunLog
    except ImportError:
        RunLog = None

# ---------------------------------------------------------------------------
# KONFIGURASI
# ---------------------------------------------------------------------------
DATA_PATH = os.path.join("data", "processed", "review_processed(fix).csv")
LABEL_PATH = os.path.join("data", "labeled", "review_label.csv")

MODEL_DIR = os.path.join("data", "models")
MODEL_PATH = os.path.join(MODEL_DIR, "svm_pipeline.pkl")
EVAL_PATH = os.path.join(MODEL_DIR, "evaluation.json")
TERMS_PATH = os.path.join(MODEL_DIR, "top_terms.json")
TUNING_CSV_PATH = os.path.join(MODEL_DIR, "tuning_results.csv")
TOP_N_TERMS = 10
RATINGS = ["1", "2", "3", "4", "5"]

LABELS = ["NEGATIF", "NETRAL", "POSITIF"]

LABEL_MAP = {
    "POSITIF": "POSITIF", "POSITIVE": "POSITIF", "POS": "POSITIF",
    "NEGATIF": "NEGATIF", "NEGATIVE": "NEGATIF", "NEG": "NEGATIF",
    "NETRAL": "NETRAL", "NEUTRAL": "NETRAL", "NET": "NETRAL",
}

DEFAULT_TFIDF = {
    "ngram_range": (1, 2),
    "min_df": 2,
    "max_df": 0.95,
    "max_features": 5000,
    "sublinear_tf": True,
}
DEFAULT_SVM = {
    "kernel": "linear",
    "C": 1.0,
    "class_weight": "balanced",
}


# ---------------------------------------------------------------------------
# HELPER
# ---------------------------------------------------------------------------
def _to_bool(value):
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ("true", "1", "1.0", "yes", "ya")


def _rating_to_sentiment(rating_value):
    """Label dari rating: >=4 POSITIF, <=2 NEGATIF, 3 NETRAL."""
    try:
        r = float(str(rating_value).strip().split()[0])
    except (ValueError, IndexError):
        return None
    if r >= 4:
        return "POSITIF"
    if r <= 2:
        return "NEGATIF"
    return "NETRAL"


def _compute_review_ids(df):
    """Buat SHA-1 ID (12 hex) identik dengan label_app.py.

    WAJIB dipanggil pada DataFrame hasil read_csv(..., dtype=str,
    keep_default_na=False) SEBELUM filter/dedup/dropna apa pun, agar
    akhiran duplikat (-2, -3, ...) cocok persis dengan review_label.csv.
    """
    seen, ids = {}, []
    for rec in df.to_dict("records"):
        review = (rec.get("review") or "").strip()
        rating = (rec.get("rating") or "").strip()
        port = (rec.get("pelabuhan") or rec.get("lokasi") or "").strip()
        # Slot kedua (dulu nama reviewer) sengaja kosong, identik dengan label_app.py:
        # nama_reviewer tidak ikut ID, jadi kolomnya aman dihapus dari CSV.
        key = "|".join([port, "", rating, review])
        base = hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
        n = seen.get(base, 0) + 1
        seen[base] = n
        ids.append(base if n == 1 else f"{base}-{n}")
    return ids


def _load_manual_labels(label_path):
    """Baca review_label.csv -> (label_dict, stats_dict) atau raise ValueError."""
    lbl_df = pd.read_csv(
        label_path, dtype=str, keep_default_na=False, encoding="utf-8-sig"
    )
    lbl_df.columns = lbl_df.columns.astype(str).str.strip().str.lower()
    missing = {"id", "label"} - set(lbl_df.columns)
    if missing:
        raise ValueError(
            f"Kolom wajib tidak ada di {label_path}: {sorted(missing)}"
        )

    total_rows = int(len(lbl_df))
    lbl_df["id"] = lbl_df["id"].astype(str).str.strip()
    lbl_df["label_raw"] = lbl_df["label"].astype(str).str.strip().str.upper()
    lbl_df["label_norm"] = lbl_df["label_raw"].map(LABEL_MAP)

    invalid_mask = (lbl_df["id"] == "") | lbl_df["label_norm"].isna()
    invalid_count = int(invalid_mask.sum())
    valid_df = lbl_df[~invalid_mask].copy()

    # Jika ada ID duplikat di CSV label (mis. edit manual), pakai entri terakhir.
    dup_count = int(valid_df["id"].duplicated(keep="last").sum())
    if dup_count > 0:
        valid_df = valid_df.drop_duplicates(subset=["id"], keep="last")

    label_dict = dict(zip(valid_df["id"], valid_df["label_norm"]))
    stats = {
        "total_rows_csv": total_rows,
        "valid_unique_ids": int(len(label_dict)),
        "invalid_rows_csv": invalid_count,
        "duplicate_ids_csv": dup_count,
    }
    return label_dict, stats


def _make_sqrt_class_weights(y_train):
    """Bobot kelas moderat: sqrt(max_count / class_count), lebih halus dari 'balanced'."""
    counts = pd.Series(y_train).value_counts()
    max_c = float(counts.max())
    return {str(k): round(float(np.sqrt(max_c / float(v))), 4) for k, v in counts.items()}


def _build_features(use_rating, tfidf_params):
    """Langkah fitur pipeline: TF-IDF saja, atau TF-IDF + one-hot rating."""
    tfidf = TfidfVectorizer(**tfidf_params)
    if not use_rating:
        return ("tfidf", tfidf)
    return ("fitur", ColumnTransformer([
        ("tfidf", tfidf, "final_text"),
        ("rating", OneHotEncoder(categories=[RATINGS], handle_unknown="ignore"), ["rating"]),
    ]))


def _build_param_grid(y_train, grid_mode="standard", linear_only=False):
    sqrt_w = _make_sqrt_class_weights(y_train)
    if grid_mode == "full":
        linear_grid = {
            "tfidf__ngram_range": [(1, 1), (1, 2)],
            "tfidf__min_df": [1, 2],
            "tfidf__max_df": [0.95],
            "tfidf__max_features": [5000, None],
            "svm__kernel": ["linear"],
            "svm__C": [0.25, 0.5, 1.0, 2.0, 5.0],
            "svm__class_weight": [None, "balanced", sqrt_w],
        }
        rbf_grid = {
            "tfidf__ngram_range": [(1, 1), (1, 2)],
            "tfidf__min_df": [2],
            "tfidf__max_df": [0.95],
            "tfidf__max_features": [5000],
            "svm__kernel": ["rbf"],
            "svm__C": [1.0, 5.0, 10.0],
            "svm__gamma": ["scale", 0.5],
            "svm__class_weight": ["balanced", sqrt_w],
        }
    else:  # "standard" (24 kandidat: cepat namun mencakup semua saran utama dosen)
        linear_grid = {
            "tfidf__ngram_range": [(1, 1), (1, 2)],
            "tfidf__min_df": [2],
            "tfidf__max_df": [0.95],
            "tfidf__max_features": [5000],
            "svm__kernel": ["linear"],
            "svm__C": [0.5, 1.0, 2.0],
            "svm__class_weight": [None, "balanced", sqrt_w],
        }
        rbf_grid = {
            "tfidf__ngram_range": [(1, 2)],
            "tfidf__min_df": [2],
            "tfidf__max_df": [0.95],
            "tfidf__max_features": [5000],
            "svm__kernel": ["rbf"],
            "svm__C": [1.0, 5.0],
            "svm__gamma": ["scale"],
            "svm__class_weight": [None, "balanced", sqrt_w],
        }

    return [linear_grid] if linear_only else [linear_grid, rbf_grid]


def _json_safe(obj):
    """Konversi tuple/numpy scalar agar aman disimpan ke evaluation.json."""
    if isinstance(obj, dict):
        return {str(k): _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        val = float(obj)
        return None if np.isnan(val) else val
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    return obj


def _format_cw(cw):
    if cw is None:
        return "None"
    if isinstance(cw, dict):
        return "sqrt_balanced"
    return str(cw)


def _extract_pipeline_config(best_params):
    tfidf_cfg = dict(DEFAULT_TFIDF)
    svm_cfg = dict(DEFAULT_SVM)
    for k, v in best_params.items():
        if k.startswith("tfidf__"):
            tfidf_cfg[k.split("tfidf__", 1)[1]] = v
        elif k.startswith("svm__"):
            svm_cfg[k.split("svm__", 1)[1]] = v
    return tfidf_cfg, svm_cfg


# ---------------------------------------------------------------------------
# FUNGSI UTAMA TRAINING
# ---------------------------------------------------------------------------
def train_svm_model(
    data_path=None,
    log_run=True,
    label_path=None,
    tune=True,
    grid_mode="standard",
    linear_only=False,
    cv_splits=5,
    n_jobs=1,
    allow_rating_fallback=False,
    use_rating=False,
):
    """Latih model lalu catat hasilnya ke data/run_log.csv (opsional).

    Default `n_jobs=1` agar aman jika dipanggil dari thread Flask (app.py).
    Dari CLI, default `--n-jobs -1` memakai semua core CPU agar tuning lebih cepat.
    """
    info = {}
    logger = (
        RunLog("training", "train_model2 train_svm_model")
        if (RunLog and log_run)
        else None
    )
    try:
        ok, msg = _train_svm_model(
            data_path=data_path,
            info=info,
            label_path=label_path,
            tune=tune,
            grid_mode=grid_mode,
            linear_only=linear_only,
            cv_splits=cv_splits,
            n_jobs=n_jobs,
            allow_rating_fallback=allow_rating_fallback,
            use_rating=use_rating,
        )
    except BaseException as e:
        if logger:
            logger.finish(
                "dihentikan" if isinstance(e, KeyboardInterrupt) else "gagal",
                info,
                f"{type(e).__name__}: {e}",
            )
        raise
    if logger:
        logger.finish("berhasil" if ok else "gagal", info, msg)
    return ok, msg


def _train_svm_model(
    data_path=None,
    info=None,
    label_path=None,
    tune=True,
    grid_mode="standard",
    linear_only=False,
    cv_splits=5,
    n_jobs=1,
    allow_rating_fallback=False,
    use_rating=False,
):
    info = {} if info is None else info
    print("=" * 60)
    print("🚀 MEMULAI PELATIHAN MODEL SVM & TF-IDF (REVISI) 🚀")
    print("=" * 60)

    os.makedirs(MODEL_DIR, exist_ok=True)

    # Eksperimen rating disimpan terpisah agar model & dashboard utama tidak tertimpa.
    suffix = "_rating" if use_rating else ""
    model_path = MODEL_PATH.replace(".pkl", f"{suffix}.pkl")
    eval_path = EVAL_PATH.replace(".json", f"{suffix}.json")
    tuning_path = TUNING_CSV_PATH.replace(".csv", f"{suffix}.csv")
    if use_rating:
        if allow_rating_fallback:
            return False, "--use-rating tidak boleh digabung dengan --allow-rating-fallback (rating jadi input sekaligus label)."
        print("⭐ Mode eksperimen: rating dipakai sebagai fitur input.")

    # --- 1. Baca dataset sumber (dtype=str agar SHA-1 ID cocok label_app.py) ---
    if data_path is None:
        data_path = DATA_PATH
    if label_path is None:
        label_path = LABEL_PATH

    if not os.path.exists(data_path):
        print(f"❌ File dataset tidak ditemukan: {data_path}")
        return False, (
            f"File dataset tidak ditemukan: {data_path}. "
            "Jalankan preprocessing terlebih dahulu untuk menghasilkan "
            "review_processed(fix).csv."
        )

    df = pd.read_csv(
        data_path, dtype=str, keep_default_na=False, encoding="utf-8-sig"
    )
    df.columns = df.columns.astype(str).str.strip().str.lower()

    info["data_path"] = data_path
    info["n_total"] = int(len(df))
    print(f"📄 File dataset : {data_path} ({len(df)} baris)")
    print(f"📄 Kolom        : {list(df.columns)}")

    if df.empty:
        return False, "Dataset bersih kosong."
    if "final_text" not in df.columns:
        return False, "Kolom wajib 'final_text' tidak ditemukan."

    total_awal = len(df)

    # Hitung SHA-1 ID SEBELUM filter/dedup/dropna agar duplikat (-2, -3) tetap sinkron.
    has_id_cols = {"review", "rating"}.issubset(df.columns)
    if has_id_cols:
        df["_label_id"] = _compute_review_ids(df)
    else:
        df["_label_id"] = ""

    # --- 2. Tentukan sumber label (prioritas: manual CSV -> kolom sentimen -> rating opsional) ---
    label_source = None
    label_match_stats = None

    if os.path.exists(label_path):
        if not has_id_cols:
            return False, (
                f"File label manual ditemukan ({label_path}), tetapi kolom "
                "'review' dan/atau 'rating' tidak ada di dataset sehingga ID SHA-1 "
                "tidak bisa dicocokkan."
            )
        try:
            label_dict, csv_stats = _load_manual_labels(label_path)
        except Exception as e:
            return False, f"Gagal membaca file label manual {label_path}: {e}"

        if len(label_dict) == 0:
            return False, (
                f"File {label_path} ditemukan tetapi tidak berisi satu pun label valid "
                f"(total baris: {csv_stats['total_rows_csv']})."
            )

        df["sentimen"] = df["_label_id"].map(label_dict)
        matched_rows = int(df["sentimen"].notna().sum())
        unlabeled_rows = int(len(df) - matched_rows)
        unmatched_ids = int(len(set(label_dict) - set(df["_label_id"])))

        label_match_stats = {
            **csv_stats,
            "matched_rows_in_dataset": matched_rows,
            "unlabeled_rows_in_dataset": unlabeled_rows,
            "unmatched_ids_from_label_csv": unmatched_ids,
        }

        print(f"\n🏷️  File label manual: {label_path}")
        print(f"   • Label valid unik di CSV     : {csv_stats['valid_unique_ids']}")
        if csv_stats["invalid_rows_csv"] > 0:
            print(f"   • Baris invalid di CSV        : {csv_stats['invalid_rows_csv']}")
        if csv_stats["duplicate_ids_csv"] > 0:
            print(f"   • ID duplikat (ambil terakhir): {csv_stats['duplicate_ids_csv']}")
        print(f"   • Cocok dengan dataset        : {matched_rows} / {len(df)} baris")
        if unmatched_ids > 0:
            print(
                f"   ⚠️ {unmatched_ids} ID di review_label.csv tidak ditemukan di dataset "
                "(pastikan review/rating/pelabuhan tidak berubah)."
            )

        if matched_rows == 0:
            return False, (
                f"Tidak ada satu pun ID di {label_path} yang cocok dengan {data_path}. "
                "Training dihentikan agar tidak jatuh ke fallback rating. "
                "Periksa apakah review_label.csv dibuat dari dataset yang sama."
            )

        label_source = "manual"
        # Jangan campur label manual dengan fallback rating!
        df = df[df["sentimen"].notna()].copy()
        if unlabeled_rows > 0:
            print(
                f"ℹ️  Mode label parsial: {unlabeled_rows} baris belum berlabel "
                "DIABAIKAN (tidak dicampur dengan rating)."
            )

    elif "sentimen" in df.columns:
        label_mentah = df["sentimen"].astype(str).str.strip().str.upper()
        df["sentimen"] = label_mentah.map(LABEL_MAP)
        tak_dikenal = [
            t for t in label_mentah[df["sentimen"].isna()].unique()
            if t not in ("NAN", "", "NONE")
        ]
        if tak_dikenal:
            print(f"⚠️ Label tidak dikenali (baris dibuang): {tak_dikenal[:10]}")
        if df["sentimen"].notna().any():
            label_source = "sentimen"
            print(f"\n🔎 Label dari kolom 'sentimen': {int(df['sentimen'].notna().sum())} baris valid")

    if label_source is None:
        if allow_rating_fallback and "rating" in df.columns:
            df["sentimen"] = df["rating"].apply(_rating_to_sentiment)
            label_source = "rating"
            print(
                f"\n⚠️ FALLBACK RATING AKTIF (--allow-rating-fallback): "
                f"{int(df['sentimen'].notna().sum())} baris valid"
            )
        else:
            return False, (
                f"Label manual tidak ditemukan di '{label_path}' dan kolom 'sentimen' "
                "kosong/tidak ada. Training dihentikan agar tidak diam-diam memakai rating. "
                "Selesaikan pelabelan lewat label_app.py, atau gunakan "
                "--allow-rating-fallback khusus untuk eksperimen baseline."
            )

    if use_rating:
        if label_source != "manual":
            return False, "--use-rating hanya untuk label manual (review_label.csv)."
        if "rating" not in df.columns:
            return False, "Kolom 'rating' tidak ada di dataset."
        df["rating"] = df["rating"].astype(str).str.strip()

    # --- 3. Filter valid_text (kalau boolean-like) & buang teks kosong ---
    if "valid_text" in df.columns:
        nilai = set(df["valid_text"].dropna().astype(str).str.strip().str.lower()) - {""}
        bool_like = {"true", "false", "1", "0", "1.0", "0.0", "yes", "no", "ya", "tidak"}
        if nilai and nilai.issubset(bool_like):
            sebelum = len(df)
            df = df[df["valid_text"].apply(_to_bool)]
            print(f"🔎 Setelah filter valid_text: {len(df)} dari {sebelum} baris")
        else:
            print("ℹ️ Kolom valid_text bukan boolean, filter dilewati.")

    df["final_text"] = df["final_text"].astype(str).str.strip()
    df = df[(df["final_text"] != "") & df["sentimen"].notna()].copy()

    if df.empty:
        return False, "Tidak ada data valid setelah filtering."

    # --- 4. Dedup teks+label & tangani konflik label ---
    before_dedup = len(df)
    df = df.drop_duplicates(subset=["final_text", "sentimen"]).copy()
    n_dedup_dropped = int(before_dedup - len(df))
    print(f"🧹 Duplikat final_text+label dibuang: {n_dedup_dropped} baris")

    konflik = df.groupby("final_text")["sentimen"].nunique()
    teks_konflik = konflik[konflik > 1].index
    n_conflicts_dropped = int(len(teks_konflik))
    if n_conflicts_dropped > 0:
        print(f"⚠️ {n_conflicts_dropped} teks punya label konflik dan dibuang. Contoh:")
        for t in list(teks_konflik)[:5]:
            labs = sorted(df.loc[df["final_text"] == t, "sentimen"].unique().tolist())
            preview = t if len(t) <= 60 else t[:57] + "..."
            print(f"   • {preview!r} -> {labs}")
        df = df[~df["final_text"].isin(teks_konflik)].copy()

    if df.empty:
        return False, "Tidak ada data valid setelah deduplikasi."

    print(
        f"\n📊 Sumber label: {label_source.upper()} | "
        f"Data awal: {total_awal} | Dipakai training+test: {len(df)}"
    )
    print("Distribusi label:")
    print(df["sentimen"].value_counts().reindex(LABELS, fill_value=0).to_string())

    X = df[["final_text", "rating"]] if use_rating else df["final_text"].astype(str)
    y = df["sentimen"]

    # --- 5. Validasi kelas ---
    if y.nunique() < 2:
        return False, "Hanya ada satu kelas sentimen pada data."

    missing_labels = set(LABELS) - set(y.unique())
    if missing_labels:
        return False, (
            f"Kelas sentimen tidak lengkap. Belum tersedia: {sorted(missing_labels)}. "
            f"Ketiga kelas harus ada: {LABELS}."
        )

    min_samples = int(y.value_counts().min())
    if min_samples < 2:
        return False, (
            f"Jumlah sampel salah satu kelas terlalu sedikit (min={min_samples}). "
            "Perlu minimal 2 per kelas."
        )

    # --- 6. Split hold-out train/test ---
    n_classes = int(y.nunique())
    n_samples = len(df)
    test_size = max(0.2, n_classes / n_samples)

    try:
        X_train, X_test, y_train, y_test = train_test_split(
            X, y, test_size=test_size, random_state=42, stratify=y
        )
    except ValueError as e:
        return False, f"Pembagian data train/test gagal: {e}"

    print(f"\n📊 Split: train={len(X_train)} | test={len(X_test)} (test_size={test_size:.3f})")
    print("Distribusi training:")
    print(y_train.value_counts().reindex(LABELS, fill_value=0).to_string())
    print("Distribusi testing:")
    print(y_test.value_counts().reindex(LABELS, fill_value=0).to_string())

    # --- 7. Tuning hyperparameter pada X_train saja (probability=False agar ~4-5x lebih cepat) ---
    min_train_class = int(y_train.value_counts().min())
    actual_splits = min(int(cv_splits), min_train_class)

    tfidf_cfg = dict(DEFAULT_TFIDF)
    svm_cfg = dict(DEFAULT_SVM)
    tuning_info = {"enabled": False, "reason": "disabled_by_flag"}

    if tune and actual_splits < 2:
        print(
            f"\n⚠️ Tuning dilewati: kelas terkecil di train hanya {min_train_class} sampel "
            "(butuh minimal 2 untuk StratifiedKFold)."
        )
        tuning_info = {"enabled": False, "reason": f"min_train_class={min_train_class}"}
    elif tune:
        param_grid = _build_param_grid(y_train, grid_mode=grid_mode, linear_only=linear_only)
        n_candidates = sum(
            int(np.prod([len(v) for v in g.values()])) for g in param_grid
        )
        print(
            f"\n🔍 Menjalankan GridSearchCV (mode={grid_mode}, linear_only={linear_only}, "
            f"cv={actual_splits}, kandidat={n_candidates}, total fit={n_candidates * actual_splits}, "
            f"n_jobs={n_jobs})..."
        )
        if use_rating:  # nama parameter TF-IDF berada di dalam ColumnTransformer
            param_grid = [
                {(f"fitur__{k}" if k.startswith("tfidf__") else k): v for k, v in g.items()}
                for g in param_grid
            ]
        search_pipe = Pipeline([
            _build_features(use_rating, {"sublinear_tf": True}),
            ("svm", SVC(probability=False, random_state=42)),
        ])
        cv = StratifiedKFold(n_splits=actual_splits, shuffle=True, random_state=42)
        grid = GridSearchCV(
            estimator=search_pipe,
            param_grid=param_grid,
            scoring="f1_macro",
            cv=cv,
            n_jobs=n_jobs,
            refit=False,
            verbose=0,
        )
        grid.fit(X_train, y_train)

        best_params = {k.replace("fitur__", ""): v for k, v in grid.best_params_.items()}
        best_cv_score = float(grid.best_score_)
        tfidf_cfg, svm_cfg = _extract_pipeline_config(best_params)

        # Susun tabel perbandingan untuk laporan dosen
        res_df = pd.DataFrame(grid.cv_results_)
        res_df.columns = [c.replace("fitur__", "") for c in res_df.columns]
        keep_cols = ["rank_test_score", "mean_test_score", "std_test_score", "mean_fit_time"]
        param_cols = [c for c in res_df.columns if c.startswith("param_")]
        summary_df = res_df[keep_cols + param_cols].sort_values("rank_test_score").copy()
        if "param_svm__class_weight" in summary_df.columns:
            summary_df["param_svm__class_weight"] = summary_df["param_svm__class_weight"].apply(_format_cw)
        if "param_tfidf__ngram_range" in summary_df.columns:
            summary_df["param_tfidf__ngram_range"] = summary_df["param_tfidf__ngram_range"].apply(str)

        summary_df.to_csv(tuning_path, index=False, encoding="utf-8-sig")
        print(f"✅ Tabel hasil tuning disimpan di: {tuning_path}")

        print("\n🏆 Top 5 Konfigurasi (CV F1-Macro):")
        show_cols = [
            c for c in [
                "rank_test_score", "mean_test_score", "std_test_score",
                "param_svm__kernel", "param_tfidf__ngram_range",
                "param_tfidf__min_df", "param_svm__C",
                "param_svm__gamma", "param_svm__class_weight",
            ]
            if c in summary_df.columns
        ]
        print(summary_df[show_cols].head(5).to_string(index=False))

        top_records = [
            _json_safe(row) for row in summary_df[show_cols].head(10).to_dict("records")
        ]

        tuning_info = {
            "enabled": True,
            "grid_mode": grid_mode,
            "linear_only": bool(linear_only),
            "cv_splits": int(actual_splits),
            "scoring": "f1_macro",
            "n_candidates": int(n_candidates),
            "best_cv_f1_macro": round(best_cv_score, 4),
            "best_params": _json_safe(best_params),
            "results_csv": tuning_path,
            "top_results": top_records,
        }

    # --- 8. Latih pipeline final dengan probability=True (wajib untuk predict.py) ---
    sentiment_pipeline = Pipeline([
        _build_features(use_rating, tfidf_cfg),
        ("svm", SVC(**svm_cfg, probability=True, random_state=42)),
    ])

    print("\n⏳ Melatih model pipeline final (probability=True)...")
    print(f"   TF-IDF: {_json_safe(tfidf_cfg)}")
    print(f"   SVM   : {_json_safe(svm_cfg)}")
    sentiment_pipeline.fit(X_train, y_train)

    y_pred = sentiment_pipeline.predict(X_test)
    labels_present = [l for l in LABELS if l in set(y)]

    f1_macro = float(f1_score(y_test, y_pred, labels=labels_present, average="macro", zero_division=0))
    f1_weighted = float(f1_score(y_test, y_pred, labels=labels_present, average="weighted", zero_division=0))
    acc = float(accuracy_score(y_test, y_pred))
    f1_per_cls = {
        lab: round(float(v), 4)
        for lab, v in zip(
            labels_present,
            f1_score(y_test, y_pred, labels=labels_present, average=None, zero_division=0),
        )
    }

    print("\n📈 EVALUASI HOLD-OUT TEST SET:")
    print(f"   Accuracy    : {acc:.4%}")
    print(f"   F1 Macro    : {f1_macro:.4%}")
    print(f"   F1 Weighted : {f1_weighted:.4%}")
    print("\n" + classification_report(y_test, y_pred, labels=labels_present, digits=4, zero_division=0))
    print("Confusion Matrix (baris=aktual, kolom=prediksi):", labels_present)
    print(confusion_matrix(y_test, y_pred, labels=labels_present))

    # --- 9. Catat metrik ke logger & simpan artefak ---
    info.update({
        "label_source": label_source,
        "n_after_dedup": int(len(df)),
        "n_train": int(len(X_train)),
        "n_test": int(len(X_test)),
        "f1_macro": round(f1_macro, 4),
        "f1_weighted": round(f1_weighted, 4),
        "accuracy": round(acc, 4),
        "f1_per_kelas": f1_per_cls,
        "model_path": model_path,
    })
    if tuning_info.get("enabled"):
        info["best_cv_f1_macro"] = tuning_info["best_cv_f1_macro"]

    joblib.dump(sentiment_pipeline, model_path)
    print(f"\n✅ Pipeline berhasil disimpan di: {model_path}")

    extra_payload = _json_safe({
        "n_after_dedup": int(len(df)),
        "n_dedup_dropped": n_dedup_dropped,
        "n_conflicts_dropped": n_conflicts_dropped,
        "data_path": data_path,
        "label_source": label_source,   # "manual", "sentimen", atau "rating"
        "use_rating": bool(use_rating),
        "n_total": int(total_awal),
        "n_train_data": int(len(X_train)),
        "n_test_data": int(len(X_test)),
        "label_distribution": {k: int(v) for k, v in y.value_counts().items()},
        "label_distribution_train": {k: int(v) for k, v in y_train.value_counts().items()},
        "label_distribution_test": {k: int(v) for k, v in y_test.value_counts().items()},
        "config": {
            "test_size": round(float(test_size), 4),
            "random_state": 42,
            "tfidf": tfidf_cfg,
            "svm": svm_cfg,
        },
        "tuning": tuning_info,
    })
    if label_source == "manual":
        extra_payload["label_path"] = label_path
        extra_payload["label_match_stats"] = _json_safe(label_match_stats)

    save_evaluation(y_test, y_pred, labels_present, eval_path, extra=extra_payload)
    print(f"✅ Evaluasi model disimpan di: {eval_path}")

    if not use_rating:  # top_terms.json milik model utama (teks saja)
        try:
            save_top_terms(sentiment_pipeline, TERMS_PATH, TOP_N_TERMS)
            print(f"✅ Istilah penting (check_terms) disimpan di: {TERMS_PATH}")
        except Exception as e:
            print(
                f"⚠️ Gagal menyimpan top_terms ({type(e).__name__}: {e}). "
                "Biasanya terjadi jika kernel terbaik bukan 'linear' (tidak memiliki coef_). "
                "Jika dashboard membutuhkan top_terms.json, jalankan ulang dengan --linear-only."
            )

    return True, (
        f"Pelatihan berhasil (label='{label_source}', "
        f"F1-macro={f1_macro:.4f}, accuracy={acc:.4f}). "
        f"Model disimpan di {model_path}."
    )


def _parse_args():
    ap = argparse.ArgumentParser(description="Training & tuning TF-IDF + SVM FerryPulse.")
    ap.add_argument("--data", default=None, help=f"Path CSV dataset (default: {DATA_PATH}).")
    ap.add_argument("--labels", default=None, help=f"Path CSV label manual (default: {LABEL_PATH}).")
    ap.add_argument("--no-tune", action="store_true", help="Lewati GridSearchCV (pakai default).")
    ap.add_argument(
        "--grid", choices=["standard", "full"], default="standard",
        help="Ukuran grid tuning (default: standard).",
    )
    ap.add_argument(
        "--linear-only", action="store_true",
        help="Batasi tuning hanya kernel linear (agar coef_/top_terms.json selalu tersedia).",
    )
    ap.add_argument("--cv", type=int, default=5, help="Jumlah fold StratifiedKFold (default: 5).")
    ap.add_argument(
        "--n-jobs", type=int, default=-1,
        help="Jumlah worker paralel GridSearchCV di CLI (default: -1, semua core).",
    )
    ap.add_argument(
        "--allow-rating-fallback", action="store_true",
        help="Izinkan fallback label otomatis dari rating (hanya untuk baseline).",
    )
    ap.add_argument(
        "--use-rating", action="store_true",
        help="Eksperimen: pakai rating sebagai fitur input (disimpan ke file *_rating).",
    )
    return ap.parse_args()


if __name__ == "__main__":
    args = _parse_args()
    ok, pesan = train_svm_model(
        data_path=args.data,
        log_run=True,
        label_path=args.labels,
        tune=not args.no_tune,
        grid_mode=args.grid,
        linear_only=args.linear_only,
        cv_splits=args.cv,
        n_jobs=args.n_jobs,
        allow_rating_fallback=args.allow_rating_fallback,
        use_rating=args.use_rating,
    )
    print(("✅ " if ok else "❌ ") + pesan)