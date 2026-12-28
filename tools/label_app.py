"""Alat pelabelan manual sentimen ulasan (untuk data training).

Aplikasi Flask mandiri, terpisah dari app.py (dashboard, port 5000).
Hanya membutuhkan Flask dan pandas; tidak memuat scraper, model, maupun scheduler.

Jalankan dari root repo:
    python tools/label_app.py                 # http://127.0.0.1:5001
    python tools/label_app.py --port 5002
    python tools/label_app.py --source "data/processed/review_processed(fix).csv"

Input : data/processed/review_predicted(fix).csv (fallback: review_processed(fix).csv),
        yaitu CSV yang sama dengan yang dipakai app.py dan modules/predict.py.
        Mode Berlanjut menampilkan teks asli (kolom review) dan, di bawahnya,
        preview translated_text (+ lang & translation_status) lalu final_text
        (hasil preprocessing), bila kolom-kolom itu ada. Urutan ini mengikuti
        alur preprocessing: review -> translated_text -> final_text.
Output: data/labeled/review_label.csv dengan kolom id, label, waktu.
        Setiap perubahan label langsung disimpan (ditulis atomik).

id = SHA-1 (12 karakter) dari pelabuhan | (slot reviewer, selalu kosong) | rating | review,
sehingga label tetap cocok walaupun urutan baris atau kolom lain di CSV sumber berubah.
Nama reviewer TIDAK dipakai sama sekali: ID sama persis ada atau tidaknya kolom
nama_reviewer di CSV. Ulasan yang identik (pelabuhan, rating, teks) diberi akhiran
-2, -3, dan seterusnya sesuai urutan baris.
Rumus ini harus identik dengan _compute_review_ids() di modules/train_model2.py.
"""
import argparse
import csv
import hashlib
import os
import threading
from datetime import datetime

import pandas as pd
from flask import Flask, Response, jsonify, request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SOURCE_CANDIDATES = [
    os.path.join(ROOT, "data", "processed", "review_predicted(fix).csv"),
    os.path.join(ROOT, "data", "processed", "review_processed(fix).csv"),
]
LABEL_PATH = os.path.join(ROOT, "data", "labeled", "review_label.csv")
VALID_LABELS = ("POSITIF", "NETRAL", "NEGATIF")
HISTORY_LIMIT = 200
DEFAULT_PORT = 5001  # app.py memakai 5000


def _now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


class Store:
    """Menyimpan ulasan sumber (read-only) dan label (dibaca/ditulis ke CSV)."""

    def __init__(self, source=None, label_path=LABEL_PATH):
        self.lock = threading.RLock()
        self.source_arg = source
        self.label_path = label_path
        self.source_path = None
        self._mtime = None
        self.rows = []
        self.index = {}
        self.labels = {}   # id -> {"label": str, "waktu": str}
        self.history = []  # [(id, label_sebelumnya_atau_None)]
        self._load_labels()
        self._load_source()

    # ---------- sumber ----------
    def _resolve_source(self):
        if self.source_arg:
            path = os.path.abspath(self.source_arg)
            if not os.path.exists(path):
                raise FileNotFoundError(f"CSV sumber tidak ditemukan: {path}")
            return path
        for p in SOURCE_CANDIDATES:
            if os.path.exists(p):
                return p
        raise FileNotFoundError(
            "CSV sumber tidak ditemukan. Dicari:\n  - " + "\n  - ".join(SOURCE_CANDIDATES)
        )

    def _load_source(self):
        path = self._resolve_source()
        df = pd.read_csv(path, dtype=str, keep_default_na=False, encoding="utf-8-sig")
        missing = {"review", "rating"} - set(df.columns)
        if missing:
            raise ValueError(f"Kolom wajib tidak ada di {path}: {sorted(missing)}")

        seen, rows = {}, []
        for rec in df.to_dict("records"):
            review = (rec.get("review") or "").strip()
            rating = (rec.get("rating") or "").strip()
            port = (rec.get("pelabuhan") or rec.get("lokasi") or "").strip()
            # Slot kedua (dulu nama reviewer) sengaja dibiarkan kosong, bukan dihapus:
            # label yang sudah tersimpan di review_label.csv dibuat dengan format ini.
            key = "|".join([port, "", rating, review])
            base = hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
            n = seen.get(base, 0) + 1
            seen[base] = n
            rows.append({
                "id": base if n == 1 else f"{base}-{n}",
                "review": review,
                "translated_text": (rec.get("translated_text") or "").strip(),
                "lang": (rec.get("lang") or "").strip(),
                "translation_status": (rec.get("translation_status") or "").strip(),
                "final_text": (rec.get("final_text") or "").strip(),
                "rating": rating,
                "pelabuhan": port,
                "sentiment": (rec.get("sentiment") or "").strip().upper(),
                "empty": review == "",
            })
        self.rows = rows
        self.index = {r["id"]: i for i, r in enumerate(rows)}
        self.source_path = path
        self._mtime = os.path.getmtime(path)

    def refresh(self):
        """Muat ulang sumber bila file berubah (mis. setelah pipeline predict dijalankan)."""
        with self.lock:
            try:
                if os.path.getmtime(self.source_path) != self._mtime:
                    self._load_source()
            except OSError:
                pass

    # ---------- label ----------
    def _load_labels(self):
        self.labels = {}
        if not os.path.exists(self.label_path):
            return
        with open(self.label_path, newline="", encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                rid = (r.get("id") or "").strip()
                lab = (r.get("label") or "").strip().upper()
                if rid and lab in VALID_LABELS:
                    self.labels[rid] = {"label": lab, "waktu": (r.get("waktu") or "").strip()}

    def _save_labels(self):
        os.makedirs(os.path.dirname(self.label_path), exist_ok=True)
        tmp = self.label_path + ".tmp"
        with open(tmp, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["id", "label", "waktu"])
            for rid, v in self.labels.items():
                w.writerow([rid, v["label"], v["waktu"]])
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, self.label_path)

    def _apply(self, rid, value):
        """Set (dict) atau hapus (None) label lalu simpan; rollback bila gagal menulis."""
        prev = self.labels.get(rid)
        if value is None:
            self.labels.pop(rid, None)
        else:
            self.labels[rid] = value
        try:
            self._save_labels()
        except Exception:
            if prev is None:
                self.labels.pop(rid, None)
            else:
                self.labels[rid] = prev
            raise
        return prev

    def set_label(self, rid, label):
        with self.lock:
            if rid not in self.index:
                raise KeyError(rid)
            if self.rows[self.index[rid]]["empty"]:
                raise ValueError("Ulasan kosong tidak bisa dilabeli.")
            if label is None and rid not in self.labels:
                return
            value = None if label is None else {"label": label, "waktu": _now()}
            prev = self._apply(rid, value)
            self.history.append((rid, prev))
            del self.history[:-HISTORY_LIMIT]

    def undo(self):
        """Batalkan aksi label terakhir; kembalikan id ulasan yang dipulihkan (atau None)."""
        with self.lock:
            if self.history:
                rid, prev = self.history[-1]
            else:  # server baru dijalankan: pakai label dengan waktu terbaru
                cand = [(v["waktu"], rid) for rid, v in self.labels.items() if rid in self.index]
                if not cand:
                    return None
                rid, prev = max(cand)[1], None
            self._apply(rid, prev)
            if self.history:
                self.history.pop()
            return rid

    # ---------- tampilan ----------
    def stats(self):
        total = sum(1 for r in self.rows if not r["empty"])
        counts = {k: 0 for k in VALID_LABELS}
        for rid, v in self.labels.items():
            i = self.index.get(rid)
            if i is not None and not self.rows[i]["empty"]:
                counts[v["label"]] += 1
        labeled = sum(counts.values())
        return {"total": total, "labeled": labeled, "counts": counts}

    def item(self, rid):
        r = self.rows[self.index[rid]]
        lab = self.labels.get(rid)
        return {"id": rid, "review": r["review"], "translated_text": r["translated_text"],
                "lang": r["lang"], "translation_status": r["translation_status"],
                "final_text": r["final_text"], "rating": r["rating"],
                "label": lab["label"] if lab else None}

    def next_unlabeled(self):
        for r in self.rows:
            if not r["empty"] and r["id"] not in self.labels:
                return r["id"]
        return None

    def page(self, offset, limit, flt):
        out, i, n = [], max(offset, 0), len(self.rows)

        def match(r):
            if flt == "unlabeled":
                return not r["empty"] and r["id"] not in self.labels
            if flt == "labeled":
                return r["id"] in self.labels
            return True

        while i < n and len(out) < limit:
            r = self.rows[i]
            if match(r):
                lab = self.labels.get(r["id"])
                out.append({
                    "no": i + 1, "id": r["id"], "review": r["review"], "rating": r["rating"],
                    "pelabuhan": r["pelabuhan"], "sentiment": r["sentiment"],
                    "label": lab["label"] if lab else None, "empty": r["empty"],
                })
            i += 1
        has_more = any(match(self.rows[j]) for j in range(i, n))
        return out, i, has_more


def create_app(source=None, label_path=LABEL_PATH):
    app = Flask(__name__)
    store = Store(source=source, label_path=label_path)

    def payload():
        rid = store.next_unlabeled()
        return {"done": rid is None, "item": store.item(rid) if rid else None,
                "stats": store.stats()}

    @app.get("/")
    def index():
        return Response(PAGE, mimetype="text/html")

    @app.get("/api/next")
    def api_next():
        store.refresh()
        with store.lock:
            data = payload()
            data["source"] = os.path.basename(store.source_path)
            data["can_undo"] = bool(store.history or store.labels)
            return jsonify(data)

    @app.post("/api/label")
    def api_label():
        body = request.get_json(silent=True) or {}
        rid = body.get("id")
        label = body.get("label")
        if label is not None:
            label = str(label).strip().upper()
            if label not in VALID_LABELS:
                return jsonify(error="Label tidak valid."), 400
        try:
            with store.lock:
                store.set_label(rid, label)
                data = payload()
                data["can_undo"] = True
                return jsonify(data)
        except KeyError:
            return jsonify(error="Ulasan tidak ditemukan (CSV sumber mungkin berubah)."), 404
        except ValueError as e:
            return jsonify(error=str(e)), 400
        except OSError as e:
            return jsonify(error=f"Gagal menyimpan label: {e}. Tutup review_label.csv bila sedang dibuka di aplikasi lain."), 500

    @app.post("/api/undo")
    def api_undo():
        try:
            with store.lock:
                rid = store.undo()
                if rid is None:
                    return jsonify(error="Tidak ada yang bisa di-undo."), 404
                return jsonify(done=False, item=store.item(rid), stats=store.stats(),
                               can_undo=bool(store.history or store.labels))
        except OSError as e:
            return jsonify(error=f"Gagal menyimpan label: {e}"), 500

    @app.get("/api/rows")
    def api_rows():
        store.refresh()
        try:
            offset = int(request.args.get("offset", 0))
            limit = min(max(int(request.args.get("limit", 40)), 1), 200)
        except ValueError:
            return jsonify(error="Parameter tidak valid."), 400
        flt = request.args.get("filter", "all")
        with store.lock:
            rows, nxt, more = store.page(offset, limit, flt)
            return jsonify(rows=rows, next_offset=nxt, has_more=more, stats=store.stats())

    return app


PAGE = r"""<!doctype html>
<html lang="id" data-theme="light">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Pelabelan Sentimen Ulasan</title>
<style>
:root{
  --bg:#f4f5f7; --surface:#ffffff; --text:#1d2129; --muted:#667085; --border:#dfe3e8;
  --accent:#2563eb; --accent-text:#ffffff; --hover:#eef1f5;
  --pos:#15803d; --pos-bg:#dcfce7; --neu:#a16207; --neu-bg:#fef3c7; --neg:#b91c1c; --neg-bg:#fee2e2;
  --star:#f59e0b; --shadow:0 1px 3px rgba(16,24,40,.08),0 4px 16px rgba(16,24,40,.06);
}
[data-theme="dark"]{
  --bg:#0f1318; --surface:#181d24; --text:#e6e9ee; --muted:#94a0b2; --border:#2a313b;
  --accent:#5b8def; --accent-text:#0b1020; --hover:#222932;
  --pos:#4ade80; --pos-bg:#12351f; --neu:#facc15; --neu-bg:#3a2f0b; --neg:#f87171; --neg-bg:#3b1517;
  --star:#fbbf24; --shadow:0 1px 3px rgba(0,0,0,.4),0 4px 16px rgba(0,0,0,.3);
}
*{box-sizing:border-box}
html,body{margin:0}
body{background:var(--bg);color:var(--text);font:15px/1.5 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
header{position:sticky;top:0;z-index:10;background:var(--surface);border-bottom:1px solid var(--border)}
.bar{max-width:1100px;margin:0 auto;padding:10px 16px;display:flex;align-items:center;gap:12px;flex-wrap:wrap}
h1{font-size:16px;margin:0 8px 0 0}
.tabs{display:flex;gap:4px}
.tab,.btn,select{font:inherit;color:var(--text);background:var(--surface);border:1px solid var(--border);border-radius:8px;padding:6px 12px;cursor:pointer}
.tab:hover,.btn:hover{background:var(--hover)}
.tab[aria-selected="true"]{background:var(--accent);border-color:var(--accent);color:var(--accent-text);font-weight:600}
.spacer{flex:1}
.progress{font-size:13px;color:var(--muted);white-space:nowrap}
.pbar{height:3px;background:var(--border)}
.pbar>div{height:100%;width:0;background:var(--accent);transition:width .25s}
main{max-width:1100px;margin:0 auto;padding:20px 16px 60px}
.hidden{display:none!important}

/* mode berlanjut */
.card{max-width:760px;margin:12px auto 0;background:var(--surface);border:1px solid var(--border);border-radius:14px;box-shadow:var(--shadow);padding:22px}
.stars{font-size:22px;letter-spacing:2px;color:var(--star)}
.stars small{font-size:13px;letter-spacing:0;color:var(--muted);margin-left:8px}
.text{margin:14px 0 20px;max-height:50vh;overflow:auto;white-space:pre-wrap;word-break:break-word;font-size:16px;line-height:1.65}
.previews{display:grid;gap:10px;margin:-6px 0 20px}
.preview{margin:0;padding:10px 12px;border:1px dashed var(--border);border-radius:10px;background:var(--bg)}
.preview-h{font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);margin-bottom:4px}
.preview-t{max-height:110px;overflow:auto;white-space:pre-wrap;word-break:break-word;font:13px/1.55 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;color:var(--muted)}
.preview-t.none{font-style:italic}
.preview-n{margin-top:6px;font-size:12px;color:var(--muted)}
.preview-n.warn{color:var(--neu)}
.actions{display:grid;grid-template-columns:repeat(3,1fr);gap:10px}
.lab{font:inherit;font-weight:600;padding:14px 8px;border-radius:10px;border:2px solid transparent;cursor:pointer}
.lab kbd{display:block;font-size:11px;font-weight:500;opacity:.75;margin-top:2px}
.lab.POSITIF{background:var(--pos-bg);color:var(--pos)}
.lab.NETRAL{background:var(--neu-bg);color:var(--neu)}
.lab.NEGATIF{background:var(--neg-bg);color:var(--neg)}
.lab:hover{border-color:currentColor}
.lab.current{border-color:currentColor;box-shadow:0 0 0 2px currentColor inset}
.lab:disabled,.btn:disabled{opacity:.5;cursor:not-allowed}
.under{display:flex;justify-content:space-between;align-items:center;margin-top:14px;color:var(--muted);font-size:13px;gap:8px;flex-wrap:wrap}
.empty{text-align:center;padding:40px 10px;color:var(--muted)}

/* mode full */
.toolbar{display:flex;gap:14px;align-items:center;flex-wrap:wrap;margin-bottom:12px}
.toolbar label{display:flex;gap:6px;align-items:center;cursor:pointer}
.wrap{background:var(--surface);border:1px solid var(--border);border-radius:12px;overflow:auto}
table{border-collapse:collapse;width:100%;min-width:640px}
th,td{padding:9px 12px;text-align:left;vertical-align:top;border-bottom:1px solid var(--border)}
th{position:sticky;top:0;background:var(--surface);font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:var(--muted);z-index:1}
td.no{color:var(--muted);width:56px}
td.rev .clip{display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden;cursor:pointer;word-break:break-word;white-space:pre-wrap}
td.rev .clip.open{-webkit-line-clamp:unset;display:block}
td.rev .none{color:var(--muted);font-style:italic}
td.rate{white-space:nowrap;color:var(--star)}
.pill{display:inline-block;padding:1px 9px;border-radius:99px;font-size:12px;font-weight:600}
.pill.POSITIF{background:var(--pos-bg);color:var(--pos)}
.pill.NETRAL{background:var(--neu-bg);color:var(--neu)}
.pill.NEGATIF{background:var(--neg-bg);color:var(--neg)}
td.lbl select{padding:5px 8px;min-width:112px}
td.lbl select.POSITIF{background:var(--pos-bg);color:var(--pos)}
td.lbl select.NETRAL{background:var(--neu-bg);color:var(--neu)}
td.lbl select.NEGATIF{background:var(--neg-bg);color:var(--neg)}
#sentinel{height:40px;text-align:center;color:var(--muted);font-size:13px;padding-top:10px}
#toast{position:fixed;left:50%;bottom:24px;transform:translateX(-50%);background:var(--neg-bg);color:var(--neg);border:1px solid var(--neg);padding:10px 16px;border-radius:10px;max-width:90vw;box-shadow:var(--shadow);z-index:50}
@media (max-width:560px){.card{padding:16px}.actions{gap:6px}}
</style>
</head>
<body>
<header>
  <div class="bar">
    <h1>Pelabelan Sentimen</h1>
    <div class="tabs" role="tablist">
      <button class="tab" role="tab" id="tab-continue" aria-selected="true">Berlanjut</button>
      <button class="tab" role="tab" id="tab-full" aria-selected="false">Full</button>
    </div>
    <span class="spacer"></span>
    <span class="progress" id="progress">…</span>
    <button class="btn" id="theme" title="Ganti tema" aria-label="Ganti tema">Tema</button>
  </div>
  <div class="pbar"><div id="pfill"></div></div>
</header>

<main>
  <section id="view-continue">
    <div class="card" id="card">
      <div class="stars" id="stars"></div>
      <div class="text" id="text"></div>
      <div class="previews">
        <div class="preview" id="trPreview">
          <div class="preview-h">Preview translated_text (hasil terjemahan)</div>
          <div class="preview-t" id="trText"></div>
          <div class="preview-n" id="trNote"></div>
        </div>
        <div class="preview" id="preview">
          <div class="preview-h">Preview final_text (hasil preprocessing)</div>
          <div class="preview-t" id="previewText"></div>
        </div>
      </div>
      <div class="actions">
        <button class="lab POSITIF" data-label="POSITIF">Positif<kbd>tombol 1</kbd></button>
        <button class="lab NETRAL" data-label="NETRAL">Netral<kbd>tombol 2</kbd></button>
        <button class="lab NEGATIF" data-label="NEGATIF">Negatif<kbd>tombol 3</kbd></button>
      </div>
      <div class="under">
        <button class="btn" id="undo">&larr; Undo (U / Backspace)</button>
        <span id="source"></span>
      </div>
    </div>
    <div class="card empty hidden" id="done">
      <strong>Semua ulasan sudah berlabel.</strong>
      <p>Gunakan mode Full untuk memeriksa atau mengubah label.</p>
      <button class="btn" id="undo2">&larr; Undo label terakhir</button>
    </div>
  </section>

  <section id="view-full" class="hidden">
    <div class="toolbar">
      <label>Tampilkan:
        <select id="filter">
          <option value="all">Semua ulasan</option>
          <option value="unlabeled">Belum berlabel</option>
          <option value="labeled">Sudah berlabel</option>
        </select>
      </label>
      <label><input type="checkbox" id="showPort"> Tampilkan pelabuhan</label>
    </div>
    <div class="wrap">
      <table id="tbl">
        <thead><tr>
          <th>No</th><th class="c-port hidden">Pelabuhan</th><th>Ulasan</th><th>Rating</th><th>Sentimen (prediksi)</th><th>Label</th>
        </tr></thead>
        <tbody id="tbody"></tbody>
      </table>
      <div id="sentinel"></div>
    </div>
  </section>
</main>
<div id="toast" class="hidden" role="alert"></div>

<script>
const $ = s => document.querySelector(s);
const NAMES = {POSITIF:'Positif', NETRAL:'Netral', NEGATIF:'Negatif'};
// Arti translation_status (lihat modules/preprocessing.py). warn = teks TIDAK diterjemahkan.
const TR_STATUS = {
  success: ['Berhasil diterjemahkan', false],
  cached: ['Terjemahan dari cache', false],
  not_needed: ['Tidak perlu diterjemahkan', false],
  failed_rate_limit: ['Gagal diterjemahkan (rate limit), teks tetap asli', true],
  failed_other: ['Gagal diterjemahkan (error lain), teks tetap asli', true],
  skipped_circuit_open: ['Terjemahan dilewati (circuit breaker aktif), teks tetap asli', true]
};
let mode = 'continue', current = null, busy = false;

/* ---------- util ---------- */
async function api(path, opts){
  const r = await fetch(path, opts);
  const j = await r.json().catch(() => ({}));
  if(!r.ok) throw new Error(j.error || ('HTTP ' + r.status));
  return j;
}
const post = (p, b) => api(p, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(b)});
let toastTimer;
function toast(msg){
  const t = $('#toast'); t.textContent = msg; t.classList.remove('hidden');
  clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.add('hidden'), 5000);
}
function stars(r){
  const n = parseInt(r, 10);
  if(isNaN(n) || n < 0 || n > 5) return r || '-';
  return '★'.repeat(n) + '☆'.repeat(5 - n);
}
function setStats(s){
  if(!s) return;
  const pct = s.total ? Math.round(s.labeled / s.total * 100) : 0;
  $('#progress').textContent = `${s.labeled} / ${s.total} berlabel (${pct}%)`;
  $('#pfill').style.width = pct + '%';
}

/* ---------- tema ---------- */
function applyTheme(t){
  document.documentElement.dataset.theme = t;
  $('#theme').textContent = t === 'dark' ? 'Terang' : 'Gelap';
}
(function(){
  let t = null;
  try { t = localStorage.getItem('theme'); } catch(e){}
  if(!t) t = matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  applyTheme(t);
})();
$('#theme').onclick = () => {
  const t = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  applyTheme(t);
  try { localStorage.setItem('theme', t); } catch(e){}
};

/* ---------- mode berlanjut ---------- */
function renderCurrent(d){
  setStats(d.stats);
  if(d.source) $('#source').textContent = d.source;
  const done = d.done || !d.item;
  current = done ? null : d.item;
  $('#card').classList.toggle('hidden', done);
  $('#done').classList.toggle('hidden', !done);
  if(!done){
    const s = $('#stars');
    s.textContent = stars(current.rating);
    const sm = document.createElement('small'); sm.textContent = current.rating + '/5';
    s.appendChild(sm);
    $('#text').textContent = current.review;
    $('#text').scrollTop = 0;
    const pv = $('#previewText'), ft = current.final_text || '';
    pv.textContent = ft || '(final_text kosong)';
    pv.classList.toggle('none', !ft);
    pv.scrollTop = 0;
    const tr = $('#trText'), tt = current.translated_text || '';
    tr.textContent = tt || '(translated_text kosong)';
    tr.classList.toggle('none', !tt);
    tr.scrollTop = 0;
    const st = current.translation_status, info = TR_STATUS[st];
    const parts = [];
    if(current.lang) parts.push('bahasa terdeteksi: ' + current.lang);
    if(st) parts.push(info ? info[0] : st);
    if(tt && tt === current.review) parts.push('isi sama persis dengan ulasan asli');
    const note = $('#trNote');
    note.textContent = parts.join(' \u00b7 ');
    note.classList.toggle('warn', !!(info && info[1]));
    note.classList.toggle('hidden', parts.length === 0);
    document.querySelectorAll('.lab').forEach(b => b.classList.toggle('current', b.dataset.label === current.label));
  }
  const canUndo = d.can_undo !== false;
  $('#undo').disabled = !canUndo; $('#undo2').disabled = !canUndo;
}
async function loadNext(){
  try { renderCurrent(await api('/api/next')); } catch(e){ toast(e.message); }
}
async function doLabel(label){
  if(busy || !current) return;
  busy = true;
  try { renderCurrent(await post('/api/label', {id: current.id, label})); }
  catch(e){ toast(e.message); }
  finally { busy = false; }
}
async function doUndo(){
  if(busy) return;
  busy = true;
  try { renderCurrent(await post('/api/undo', {})); }
  catch(e){ toast(e.message); }
  finally { busy = false; }
}
document.querySelectorAll('.lab').forEach(b => b.onclick = () => doLabel(b.dataset.label));
$('#undo').onclick = doUndo; $('#undo2').onclick = doUndo;
document.addEventListener('keydown', e => {
  if(mode !== 'continue' || e.ctrlKey || e.metaKey || e.altKey) return;
  const tag = (e.target.tagName || '').toLowerCase();
  if(tag === 'input' || tag === 'select' || tag === 'textarea') return;
  if(e.key === '1') doLabel('POSITIF');
  else if(e.key === '2') doLabel('NETRAL');
  else if(e.key === '3') doLabel('NEGATIF');
  else if(e.key === 'Backspace' || e.key.toLowerCase() === 'u'){ e.preventDefault(); doUndo(); }
});

/* ---------- mode full ---------- */
let nextOffset = 0, hasMore = true, loading = false, gen = 0;
function makeRow(r){
  const tr = document.createElement('tr');
  const td = (cls) => { const c = document.createElement('td'); if(cls) c.className = cls; tr.appendChild(c); return c; };
  td('no').textContent = r.no;
  const port = td('c-port'); port.textContent = r.pelabuhan;
  if(!$('#showPort').checked) port.classList.add('hidden');
  const rev = td('rev');
  if(r.empty){ const s = document.createElement('span'); s.className = 'none'; s.textContent = '(ulasan kosong)'; rev.appendChild(s); }
  else {
    const c = document.createElement('div'); c.className = 'clip'; c.textContent = r.review;
    c.title = 'Klik untuk buka/tutup'; c.onclick = () => c.classList.toggle('open');
    rev.appendChild(c);
  }
  td('rate').textContent = stars(r.rating);
  const se = td('sent');
  if(r.sentiment){ const p = document.createElement('span'); p.className = 'pill ' + r.sentiment; p.textContent = NAMES[r.sentiment] || r.sentiment; se.appendChild(p); }
  else se.textContent = '-';
  const lb = td('lbl');
  const sel = document.createElement('select');
  [['', '— belum —'], ['POSITIF','Positif'], ['NETRAL','Netral'], ['NEGATIF','Negatif']].forEach(([v, t]) => {
    const o = document.createElement('option'); o.value = v; o.textContent = t; sel.appendChild(o);
  });
  sel.value = r.label || ''; sel.className = r.label || ''; sel.disabled = r.empty;
  sel.onchange = async () => {
    const old = r.label || '';
    sel.disabled = true;
    try {
      const d = await post('/api/label', {id: r.id, label: sel.value || null});
      r.label = sel.value || null; sel.className = sel.value; setStats(d.stats);
    } catch(e){ sel.value = old; toast(e.message); }
    finally { sel.disabled = false; }
  };
  lb.appendChild(sel);
  return tr;
}
async function loadMore(){
  if(loading || !hasMore) return;
  loading = true; const g = gen;
  $('#sentinel').textContent = 'Memuat…';
  try {
    const d = await api(`/api/rows?offset=${nextOffset}&limit=40&filter=${$('#filter').value}`);
    if(g !== gen) return;
    const frag = document.createDocumentFragment();
    d.rows.forEach(r => frag.appendChild(makeRow(r)));
    $('#tbody').appendChild(frag);
    nextOffset = d.next_offset; hasMore = d.has_more; setStats(d.stats);
    $('#sentinel').textContent = hasMore ? '' : ($('#tbody').children.length ? 'Sudah di akhir daftar.' : 'Tidak ada ulasan.');
  } catch(e){ toast(e.message); $('#sentinel').textContent = ''; }
  finally { if(g === gen) loading = false; }
}
function resetTable(){
  gen++; loading = false; nextOffset = 0; hasMore = true;
  $('#tbody').textContent = '';
  loadMore();
}
new IntersectionObserver(es => { if(es[0].isIntersecting && mode === 'full') loadMore(); }, {rootMargin:'600px'})
  .observe($('#sentinel'));
$('#filter').onchange = resetTable;
$('#showPort').onchange = () => {
  const on = $('#showPort').checked;
  document.querySelectorAll('.c-port').forEach(el => el.classList.toggle('hidden', !on));
};

/* ---------- ganti mode ---------- */
function setMode(m){
  mode = m;
  $('#tab-continue').setAttribute('aria-selected', m === 'continue');
  $('#tab-full').setAttribute('aria-selected', m === 'full');
  $('#view-continue').classList.toggle('hidden', m !== 'continue');
  $('#view-full').classList.toggle('hidden', m !== 'full');
  if(m === 'continue') loadNext(); else resetTable();
}
$('#tab-continue').onclick = () => setMode('continue');
$('#tab-full').onclick = () => setMode('full');
loadNext();
</script>
</body>
</html>
"""


def main():
    ap = argparse.ArgumentParser(description="Alat pelabelan manual sentimen ulasan.")
    ap.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Port (default {DEFAULT_PORT}).")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--source", help="Path CSV sumber (default: otomatis seperti app.py).")
    args = ap.parse_args()
    app = create_app(source=args.source)
    print(f"Label disimpan di: {LABEL_PATH}")
    app.run(host=args.host, port=args.port, debug=False)


if __name__ == "__main__":
    main()
