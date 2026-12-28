import argparse
import hashlib
import json
import os
import random
import re
import shutil
import sys
import time
import emoji
import pandas as pd
import requests
from Sastrawi.Stemmer.StemmerFactory import StemmerFactory
from Sastrawi.StopWordRemover.StopWordRemoverFactory import StopWordRemoverFactory
from deep_translator import GoogleTranslator
from deep_translator.exceptions import TooManyRequests, RequestError, TranslationNotFound
from langdetect import detect, DetectorFactory

try:  # pencatatan riwayat eksekusi (modules/run_logger.py), opsional
    from run_logger import RunLog
except ImportError:
    try:
        from .run_logger import RunLog
    except ImportError:
        RunLog = None

DetectorFactory.seed = 0

# =============================================================================
# KONFIGURASI
# =============================================================================
NEGATION_WORDS = {'tidak', 'tak', 'bukan', 'belum', 'jangan', 'kurang', 'tanpa'}

# Kata yang DILINDUNGI dari penghapusan stopword (huruf kecil, bentuk akhir setelah
# normalisasi slang). Prioritas tertinggi: kata di sini tidak akan dibuang oleh
# stopword Sastrawi, DOMAIN_STOPWORDS, CUSTOM_STOPWORDS, maupun
# LOCATION_STOPWORDS_FOR_FINAL, walaupun ada di daftar-daftar itu. Bentuk hasil
# stemming-nya ikut terlindungi (melindungi 'baik' juga melindungi 'terbaik',
# 'membaik', dst. yang di-stem menjadi 'baik'). Kata tetap melewati stemming.
PROTECTED_WORDS = {
    'baik', 'bagus', 'buruk', 'jelek', 'mantap', 'keren', 'oke',
    'ramah', 'kasar', 'sopan', 'nyaman', 'bersih', 'kotor', 'rapi', 'luas',
    'macet', 'lancar', 'lambat', 'mahal', 'murah', 'aman', 'rusak', 'bau', 'panas',
    'antre', 'tiket', 'imigrasi', 'paspor', 'visa', 'feri', 'fery', 'kapal',
    'parkir', 'toilet', 'lift', 'eskalator', 'ac', 'suap', 'korupsi', 'tipu',
    # Kata kontras & intensifier (untuk menangkap kalimat campuran & penekanan)
    'tapi', 'tetapi', 'namun', 'cuma', 'hanya', 'terlalu', 'sangat',
}

# Kata generik & nama pelabuhan (Entity Masking untuk mencegah bias lokasi)
DOMAIN_STOPWORDS = {
    'pelabuhan', 'ferry', 'terminal', 'batam', 'centre', 'center',
    'sekupang', 'punggur', 'telaga', 'nongsapura',
    'harbour', 'bay', 'harbourfront', 'harbourbay', 'megamall', 'mega', 'mall',
}

# Nama lokasi tujuan hanya dihapus setelah stemming untuk final_text
LOCATION_STOPWORDS_FOR_FINAL = {
    'kepri', 'karimun', 'dumai', 'balai', 'dabo', 'johor', 'nongsa',
    'tanjungpinang', 'batam', 'bintang', 'pulau', 'kota', 'internasional', 'domestik',
    'singapura', 'singapore', 'malaysia', 'indonesia', 'bintan', 'riau', 'stulang', 'bahru',
}

CUSTOM_STOPWORDS = {
    # Kata penghubung / partikel / kata tugas umum
    'kalau', 'lalu', 'sama', 'guna', 'lewat', 'apa', 'cuma',
    'terlalu', 'saja', 'sudah', 'akan', 'ada', 'jadi', 'pun',
    'lah', 'kah', 'tah', 'nih', 'tuh', 'dong', 'deh', 'kok',
    'sih', 'ya', 'yah', 'yo', 'wkwk', 'hehe', 'haha', 'hahaha',
    'eh', 'bang', 'neng', 'pak', 'bu', 'noh',
    'mampir', 'boleh', 'kasih', 'terus', 'perubahan', 'mungkin', 'tambah', 'ditambah',
    'yg', 'utk', 'dgn', 'dg', 'dr', 'sdh', 'lg', 'jg', 'klo', 'tdk', 'gk', 'nggak',
    'dll', 'rb', 'rp', 'the', 'in', 'to', 'of', 'for', 'and', 'is', 'a', 'an',
    'saya', 'aku', 'kami', 'kita', 'kamu', 'anda', 'dia', 'mereka', 'nya',
    'ini', 'itu', 'sini', 'situ', 'sana', 'di', 'ke', 'dari', 'yang', 'dan',
    'atau', 'tapi', 'namun', 'karena', 'sebab', 'untuk', 'bagi', 'dengan',
    'bisa', 'dapat', 'mau', 'ingin', 'harus', 'perlu', 'coba', 'mohon', 'tolong',

    # Kata kerja/kata benda umum yang sering muncul sebagai pengisi kalimat
    'orang', 'buat', 'bawa', 'keluar', 'masuk', 'lihat',
    'hubung', 'bangun', 'tingkat', 'saran', 'libur', 'pagi', 'malam',
    'tahun', 'kesini', 'kesana', 'sekitar', 'bagian', 'sisi', 'arah',
    'tempat', 'area', 'pintu', 'naik', 'turun',
    'pergi', 'pulang', 'sampai', 'tiba',
    'kali', 'hari', 'jam', 'menit', 'waktu', 'bulan', 'minggu', 'pekan',
    'alas', 'hal', 'cara', 'macam', 'jenis', 'milik', 'sedia',
}

SLANG_DICT = {
    'lwt': 'lewat', 'mo': 'mau',
    'kemane': 'ke mana',
    'kaga': 'tidak',
    'numpang': 'menumpang',
    'lewatan': 'lewat',
    'aje': 'saja',
    'noh': 'itu',
    'ga': 'tidak',
    'luas': 'luas',
    'sikit': 'sedikit',
    'nebrang': 'seberang',
    'nyebrang': 'seberang',
    'nyebrangin': 'seberangkan',
    'sebrang': 'seberang',
    'penyebrangan': 'penyeberangan',
    'sebrangin': 'seberangkan',
    'disebrang': 'di seberang',
    'kesebrang': 'ke seberang',
    'kesana': 'ke sana',
    'tp': 'tapi',
    'sutris': 'stres',
    'tksi': 'taksi',
    'taxy': 'taksi',
    'prkir': 'parkir',
    'prkiran': 'parkir',
    'parkiran': 'parkir',
    'tkt': 'tiket',
    'tik': 'tiket',
    'fslts': 'fasilitas',
    'fasilts': 'fasilitas',
    'nyamn': 'nyaman',
    'brsih': 'bersih',
    'rmai': 'ramai',
    'spi': 'sepi',
    'lmyan': 'lumayan',
    'bgtu': 'begitu',
    'gtu': 'begitu',
    'gini': 'begini',
    'bgn': 'begini',
    'emg': 'memang',
    'emang': 'memang',
    'bener': 'benar',
    'beneran': 'benar',
    'bgt': 'banget',
    'bngt': 'banget',
    'bngat': 'banget',
    'skali': 'sekali',
    'hrs': 'harus',
    'hrus': 'harus',
    'dpt': 'dapat',
    'dpn': 'depan',
    'blkng': 'belakang',
    'blkg': 'belakang',
    'dkt': 'dekat',
    'jauh': 'jauh',
    'mhal': 'mahal',
    'mrh': 'murah',
    'antri': 'antre',
    'ngantri': 'antre',
    'antrian': 'antre',
    'bking': 'booking',
    'boking': 'booking',
    'imigrasi': 'imigrasi',
    'paspor': 'paspor',
    'passport': 'paspor',
    'bawaan': 'barang',
    'brg': 'barang',
    'org': 'orang',
    'bkin': 'buat',
    'bikin': 'buat',
    'kalo': 'kalau',
    'kl': 'kalau',
    'pd': 'pada',
    'drpd': 'daripada',
    'spy': 'supaya',
    'biar': 'agar',
    'aj': 'saja',
    'aja': 'saja',
    'ajah': 'saja',
    'doang': 'saja',
    'mulu': 'terus',
    'trus': 'terus',
    'mantul': 'mantap',
    'keren': 'keren',
    'ok': 'oke',
    'oke': 'oke',
    'tg': 'tanjung',
    'yg': 'yang',
    'utk': 'untuk',
    'dgn': 'dengan',
    'dg': 'dengan',
    'dr': 'dari',
    'sdh': 'sudah',
    'udah': 'sudah',
    'lg': 'lagi',
    'jg': 'juga',
    'klo': 'kalau',
    'tdk': 'tidak',
    'gk': 'tidak',
    'nggak': 'tidak',
    'pake': 'pakai',
    'moga': 'semoga',
    'fery': 'feri',
    'supir': 'sopir',
    'ngerti': 'mengerti',
    'ngrti': 'mengerti',
    'tau': 'tahu',
    'liat': 'lihat',
    'bilang': 'katakan',
    # Variasi negasi informal dan typo umum
    'gak': 'tidak',
    'ngga': 'tidak',
    'enggak': 'tidak',
    'engga': 'tidak',
    'kagak': 'tidak',
    'ndak': 'tidak',
    'gx': 'tidak',
    'blm': 'belum',
    'blom': 'belum',
    'bkn': 'bukan',
    'jgn': 'jangan',
    'krg': 'kurang',
    'udh': 'sudah',
    'mantab': 'mantap',
    'seneng': 'senang',
    'musholla': 'mushola',
}

ID_KEYWORDS = {
    'bagus', 'baik', 'buruk', 'jelek', 'sangat', 'nyaman',
    'pelayanan', 'pelayanannya', 'fasilitas', 'fasilitasnya',
    'bersih', 'kotor', 'ramai', 'sepi', 'parkir', 'parkirnya',
    'susah', 'mudah', 'sulit', 'dekat', 'jauh',
    'tidak', 'bukan', 'nggak', 'gak', 'tak',
    'saya', 'kami', 'kita', 'mereka',
    'dengan', 'yang', 'untuk', 'karena', 'tetapi', 'tapi',
    'bisa', 'sudah', 'belum', 'udah',
    'mantap', 'mantab', 'lumayan', 'oke', 'keren',
    'senang', 'seneng', 'suka', 'benci', 'puas', 'kecewa',
    'mahal', 'murah', 'cepat', 'lambat',
    'banyak', 'sedikit', 'juga', 'atau', 'saja',
    'selalu', 'sering', 'jarang',
    'banget', 'bgt', 'sekali',
    'bayar', 'beli', 'pesan', 'pergi', 'datang', 'masuk', 'keluar',
    'tunggu', 'antri', 'antre', 'jalan', 'bawa', 'beri',
    'uang', 'harga', 'biaya', 'ongkos', 'tiket',
    'makanan', 'minuman', 'toilet', 'kamar',
    'panas', 'dingin', 'bau', 'lama', 'baru', 'besar', 'kecil',
    'dan', 'di', 'ke', 'dari', 'pada', 'dalam', 'ini', 'itu',
    'masih', 'hanya', 'telah', 'pernah', 'lagi', 'harus', 'mau', 'ada',
    'checkin', 'online', 'taxi', 'order',
}

EN_KEYWORDS = {
    'good', 'bad', 'great', 'poor', 'nice', 'terrible', 'worst', 'best',
    'awful', 'excellent', 'amazing', 'wonderful', 'horrible', 'fantastic',
    'perfect', 'disgusting', 'disappointing', 'disappointed',
    'clean', 'dirty', 'fast', 'slow', 'expensive', 'cheap', 'friendly',
    'rude', 'crowded', 'comfortable', 'convenient', 'quality', 'worth',
    'waste', 'sucks', 'awesome', 'love', 'hate', 'recommend', 'recommended',
    'very', 'really', 'so', 'too', 'much', 'way', 'issue', 'problem',
    'weekend', 'weekday', 'busy', 'quiet', 'calm',
    'beautiful', 'antique', 'view', 'sunset', 'relax', 'picnic', 'suitable',
    'small', 'large', 'big', 'long', 'short', 'quick',
    'wait', 'walk', 'queue', 'queuing', 'boarding', 'lift', 'escalator',
    'aircon', 'wifi', 'bridge', 'mall', 'shop', 'store', 'restaurant',
    'cafe', 'pub', 'staff', 'service', 'ticket',
    'visit', 'vist', 'ride', 'come', 'go', 'back', 'there', 'here',
    'people', 'folks', 'minute', 'hour',
    'the', 'is', 'are', 'was', 'were', 'be', 'been', 'being',
    'this', 'that', 'these', 'those', 'with', 'from', 'have', 'has',
    'not', 'no', 'but', 'like', 'they', 'them', 'their',
    'don', 'doesn', 'didn', 'isn', 'aren', 'wasn', 'weren',
    'won', 'wouldn', 'couldn', 'shouldn',
    'could', 'would', 'should',
    'ever', 'never', 'always',
}

MS_KEYWORDS = {
    'teruk', 'mesra', 'selesa', 'kualiti', 'berbaloi', 'syor',
    'korang', 'sahaja', 'lori',
}

NO_TEXT_MARKERS = {
    '', '[tanpa teks]', 'tanpa teks', '[no text]', 'no text',
    '[empty]', '(empty)',
}

INPUT_PATH = os.path.join("data", "raw", "review_pelabuhan(fix).csv")
INPUT_FALLBACK_PATHS = [
    os.path.join("data", "raw", "review_pelabuhan(fix).csv"),
    os.path.join("data", "raw", "review_pelabuhan(test).csv"),
    os.path.join("data", "raw", "review_pelabuhan1.csv"),
]

OUTPUT_DIR = os.path.join("data", "processed")
OUTPUT_FILENAME = "review_processed(fix).csv"

SAVE_DROPPED_AUDIT = True
AUDIT_DROPPED_FILENAME = "audit_dropped_rows.csv"
DROP_REASON_LABELS = {
    'no_text': 'Ulasan [Tanpa Teks]',
    'no_meaningful_text': 'Tidak ada teks bermakna (emoji/angka saja)',
    'duplicate': 'Duplikat',
    'unsupported_language': 'Bahasa tidak terdeteksi atau tidak didukung',
    'empty_after_stemming': 'Kosong setelah stemming',
}

TEXT_COL = 'review'

# Dedup hanya untuk ulasan yang LEBIH dari DEDUP_MIN_KATA kata. Ulasan pendek
# ("Bagus", "Good", "Mantap") sering kembar secara wajar karena ditulis orang
# berbeda, sehingga tidak boleh dibuang. Ulasan panjang yang persis sama (pelabuhan,
# bintang, tanggal, isi) jauh lebih mencurigakan: kemungkinan spam atau salinan ganda.
DEDUP_MIN_KATA = 6
SENTIMENT_COL = 'sentimen'

# [PRIVACY BY DESIGN / DATA MINIMIZATION]
# Kolom identitas pengguna ('nama_reviewer') tidak disertakan pada output
IDENTITY_COLUMNS = {'nama_reviewer', 'reviewer_name', 'author', 'username', 'user_id'}

OUTPUT_COLUMNS = [
    'lokasi', 'pelabuhan', 'rating',
    'tanggal', 'tanggal_estimasi',
    'review',
    'memiliki_foto', 'scraped_at',
    'valid_text', 'lang', 'translated_text', 'translation_status',
    'semi_clean_text', 'final_text',
]

ALLOWED_LANGS = {'id', 'en', 'ms'}
LANG_UND = 'und'
TRANSLATE_LANGS = {'en', 'ms'}

MIN_WORDS_FOR_DETECTION = 5
MAX_TRANSLATE_CHARS = 4900

# --- Pengaturan translasi -----------------------------------------------------
TRANSLATE_MIN_INTERVAL = 0.5           # jeda minimum antar request (detik)
TRANSLATE_MAX_RETRIES = 2              # retry per teks (total percobaan = 1 + ini)
TRANSLATE_BACKOFF_BASE = 2.0           # backoff error umum: 2s, 4s, ...
TRANSLATE_RATE_LIMIT_COOLDOWN = 15.0   # backoff rate limit: 15s, 30s, 60s (+jitter)
TRANSLATE_BACKOFF_MAX = 60.0

# Circuit breaker: dihitung per TEKS yang gagal setelah semua retry,
# bukan per percobaan. Setelah trip, jalankan cooldown lalu coba lagi (half-open).
TRANSLATE_CIRCUIT_BREAKER_THRESHOLD = 3
TRANSLATE_CIRCUIT_COOLDOWN = 120.0     # cooldown trip pertama (detik), lalu x2
TRANSLATE_CIRCUIT_COOLDOWN_MAX = 900.0
TRANSLATE_CIRCUIT_MAX_TRIPS = 3        # trip beruntun sebelum translasi dihentikan

# Setelah satu putaran penuh, baris yang masih gagal dicoba lagi (dengan jeda)
TRANSLATE_RETRY_PASSES = 2
TRANSLATE_PASS_COOLDOWN = 300.0
TRANSLATE_CACHE_SAVE_INTERVAL = 5

# Mode menjalankan preprocessing
MODE_FULL = "full"                # dari awal
MODE_RETRANSLATE = "retranslate"  # mulai dari translasi (hanya ulasan EN/MS yang belum berhasil)
MODE_CLEAN = "clean"              # mulai dari cleaning untuk semua ulasan
MODES = (MODE_FULL, MODE_RETRANSLATE, MODE_CLEAN)

SKIP_TRANSLATE = os.environ.get("SKIP_TRANSLATE", "0") == "1"

TRANSLATION_STATUSES = {
    "success": "✅ Berhasil diterjemahkan",
    "cached": "📦 Dari cache",
    "not_needed": "➖ Tidak perlu translate",
    "failed_rate_limit": "❌ Gagal: rate limit",
    "failed_other": "❌ Gagal: error lain",
    "skipped_circuit_open": "⏸  Skip: circuit breaker",
}
# Status yang berarti translasi belum berhasil dan layak dicoba ulang
TRANSLATION_FAILED_STATUSES = {"failed_rate_limit", "failed_other", "skipped_circuit_open"}
TRANSLATION_OK_STATUSES = {"success", "cached"}

# Penanda hasil sensor PII (muncul di CSV yang sudah diproses)
REDACTION_MARKER_REGEX = re.compile(r'\[(?:phone|email)_redacted\]', re.IGNORECASE)

# --- Engine translasi ---------------------------------------------------------
# deep : deep_translator.GoogleTranslator (halaman translate.google.com/m)
# gtx  : endpoint JSON translate.googleapis.com (kuota/blokir terpisah dari 'deep')
# auto : coba 'deep' dulu, jika gagal/diblokir pindah ke 'gtx' (dan sebaliknya)
ENGINES = ("auto", "deep", "gtx")
ENGINE_ORDER = {"auto": ("deep", "gtx"), "deep": ("deep",), "gtx": ("gtx",)}
ENGINE_BLOCK_SECONDS = 120.0     # engine yang kena 429 dilewati selama ini
GTX_URL = "https://translate.googleapis.com/translate_a/single"
GTX_MAX_CHARS = 1500
REQUEST_TIMEOUT = 20
BROWSER_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"),
    "Accept-Language": "en-US,en;q=0.9,id;q=0.8",
}


class _RequestsShim:
    """Dipasang ke deep_translator agar request-nya memakai User-Agent browser
    dan timeout (default-nya: UA 'python-requests' dan tanpa timeout)."""

    def get(self, url, **kw):
        kw.setdefault("headers", BROWSER_HEADERS)
        kw.setdefault("timeout", REQUEST_TIMEOUT)
        return requests.get(url, **kw)

    def __getattr__(self, name):
        return getattr(requests, name)


try:
    import deep_translator.google as _dt_google
    _dt_google.requests = _RequestsShim()
except Exception:  # versi deep_translator berbeda: lewati saja
    pass

# Regex PII (Nomor Telepon Indonesia/Singapura/Malaysia & Alamat Email)
PHONE_REGEX = re.compile(
    r'(?<!\d)(?:'
    r'(?:\(\+62\)|\+62|62|0)[\s.-]*8[1-9](?:[\s.-]*\d){6,10}'
    r'|\(08[1-9]\d{1,2}\)[\s.-]*\d{3,4}[\s.-]*\d{3,4}'
    r'|(?:\(\+65\)|\+65)[\s.-]*[689](?:[\s.-]*\d){7}'
    r'|(?:\(\+60\)|\+60)[\s.-]*1\d(?:[\s.-]*\d){7,8}'
    r')(?!\d)'
)
EMAIL_REGEX = re.compile(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b')


def _redact_pii(text):
    """Sensor nomor HP dan alamat email pada kolom teks sebelum disimpan ke CSV."""
    if text is None or (isinstance(text, float) and pd.isna(text)):
        return text
    s = str(text)
    s = PHONE_REGEX.sub('[PHONE_REDACTED]', s)
    s = EMAIL_REGEX.sub('[EMAIL_REDACTED]', s)
    return s


def _strip_pii_for_nlp(text):
    """Hapus nomor HP dan alamat email utuh sebelum tokenization/cleaning NLP."""
    s = str(text)
    s = PHONE_REGEX.sub(' ', s)
    s = EMAIL_REGEX.sub(' ', s)
    return s


def _sanitize_for_translate(text):
    """Hapus PII & penanda sensor sebelum teks dikirim ke API translasi eksternal.
    Jika tidak ada PII/marker (hasil sama persis dengan input), kembalikan string
    asli apa adanya agar cache key .translate_cache.json tetap cocok."""
    s = str(text)
    cleaned = _strip_pii_for_nlp(s)
    cleaned = REDACTION_MARKER_REGEX.sub(' ', cleaned)
    if cleaned == s:
        return s
    return re.sub(r'\s+', ' ', cleaned).strip()


def _norm_set(words):
    return {str(w).strip().lower() for w in words if str(w).strip()}


def _resolve_input_path(path=None):
    if path:
        return path if os.path.isfile(path) else None
    for p in INPUT_FALLBACK_PATHS:
        if os.path.isfile(p):
            return p
    return None


def _print_audit_trail(no_text_stats):
    if not no_text_stats:
        return
    print("\n" + "=" * 60, file=sys.stderr, flush=True)
    print("📊 AUDIT TRAIL DATA", file=sys.stderr, flush=True)
    print("=" * 60, file=sys.stderr, flush=True)
    print(f"  Total data mentah              : {no_text_stats.get('total_awal', 0)}",
          file=sys.stderr, flush=True)
    print(f"  - Ulasan [Tanpa Teks]          : {no_text_stats.get('removed_no_text', 0)}",
          file=sys.stderr, flush=True)
    print(f"  - Tanpa teks bermakna (emoji)  : {no_text_stats.get('removed_no_meaningful', 0)}",
          file=sys.stderr, flush=True)
    print(f"  - Duplikat                     : {no_text_stats.get('removed_dedup', 0)}",
          file=sys.stderr, flush=True)
    print(f"  - Bahasa tidak terdeteksi/didukung: {no_text_stats.get('removed_lang', 0)}",
          file=sys.stderr, flush=True)
    print(f"  - Kosong setelah stemming      : {no_text_stats.get('removed_empty_final', 0)}",
          file=sys.stderr, flush=True)
    print(f"  = Ulasan siap analisis         : {no_text_stats.get('kept', 0)}",
          file=sys.stderr, flush=True)
    print("=" * 60 + "\n", file=sys.stderr, flush=True)


class TextPreprocessor:
    def __init__(self, negation_words=None, domain_stopwords=None,
                 custom_stopwords=None, slang_dict=None,
                 skip_translate=None, out_dir=None,
                 drop_location_from_final=True, retry_passes=None, engine="auto",
                 protected_words=None):
        if engine not in ENGINES:
            raise ValueError(f"Engine tidak dikenal: {engine}. Pilihan: {ENGINES}")
        self.engine = engine
        self._engine_blocked_until = {}
        self.engine_used = {}
        factory_stem = StemmerFactory()
        self.stemmer = factory_stem.create_stemmer()
        self._stem_cache = {}

        factory_stop = StopWordRemoverFactory()
        self.base_stopwords = set(factory_stop.get_stop_words())

        self.negation_words = _norm_set(
            NEGATION_WORDS if negation_words is None else negation_words
        )
        self.domain_stopwords = _norm_set(
            DOMAIN_STOPWORDS if domain_stopwords is None else domain_stopwords
        )
        self.custom_stopwords = _norm_set(
            CUSTOM_STOPWORDS if custom_stopwords is None else custom_stopwords
        )
        self.protected_words = _norm_set(
            PROTECTED_WORDS if protected_words is None else protected_words
        )
        self.drop_location_from_final = bool(drop_location_from_final)
        self.location_stopwords_for_final = (
            _norm_set(LOCATION_STOPWORDS_FOR_FINAL)
            if self.drop_location_from_final else set()
        )

        raw_slang = SLANG_DICT if slang_dict is None else slang_dict
        self.slang_dict = {
            str(k).strip().lower(): str(v).strip().lower() for k, v in raw_slang.items()
        }

        self.all_stopwords = (
            ((self.base_stopwords | self.domain_stopwords) - self.negation_words)
            | self.custom_stopwords
        ) - self.protected_words

        stemmed_negation = {self._stem_word(w) for w in self.negation_words}
        stemmed_protected = {self._stem_word(w) for w in self.protected_words} - {''}
        stemmed_domain = {self._stem_word(w) for w in self.domain_stopwords}
        stemmed_location = {self._stem_word(w) for w in self.location_stopwords_for_final}
        self.stemmed_custom_stopwords = (
            {self._stem_word(w) for w in self.custom_stopwords} - {''}
        ) - stemmed_protected
        self.stemmed_domain_stopwords = (
            ((stemmed_domain | stemmed_location) - stemmed_negation) - {''}
        ) - stemmed_protected

        self.skip_translate = SKIP_TRANSLATE if skip_translate is None else skip_translate

        cache_dir = out_dir if out_dir else OUTPUT_DIR
        self._translate_cache_path = os.path.join(cache_dir, ".translate_cache.json")
        self._translate_cache = self._load_translate_cache()
        self._last_translate_ts = 0.0
        self._dirty_cache = False
        self._translator_disabled = False
        self._consecutive_failures = 0   # jumlah TEKS beruntun yang gagal total
        self._circuit_trips = 0          # trip beruntun tanpa satu pun sukses
        self._success_since_save = 0
        self._translators = {}           # GoogleTranslator per bahasa sumber
        self.retry_passes = (TRANSLATE_RETRY_PASSES if retry_passes is None
                             else max(0, int(retry_passes)))

        self.stats = {
            "success": 0, "cached": 0, "failed_rate_limit": 0,
            "failed_other": 0, "skipped_circuit_open": 0, "not_needed": 0,
        }

        self.no_text_stats = {
            "total_awal": 0, "removed_no_text": 0, "removed_no_meaningful": 0,
            "removed_lang": 0, "removed_dedup": 0, "removed_empty_final": 0,
            "kept": 0,
        }

    # ------------------------------------------------------------------
    # Cache
    # ------------------------------------------------------------------
    def _load_translate_cache(self):
        if os.path.exists(self._translate_cache_path):
            try:
                with open(self._translate_cache_path, "r", encoding="utf-8") as f:
                    return json.load(f)
            except Exception:
                pass
        return {}

    def save_translate_cache(self, force=False):
        if not self._translate_cache:
            return
        if not self._dirty_cache and not force:
            return
        try:
            os.makedirs(os.path.dirname(self._translate_cache_path) or ".", exist_ok=True)
            tmp = self._translate_cache_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._translate_cache, f, ensure_ascii=False)
            os.replace(tmp, self._translate_cache_path)
            self._dirty_cache = False
            self._success_since_save = 0
            print(f"   💾 Cache saved ({len(self._translate_cache)} entri)",
                  file=sys.stderr, flush=True)
        except Exception as e:
            print(f"⚠️  Gagal menyimpan cache: {e}", file=sys.stderr, flush=True)

    @staticmethod
    def _cache_key(text):
        return hashlib.md5(text.encode("utf-8")).hexdigest()

    # ------------------------------------------------------------------
    # Stems
    # ------------------------------------------------------------------
    def _stem_word(self, word):
        if word not in self._stem_cache:
            self._stem_cache[word] = self.stemmer.stem(word)
        return self._stem_cache[word]

    # ------------------------------------------------------------------
    # Dedup (Anti-Data Poisoning / Spam Flooding) - hanya ulasan > DEDUP_MIN_KATA kata
    # ------------------------------------------------------------------
    def deduplicate_reviews(self, df, text_col=TEXT_COL):
        if df.empty or text_col not in df.columns:
            stats = {"before": len(df), "after": len(df), "removed": 0, "subset": []}
            df.attrs["dedup_stats"] = stats
            return df, stats
        subset = [c for c in ("pelabuhan", "rating", "tanggal", text_col)
                  if c in df.columns]
        if text_col not in subset:
            subset = [text_col]
        before = len(df)

        # Normalisasi key sementara agar nilai teks asli di df tidak ikut berubah
        key_df = pd.DataFrame(index=df.index)
        for col in subset:
            key_df[col] = (
                df[col].fillna('').astype(str)
                .str.replace(r'\s+', ' ', regex=True)
                .str.strip().str.casefold()
            )
        # Hanya ulasan panjang yang dicek. Teks pada satu grup duplikat identik
        # (sudah dinormalisasi), jadi jumlah katanya pasti sama di seluruh grup.
        n_kata = key_df[text_col].str.split().str.len()
        eligible = n_kata > DEDUP_MIN_KATA
        mask_keep = ~key_df.duplicated(keep="first") | ~eligible
        df = df[mask_keep].copy()

        stats = {"before": before, "after": len(df),
                 "removed": before - len(df), "subset": subset,
                 "min_kata": DEDUP_MIN_KATA, "dicek": int(eligible.sum())}
        df.attrs["dedup_stats"] = stats
        return df, stats

    # ------------------------------------------------------------------
    # Deteksi Bahasa
    # ------------------------------------------------------------------
    def detect_and_filter_language(self, text):
        if text is None:
            return None, None, None, 'none'
        text = str(text).strip()
        if not text:
            return None, None, None, 'empty'

        probe = re.sub(r'http\S+|www\S+', '', text)
        probe = emoji.replace_emoji(probe, replace=' ')
        words = re.findall(r'[A-Za-z]+', probe)

        if not words:
            return None, None, None, 'no_words'

        lower_words = [w.lower() for w in words]
        n_words = len(lower_words)
        n_unique = len(set(lower_words))

        id_hits = sum(1 for w in lower_words if w in ID_KEYWORDS)
        en_hits = sum(1 for w in lower_words if w in EN_KEYWORDS)
        ms_hits = sum(1 for w in lower_words if w in MS_KEYWORDS)
        prefix = (f"words={n_words} uniq={n_unique} "
                  f"id={id_hits} en={en_hits} ms={ms_hits}")

        ranked = sorted(
            [('id', id_hits), ('en', en_hits), ('ms', ms_hits)],
            key=lambda x: x[1], reverse=True,
        )
        top_lang, top_hits = ranked[0]
        second_hits = ranked[1][1]

        if top_hits >= 2 and top_hits >= 2 * max(second_hits, 1):
            return text, top_lang, top_lang, f"{prefix} decision={top_lang}(clear)"

        if n_words < MIN_WORDS_FOR_DETECTION:
            if top_hits > 0 and top_hits == second_hits:
                return text, LANG_UND, None, (
                    f"{prefix} decision=und(ambiguous_short)"
                )
            if top_lang in ('en', 'ms') and top_hits >= 1 and id_hits == 0:
                return text, top_lang, top_lang, (
                    f"{prefix} decision={top_lang}(short_keyword_only)"
                )
            return text, 'id', 'id', (
                f"{prefix} decision=id(short_default)"
            )

        try:
            ld_result = detect(probe)
            ld_note = f"langdetect={ld_result}"
        except Exception as e:
            ld_result = None
            ld_note = f"langdetect_error={type(e).__name__}"

        if ld_result in ALLOWED_LANGS:
            return text, ld_result, ld_result, f"{prefix} {ld_note}"

        if id_hits >= 1 and id_hits > max(en_hits, ms_hits):
            return text, 'id', ld_result, (
                f"{prefix} {ld_note} decision=id(keyword_override)"
            )
        if en_hits >= 1 and en_hits > max(id_hits, ms_hits):
            return text, 'en', ld_result, (
                f"{prefix} {ld_note} decision=en(keyword_override)"
            )
        if ms_hits >= 1 and ms_hits > max(id_hits, en_hits):
            return text, 'ms', ld_result, (
                f"{prefix} {ld_note} decision=ms(keyword_override)"
            )

        return text, LANG_UND, ld_result, (
            f"{prefix} {ld_note} decision=und(fallback)"
        )

    # ------------------------------------------------------------------
    # Translasi + Circuit Breaker
    # ------------------------------------------------------------------
    def _throttle(self):
        elapsed = time.time() - self._last_translate_ts
        if elapsed < TRANSLATE_MIN_INTERVAL:
            time.sleep(TRANSLATE_MIN_INTERVAL - elapsed)

    def _get_translator(self, source):
        """Satu GoogleTranslator per bahasa sumber (dipakai ulang antar request)."""
        tr = self._translators.get(source)
        if tr is None:
            tr = GoogleTranslator(source=source, target='id')
            self._translators[source] = tr
        return tr

    @staticmethod
    def _split_text(text, limit=MAX_TRANSLATE_CHARS):
        """Pecah teks panjang per kalimat (<= limit) agar tidak terpotong."""
        if len(text) <= limit:
            return [text]
        chunks, cur = [], ''
        for sent in re.split(r'(?<=[.!?\n])\s+', text):
            while len(sent) > limit:
                if cur:
                    chunks.append(cur)
                    cur = ''
                chunks.append(sent[:limit])
                sent = sent[limit:]
            if not sent:
                continue
            if cur and len(cur) + 1 + len(sent) > limit:
                chunks.append(cur)
                cur = sent
            else:
                cur = f"{cur} {sent}" if cur else sent
        if cur:
            chunks.append(cur)
        return chunks

    @staticmethod
    def _gtx_translate(chunk, source):
        """Translasi lewat endpoint JSON translate.googleapis.com."""
        r = requests.get(
            GTX_URL,
            params={"client": "gtx", "sl": source, "tl": "id", "dt": "t", "q": chunk},
            headers=BROWSER_HEADERS, timeout=REQUEST_TIMEOUT,
        )
        if r.status_code == 429:
            raise TooManyRequests()
        if r.status_code != 200:
            raise RequestError(f"HTTP {r.status_code} dari endpoint gtx")
        try:
            data = r.json()
            return ''.join(p[0] for p in data[0] if p and p[0])
        except Exception:
            # biasanya halaman blokir/captcha, bukan JSON
            raise TranslationNotFound(chunk)

    def _engine_order(self):
        names = ENGINE_ORDER[self.engine]
        now = time.time()
        free = [n for n in names if self._engine_blocked_until.get(n, 0) <= now]
        return free or list(names)   # semua sedang diblokir -> coba semuanya lagi

    def _translate_chunk(self, name, chunk, source):
        if name == "deep":
            out = self._get_translator(source).translate(chunk)
        else:
            out = self._gtx_translate(chunk, source)
        if not isinstance(out, str) or not out.strip():
            raise TranslationNotFound(chunk)
        return out

    def _translate_once(self, text, source):
        """Satu kali translasi (semua potongan harus berhasil). Jika satu engine
        gagal/diblokir, pindah ke engine berikutnya. Raise jika semuanya gagal."""
        errors = []
        for name in self._engine_order():
            limit = MAX_TRANSLATE_CHARS if name == "deep" else GTX_MAX_CHARS
            try:
                parts = [self._translate_chunk(name, c, source)
                         for c in self._split_text(text, limit)]
            except TooManyRequests as e:
                self._engine_blocked_until[name] = time.time() + ENGINE_BLOCK_SECONDS
                errors.append(e)
            except (RequestError, TranslationNotFound,
                    requests.exceptions.RequestException) as e:
                errors.append(e)
            else:
                self.engine_used[name] = self.engine_used.get(name, 0) + 1
                return ' '.join(parts)
        for e in errors:
            if isinstance(e, TooManyRequests):
                raise e
        raise errors[-1]

    @staticmethod
    def _jitter(seconds):
        return seconds * random.uniform(0.8, 1.2)

    def _reset_circuit(self):
        """Buka kembali translasi dalam kondisi half-open: 1 kegagalan -> trip lagi."""
        self._translator_disabled = False
        self._circuit_trips = 0
        self._consecutive_failures = TRANSLATE_CIRCUIT_BREAKER_THRESHOLD - 1

    def _on_text_failed(self):
        """Dipanggil saat satu teks gagal total (semua retry habis)."""
        self._consecutive_failures += 1
        if self._consecutive_failures < TRANSLATE_CIRCUIT_BREAKER_THRESHOLD:
            return
        self._circuit_trips += 1
        self.save_translate_cache(force=True)
        if self._circuit_trips > TRANSLATE_CIRCUIT_MAX_TRIPS:
            print(f"\n🛑 CIRCUIT BREAKER: {TRANSLATE_CIRCUIT_MAX_TRIPS} kali trip "
                  f"beruntun. Translasi dihentikan untuk sesi ini.",
                  file=sys.stderr, flush=True)
            self._translator_disabled = True
            return
        cooldown = min(
            TRANSLATE_CIRCUIT_COOLDOWN * (2 ** (self._circuit_trips - 1)),
            TRANSLATE_CIRCUIT_COOLDOWN_MAX,
        )
        print(f"\n🛑 CIRCUIT BREAKER (trip {self._circuit_trips}/"
              f"{TRANSLATE_CIRCUIT_MAX_TRIPS}): {TRANSLATE_CIRCUIT_BREAKER_THRESHOLD} "
              f"teks beruntun gagal. Istirahat {cooldown:.0f}s lalu coba lagi...",
              file=sys.stderr, flush=True)
        time.sleep(cooldown)
        self._consecutive_failures = TRANSLATE_CIRCUIT_BREAKER_THRESHOLD - 1

    def translate_if_needed(self, text, lang):
        """Terjemahkan satu teks EN/MS -> ID. Return (teks, status)."""
        if self.skip_translate:
            return text, "not_needed"
        if lang not in TRANSLATE_LANGS:
            return text, "not_needed"
        text = str(text)
        if not text.strip():
            return text, "not_needed"

        key = self._cache_key(text)
        if key in self._translate_cache:
            return self._translate_cache[key], "cached"
        if self._translator_disabled:
            return text, "skipped_circuit_open"

        self._throttle()
        kind = None
        for attempt in range(TRANSLATE_MAX_RETRIES + 1):
            try:
                result = self._translate_once(text, lang)
            except TooManyRequests:
                kind = "rate_limit"
                wait = min(TRANSLATE_RATE_LIMIT_COOLDOWN * (2 ** attempt),
                           TRANSLATE_BACKOFF_MAX)
            except (RequestError, TranslationNotFound,
                    requests.exceptions.RequestException) as e:
                # Termasuk TranslationNotFound: Google sering membalas halaman
                # blokir (HTTP 200) yang tidak berisi hasil -> anggap sementara.
                kind = "other"
                wait = min(TRANSLATE_BACKOFF_BASE ** (attempt + 1), TRANSLATE_BACKOFF_MAX)
                last_err = type(e).__name__
            except Exception as e:
                # Error tak terduga (bug / input tidak valid): tidak di-retry
                # dan tidak dihitung ke circuit breaker.
                print(f"⚠️  Translasi gagal ({type(e).__name__}: {e}).",
                      file=sys.stderr, flush=True)
                self._last_translate_ts = time.time()
                return text, "failed_other"
            else:
                self._last_translate_ts = time.time()
                self._consecutive_failures = 0
                self._circuit_trips = 0
                self._translate_cache[key] = result
                self._dirty_cache = True
                self._success_since_save += 1
                if self._success_since_save >= TRANSLATE_CACHE_SAVE_INTERVAL:
                    self.save_translate_cache()
                return result, "success"

            self._last_translate_ts = time.time()
            if attempt < TRANSLATE_MAX_RETRIES:
                wait = self._jitter(wait)
                label = "TooManyRequests" if kind == "rate_limit" else last_err
                print(f"⚠️  {label} (percobaan {attempt + 1}/"
                      f"{TRANSLATE_MAX_RETRIES + 1}). Tunggu {wait:.0f}s...",
                      file=sys.stderr, flush=True)
                time.sleep(wait)

        self._on_text_failed()
        return text, ("failed_rate_limit" if kind == "rate_limit" else "failed_other")

    def _tally(self, statuses):
        for k in self.stats:
            self.stats[k] = sum(1 for s in statuses if s == k)

    def translate_batch(self, texts, langs):
        """Terjemahkan banyak teks. Baris yang gagal dicoba lagi di putaran
        berikutnya (setelah jeda). Return (list_teks, list_status)."""
        n = len(texts)
        out = list(texts)
        status = ["not_needed"] * n
        if self.skip_translate:
            self._tally(status)
            return out, status

        pending = [i for i in range(n)
                   if langs[i] in TRANSLATE_LANGS and str(texts[i]).strip()]
        try:
            for pass_no in range(self.retry_passes + 1):
                if not pending:
                    break
                if pass_no > 0:
                    heavy = any(status[i] in ("failed_rate_limit", "skipped_circuit_open")
                                for i in pending)
                    pause = TRANSLATE_PASS_COOLDOWN if heavy else 5.0
                    print(f"\n🔁 Putaran ulang {pass_no}/{self.retry_passes}: "
                          f"{len(pending)} ulasan belum berhasil. "
                          f"Istirahat {pause:.0f}s...", file=sys.stderr, flush=True)
                    time.sleep(pause)
                    self._reset_circuit()

                failed = []
                ok = 0
                for k, i in enumerate(pending, 1):
                    res, st = self.translate_if_needed(texts[i], langs[i])
                    out[i], status[i] = res, st
                    if st in TRANSLATION_FAILED_STATUSES:
                        failed.append(i)
                    elif st in TRANSLATION_OK_STATUSES:
                        ok += 1
                    if k % 25 == 0:
                        print(f"   · translasi {k}/{len(pending)} "
                              f"(putaran {pass_no + 1}) | ✓{ok} ❌{len(failed)}",
                              file=sys.stderr, flush=True)
                pending = failed
        finally:
            self.save_translate_cache(force=True)
            self._tally(status)

        if self.engine_used:
            print("   · engine terpakai: " + ", ".join(
                f"{k}={v}" for k, v in sorted(self.engine_used.items())),
                file=sys.stderr, flush=True)
        if pending:
            print(f"\n⚠️  {len(pending)} ulasan masih belum diterjemahkan. Jalankan "
                  f"ulang nanti dengan:  python preprocessing.py --mode "
                  f"{MODE_RETRANSLATE}", file=sys.stderr, flush=True)
        return out, status

    # ------------------------------------------------------------------
    # Cleaning + PII Scrubbing
    # ------------------------------------------------------------------
    def clean_text(self, text):
        text = str(text).lower()
        # [PRIVACY] Hapus nomor HP & email utuh sebelum pembersihan simbol
        text = _strip_pii_for_nlp(text)
        # Penanda sensor ([PHONE_REDACTED]/[EMAIL_REDACTED]) dari CSV hasil proses
        # sebelumnya jangan sampai menjadi kata "phone"/"redacted" di teks NLP.
        text = REDACTION_MARKER_REGEX.sub(' ', text)
        # Hapus karakter ikon Private Use Area Google Maps sebelum emoji
        text = re.sub(r'[\ue000-\uf8ff]', ' ', text)

        for pat in [
            r"lihat terjemahan\s*\([^)]*\)", r"lihat terjemahan\b",
            r"lihat terjemahan lainnya\b", r"terjemahkan ulasan ini\b",
            r"lihat versi asli\s*\([^)]*\)", r"lihat versi asli\b",
            r"see translation\s*\([^)]*\)", r"see translation\b",
            r"see original\s*\([^)]*\)", r"see original\b",
            r"view original\s*\([^)]*\)", r"view original\b",
            r"translated by google\b", r"diterjemahkan oleh google\b",
            r"\(translated by google\)", r"\(diterjemahkan oleh google\)",
            r"\(original\)", r"\(asli\)",
        ]:
            text = re.sub(pat, " ", text, flags=re.IGNORECASE)
        text = emoji.replace_emoji(text, replace=' ')
        text = re.sub(r'(https?://\S+|www\.\S+)', ' ', text)
        text = re.sub(r'[^a-z\s]', ' ', text)
        text = re.sub(r'(.)\1{2,}', r'\1', text)
        text = re.sub(r'\s+', ' ', text).strip()
        return text

    def normalize_slang(self, text):
        return ' '.join(self.slang_dict.get(w, w) for w in text.split())

    def remove_stopwords_and_stem(self, text):
        words = [w for w in text.split() if w not in self.all_stopwords]
        stemmed = [
            w if (w in self.negation_words and w not in self.custom_stopwords)
            else self._stem_word(w)
            for w in words
        ]
        result = []
        for w in stemmed:
            if not w or w in self.stemmed_custom_stopwords:
                continue
            is_negation = w in self.negation_words
            if not is_negation and w in self.stemmed_domain_stopwords:
                continue
            result.append(w)
        return ' '.join(result)

    # ------------------------------------------------------------------
    # Finalize
    # ------------------------------------------------------------------
    def _finalize(self, df, sentiment_col, dedup_stats, dropped_frames):
        df.attrs['sentiment_col'] = sentiment_col
        df.attrs['dedup_stats'] = dedup_stats
        df.attrs['translate_stats'] = self.stats
        df.attrs['no_text_stats'] = self.no_text_stats
        if dropped_frames:
            df.attrs['dropped_audit'] = pd.concat(
                dropped_frames, ignore_index=True, sort=False
            )
        else:
            df.attrs['dropped_audit'] = pd.DataFrame()
        return df

    def apply_cleaning_steps(self, df, mask=None):
        """Cleaning -> normalisasi slang -> stopword + stemming, dibaca dari
        kolom 'translated_text'. Hasil ke 'semi_clean_text' & 'final_text'.
        `mask` (boolean Series) membatasi baris yang diproses; None = semua."""
        idx = df.index if mask is None else df.index[mask]
        total = len(idx)
        if total == 0:
            print("ℹ️  Tidak ada baris yang perlu di-cleaning.",
                  file=sys.stderr, flush=True)
            return df

        print(f"\n🧹 Cleaning teks & PII scrubbing ({total} baris)...",
              file=sys.stderr, flush=True)
        semi = df.loc[idx, 'translated_text'].fillna('').apply(self.clean_text)
        print("✅ Cleaning selesai.", file=sys.stderr, flush=True)

        print(f"🔄 Normalisasi slang ({total} baris)...", file=sys.stderr, flush=True)
        semi = semi.apply(self.normalize_slang)
        print("✅ Normalisasi slang selesai.", file=sys.stderr, flush=True)

        print(f"🌱 Stemming & stopword removal ({total} baris)...",
              file=sys.stderr, flush=True)
        final_texts = []
        for i, text in enumerate(semi, 1):
            final_texts.append(self.remove_stopwords_and_stem(text))
            if i % 250 == 0 or i == total:
                print(f"   · stemming {i}/{total} baris "
                      f"| cache kata: {len(self._stem_cache)}",
                      file=sys.stderr, flush=True)
        print("✅ Stemming selesai.", file=sys.stderr, flush=True)

        df.loc[idx, 'semi_clean_text'] = semi.tolist()
        df.loc[idx, 'final_text'] = final_texts
        return df

    @staticmethod
    def _has_letters(t):
        if not isinstance(t, str):
            return False
        probe = re.sub(r'http\S+|www\S+', '', t)
        probe = emoji.replace_emoji(probe, replace=' ')
        return bool(re.search(r'[A-Za-z]', probe))

    # ------------------------------------------------------------------
    # Pipeline
    # ------------------------------------------------------------------
    def process_dataframe(self, df, text_col=TEXT_COL, sentiment_col=SENTIMENT_COL):
        if df.empty or text_col not in df.columns:
            return df
        if sentiment_col not in df.columns:
            sentiment_col = None

        dropped_frames = []
        self.no_text_stats["total_awal"] = len(df)

        df = df.copy()

        # [DATA MINIMIZATION] Hapus kolom identitas pengguna jika masih ada pada CSV lama
        cols_to_drop = [c for c in df.columns if c.strip().lower() in IDENTITY_COLUMNS]
        if cols_to_drop:
            df = df.drop(columns=cols_to_drop)
            print(f"🔒 Data Minimization: kolom identitas dihapus {cols_to_drop}",
                  file=sys.stderr, flush=True)

        df[text_col] = df[text_col].fillna('').astype(str).str.strip()

        # ============================================================
        # 1. FILTER ULASAN TANPA TEKS
        # ============================================================
        mask_no_text = df[text_col].str.lower().isin(NO_TEXT_MARKERS)
        n_no_text = int(mask_no_text.sum())
        self.no_text_stats["removed_no_text"] = n_no_text
        if n_no_text:
            dropped = df[mask_no_text].copy()
            dropped['_drop_reason'] = 'no_text'
            dropped_frames.append(dropped)
        df = df[~mask_no_text].copy()

        print("\n" + "=" * 60, file=sys.stderr, flush=True)
        print("📊 FILTER AWAL DATA", file=sys.stderr, flush=True)
        print("=" * 60, file=sys.stderr, flush=True)
        print(f"  Total data mentah         : {self.no_text_stats['total_awal']}",
              file=sys.stderr, flush=True)
        print(f"  Ulasan [Tanpa Teks]       : {n_no_text} (dibuang)",
              file=sys.stderr, flush=True)
        print(f"  Ulasan dengan teks        : {len(df)}",
              file=sys.stderr, flush=True)
        print("=" * 60 + "\n", file=sys.stderr, flush=True)

        if df.empty:
            self.no_text_stats["kept"] = 0
            return self._finalize(
                df, sentiment_col,
                {"before": 0, "after": 0, "removed": 0, "subset": []},
                dropped_frames,
            )

        # ============================================================
        # 1b. FILTER TANPA TEKS BERMAKNA (emoji/angka saja)
        # ============================================================
        mask_no_meaning = ~df[text_col].apply(self._has_letters)
        n_no_meaning = int(mask_no_meaning.sum())
        self.no_text_stats["removed_no_meaningful"] = n_no_meaning
        if n_no_meaning:
            dropped = df[mask_no_meaning].copy()
            dropped['_drop_reason'] = 'no_meaningful_text'
            dropped_frames.append(dropped)
        df = df[~mask_no_meaning].copy()

        if n_no_meaning:
            print(f"🗑  {n_no_meaning} ulasan tanpa teks bermakna "
                  f"(emoji/angka saja) dibuang.", file=sys.stderr, flush=True)

        if df.empty:
            self.no_text_stats["kept"] = 0
            return self._finalize(
                df, sentiment_col,
                {"before": 0, "after": 0, "removed": 0, "subset": []},
                dropped_frames,
            )

        # ============================================================
        # 2. DEDUP
        # ============================================================
        df['_audit_row_id'] = range(len(df))
        before_dedup_df = df.copy()
        df, dedup_stats = self.deduplicate_reviews(df, text_col)
        if dedup_stats['removed'] > 0:
            kept_ids = set(df['_audit_row_id'].tolist())
            dropped = before_dedup_df[
                ~before_dedup_df['_audit_row_id'].isin(kept_ids)
            ].copy()
            dropped['_drop_reason'] = 'duplicate'
            dropped_frames.append(dropped)
        self.no_text_stats["removed_dedup"] = dedup_stats['removed']

        # ============================================================
        # 3. DETEKSI BAHASA
        # ============================================================
        print(f"🌐 Mendeteksi bahasa untuk {len(df)} baris...",
              file=sys.stderr, flush=True)
        results = []
        for i, text in enumerate(df[text_col], 1):
            results.append(self.detect_and_filter_language(text))
            if i % 500 == 0:
                print(f"   · deteksi bahasa {i}/{len(df)}", file=sys.stderr, flush=True)

        df['valid_text'] = [r[0] for r in results]
        df['lang'] = [r[1] for r in results]
        df['_detected_lang'] = [r[2] for r in results]
        df['_detail_deteksi'] = [r[3] for r in results]

        n_short = int(df['_detail_deteksi'].str.contains(
            'short_default|short_keyword_only', na=False).sum())
        if n_short:
            print(f"   ℹ️  {n_short} baris memakai aturan teks pendek "
                  f"(short_default / short_keyword_only).",
                  file=sys.stderr, flush=True)
        n_override = int(df['_detail_deteksi'].str.contains(
            'keyword_override', na=False).sum())
        if n_override:
            print(f"   ℹ️  {n_override} baris di-override ke id/en/ms karena "
                  f"langdetect tidak mendukung.", file=sys.stderr, flush=True)
        n_ambig = int(df['_detail_deteksi'].str.contains(
            'ambiguous_short|und\\(', na=False).sum())
        if n_ambig:
            print(f"   ℹ️  {n_ambig} baris ambigu (lang='und', tetap dipertahankan).",
                  file=sys.stderr, flush=True)

        mask_invalid_lang = df['valid_text'].isna()
        n_invalid = int(mask_invalid_lang.sum())
        if n_invalid:
            dropped = df[mask_invalid_lang].copy()
            dropped['_drop_reason'] = 'unsupported_language'
            dropped_frames.append(dropped)
        self.no_text_stats["removed_lang"] = n_invalid
        df = df[~mask_invalid_lang].copy()

        print(f"✅ Deteksi selesai. {len(df)} valid ({n_invalid} dibuang).",
              file=sys.stderr, flush=True)

        if df.empty:
            self.no_text_stats["kept"] = 0
            return self._finalize(df, sentiment_col, dedup_stats, dropped_frames)

        total = len(df)

        # ============================================================
        # 4. TRANSLASI
        # ============================================================
        # Siapkan teks yang sudah disanitasi (tanpa PII & penanda sensor) sebelum
        # dikirim ke API translasi eksternal. Teks tanpa PII dikembalikan apa adanya
        # agar cache key .translate_cache.json tetap cocok.
        texts_for_translate = [
            _sanitize_for_translate(t) if lang in TRANSLATE_LANGS else t
            for t, lang in zip(df['valid_text'], df['lang'])
        ]

        need_translate = int(sum(1 for l in df['lang'] if l in TRANSLATE_LANGS))
        if self.skip_translate and need_translate > 0:
            print(f"\n⚠️  SKIP_TRANSLATE aktif: {need_translate} ulasan EN/MS "
                  f"akan MELEWATI translasi.", file=sys.stderr, flush=True)
        elif need_translate and not self.skip_translate:
            cached_count = sum(
                1 for text, lang in zip(texts_for_translate, df['lang'])
                if lang in TRANSLATE_LANGS
                and self._cache_key(str(text)) in self._translate_cache
            )
            print(f"\n🌐 Translasi: {need_translate} baris perlu diterjemahkan "
                  f"(cache hit: {cached_count}). Total: {total}.",
                  file=sys.stderr, flush=True)
        elif self.skip_translate:
            print("\n🌐 Translasi dimatikan (SKIP_TRANSLATE=1).",
                  file=sys.stderr, flush=True)

        translated, statuses = self.translate_batch(
            texts_for_translate, df['lang'].tolist()
        )

        # Untuk baris yang TIDAK berhasil diterjemahkan (not_needed, gagal, skip),
        # kembalikan translated_text ke valid_text asli agar langkah 9 (sensor PII)
        # menandai [PHONE_REDACTED]/[EMAIL_REDACTED] secara konsisten.
        valid_text_list = df['valid_text'].tolist()
        for i, st in enumerate(statuses):
            if st not in TRANSLATION_OK_STATUSES:
                translated[i] = valid_text_list[i]

        df['translated_text'] = translated
        df['translation_status'] = statuses

        # ============================================================
        # 5-7. CLEANING (+ PII SCRUBBING) -> NORMALISASI SLANG -> STEMMING
        # ============================================================
        df = self.apply_cleaning_steps(df)

        # ============================================================
        # 8. FILTER KOSONG SETELAH STEMMING
        # ============================================================
        mask_empty = df['final_text'].fillna('').astype(str).str.strip() == ''
        n_empty = int(mask_empty.sum())
        if n_empty:
            dropped = df[mask_empty].copy()
            dropped['_drop_reason'] = 'empty_after_stemming'
            dropped_frames.append(dropped)
        self.no_text_stats["removed_empty_final"] = n_empty
        df = df[~mask_empty].reset_index(drop=True)
        if n_empty > 0:
            print(f"🗑  {n_empty} baris kosong dibuang setelah stemming.",
                  file=sys.stderr, flush=True)

        self.no_text_stats["kept"] = len(df)
        if df.empty:
            return self._finalize(df, sentiment_col, dedup_stats, dropped_frames)

        # ============================================================
        # 9. SENSOR PII PADA KOLOM TEKS MENTAH & REORDER KOLOM
        # ============================================================
        for col in (text_col, "valid_text", "translated_text"):
            if col in df.columns:
                df[col] = df[col].apply(_redact_pii)

        ordered = [c for c in OUTPUT_COLUMNS if c in df.columns]
        if text_col not in ordered:
            ordered.append(text_col)
        if sentiment_col:
            ordered = [c for c in ordered if c != sentiment_col]
            ordered.insert(ordered.index(text_col) + 1, sentiment_col)
        rest = [c for c in df.columns
                if c not in ordered and not c.startswith('_')]
        df = df[ordered + rest]
        return self._finalize(df, sentiment_col, dedup_stats, dropped_frames)

    # ------------------------------------------------------------------
    # Resume dari tahap tertentu (memakai CSV hasil preprocessing sebelumnya)
    # ------------------------------------------------------------------
    def resume_dataframe(self, df, mode, text_col=TEXT_COL, sentiment_col=SENTIMENT_COL):
        """
        MODE_RETRANSLATE : terjemahkan hanya ulasan EN/MS yang belum berhasil
                           diterjemahkan, lalu cleaning -> slang -> stemming
                           HANYA untuk baris yang baru berhasil diterjemahkan.
        MODE_CLEAN       : cleaning -> slang -> stemming untuk SEMUA ulasan
                           (memakai 'translated_text' yang sudah ada).
        """
        required = {'translated_text'}
        if mode == MODE_RETRANSLATE:
            required |= {'lang', 'valid_text', 'translation_status'}
        missing = sorted(required - set(df.columns))
        if missing:
            raise ValueError(
                f"Kolom {missing} tidak ada di CSV. Mode '{mode}' membutuhkan CSV "
                f"hasil preprocessing (jalankan mode '{MODE_FULL}' dulu)."
            )
        if mode == MODE_RETRANSLATE and self.skip_translate:
            raise ValueError(f"Mode '{MODE_RETRANSLATE}' tidak bisa dipakai bersama "
                             f"--no-translate / SKIP_TRANSLATE=1.")

        df = df.copy().reset_index(drop=True)

        # [DATA MINIMIZATION] Hapus kolom identitas pengguna jika masih ada
        cols_to_drop = [c for c in df.columns if c.strip().lower() in IDENTITY_COLUMNS]
        if cols_to_drop:
            df = df.drop(columns=cols_to_drop)
            print(f"🔒 Data Minimization: kolom identitas dihapus {cols_to_drop}",
                  file=sys.stderr, flush=True)

        if sentiment_col not in df.columns:
            sentiment_col = None
        dropped_frames = []
        self.no_text_stats["total_awal"] = len(df)

        if mode == MODE_RETRANSLATE:
            # Cast ke object agar df.at[i, ...] tidak error dtype pandas
            df['translated_text'] = df['translated_text'].astype(object)
            if 'translation_status' in df.columns:
                df['translation_status'] = df['translation_status'].astype(object)

            need = (df['lang'].isin(TRANSLATE_LANGS)
                    & ~df['translation_status'].isin(TRANSLATION_OK_STATUSES))
            idx = df.index[need]
            print(f"\n🔁 Mode {MODE_RETRANSLATE}: {len(idx)} dari {len(df)} ulasan "
                  f"EN/MS belum berhasil diterjemahkan.", file=sys.stderr, flush=True)

            newly_ok = pd.Series(False, index=df.index)
            if len(idx):
                # Fallback ke kolom teks asli jika valid_text NaN/kosong
                if text_col in df.columns:
                    fallback = df.loc[idx, text_col].fillna('').astype(str)
                else:
                    fallback = pd.Series('', index=idx)
                raw_valid = df.loc[idx, 'valid_text']
                has_content = raw_valid.notna() & raw_valid.astype(str).str.strip().ne('')
                src = raw_valid.astype(str).where(has_content, fallback)
                src = src.apply(_sanitize_for_translate)

                translated, statuses = self.translate_batch(
                    src.tolist(), df.loc[idx, 'lang'].tolist()
                )
                for i, tr, st in zip(idx, translated, statuses):
                    if st == "not_needed":
                        continue
                    df.at[i, 'translation_status'] = st
                    if st in TRANSLATION_OK_STATUSES:
                        df.at[i, 'translated_text'] = tr
                        newly_ok[i] = True
            print(f"✅ {int(newly_ok.sum())} ulasan baru berhasil diterjemahkan.",
                  file=sys.stderr, flush=True)
            df = self.apply_cleaning_steps(df, mask=newly_ok)
        else:
            print(f"\n🔁 Mode {MODE_CLEAN}: cleaning -> slang -> stemming untuk "
                  f"semua {len(df)} ulasan.", file=sys.stderr, flush=True)
            df = self.apply_cleaning_steps(df)

        if 'final_text' not in df.columns:
            df['final_text'] = ''
        mask_empty = df['final_text'].fillna('').astype(str).str.strip() == ''
        n_empty = int(mask_empty.sum())
        if n_empty:
            dropped = df[mask_empty].copy()
            dropped['_drop_reason'] = 'empty_after_stemming'
            dropped_frames.append(dropped)
            print(f"🗑  {n_empty} baris kosong dibuang setelah stemming.",
                  file=sys.stderr, flush=True)
        self.no_text_stats["removed_empty_final"] = n_empty
        df = df[~mask_empty].reset_index(drop=True)
        self.no_text_stats["kept"] = len(df)

        for col in (text_col, "valid_text", "translated_text"):
            if col in df.columns:
                df[col] = df[col].apply(_redact_pii)
        df = df[[c for c in df.columns if not c.startswith('_')]]
        return self._finalize(
            df, sentiment_col,
            {"before": len(df), "after": len(df), "removed": 0, "subset": []},
            dropped_frames,
        )


# =============================================================================
# Entry point
# =============================================================================
def _save_dropped_audit(df_processed, out_dir, text_col=TEXT_COL, append=False):
    if not SAVE_DROPPED_AUDIT:
        return
    dropped_audit = df_processed.attrs.get('dropped_audit')
    if dropped_audit is None or dropped_audit.empty:
        return
    audit_export = dropped_audit.copy()

    # [PRIVACY] Pastikan file audit baris terbuang juga bebas dari identitas & PII
    id_cols = [c for c in audit_export.columns if c.strip().lower() in IDENTITY_COLUMNS]
    if id_cols:
        audit_export = audit_export.drop(columns=id_cols, errors='ignore')
    for col in (text_col, "valid_text", "translated_text"):
        if col in audit_export.columns:
            audit_export[col] = audit_export[col].apply(_redact_pii)

    if '_drop_reason' in audit_export.columns:
        audit_export['alasan_dibuang'] = audit_export['_drop_reason'].map(
            lambda r: DROP_REASON_LABELS.get(r, r)
        )

    rename_map = {
        '_detected_lang': 'bahasa_terdeteksi',
        '_detail_deteksi': 'detail_deteksi',
    }
    audit_export = audit_export.rename(
        columns={k: v for k, v in rename_map.items() if k in audit_export.columns}
    )

    internal_cols = [c for c in audit_export.columns if c.startswith('_')]
    audit_export = audit_export.drop(columns=internal_cols, errors='ignore')

    audit_path = os.path.join(out_dir, AUDIT_DROPPED_FILENAME)
    if append and os.path.isfile(audit_path):
        try:
            audit_export = pd.concat(
                [pd.read_csv(audit_path), audit_export], ignore_index=True, sort=False
            )
        except Exception as e:
            print(f"⚠️  Audit lama tidak terbaca, ditimpa: {e}",
                  file=sys.stderr, flush=True)
    try:
        audit_export.to_csv(audit_path, index=False, encoding="utf-8-sig")
        print(f"📋 Audit baris dibuang: {audit_path} ({len(audit_export)} baris)",
              file=sys.stderr, flush=True)
        if 'alasan_dibuang' in audit_export.columns:
            dist = audit_export['alasan_dibuang'].value_counts()
            for reason, cnt in dist.items():
                print(f"     · {reason}: {cnt}", file=sys.stderr, flush=True)
    except Exception as e:
        print(f"⚠️  Gagal simpan audit: {e}", file=sys.stderr, flush=True)


def _print_translate_stats(tstats):
    if not tstats:
        return
    print("=" * 60, file=sys.stderr, flush=True)
    print("📊 TRANSLATE STATS", file=sys.stderr, flush=True)
    print("=" * 60, file=sys.stderr, flush=True)
    for key in ("success", "cached", "not_needed",
                "failed_rate_limit", "failed_other", "skipped_circuit_open"):
        print(f"  {TRANSLATION_STATUSES.get(key, key):30s}: {tstats.get(key, 0)}",
              file=sys.stderr, flush=True)
    print("=" * 60 + "\n", file=sys.stderr, flush=True)


def _run_resume_job(mode, raw_path, out_dir, text_col, sentiment_col,
                    skip_translate, drop_location_from_final, retry_passes,
                    engine="auto", info=None):
    """Lanjutkan preprocessing dari CSV hasil proses sebelumnya."""
    info = {} if info is None else info
    out_path = os.path.join(out_dir, OUTPUT_FILENAME)
    src_path = raw_path or out_path
    if not os.path.isfile(src_path):
        return False, (f"CSV hasil preprocessing tidak ditemukan: {src_path}\n"
                       f"Mode '{mode}' butuh hasil preprocessing sebelumnya. "
                       f"Jalankan dulu mode '{MODE_FULL}'.")
    try:
        df_in = pd.read_csv(src_path)
    except Exception as e:
        return False, f"Gagal membaca: {e}"
    if df_in.empty:
        return False, "CSV hasil preprocessing kosong."

    print(f"\n📂 Input (mode {mode}): {src_path} ({len(df_in)} baris)",
          file=sys.stderr, flush=True)
    try:
        pre = TextPreprocessor(
            skip_translate=skip_translate, out_dir=out_dir,
            drop_location_from_final=drop_location_from_final,
            retry_passes=retry_passes, engine=engine,
        )
        df_out = pre.resume_dataframe(df_in, mode, text_col=text_col,
                                      sentiment_col=sentiment_col)
    except KeyboardInterrupt:
        print("\n⚠️  Dihentikan (Ctrl+C). File output tidak diubah.",
              file=sys.stderr, flush=True)
        info["dihentikan"] = True
        return False, "Dihentikan oleh pengguna."
    except Exception as e:
        import traceback; traceback.print_exc()
        return False, f"Preprocessing gagal: {e}"

    info.update({
        "mode": mode, "input": src_path, "output": out_path,
        "baris_masuk": len(df_in), "baris_keluar": len(df_out),
        "translate": {k: v for k, v in pre.stats.items() if v},
        "engine_terpakai": dict(pre.engine_used),
    })
    os.makedirs(out_dir, exist_ok=True)
    _save_dropped_audit(df_out, out_dir, text_col=text_col, append=True)
    if df_out.empty:
        return False, "Tidak ada ulasan tersisa; file output tidak diubah."

    if os.path.isfile(out_path):
        shutil.copy2(out_path, out_path + ".bak")
    df_out.to_csv(out_path, index=False, encoding="utf-8-sig")

    _print_translate_stats(df_out.attrs.get("translate_stats", {}))
    still = 0
    if {'lang', 'translation_status'} <= set(df_out.columns):
        still = int((df_out['lang'].isin(TRANSLATE_LANGS)
                     & ~df_out['translation_status'].isin(TRANSLATION_OK_STATUSES)).sum())
    info["belum_diterjemahkan"] = still
    note = (f" Masih ada {still} ulasan EN/MS yang belum diterjemahkan "
            f"(jalankan lagi --mode {MODE_RETRANSLATE})." if still else "")
    return True, (f"Mode '{mode}' selesai! {len(df_out)} ulasan tersimpan di "
                  f"{out_path} (cadangan: {out_path}.bak).{note}")


def _run_preprocessing_job(raw_path=None, out_dir=OUTPUT_DIR,
                           text_col=TEXT_COL, sentiment_col=SENTIMENT_COL,
                           skip_translate=None,
                           drop_location_from_final=True,
                           mode=MODE_FULL, retry_passes=None, engine="auto",
                           info=None):
    info = {} if info is None else info
    mode = (mode or MODE_FULL).lower()
    if mode not in MODES:
        return False, f"Mode tidak dikenal: '{mode}'. Pilihan: {', '.join(MODES)}."
    if engine not in ENGINES:
        return False, f"Engine tidak dikenal: '{engine}'. Pilihan: {', '.join(ENGINES)}."
    if mode != MODE_FULL:
        return _run_resume_job(mode, raw_path, out_dir, text_col, sentiment_col,
                               skip_translate, drop_location_from_final, retry_passes,
                               engine, info)

    out_path = os.path.join(out_dir, OUTPUT_FILENAME)

    resolved = _resolve_input_path(raw_path)
    if not resolved:
        if raw_path:
            return False, f"File yang diberikan tidak ditemukan: {raw_path}"
        tried = "\n  - ".join(INPUT_FALLBACK_PATHS)
        return False, (f"File data mentah tidak ditemukan. Dicoba:\n  - {tried}\n"
                       "Jalankan scraper terlebih dahulu.")

    try:
        df_raw = pd.read_csv(resolved)
    except Exception as e:
        return False, f"Gagal membaca: {e}"
    if df_raw.empty:
        return False, "Data mentah kosong."
    if text_col not in df_raw.columns:
        return False, f"Kolom '{text_col}' tidak ditemukan."

    print(f"\n📂 Input: {resolved} ({len(df_raw)} baris)",
          file=sys.stderr, flush=True)

    try:
        pre = TextPreprocessor(
            skip_translate=skip_translate,
            out_dir=out_dir,
            drop_location_from_final=drop_location_from_final,
            retry_passes=retry_passes, engine=engine,
        )
        df_processed = pre.process_dataframe(
            df_raw, text_col=text_col, sentiment_col=sentiment_col
        )
    except KeyboardInterrupt:
        print("\n⚠️  Dihentikan (Ctrl+C).", file=sys.stderr, flush=True)
        info["dihentikan"] = True
        return False, "Dihentikan oleh pengguna."
    except Exception as e:
        import traceback; traceback.print_exc()
        return False, f"Preprocessing gagal: {e}"

    info.update({
        "mode": MODE_FULL, "input": resolved, "output": out_path,
        "baris_masuk": len(df_raw), "baris_keluar": len(df_processed),
        "dibuang": {k[len("removed_"):]: v for k, v in pre.no_text_stats.items()
                    if k.startswith("removed_")},
        "translate": {k: v for k, v in pre.stats.items() if v},
        "engine_terpakai": dict(pre.engine_used),
    })
    _print_audit_trail(df_processed.attrs.get("no_text_stats", {}))
    os.makedirs(out_dir, exist_ok=True)
    _save_dropped_audit(df_processed, out_dir, text_col=text_col)

    if df_processed.empty:
        return False, ("Tidak ada ulasan tersisa. Audit baris dibuang tetap "
                       f"disimpan di {os.path.join(out_dir, AUDIT_DROPPED_FILENAME)}.")

    df_processed.to_csv(out_path, index=False, encoding="utf-8-sig")

    if "lang" in df_processed.columns:
        print("📊 Distribusi bahasa (data valid):", file=sys.stderr, flush=True)
        for lang, cnt in df_processed['lang'].value_counts().items():
            label = "und (ambigu, tetap dipertahankan)" if lang == LANG_UND else lang
            print(f"  {label}: {cnt}", file=sys.stderr, flush=True)
        print("", file=sys.stderr, flush=True)

    _print_translate_stats(df_processed.attrs.get("translate_stats", {}))

    used_sentiment = df_processed.attrs.get('sentiment_col')
    note = (f" Kolom sentimen '{used_sentiment}' ikut disimpan."
            if used_sentiment
            else " Kolom sentimen tidak ditemukan.")
    return True, (f"Preprocessing selesai! {len(df_processed)} dari {len(df_raw)} "
                  f"ulasan bersih tersimpan di {out_path}. {note}")


def run_preprocessing_job(raw_path=None, out_dir=OUTPUT_DIR,
                          text_col=TEXT_COL, sentiment_col=SENTIMENT_COL,
                          skip_translate=None,
                          drop_location_from_final=True,
                          mode=MODE_FULL, retry_passes=None, engine="auto",
                          log_run=True):
    """Jalankan preprocessing lalu catat hasilnya ke data/run_log.csv
    (lihat run_logger.py). Set log_run=False atau env RUN_LOG_DISABLE=1
    untuk mematikan pencatatan."""
    info = {}
    perintah = f"preprocessing --mode {(mode or MODE_FULL)} --engine {engine}"
    if raw_path:
        perintah += f" -i {raw_path}"
    if skip_translate:
        perintah += " --no-translate"
    logger = RunLog("preprocessing", perintah) if (RunLog and log_run) else None
    try:
        ok, msg = _run_preprocessing_job(
            raw_path=raw_path, out_dir=out_dir, text_col=text_col,
            sentiment_col=sentiment_col, skip_translate=skip_translate,
            drop_location_from_final=drop_location_from_final, mode=mode,
            retry_passes=retry_passes, engine=engine, info=info,
        )
    except BaseException as e:
        if logger:
            logger.finish("dihentikan" if isinstance(e, KeyboardInterrupt) else "gagal",
                          info, f"{type(e).__name__}: {e}")
        raise
    if logger:
        status = ("dihentikan" if info.get("dihentikan")
                  else "berhasil" if ok else "gagal")
        logger.finish(status, info, msg)
    return ok, msg


def _run_translate_diagnostics():
    """Cek engine mana yang bisa dipakai dari jaringan ini (1 request per tes)."""
    sample = "Good service, clean toilet and cheap ticket"
    print(f"Sampel: {sample!r}\n")

    print("[1] Request mentah (lihat status HTTP dari Google)")
    for label, url, params in (
        ("translate.google.com/m ", "https://translate.google.com/m",
         {"sl": "en", "tl": "id", "q": sample}),
        ("translate.googleapis.com", GTX_URL,
         {"client": "gtx", "sl": "en", "tl": "id", "dt": "t", "q": sample}),
    ):
        try:
            r = requests.get(url, params=params, headers=BROWSER_HEADERS,
                             timeout=REQUEST_TIMEOUT)
            snippet = re.sub(r'\s+', ' ', r.text[:120])
            print(f"  {label}: HTTP {r.status_code} | {snippet}")
        except Exception as e:
            print(f"  {label}: {type(e).__name__}: {e}")

    print("\n[2] Lewat kode preprocessing")
    for engine in ("deep", "gtx"):
        pre = TextPreprocessor.__new__(TextPreprocessor)
        pre.engine, pre._engine_blocked_until, pre.engine_used = engine, {}, {}
        pre._translators = {}
        try:
            out = pre._translate_once(sample, "en")
            print(f"  engine {engine:4s}: OK -> {out!r}")
        except Exception as e:
            print(f"  engine {engine:4s}: GAGAL ({type(e).__name__})")
    print("\nJika semua 'HTTP 429' / GAGAL: jaringan/IP ini sedang dibatasi Google. "
          "Coba jaringan lain atau tunggu lebih lama.")
    return 0


def _run_detection_tests():
    samples = [

        ("Bagus saya senang", "id", "sanity"),
        ("Pelayanannya sangat bagus", "id", "sanity"),
        ("Musholla yg nyaman", "id", "short_default"),
        ("very friendly staff", "en", "clear EN"),
        ("Ok.But Indonesia net is very poor", "en", "clear EN"),
        ("Don't vist on weekend.", "en", "clear EN"),
        ("Good, pelayanan sangat bagus", "id", "clear ID (3 vs 1)"),
        ("The parkir is very crowded", "en", "clear EN (4 vs 1)"),
        ("I like this tempat", "en", "clear EN (2 vs 0)"),
        ("Keren, elite, bersih", "id", "clear ID"),
        ("Fasilitas yang nyaman", "id", "clear ID"),
        ("So small terminal", "en", "clear EN"),
        ("Its a hell. No aircon no proper queuing", "en", "clear EN"),
        ("Tempat ini kotor dan bau", "id", "clear ID (3 keywords)"),
        ("Makanan enak tapi mahal", "id", "clear ID (2)"),
        ("Gas gas nyebrang", "id", "short_default"),
        ("Good.", "en", "short_keyword_only"),
        ("Bad.", "en", "short_keyword_only"),
        ("Teruk.", "ms", "short_keyword_only"),
        ("Bagus.", "id", "short_default"),
        ("Check in online bikin susah", "id",
         "was: rejected (tr); now: keyword_override"),
        ("HELM KU HILANG BEJIRRRRR PADAHAL PARKIR DI DALAM", "id",
         "was: rejected (de); now: keyword_override"),
        ("Bayarnya masih cash, hadeehh thn 2024 ini", "id",
         "was: rejected (so); now: keyword_override/fallback"),
        ("Tak di bolehkan order taxi online. 1", "id",
         "was: rejected (tr); now: keyword_override"),
        ("GM(pak Gazali) Nongsapura mantap", "id",
         "was: rejected (tl); now: keyword_override"),
        ("Quick get in and get out.", "en",
         "was: rejected (nl); now: clear EN (langdetect)"),
        ("ferry terminal domestik dan internasional", "id",
         "was: rejected (it); now: keyword_override"),
        ("Good pelayanan", "und", "tie: en=1 id=1 → und(ambiguous_short)"),
        ("Good good good good pelayanan bagus", "en",
         "frekuensi: en=4 id=2 → clear EN"),
        ("Nice jelek", "und", "tie: en=1 id=1 → und(ambiguous_short)"),
        ("Tujuan pinang, tg. Uban, dabo singkep, natuna", ["id", "und"],
         "was: rejected (tl); now: kept (id/en/ms/und semua OK)"),
    ]
    pre = TextPreprocessor()
    print(f"{'':2}{'Review':<58}| {'Expect':<14}| {'Got':<7}| Detail")
    print("-" * 180)
    ok = 0
    for review, expected, note in samples:
        _, lang, _, detail = pre.detect_and_filter_language(review)
        if isinstance(expected, list):
            passed = lang in expected
            exp_display = "/".join(str(e) for e in expected)
        else:
            passed = lang == expected
            exp_display = str(expected)
        status = "✓" if passed else "✗"
        ok += int(passed)
        print(f"{status:2}{review[:55]:<58}| "
              f"{exp_display:<14}| {str(lang):<7}| {detail}")
    print("-" * 180)
    print(f"Hasil: {ok}/{len(samples)} cocok")
    return 0 if ok == len(samples) else 1


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Preprocessing ulasan: deteksi bahasa, terjemahan, pembersihan, "
                    "normalisasi slang, stopword, dan stemming."
    )
    parser.add_argument("-i", "--input", default=None,
                        help="Path file CSV input. Jika tidak diberikan, pakai "
                             "INPUT_FALLBACK_PATHS. Jika diberikan tapi tidak ada, "
                             "program gagal (tidak fallback).")
    parser.add_argument("-o", "--output-dir", default=None)
    parser.add_argument("--text-col", default=None)
    parser.add_argument("--sentiment-col", default=None)
    parser.add_argument("--mode", choices=MODES, default=MODE_FULL,
                        help=f"Mulai dari tahap mana. '{MODE_FULL}' (default): dari awal. "
                             f"'{MODE_RETRANSLATE}': terjemahkan ulang hanya ulasan EN/MS "
                             f"yang belum berhasil, lalu cleaning->slang->stemming untuk "
                             f"baris tersebut saja. '{MODE_CLEAN}': cleaning->slang->stemming "
                             f"untuk semua ulasan. Dua mode terakhir membaca CSV hasil "
                             f"preprocessing sebelumnya (default: file output; bisa diganti "
                             f"lewat -i) dan menyimpan cadangan .bak.")
    parser.add_argument("--retry-passes", type=int, default=None,
                        help=f"Berapa kali baris yang gagal diterjemahkan dicoba ulang "
                             f"setelah satu putaran penuh (default {TRANSLATE_RETRY_PASSES}).")
    parser.add_argument("--engine", choices=ENGINES, default="auto",
                        help="Engine translasi: 'deep' (deep_translator), 'gtx' (endpoint "
                             "JSON Google), atau 'auto' (default): coba satu lalu pindah ke "
                             "yang lain jika kena rate limit.")
    parser.add_argument("--test-translate", action="store_true",
                        help="Diagnosis: cek engine translasi mana yang bisa dipakai dari "
                             "jaringan ini, lalu keluar.")
    parser.add_argument("--no-translate", action="store_true")
    parser.add_argument("--clear-cache", action="store_true")
    parser.add_argument("--keep-location-in-final", action="store_true",
                        help="Jangan hapus nama lokasi (singapore, bintan, dst.) "
                             "dari final_text.")
    parser.add_argument("--test-detection", action="store_true",
                        help="Jalankan contoh uji deteksi bahasa lalu keluar.")
    args = parser.parse_args(argv)

    if args.test_detection:
        return _run_detection_tests()
    if args.test_translate:
        return _run_translate_diagnostics()

    if args.clear_cache:
        cache_path = os.path.join(args.output_dir or OUTPUT_DIR, ".translate_cache.json")
        if os.path.exists(cache_path):
            os.remove(cache_path)
            print(f"🧹 Cache dihapus: {cache_path}", file=sys.stderr, flush=True)

    overrides = {
        "raw_path": args.input,
        "out_dir": args.output_dir,
        "text_col": args.text_col,
        "sentiment_col": args.sentiment_col,
        "skip_translate": True if args.no_translate else None,
        "drop_location_from_final": (not args.keep_location_in_final),
        "mode": args.mode,
        "retry_passes": args.retry_passes,
        "engine": args.engine,
    }
    ok, message = run_preprocessing_job(
        **{k: v for k, v in overrides.items() if v is not None}
    )
    print(message, file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())