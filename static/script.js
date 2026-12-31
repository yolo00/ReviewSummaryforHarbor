/* =========================================================
   FERRYPULSE — SCRIPT UTAMA (LANDING PAGE & DASHBOARD)
   ========================================================= */

/* ============ KONSTANTA & HELPER BAKU PELABUHAN ============ */
const PORT_ORDER = [
    "Batam Centre",
    "Harbour Bay",
    "Nongsapura",
    "Sekupang",
    "Telaga Punggur"
];

function normalisasiNamaPelabuhan(nama) {
    return String(nama ?? "")
        .trim()
        .replace(/\bbatam center\b/gi, "Batam Centre");
}

function indeksPelabuhan(nama) {
    const lower = normalisasiNamaPelabuhan(nama).toLowerCase();
    const idx = PORT_ORDER.findIndex(p => lower.includes(p.toLowerCase()));
    return idx === -1 ? PORT_ORDER.length : idx;
}

function urutkanPelabuhan(daftar, ambilNama = item => item) {
    return [...daftar].sort((a, b) => {
        const namaA = normalisasiNamaPelabuhan(ambilNama(a));
        const namaB = normalisasiNamaPelabuhan(ambilNama(b));
        const diff = indeksPelabuhan(namaA) - indeksPelabuhan(namaB);
        return diff !== 0 ? diff : namaA.localeCompare(namaB, "id");
    });
}

function urutkanOpsiDropdownPelabuhan(selectEl) {
    if (!selectEl) return;
    const nilaiAktif = selectEl.value;
    const options = Array.from(selectEl.options);
    const placeholder = [];
    const opsiSemua = [];
    const opsiPelabuhan = [];

    options.forEach(opt => {
        if (opt.value === "") placeholder.push(opt);
        else if (opt.value === "ALL") opsiSemua.push(opt);
        else {
            opt.textContent = normalisasiNamaPelabuhan(opt.textContent);
            opsiPelabuhan.push(opt);
        }
    });

    const terurut = urutkanPelabuhan(opsiPelabuhan, opt => opt.value || opt.textContent);
    selectEl.innerHTML = "";
    [...placeholder, ...opsiSemua, ...terurut].forEach(opt => selectEl.appendChild(opt));
    selectEl.value = nilaiAktif;
}

/* ============ STATE GLOBAL ============ */
let selectedPorts = [];
let rawReviewData = [];
let processedReviewData = [];

let chartDonut = null;
let chartPopularitas = null;
let chartRatingVolume = null;
let chartTrenVolume = null;
let chartTrenAspek = null;
let chartTrenSentimen = null;
let chartTrenSentimenPort = [];
let chartAspekStacked = null;

let dataRequestSeq = 0;
let chartRequestSeq = 0;
let wordcloudRequestSeq = 0;
let heatmapImages = null;

/* ============ PALET WARNA & ALT TEXT GRAFIK ============ */
const COLORS = {
    primary:   "#0D47A1",
    secondary: "#2196F3",
    accent:    "#90CAF9",
    positif:   "#00B809",
    netral:    "#FFCC00",
    negatif:   "#9D0003",
    muted:     "#525252",
    bg:        "#E3F2FD",
    card:      "#FFFFFF"
};

const PORT_COLORS = {
    "Batam Centre":   "#0D47A1",
    "Harbour Bay":    "#1565C0",
    "Nongsapura":     "#42A5F5",
    "Sekupang":       "#90CAF9",
    "Telaga Punggur": "#1976D2",
    "Default":        "#2196F3"
};

const CHART_IMAGE_ALT = {
    imgWordcloud: "Word Cloud kata yang paling sering muncul pada ulasan pelabuhan sesuai filter aktif",
    imgHeatmap: {
        pelabuhan: "Heatmap distribusi sentimen ulasan per pelabuhan sesuai filter aktif",
        aspek:     "Heatmap distribusi sentimen ulasan per aspek layanan sesuai filter aktif"
    },
    imgConfusion: "Confusion Matrix hasil evaluasi global model klasifikasi sentimen SVM pada data uji"
};

function getColorForPort(portName) {
    if (!portName) return PORT_COLORS["Default"];
    const normalized = normalisasiNamaPelabuhan(portName).toLowerCase();
    for (const key in PORT_COLORS) {
        if (key !== "Default" && normalized.includes(key.toLowerCase())) {
            return PORT_COLORS[key];
        }
    }
    return PORT_COLORS["Default"];
}

function setCanvasA11y(canvas, label) {
    if (!canvas) return;
    canvas.setAttribute("role", "img");
    canvas.setAttribute("aria-label", label);
}

function initDecorativeIconsA11y() {
    document.querySelectorAll("i[class*='fa-']").forEach(icon => {
        if (!icon.hasAttribute("aria-hidden") && !icon.hasAttribute("aria-label")) {
            icon.setAttribute("aria-hidden", "true");
        }
    });
}

function initKeyboardRawTableToggle() {
    const candidates = Array.from(
        document.querySelectorAll("[data-bs-toggle='collapse'], [onclick], .raw-data-toggle, #toggleRawData, #btnToggleRawReviews")
    );
    const target = candidates.find(el =>
        (el.textContent || "").toLowerCase().includes("lihat data ulasan mentah")
    );
    if (!target) return;

    const tag = target.tagName.toLowerCase();
    if (tag !== "button" && tag !== "summary" && !(tag === "a" && target.hasAttribute("href"))) {
        if (!target.hasAttribute("tabindex")) target.setAttribute("tabindex", "0");
        if (!target.hasAttribute("role")) target.setAttribute("role", "button");
        target.addEventListener("keydown", (e) => {
            if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                target.click();
            }
        });
    }

    const targetSelector = target.getAttribute("data-bs-target") || target.getAttribute("aria-controls");
    if (targetSelector) {
        const panel = targetSelector.startsWith("#")
            ? document.querySelector(targetSelector)
            : document.getElementById(targetSelector);
        if (panel) {
            panel.addEventListener("shown.bs.collapse", () => target.setAttribute("aria-expanded", "true"));
            panel.addEventListener("hidden.bs.collapse", () => target.setAttribute("aria-expanded", "false"));
        }
    }
}

/* ============ SAFE STORAGE ============ */
function bacaStorage(key) {
    try { return localStorage.getItem(key); } catch (e) { return null; }
}

function simpanStorage(key, value) {
    try { localStorage.setItem(key, value); } catch (e) { /* mode privat */ }
}

/* ============ FORMAT ANGKA & TANGGAL (seragam di semua halaman) ============ */
function fmtAngka(n, desimal = 0) {
    return Number(n).toLocaleString("id-ID", {
        minimumFractionDigits: desimal,
        maximumFractionDigits: desimal
    });
}

// "2026-10-29" -> "29 Okt 2026"; "2026-10" -> "Okt 2026". Teks lain dikembalikan apa adanya.
function fmtTanggal(iso, opsi = {}) {
    const m = String(iso ?? "").match(/^(\d{4})-(\d{2})(?:-(\d{2}))?/);
    if (!m) return String(iso ?? "");
    const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3] || 1));
    return d.toLocaleDateString("id-ID", {
        day: m[3] ? "numeric" : undefined,
        month: "short",
        year: "numeric",
        ...opsi
    });
}

function labelSentimen(s) {
    return s ? s.charAt(0) + s.slice(1).toLowerCase() : "Belum";
}

function judulSumbu(text) {
    return { display: true, text, font: { family: "Inter", weight: "700", size: 12 }, color: COLORS.muted };
}

if (window.Chart) { // halaman landing tidak memuat Chart.js
    Chart.defaults.locale = "id-ID";
    Chart.defaults.font.family = "Inter";
    Chart.defaults.font.size = 12;
}

/* ============ HELPER TANGGAL AMAN & PRESET CEPAT ============ */
// Pengurang bulan aman dari overflow tanggal 31 (mis. 31 Mar - 1 bln -> 28/29 Feb)
function kurangiBulanAman(tanggalDasar, jumlahBulan) {
    const tahun = tanggalDasar.getFullYear();
    const bulan = tanggalDasar.getMonth();
    const hari  = tanggalDasar.getDate();
    const hasil = new Date(tahun, bulan - jumlahBulan, 1);
    const hariTerakhir = new Date(hasil.getFullYear(), hasil.getMonth() + 1, 0).getDate();
    hasil.setDate(Math.min(hari, hariTerakhir));
    return hasil;
}

function getActiveDateInputs() {
    const dashFrom = document.getElementById("filterTanggalFrom");
    const dashTo   = document.getElementById("filterTanggalTo");
    if (dashFrom && dashTo) {
        return {
            scope: "dashboard",
            fromInput: dashFrom,
            toInput: dashTo,
            errorDiv: document.getElementById("dateErrorMsg")
        };
    }
    const idxFrom = document.getElementById("indexTanggalFrom");
    const idxTo   = document.getElementById("indexTanggalTo");
    if (idxFrom && idxTo) {
        return {
            scope: "index",
            fromInput: idxFrom,
            toInput: idxTo,
            errorDiv: getOrCreateErrorEl("indexDateErrorMsg", idxTo.closest(".row") || idxTo, "text-danger small mt-2")
        };
    }
    return null;
}

function highlightActivePreset(presetValue) {
    document.querySelectorAll("[data-preset]").forEach(btn => {
        const aktif = Boolean(presetValue && btn.dataset.preset === presetValue);
        btn.classList.toggle("active", aktif);
        btn.setAttribute("aria-pressed", String(aktif));
    });
}

function terapkanPresetTanggal(preset) {
    const ctx = getActiveDateInputs();
    if (!ctx) return;

    const hariIni = new Date();
    hariIni.setHours(0, 0, 0, 0);

    if (preset === "all") {
        ctx.fromInput.value = "";
        ctx.toInput.value   = "";
    } else if (preset === "30d") {
        const mulai = new Date(hariIni.getFullYear(), hariIni.getMonth(), hariIni.getDate() - 30);
        ctx.fromInput.value = toLocalISODate(mulai);
        ctx.toInput.value   = toLocalISODate(hariIni);
    } else if (preset === "6m") {
        ctx.fromInput.value = toLocalISODate(kurangiBulanAman(hariIni, 6));
        ctx.toInput.value   = toLocalISODate(hariIni);
    } else if (preset === "1y") {
        ctx.fromInput.value = toLocalISODate(kurangiBulanAman(hariIni, 12));
        ctx.toInput.value   = toLocalISODate(hariIni);
    } else {
        return;
    }

    highlightActivePreset(preset);
    if (ctx.scope === "dashboard") {
        updateFilterState();
    } else {
        validateDates(ctx.fromInput.value || null, ctx.toInput.value || null, ctx);
    }
}

function initDatePresets() {
    document.querySelectorAll("[data-preset]").forEach(btn => {
        btn.addEventListener("click", () => terapkanPresetTanggal(btn.dataset.preset));
    });
    // ... sisa kode di bawahnya biarkan tetap sama

    const ctx = getActiveDateInputs();
    if (!ctx) return;

    const handleManualChange = () => {
        highlightActivePreset(!ctx.fromInput.value && !ctx.toInput.value ? "all" : "");
        if (ctx.scope === "index") {
            validateDates(ctx.fromInput.value || null, ctx.toInput.value || null, ctx);
        }
    };

    ctx.fromInput.addEventListener("change", handleManualChange);
    ctx.toInput.addEventListener("change", handleManualChange);
}

/* ============ PESAN ERROR INLINE (ROLE="ALERT") ============ */
function getOrCreateErrorEl(id, anchorEl, className = "text-danger small mt-1") {
    let el = document.getElementById(id);
    if (el) return el;
    if (!anchorEl) return null;

    el = document.createElement("div");
    el.id = id;
    el.className = className;
    el.style.display = "none";
    el.setAttribute("role", "alert");
    el.setAttribute("aria-live", "assertive");
    el.innerHTML = "<span></span>";
    anchorEl.insertAdjacentElement("afterend", el);
    return el;
}

function setPortError(pesan) {
    const container = document.getElementById("selectedPortsContainer");
    const selectEl  = document.getElementById("filterPelabuhanSelect");
    const errorEl   = getOrCreateErrorEl("portErrorMsg", container, "text-danger small mt-1");

    if (errorEl) {
        errorEl.setAttribute("role", "alert");
        errorEl.setAttribute("aria-live", "assertive");
        const target = errorEl.querySelector("span") || errorEl;
        target.textContent = pesan || "";
        errorEl.style.display = pesan ? "block" : "none";
    }
    if (selectEl) {
        if (pesan) selectEl.setAttribute("aria-invalid", "true");
        else selectEl.removeAttribute("aria-invalid");
    }
}

/* ============ VALIDASI TANGGAL (TERPADU: LANDING & DASHBOARD) ============ */
function validateDates(fromISO, toISO, opts = {}) {
    const errorDiv  = opts.errorDiv  || document.getElementById("dateErrorMsg");
    const fromInput = opts.fromInput || document.getElementById("filterTanggalFrom");
    const toInput   = opts.toInput   || document.getElementById("filterTanggalTo");

    if (!fromInput || !toInput) return true;

    const targetErrorDiv = errorDiv || getOrCreateErrorEl(
        "dateErrorMsg",
        toInput.closest(".row") || toInput,
        "text-danger small mt-2"
    );

    if (targetErrorDiv) {
        targetErrorDiv.setAttribute("role", "alert");
        targetErrorDiv.setAttribute("aria-live", "assertive");
        targetErrorDiv.style.display = "none";
    }

    fromInput.classList.remove("date-error-active");
    toInput.classList.remove("date-error-active");
    fromInput.removeAttribute("aria-invalid");
    toInput.removeAttribute("aria-invalid");

    if (!fromISO && !toISO) return true;

    const todayStr = toLocalISODate(new Date());
    const tampilkanPesan = (pesan) => {
        if (!targetErrorDiv) return;
        const textTarget = targetErrorDiv.querySelector("span") || targetErrorDiv;
        textTarget.textContent = pesan;
        targetErrorDiv.style.display = "block";
    };

    // 1. Tanggal 'Dari' tidak boleh melebihi hari ini
    if (fromISO && fromISO > todayStr) {
        tampilkanPesan("Tanggal 'Dari' tidak boleh melebihi hari ini. (Input di-reset)");
        fromInput.classList.add("date-error-active");
        fromInput.setAttribute("aria-invalid", "true");
        fromInput.value = "";
        return false;
    }

    // 2. Tanggal 'Sampai' tidak boleh melebihi hari ini
    if (toISO && toISO > todayStr) {
        tampilkanPesan("Tanggal 'Sampai' tidak boleh melebihi hari ini. (Input di-reset)");
        toInput.classList.add("date-error-active");
        toInput.setAttribute("aria-invalid", "true");
        toInput.value = "";
        return false;
    }

    // 3. Tanggal 'Dari' tidak boleh melebihi tanggal 'Sampai'
    if (fromISO && toISO && fromISO > toISO) {
        tampilkanPesan("Tanggal 'Dari' tidak boleh melebihi tanggal 'Sampai'. (Input 'Sampai' di-reset)");
        fromInput.classList.add("date-error-active");
        toInput.classList.add("date-error-active");
        fromInput.setAttribute("aria-invalid", "true");
        toInput.setAttribute("aria-invalid", "true");
        toInput.value = "";
        return false;
    }

    return true;
}

/* ============ STATE TOMBOL MULAI ANALISIS (DISABLED vs LOADING) ============ */
function syncBtnMulaiDisabledState() {
    const btnMulai = document.getElementById("btnMulai");
    if (!btnMulai || btnMulai.classList.contains("is-loading")) return;
    btnMulai.disabled = selectedPorts.length === 0;
}

function setBtnMulaiLoading(isLoading) {
    const btnMulai = document.getElementById("btnMulai");
    if (!btnMulai) return;

    if (!btnMulai.dataset.originalHtml) {
        btnMulai.dataset.originalHtml = btnMulai.innerHTML;
    }

    if (isLoading) {
        btnMulai.disabled = true;
        btnMulai.classList.add("is-loading");
        btnMulai.setAttribute("aria-busy", "true");
        btnMulai.innerHTML =
            '<span class="spinner-border spinner-border-sm me-2" role="status" aria-hidden="true"></span>Memproses...';
    } else {
        btnMulai.classList.remove("is-loading");
        btnMulai.removeAttribute("aria-busy");
        btnMulai.innerHTML = btnMulai.dataset.originalHtml;
        btnMulai.disabled = selectedPorts.length === 0;
    }
}

/* =========================================================
   LOGIKA LANDING PAGE (INDEX)
   ========================================================= */
document.addEventListener("DOMContentLoaded", () => {
    const btnMulai = document.getElementById("btnMulai");
    if (!btnMulai) return;

    if (!btnMulai.dataset.originalHtml) {
        btnMulai.dataset.originalHtml = btnMulai.innerHTML;
    }

    btnMulai.addEventListener("click", function (e) {
        if (btnMulai.classList.contains("is-loading")) {
            e.preventDefault();
            return;
        }

        // 1. Validasi pilihan pelabuhan tidak boleh kosong
        if (selectedPorts.length === 0) {
            e.preventDefault();
            setPortError('Pilih minimal satu pelabuhan atau "Semua Pelabuhan".');
            const selectEl = document.getElementById("filterPelabuhanSelect");
            if (selectEl) selectEl.focus();
            syncBtnMulaiDisabledState();
            return;
        }
        setPortError("");

        // 2. Validasi tanggal inline (menggantikan alert())
        const fromInput = document.getElementById("indexTanggalFrom");
        const toInput   = document.getElementById("indexTanggalTo");
        const from = fromInput ? fromInput.value : "";
        const to   = toInput   ? toInput.value   : "";

        if (fromInput && toInput) {
            const errorDiv = getOrCreateErrorEl(
                "indexDateErrorMsg",
                toInput.closest(".row") || toInput,
                "text-danger small mt-2"
            );
            if (!validateDates(from || null, to || null, { fromInput, toInput, errorDiv })) {
                e.preventDefault();
                return;
            }
        }

        // 3. Simpan pilihan (terurut PORT_ORDER) dan masuk state loading sebelum navigasi
        const portsArr = selectedPorts.includes("ALL")
            ? ["ALL"]
            : urutkanPelabuhan(selectedPorts);

        simpanStorage("selectedPorts", JSON.stringify(portsArr));
        simpanStorage("filterTanggalFrom", from || "");
        simpanStorage("filterTanggalTo",   to   || "");

        setBtnMulaiLoading(true);

        // Jika masih berupa <a> dengan href, biarkan browser bernavigasi sambil menampilkan spinner
        if (btnMulai.tagName.toLowerCase() !== "a" || !btnMulai.getAttribute("href")) {
            e.preventDefault();
            const targetUrl = btnMulai.dataset.href || btnMulai.getAttribute("href") || "/dashboard";
            window.location.href = targetUrl;
        }
    });
});

// Reset state loading saat user kembali lewat tombol Back (bfcache)
window.addEventListener("pageshow", () => {
    setBtnMulaiLoading(false);
    syncBtnMulaiDisabledState();
});

/* ============ SIDEBAR TOGGLE ============ */
function initSidebar() {
    const sidebar  = document.getElementById("sidebar-wrapper");
    const overlay  = document.getElementById("sidebarOverlay");
    const toggle   = document.getElementById("sidebarToggle");
    const closeBtn = document.getElementById("sidebarClose");

    if (!sidebar) return;

    function openSidebar() {
        sidebar.classList.add("show");
        if (overlay) overlay.classList.add("show");
        document.body.style.overflow = "hidden";
        if (toggle) toggle.setAttribute("aria-expanded", "true");
        if (closeBtn) closeBtn.focus();
    }

    function closeSidebar(kembalikanFokus = false) {
        const sedangTerbuka = sidebar.classList.contains("show");
        sidebar.classList.remove("show");
        if (overlay) overlay.classList.remove("show");
        document.body.style.overflow = "";
        if (toggle) toggle.setAttribute("aria-expanded", "false");
        if (kembalikanFokus && sedangTerbuka && toggle) toggle.focus();
    }

    if (toggle)   toggle.addEventListener("click", openSidebar);
    if (closeBtn) closeBtn.addEventListener("click", () => closeSidebar(true));
    if (overlay)  overlay.addEventListener("click", () => closeSidebar(false));

    document.querySelectorAll("#sidebar-menu .list-group-item").forEach(item => {
        item.addEventListener("click", () => {
            if (window.innerWidth < 992) closeSidebar(false);
        });
    });

    window.addEventListener("resize", () => {
        if (window.innerWidth >= 992) closeSidebar(false);
    });

    document.addEventListener("keydown", (e) => {
        if (e.key === "Escape") closeSidebar(true);
    });
}

document.addEventListener("DOMContentLoaded", initSidebar);

/* ============ Cara Baca Dashboard ============ */
document.addEventListener("DOMContentLoaded", () => {
    const box = document.getElementById("caraBaca");
    if (!box) return;
    if (bacaStorage("caraBacaDitutup") === "1") box.open = false;
    box.addEventListener("toggle", () => {
        simpanStorage("caraBacaDitutup", box.open ? "0" : "1");
    });
});

/* ============ Navigasi SPA ============ */
function switchPage(pageId, element) {
    document.querySelectorAll(".app-page").forEach(el => el.classList.add("d-none"));
    const target = document.getElementById("page-" + pageId);
    if (target) target.classList.remove("d-none");

    document.querySelectorAll("#sidebar-menu .list-group-item").forEach(el => {
        el.classList.remove("active", "text-muted");
        el.classList.add("text-muted");
        el.removeAttribute("aria-current");
    });
    if (element) {
        element.classList.remove("text-muted");
        element.classList.add("active");
        element.setAttribute("aria-current", "page");
    }

    if (window.innerWidth < 992) {
        const sidebar = document.getElementById("sidebar-wrapper");
        const overlay = document.getElementById("sidebarOverlay");
        if (sidebar) sidebar.classList.remove("show");
        if (overlay) overlay.classList.remove("show");
        document.body.style.overflow = "";
    }

    if (pageId === "popularitas") { renderChartPopularitas(); renderChartRatingVolume(); }
    if (pageId === "tren")        { renderChartTrenVolume(); renderChartTrenSentimen(); renderChartTrenAspek(); }
    if (pageId === "aspek")       { renderChartAspekStacked(); }
    if (pageId === "sentimen")    { loadEvaluation(); }
    if (pageId === "uji")         { siapkanModelUji(); }
}

/* ============ Inisialisasi Dashboard & Shared Filter ============ */
document.addEventListener("DOMContentLoaded", () => {
    const tableBody  = document.getElementById("tableBody");
    const portSelect = document.getElementById("filterPelabuhanSelect");
    const chipsBox   = document.getElementById("selectedPortsContainer");

    // Seragamkan urutan opsi dropdown pelabuhan sesuai PORT_ORDER
    urutkanOpsiDropdownPelabuhan(portSelect);

    // Delegasi klik tombol hapus (x) pada chip pelabuhan
    if (chipsBox) {
        chipsBox.addEventListener("click", (e) => {
            const removeBtn = e.target.closest(".remove-chip");
            if (!removeBtn) return;
            removePort(removeBtn.dataset.port);
        });
    }

    if (tableBody) {
        const savedPortsStr = bacaStorage("selectedPorts");
        const savedFrom = bacaStorage("filterTanggalFrom");
        const savedTo   = bacaStorage("filterTanggalTo");

        if (savedPortsStr) {
            try { selectedPorts = JSON.parse(savedPortsStr); }
            catch (e) { selectedPorts = []; }
        }
        if (!Array.isArray(selectedPorts) || selectedPorts.length === 0) {
            selectedPorts = ["ALL"];
        }

        const dashFrom = document.getElementById("filterTanggalFrom");
        const dashTo   = document.getElementById("filterTanggalTo");
        if (savedFrom && dashFrom) dashFrom.value = savedFrom;
        if (savedTo   && dashTo)   dashTo.value   = savedTo;

        highlightActivePreset(!savedFrom && !savedTo ? "all" : "");
        renderPortChips();

        if (validateDates(savedFrom, savedTo)) {
            loadAllData();
        }
    } else {
        // Landing page: mulai dari "Semua Pelabuhan (Default)"
        selectedPorts = ["ALL"];
        highlightActivePreset("all");
        renderPortChips();
        syncBtnMulaiDisabledState();
    }

    if (portSelect) {
        portSelect.addEventListener("change", function () {
            const val = this.value;
            if (!val) return;

            if (val === "ALL") {
                selectedPorts = ["ALL"];
            } else {
                selectedPorts = selectedPorts.filter(p => p !== "ALL");
                if (!selectedPorts.includes(val)) {
                    selectedPorts.push(val);
                }
            }
            this.value = "";
            setPortError("");
            updateFilterState();
        });
    }

    initDatePresets();
    initKeyboardRawTableToggle();
    initDecorativeIconsA11y();
});

/* ============ Manajemen Multi-Select ============ */
function renderPortChips() {
    const container = document.getElementById("selectedPortsContainer");
    if (!container) return;

    container.innerHTML = "";

    if (selectedPorts.length === 0) {
        const empty = document.createElement("span");
        empty.className = "text-muted small fst-italic";
        empty.textContent = "Belum ada pelabuhan dipilih.";
        container.appendChild(empty);
        return;
    }

    if (selectedPorts.length === 1 && selectedPorts[0] === "ALL") {
        container.innerHTML = '<span class="badge bg-secondary opacity-75">Semua Pelabuhan (Default)</span>';
        return;
    }

    urutkanPelabuhan(selectedPorts).forEach(port => {
        const namaTampil = normalisasiNamaPelabuhan(port);
        const chip = document.createElement("div");
        chip.className = "port-chip";

        const labelSpan = document.createElement("span");
        labelSpan.textContent = namaTampil;

        const removeBtn = document.createElement("button");
        removeBtn.type = "button";
        removeBtn.className = "remove-chip";
        removeBtn.dataset.port = port;
        removeBtn.setAttribute("aria-label", `Hapus ${namaTampil}`);
        removeBtn.innerHTML = "×";

        chip.append(labelSpan, removeBtn);
        container.appendChild(chip);
    });
}

function removePort(portToRemove) {
    selectedPorts = selectedPorts.filter(p => p !== portToRemove);
    updateFilterState();
}

function clearAllPorts() {
    selectedPorts = [];
    const portSelect = document.getElementById("filterPelabuhanSelect");
    if (portSelect) portSelect.value = "";
    updateFilterState();
}

function resetTanggalFilter() {
    const dashFrom = document.getElementById("filterTanggalFrom");
    const dashTo   = document.getElementById("filterTanggalTo");
    if (dashFrom) dashFrom.value = "";
    if (dashTo)   dashTo.value   = "";
    highlightActivePreset("all");
    updateFilterState();
}

function updateFilterState() {
    renderPortChips();

    if (selectedPorts.length === 0) {
        setPortError('Pilih minimal satu pelabuhan atau "Semua Pelabuhan".');
    } else {
        setPortError("");
    }

    syncBtnMulaiDisabledState();

    // Landing page tidak punya filter tanggal dashboard: berhenti setelah update chip & error
    const dashFrom = document.getElementById("filterTanggalFrom");
    const dashTo   = document.getElementById("filterTanggalTo");
    if (!dashFrom || !dashTo) return;

    // Dashboard: jangan fetch data jika belum ada pelabuhan dipilih
    if (selectedPorts.length === 0) return;

    const fromISO = dashFrom.value || null;
    const toISO   = dashTo.value   || null;

    if (!validateDates(fromISO, toISO)) return;

    const portsToSave = selectedPorts.includes("ALL") ? ["ALL"] : urutkanPelabuhan(selectedPorts);
    simpanStorage("selectedPorts", JSON.stringify(portsToSave));
    simpanStorage("filterTanggalFrom", fromISO || "");
    simpanStorage("filterTanggalTo",   toISO   || "");

    loadAllData();
}

/* ============ Pemanggilan Data ============ */
async function loadAllData() {
    if (selectedPorts.length === 0) {
        setPortError('Pilih minimal satu pelabuhan atau "Semua Pelabuhan".');
        return;
    }

    const dashFrom = document.getElementById("filterTanggalFrom");
    const dashTo   = document.getElementById("filterTanggalTo");
    const checkFrom = dashFrom ? (dashFrom.value || null) : null;
    const checkTo   = dashTo   ? (dashTo.value   || null) : null;
    if (!validateDates(checkFrom, checkTo)) return;

    const mySeq = ++dataRequestSeq;

    try {
        const portsParam = selectedPorts.includes("ALL") ? "" : urutkanPelabuhan(selectedPorts).join(",");
        const fromParam  = checkFrom || "";
        const toParam    = checkTo   || "";

        const qs = `?ports=${encodeURIComponent(portsParam)}&from=${encodeURIComponent(fromParam)}&to=${encodeURIComponent(toParam)}`;

        const [resRaw, resProc] = await Promise.all([
            fetch(`/get-data${qs}&source=raw`),
            fetch(`/get-data${qs}&source=processed`)
        ]);
        const [resultRaw, resultProc] = await Promise.all([
            resRaw.json(),
            resProc.json()
        ]);

        if (mySeq !== dataRequestSeq) return; // abaikan respons lama

        if (resultRaw.status === "success" && resultRaw.raw) {
            rawReviewData = resultRaw.raw;
            tampilkanPeriodeData(resultRaw.raw_meta);
        } else {
            console.warn("Gagal memuat data raw:", resultRaw.raw_error);
            rawReviewData = [];
        }

        if (resultProc.status === "success" && resultProc.processed) {
            processedReviewData = resultProc.processed;
            if (resultProc.warning) console.warn(resultProc.warning);
        } else {
            console.warn("Gagal memuat data processed:", resultProc.processed_error);
            processedReviewData = [];
        }

        applyFiltersToData();
    } catch (err) {
        if (mySeq !== dataRequestSeq) return;
        console.error("Gagal memuat keseluruhan data:", err);
    }
}

function tampilkanPeriodeData(meta) {
    const el = document.getElementById("dataTerakhir");
    if (!el || !meta || !meta.terakhir_diperbarui) return;
    el.textContent = `| Update Terakhir: ${fmtTanggal(meta.terakhir_diperbarui, { day: undefined, month: "long" })}`;
}

function applyFiltersToData() {
    renderFilteredData(processedReviewData, rawReviewData);

    try { renderChartDonut(); }        catch (e) { console.error("Error Donut:", e); }
    try { renderChartPopularitas(); }  catch (e) { console.error("Error Popularitas:", e); }
    try { renderChartRatingVolume(); } catch (e) { console.error("Error Rating:", e); }
    try { renderChartTrenVolume(); }   catch (e) { console.error("Error Tren Volume:", e); }
    try { renderChartTrenSentimen(); } catch (e) { console.error("Error Tren Sentimen:", e); }
    try { renderChartTrenAspek(); }    catch (e) { console.error("Error Tren Aspek:", e); }
    try { renderChartAspekStacked(); } catch (e) { console.error("Error Aspek Stacked:", e); }

    const f = getChartFilterParams();
    refreshChartsFromPython(f.ports, f.from, f.to);
}

function getChartFilterParams() {
    const dashFrom = document.getElementById("filterTanggalFrom");
    const dashTo   = document.getElementById("filterTanggalTo");
    return {
        ports: selectedPorts.includes("ALL") ? "" : urutkanPelabuhan(selectedPorts).join(","),
        from: dashFrom ? (dashFrom.value || "") : "",
        to:   dashTo   ? (dashTo.value   || "") : ""
    };
}

/* ============ 1. RENDER CHART.JS ============ */
function renderChartDonut() {
    const dataToUse = processedReviewData;
    const pos = dataToUse.filter(r => getSentiment(r) === "POSITIF").length;
    const net = dataToUse.filter(r => getSentiment(r) === "NETRAL").length;
    const neg = dataToUse.filter(r => getSentiment(r) === "NEGATIF").length;

    const ctx = document.getElementById("sentimentChart");
    if (!ctx) return;
    setCanvasA11y(ctx, `Grafik donat distribusi sentimen ulasan: ${pos} positif, ${net} netral, ${neg} negatif`);
    if (chartDonut) chartDonut.destroy();

    chartDonut = new Chart(ctx, {
        type: "doughnut",
        data: {
            labels: ["Positif", "Netral", "Negatif"],
            datasets: [{
                data: [pos, net, neg],
                backgroundColor: [COLORS.positif, COLORS.netral, COLORS.negatif],
                borderColor: "#ffffff",
                borderWidth: 3,
                hoverOffset: 8
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            cutout: "62%",
            plugins: {
                legend: {
                    position: "bottom",
                    labels: {
                        padding: 18,
                        font: { family: "Inter", size: 12, weight: "600" },
                        usePointStyle: true,
                        pointStyle: "circle"
                    }
                },
                tooltip: {
                    backgroundColor: COLORS.primary,
                    titleFont: { family: "Inter", size: 12, weight: "700" },
                    bodyFont:  { family: "Inter", size: 12 },
                    padding: 12,
                    cornerRadius: 8
                }
            }
        }
    });
}

function renderChartPopularitas() {
    const ctx = document.getElementById("chartPopularitas");
    if (!ctx) return;

    const counts = {};
    rawReviewData.forEach(r => {
        const p = getPortName(r);
        counts[p] = (counts[p] || 0) + 1;
    });

    const labels   = urutkanPelabuhan(Object.keys(counts));
    const data     = labels.map(label => counts[label]);
    const bgColors = labels.map(label => getColorForPort(label));

    setCanvasA11y(ctx, "Grafik batang perbandingan jumlah ulasan per pelabuhan sesuai urutan baku alfabetis");
    if (chartPopularitas) chartPopularitas.destroy();
    chartPopularitas = new Chart(ctx, {
        type: "bar",
        data: {
            labels: labels,
            datasets: [{
                label: "Jumlah Ulasan (Total)",
                data: data,
                backgroundColor: bgColors,
                borderRadius: 8,
                borderSkipped: false,
                maxBarThickness: 60
            }]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            plugins: {
                legend: { display: false },
                tooltip: {
                    backgroundColor: COLORS.primary,
                    padding: 12,
                    cornerRadius: 8,
                    titleFont: { family: "Inter", weight: "700" },
                    bodyFont:  { family: "Inter" }
                }
            },
            scales: {
                x: {
                    title: judulSumbu("Pelabuhan"),
                    ticks: { font: { family: "Inter", size: 12 } },
                    grid: { display: false }
                },
                y: {
                    title: judulSumbu("Jumlah Ulasan"),
                    beginAtZero: true,
                    ticks: { font: { family: "Inter", size: 12 }, precision: 0 },
                    grid: { color: "rgba(13, 71, 161, 0.08)" }
                }
            }
        }
    });
}

// Tulis nama & angka di dekat tiap titik. Posisi digeser agar tidak bertumpuk;
// di layar sempit label dilewati karena angkanya sudah ada di tabel dan tooltip.
const pluginLabelTitik = {
    id: "labelTitik",
    afterDatasetsDraw(chart) {
        if (chart.width < 600) return;
        const { ctx, chartArea } = chart;
        const terpakai = chart.data.datasets.map((_, i) => {
            const p = chart.getDatasetMeta(i).data[0];
            return p ? { x: p.x - 10, y: p.y - 10, w: 20, h: 20 } : null;
        }).filter(Boolean);
        const tabrak = (a, b) => a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;

        chart.data.datasets.forEach((ds, i) => {
            if (!chart.isDatasetVisible(i)) return;
            const p = chart.getDatasetMeta(i).data[0];
            const d = ds.data[0];
            if (!p || !d) return;

            const baris = [ds.label, `★ ${fmtAngka(d.y, 2)} · ${fmtAngka(d.x)} ulasan`];
            ctx.save();
            ctx.font = "600 12px Inter, sans-serif";
            const w = Math.max(...baris.map(t => ctx.measureText(t).width)) + 4;
            const h = 30;
            const kiriMaks = chartArea.right - w;
            const tengah = Math.min(Math.max(p.x - w / 2, chartArea.left), kiriMaks);
            const kandidat = [
                { x: tengah, y: p.y - h - 12 },
                { x: tengah, y: p.y + 12 },
                { x: p.x - w - 14, y: p.y - h / 2 },
                { x: p.x + 14, y: p.y - h / 2 },
                { x: tengah, y: p.y - 2 * h - 16 },
                { x: tengah, y: p.y + h + 16 }
            ].map(k => ({ ...k, w, h }));
            const pos = kandidat.find(k => k.x >= chartArea.left && k.x + k.w <= chartArea.right
                && k.y >= chartArea.top && k.y + k.h <= chartArea.bottom
                && !terpakai.some(t => tabrak(k, t)));
            if (pos) {
                terpakai.push(pos);
                ctx.textAlign = "center";
                ctx.textBaseline = "top";
                ctx.fillStyle = COLORS.primary;
                ctx.fillText(baris[0], pos.x + w / 2, pos.y);
                ctx.font = "500 12px Inter, sans-serif";
                ctx.fillStyle = COLORS.muted;
                ctx.fillText(baris[1], pos.x + w / 2, pos.y + 16);
            }
            ctx.restore();
        });
    }
};

function renderChartRatingVolume() {
    const ctx = document.getElementById("chartRatingVsVolume");
    if (!ctx) return;

    const agg = {};
    rawReviewData.forEach(r => {
        const p = getPortName(r);
        const rat = parseFloat(r.rating);
        if (!isNaN(rat)) {
            if (!agg[p]) agg[p] = { sum: 0, count: 0 };
            agg[p].sum += rat;
            agg[p].count++;
        }
    });

    const sortedPorts = urutkanPelabuhan(Object.keys(agg));
    const datasets = sortedPorts.map(p => ({
        label: p,
        data: [{ x: agg[p].count, y: agg[p].sum / agg[p].count }],
        backgroundColor: getColorForPort(p),
        pointRadius: 9,
        pointHoverRadius: 13,
        pointHitRadius: 8,
        pointBorderColor: "#ffffff",
        pointBorderWidth: 2
    }));

    const tbody = document.getElementById("tabelRatingVolume");
    if (tbody) {
        tbody.innerHTML = sortedPorts.length
            ? sortedPorts.map(p => {
                const a = agg[p];
                return `<tr>
                    <td><span class="eval-dot" style="background:${getColorForPort(p)};"></span>${escapeHtml(p)}</td>
                    <td class="text-end">${fmtAngka(a.sum / a.count, 2)}</td>
                    <td class="text-end">${fmtAngka(a.count)}</td>
                </tr>`;
            }).join("")
            : '<tr><td colspan="3" class="text-center text-muted">Tidak ada data untuk filter ini.</td></tr>';
    }

    if (!ctx.getAttribute("aria-label")) {
        setCanvasA11y(ctx, "Grafik sebar perbandingan kualitas rata-rata rating terhadap volume ulasan per pelabuhan");
    }

    if (chartRatingVolume) chartRatingVolume.destroy();
    chartRatingVolume = new Chart(ctx, {
        type: "scatter",
        data: { datasets: datasets },
        plugins: [pluginLabelTitik],
        options: {
            responsive: true,
            maintainAspectRatio: false,
            scales: {
                x: {
                    title: judulSumbu("Jumlah Ulasan"),
                    grace: "10%",
                    grid: { color: "rgba(13, 71, 161, 0.08)" },
                    ticks: { font: { family: "Inter", size: 12 }, precision: 0 }
                },
                y: {
                    title: judulSumbu("Rata-rata Rating (1–5)"),
                    min: 1, max: 5,
                    grid: { color: "rgba(13, 71, 161, 0.08)" },
                    ticks: { font: { family: "Inter", size: 12 }, stepSize: 1 }
                }
            },
            plugins: {
                legend: {
                    labels: {
                        font: { family: "Inter", size: 12, weight: "600" },
                        usePointStyle: true,
                        pointStyle: "circle",
                        padding: 14
                    }
                },
                tooltip: {
                    backgroundColor: COLORS.primary,
                    padding: 12,
                    cornerRadius: 8,
                    titleFont: { family: "Inter", weight: "700" },
                    bodyFont:  { family: "Inter" },
                    callbacks: {
                        title: (items) => items[0].dataset.label,
                        label: (c) => [
                            `Rata-rata rating: ${fmtAngka(c.raw.y, 2)}`,
                            `Jumlah ulasan: ${fmtAngka(c.raw.x)}`
                        ]
                    }
                }
            }
        }
    });
}

/* ---- Grafik tren (UC-04 & UC-05) ---- */
const TREN_MIN_BULAN = 2;
const SENTIMEN_TREN = [
    { key: "POSITIF", label: "Positif", color: COLORS.positif },
    { key: "NETRAL",  label: "Netral",  color: COLORS.netral },
    { key: "NEGATIF", label: "Negatif", color: COLORS.negatif }
];

function getReviewMonth(row) {
    const d = getReviewDateISO(row);
    return d ? d.substring(0, 7) : null;
}

function uniqueMonths(rows) {
    return Array.from(new Set(rows.map(r => r.bulan))).sort();
}

function cekDataTren(canvas, months) {
    const box = canvas.closest(".chart-container");
    if (!box) return false;
    const msg = box.nextElementSibling;
    let pesan = "";
    if (months.length === 0) pesan = "Tidak ada data untuk filter ini.";
    else if (months.length < TREN_MIN_BULAN) {
        pesan = `Data terlalu sedikit untuk membentuk tren: hanya ada ulasan pada bulan ${fmtTanggal(months[0])}. `
              + `Dibutuhkan minimal ${TREN_MIN_BULAN} bulan berbeda.`;
    }
    box.classList.toggle("d-none", !!pesan);
    if (msg) {
        msg.classList.toggle("d-none", !pesan);
        msg.textContent = pesan;
    }
    return !pesan;
}

function trenDataset(label, data, color, fill = false) {
    return {
        label, data, fill,
        borderColor: color,
        backgroundColor: color + "22",
        tension: 0.4,
        cubicInterpolationMode: "monotone",
        borderWidth: 3,
        pointRadius: 4,
        pointHoverRadius: 7,
        pointBackgroundColor: color,
        pointBorderColor: "#fff",
        pointBorderWidth: 2
    };
}

function sentimenDatasets(rows, months) {
    return SENTIMEN_TREN.map(s => trenDataset(
        s.label,
        months.map(m => rows.filter(r => r.bulan === m && r.sentimen === s.key).length),
        s.color
    ));
}

function buatGrafikTren(canvas, months, datasets, yMax) {
    return new Chart(canvas, {
        type: "line",
        data: { labels: months.map(m => fmtTanggal(m)), datasets },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            interaction: { mode: "index", intersect: false },
            plugins: {
                legend: {
                    position: "top",
                    labels: {
                        font: { family: "Inter", size: 12, weight: "600" },
                        usePointStyle: true,
                        pointStyle: "circle",
                        padding: 14
                    }
                },
                tooltip: {
                    backgroundColor: COLORS.primary,
                    padding: 12,
                    cornerRadius: 8,
                    titleFont: { family: "Inter", weight: "700" },
                    bodyFont:  { family: "Inter" }
                }
            },
            scales: {
                x: {
                    title: judulSumbu("Bulan (estimasi)"),
                    ticks: { font: { family: "Inter", size: 12 } },
                    grid: { display: false }
                },
                y: {
                    title: judulSumbu("Jumlah Ulasan"),
                    beginAtZero: true,
                    suggestedMax: yMax,
                    ticks: { font: { family: "Inter", size: 12 }, precision: 0 },
                    grid: { color: "rgba(13, 71, 161, 0.08)" }
                }
            }
        }
    });
}

function renderChartTrenVolume() {
    const ctx = document.getElementById("chartTrenVolume");
    if (!ctx) return;

    const rows = rawReviewData
        .map(r => ({ bulan: getReviewMonth(r), port: getPortName(r) }))
        .filter(r => r.bulan && r.port);
    const months = uniqueMonths(rows);
    const ports  = urutkanPelabuhan(Array.from(new Set(rows.map(r => r.port))));

    setCanvasA11y(ctx, "Grafik garis tren volume ulasan per bulan untuk tiap pelabuhan");
    if (chartTrenVolume) chartTrenVolume.destroy();
    chartTrenVolume = null;
    if (!cekDataTren(ctx, months)) return;

    const datasets = ports.map(port => trenDataset(
        port,
        months.map(m => rows.filter(r => r.bulan === m && r.port === port).length),
        getColorForPort(port),
        ports.length === 1
    ));
    chartTrenVolume = buatGrafikTren(ctx, months, datasets);
}

function renderChartTrenSentimen() {
    const ctx  = document.getElementById("chartTrenSentimen");
    const grid = document.getElementById("trenSentimenPelabuhan");
    if (!ctx || !grid) return;

    const rows = processedReviewData
        .map(r => ({ bulan: getReviewMonth(r), port: getPortName(r), sentimen: getSentiment(r) }))
        .filter(r => r.bulan && SENTIMEN_TREN.some(s => s.key === r.sentimen));
    const months = uniqueMonths(rows);
    const ports  = urutkanPelabuhan(Array.from(new Set(rows.map(r => r.port))));

    if (chartTrenSentimen) chartTrenSentimen.destroy();
    chartTrenSentimen = null;
    chartTrenSentimenPort.forEach(c => c.destroy());
    chartTrenSentimenPort = [];
    grid.innerHTML = "";

    const judulEl = document.getElementById("judulTrenSentimen");
    if (judulEl) {
        judulEl.textContent = "Tren Sentimen Per Bulan"
            + (ports.length > 1 ? " (Gabungan)" : ports.length === 1 ? ` - ${ports[0]}` : "");
    }

    setCanvasA11y(
        ctx,
        ports.length === 1
            ? `Grafik garis tren sentimen per bulan untuk ${ports[0]}`
            : "Grafik garis tren sentimen gabungan per bulan"
    );

    if (!cekDataTren(ctx, months)) return;
    chartTrenSentimen = buatGrafikTren(ctx, months, sentimenDatasets(rows, months));

    if (ports.length < 2) return;

    const perSel = {};
    rows.forEach(r => {
        const k = `${r.port}|${r.bulan}|${r.sentimen}`;
        perSel[k] = (perSel[k] || 0) + 1;
    });
    const nilaiSel = Object.values(perSel);
    const yMax = nilaiSel.length ? Math.max(...nilaiSel) : undefined;

    ports.forEach(port => {
        const col = document.createElement("div");
        col.className = "col-12 col-xl-6";
        col.innerHTML = `
            <p class="fw-bold small mb-1" style="color: var(--primary);">${escapeHtml(port)}</p>
            <div class="chart-container chart-container-sm"><canvas></canvas></div>
            <p class="text-muted small text-center py-5 mb-0 d-none"></p>`;
        grid.appendChild(col);

        const canvas = col.querySelector("canvas");
        setCanvasA11y(canvas, `Grafik garis tren sentimen per bulan untuk ${port}`);
        const portRows = rows.filter(r => r.port === port);
        if (!cekDataTren(canvas, uniqueMonths(portRows))) return;
        chartTrenSentimenPort.push(buatGrafikTren(canvas, months, sentimenDatasets(portRows, months), yMax));
    });
}

function renderChartTrenAspek() {
    const ctx    = document.getElementById("chartTrenAspek");
    const select = document.getElementById("selectAspekTren");
    if (!ctx || !select) return;

    const jumlah = {};
    processedReviewData.forEach(r => (r.aspek || []).forEach(a => jumlah[a] = (jumlah[a] || 0) + 1));

    const dipilih = select.value;
    const daftar = Object.keys(jumlah).sort((a, b) => jumlah[b] - jumlah[a]);
    if (dipilih && !jumlah[dipilih]) daftar.push(dipilih);
    select.innerHTML = daftar
        .map(a => `<option value="${escapeHtml(a)}">${escapeHtml(a)} (${jumlah[a] || 0} ulasan)</option>`)
        .join("");
    if (dipilih) select.value = dipilih;

    const aspekAktif = select.value || "terpilih";
    setCanvasA11y(ctx, `Grafik garis tren sentimen per bulan untuk aspek ${aspekAktif}`);

    const rows = processedReviewData
        .filter(r => (r.aspek || []).includes(select.value))
        .map(r => ({ bulan: getReviewMonth(r), sentimen: getSentiment(r) }))
        .filter(r => r.bulan && SENTIMEN_TREN.some(s => s.key === r.sentimen));
    const months = uniqueMonths(rows);

    if (chartTrenAspek) chartTrenAspek.destroy();
    chartTrenAspek = null;
    if (!cekDataTren(ctx, months)) return;
    chartTrenAspek = buatGrafikTren(ctx, months, sentimenDatasets(rows, months));
}

document.addEventListener("DOMContentLoaded", () => {
    const select = document.getElementById("selectAspekTren");
    if (select) select.addEventListener("change", renderChartTrenAspek);
});

function renderChartAspekStacked() {
    const ctx = document.getElementById("chartAspekStacked");
    if (!ctx) return;

    const stats = {};
    for (const [aspek] of Object.entries(ASPECT_KEYWORDS)) {
        stats[aspek] = { POSITIF: 0, NETRAL: 0, NEGATIF: 0 };
    }

    processedReviewData.forEach(r => {
        const text = (r.review || r.final_text || "").toLowerCase();
        const sent = getSentiment(r);
        for (const [aspek, kws] of Object.entries(ASPECT_KEYWORDS)) {
            if (kws.some(kw => text.includes(kw)) && stats[aspek][sent] !== undefined) {
                stats[aspek][sent]++;
            }
        }
    });

    const labels  = Object.keys(stats).filter(a => (stats[a].POSITIF + stats[a].NETRAL + stats[a].NEGATIF) > 0);
    const posData = labels.map(a => stats[a].POSITIF);
    const netData = labels.map(a => stats[a].NETRAL);
    const negData = labels.map(a => stats[a].NEGATIF);

    setCanvasA11y(ctx, "Grafik batang bertumpuk jumlah ulasan positif, netral, dan negatif untuk setiap aspek layanan");
    if (chartAspekStacked) chartAspekStacked.destroy();
    chartAspekStacked = new Chart(ctx, {
        type: "bar",
        data: {
            labels: labels,
            datasets: [
                { label: "Positif", data: posData, backgroundColor: COLORS.positif, borderRadius: 4 },
                { label: "Netral",  data: netData, backgroundColor: COLORS.netral,  borderRadius: 4 },
                { label: "Negatif", data: negData, backgroundColor: COLORS.negatif, borderRadius: 4 }
            ]
        },
        options: {
            responsive: true,
            maintainAspectRatio: false,
            scales: {
                x: {
                    title: judulSumbu("Aspek"),
                    stacked: true,
                    ticks: { font: { family: "Inter", size: 12 }, maxRotation: 45, minRotation: 0 },
                    grid: { display: false }
                },
                y: {
                    title: judulSumbu("Jumlah Ulasan"),
                    stacked: true,
                    beginAtZero: true,
                    ticks: { font: { family: "Inter", size: 12 }, precision: 0 },
                    grid: { color: "rgba(13, 71, 161, 0.08)" }
                }
            },
            plugins: {
                legend: {
                    position: "top",
                    labels: {
                        font: { family: "Inter", size: 12, weight: "600" },
                        usePointStyle: true,
                        pointStyle: "rectRounded",
                        padding: 14
                    }
                },
                tooltip: {
                    backgroundColor: COLORS.primary,
                    padding: 12,
                    cornerRadius: 8,
                    titleFont: { family: "Inter", weight: "700" },
                    bodyFont:  { family: "Inter" }
                }
            }
        }
    });
}

/* ============ 2. FETCH GAMBAR PYTHON ============ */
function getWordcloudSentiments() {
    return Array.from(document.querySelectorAll(".wc-sentiment:checked"))
        .map(cb => cb.value).join(",");
}

function showHeatmap() {
    if (!heatmapImages) return;
    const modeRadio = document.querySelector('input[name="heatmapMode"]:checked');
    const mode = modeRadio ? modeRadio.value : "pelabuhan";
    const altHeatmap = CHART_IMAGE_ALT.imgHeatmap[mode] || CHART_IMAGE_ALT.imgHeatmap.pelabuhan;
    setChartImage("imgHeatmap", heatmapImages[mode], altHeatmap);
}

document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll('input[name="heatmapMode"]')
        .forEach(radio => radio.addEventListener("change", showHeatmap));
});

function setChartImage(id, base64, customAlt) {
    const imgEl = document.getElementById(id);
    if (!imgEl) return;
    const fallback = document.getElementById(id + "Fallback");
    if (base64) {
        imgEl.src = base64;
        const altDefault = typeof CHART_IMAGE_ALT[id] === "string" ? CHART_IMAGE_ALT[id] : "";
        imgEl.alt = customAlt || altDefault || "Grafik visualisasi analisis ulasan";
        imgEl.style.display = "";
        if (fallback) fallback.style.display = "none";
    } else {
        imgEl.removeAttribute("src");
        imgEl.alt = "";
        imgEl.style.display = "none";
        if (fallback) fallback.style.display = "block";
    }
}

async function refreshChartsFromPython(ports, from, to) {
    const mySeq = ++chartRequestSeq;
    const wcSeq = ++wordcloudRequestSeq;
    const params = new URLSearchParams({
        ports: ports || "",
        from:  from  || "",
        to:    to    || "",
        sentiments: getWordcloudSentiments()
    });
    const imgIds = ["imgWordcloud", "imgHeatmap", "imgConfusion"];

    imgIds.forEach(id => {
        const imgEl = document.getElementById(id);
        if (imgEl && !imgEl.src.startsWith("data:image")) imgEl.alt = "Memuat...";
    });

    try {
        const res = await fetch(`/api/charts?${params.toString()}`);
        if (mySeq !== chartRequestSeq) return;
        const data = await res.json();
        if (mySeq !== chartRequestSeq) return;

        if (!res.ok || data.status !== "success") {
            throw new Error(data.message || `Server status ${res.status}`);
        }

        const mapping = {
            "imgWordcloud": data.charts && data.charts.wordcloud,
            "imgConfusion": data.charts && data.charts.confusion_matrix
        };

        for (const [id, base64] of Object.entries(mapping)) {
            if (id === "imgWordcloud" && wcSeq !== wordcloudRequestSeq) continue;
            setChartImage(id, base64);
        }
        heatmapImages = {
            pelabuhan: data.charts && data.charts.heatmap,
            aspek:     data.charts && data.charts.heatmap_aspek
        };
        showHeatmap();
    } catch (err) {
        if (mySeq !== chartRequestSeq) return;
        console.error("Gagal memuat grafik Python:", err);
        imgIds.forEach(id => {
            const imgEl = document.getElementById(id);
            if (imgEl) imgEl.alt = "Gagal memuat grafik (Cek Console)";
        });
    }
}

async function refreshWordcloud() {
    const wcSeq = ++wordcloudRequestSeq;
    const f = getChartFilterParams();
    const params = new URLSearchParams({
        ports: f.ports,
        from: f.from,
        to: f.to,
        sentiments: getWordcloudSentiments()
    });
    const imgEl = document.getElementById("imgWordcloud");
    if (imgEl && !imgEl.src.startsWith("data:image")) imgEl.alt = "Memuat...";
    try {
        const res = await fetch(`/api/wordcloud?${params.toString()}`);
        const data = await res.json();
        if (wcSeq !== wordcloudRequestSeq) return;
        if (!res.ok || data.status !== "success") {
            throw new Error(data.message || `Server status ${res.status}`);
        }
        setChartImage("imgWordcloud", data.image);
    } catch (err) {
        if (wcSeq !== wordcloudRequestSeq) return;
        console.error("Gagal memuat word cloud:", err);
        if (imgEl) imgEl.alt = "Gagal memuat Word Cloud (Cek Console)";
    }
}

document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll(".wc-sentiment")
        .forEach(cb => cb.addEventListener("change", refreshWordcloud));
});

/* ============ RENDER TABEL & TEKS ============ */
function renderFilteredData(processedList, rawList) {
    const tbody = document.getElementById("tableBody");
    if (!tbody) return;
    tbody.innerHTML = "";

    if (!processedList || processedList.length === 0) {
        tbody.innerHTML = '<tr><td colspan="6" class="text-center text-muted">Tidak ada data teks untuk ditampilkan.</td></tr>';
        updateSummaryCounts(0, 0, 0, 0, 0);
        renderNegativeReviews([]);
        renderAspectAnalysis([]);
        return;
    }

    let countPos = 0, countNeg = 0, countNet = 0;

    processedList.forEach((row, index) => {
        const rawSentiment = getSentiment(row);
        let badgeClass = "bg-secondary";
        if (rawSentiment === "POSITIF") { badgeClass = "badge-positif"; countPos++; }
        else if (rawSentiment === "NEGATIF") { badgeClass = "badge-negatif"; countNeg++; }
        else if (rawSentiment === "NETRAL") { badgeClass = "badge-netral"; countNet++; }

        const tr = document.createElement("tr");
        tr.innerHTML = `
            <td>${index + 1}</td>
            <td><span class="fw-bold" style="color: var(--primary);">${escapeHtml(getPortName(row))}</span></td>
            <td><small class="text-muted">${escapeHtml(row.tanggal_estimasi ? fmtTanggal(row.tanggal_estimasi) : (row.tanggal || "-"))}</small></td>
            <td class="text-nowrap"><span class="rating-badge">${escapeHtml(row.rating || "-")} <i class="fa-solid fa-star" aria-hidden="true"></i></span></td>
            <td>${escapeHtml(row.review || row.final_text || "-")}</td>
            <td><span class="badge ${badgeClass}">${escapeHtml(labelSentimen(rawSentiment))}</span></td>
        `;
        tbody.appendChild(tr);
    });

    let ratingSum = 0, ratingCount = 0;
    const totalRaw = rawList.length;

    rawList.forEach(row => {
        const rating = parseFloat(row.rating);
        if (!isNaN(rating)) {
            ratingSum += rating;
            ratingCount++;
        }
    });

    const avgRating = ratingCount > 0 ? fmtAngka(ratingSum / ratingCount, 2) : 0;

    updateSummaryCounts(totalRaw, countPos, countNeg, countNet, avgRating);
    renderNegativeReviews(processedList);
    renderAspectAnalysis(processedList);
}

function updateSummaryCounts(total, pos, neg, net, avgRating) {
    const setText = (id, val) => {
        const el = document.getElementById(id);
        if (el) el.innerText = typeof val === "number" ? fmtAngka(val) : val;
    };
    setText("kpiTotal", total);
    setText("kpiPositif", pos);
    setText("kpiNetral", net);
    setText("kpiNegatif", neg);
    setText("tabCountPos", pos);
    setText("tabCountNet", net);
    setText("tabCountNeg", neg);
    if (avgRating !== undefined) setText("kpiRating", avgRating);
}

let _searchTimer = null;

function filterReviewTable() {
    clearTimeout(_searchTimer);
    _searchTimer = setTimeout(() => {
        const input = document.getElementById("tableSearchInput");
        const tbody = document.getElementById("tableBody");
        if (!input || !tbody) return;

        const keyword = input.value.toLowerCase().trim();
        const rows = tbody.children;

        for (let i = 0; i < rows.length; i++) {
            const tr = rows[i];
            const text = tr.textContent.toLowerCase();
            tr.style.display = (!keyword || text.includes(keyword)) ? "" : "none";
        }
    }, 180);
}

/* ============ FILTER SENTIMEN RINGKASAN ============ */
let activeSummarySentiment = "NEGATIF";

const SUMMARY_META = {
    POSITIF: {
        label: "positif",
        color: "var(--positif-text)",
        bg: "rgba(0,184,9,0.09)",
        border: "rgba(0,184,9,0.3)",
        iconLeft: "fa-solid fa-thumbs-up",
        titleLeft: "Temuan Aspek & Keunggulan Utama",
        iconRight: "fa-regular fa-face-smile",
        titleRight: "Contoh Ulasan Positif Terbaru",
        alertIcon: "fa-solid fa-circle-check",
        lblVolume: "• Volume Pujian Tertinggi:",
        lblVolumeUnit: "pujian",
        lblRate: "• Aspek dengan Proporsi Sentimen Positif Tertinggi:",
        lblPort: "• Pelabuhan dengan Ulasan Positif Terbanyak:",
        emptyText: "Tidak ada ulasan positif pada filter ini."
    },
    NETRAL: {
        label: "netral",
        color: "var(--netral-text)",
        bg: "rgba(255,204,0,0.16)",
        border: "rgba(255,204,0,0.45)",
        iconLeft: "fa-solid fa-scale-balanced",
        titleLeft: "Temuan Aspek & Ulasan Netral",
        iconRight: "fa-regular fa-face-meh",
        titleRight: "Contoh Ulasan Netral Terbaru",
        alertIcon: "fa-solid fa-circle-info",
        lblVolume: "• Aspek Paling Sering Dibahas (Netral):",
        lblVolumeUnit: "ulasan",
        lblRate: "• Aspek dengan Proporsi Sentimen Netral Tertinggi:",
        lblPort: "• Pelabuhan dengan Ulasan Netral Terbanyak:",
        emptyText: "Tidak ada ulasan netral pada filter ini."
    },
    NEGATIF: {
        label: "negatif",
        color: "var(--negatif)",
        bg: "rgba(157,0,3,0.08)",
        border: "rgba(157,0,3,0.3)",
        iconLeft: "fa-solid fa-thumbtack",
        titleLeft: "Temuan Aspek & Distribusi Keluhan",
        iconRight: "fa-solid fa-comment-slash",
        titleRight: "Contoh Ulasan Negatif Terbaru",
        alertIcon: "fa-solid fa-triangle-exclamation",
        lblVolume: "• Volume Keluhan Tertinggi:",
        lblVolumeUnit: "keluhan",
        lblRate: "• Aspek dengan Proporsi Sentimen Negatif Tertinggi:",
        lblPort: "• Pelabuhan Paling Dikeluhkan:",
        emptyText: "Tidak ada ulasan negatif pada filter ini."
    }
};

function setSummarySentiment(sentiment, btnEl) {
    activeSummarySentiment = sentiment;
    document.querySelectorAll("#summarySentimentTabs button").forEach(b => b.classList.remove("active"));
    if (btnEl) btnEl.classList.add("active");

    renderNegativeReviews(processedReviewData);
    renderAspectAnalysis(processedReviewData);
}

function renderNegativeReviews(dataList) {
    const el = document.getElementById("listNegatif");
    const titleEl = document.getElementById("listUlasanTitle");
    if (!el) return;

    const meta = SUMMARY_META[activeSummarySentiment] || SUMMARY_META.NEGATIF;
    if (titleEl) {
        titleEl.innerHTML = `<i class="${meta.iconRight} me-2" style="color: ${meta.color};" aria-hidden="true"></i>${meta.titleRight}`;
    }

    const filtered = (dataList || []).filter(r => getSentiment(r) === activeSummarySentiment).slice(0, 10);
    if (!filtered.length) {
        el.innerHTML = `<p class="text-muted small mb-0">${meta.emptyText}</p>`;
        return;
    }

    el.innerHTML = filtered.map(r => {
        const port = escapeHtml(getPortName(r));
        const text = escapeHtml(r.review || r.final_text || "-");
        return `
            <div class="review-item-card">
                <div class="d-flex justify-content-between align-items-center mb-1">
                    <span class="fw-bold small" style="color: var(--primary);"><i class="fa-solid fa-location-dot me-1" aria-hidden="true"></i>${port}</span>
                    <span class="rating-badge">${escapeHtml(r.rating || "-")} <i class="fa-solid fa-star" aria-hidden="true"></i></span>
                </div>
                <p class="text-muted mb-0 mt-1" style="font-size:13px; line-height:1.55;">${text}</p>
            </div>`;
    }).join("");
}

function renderAspectAnalysis(dataList) {
    const container = document.getElementById("aspekContent");
    const titleEl = document.getElementById("aspekCardTitle");
    if (!container) return;

    const meta = SUMMARY_META[activeSummarySentiment] || SUMMARY_META.NEGATIF;
    if (titleEl) {
        titleEl.innerHTML = `<i class="${meta.iconLeft} me-2" style="color: ${meta.color};" aria-hidden="true"></i>${meta.titleLeft}`;
    }

    if (!dataList || dataList.length === 0) {
        container.innerHTML = '<p class="text-muted small mb-0">Tidak ada data.</p>';
        return;
    }

    const aspectStats = {}, portCounts = {};
    let totalTarget = 0;

    dataList.forEach(row => {
        const sentiment = getSentiment(row);
        const text = (row.review || row.final_text || "").toLowerCase();
        const port = getPortName(row);

        if (sentiment === activeSummarySentiment) {
            totalTarget++;
            portCounts[port] = (portCounts[port] || 0) + 1;
        }

        for (const [aspect, keywords] of Object.entries(ASPECT_KEYWORDS)) {
            if (keywords.some(kw => text.includes(kw))) {
                if (!aspectStats[aspect]) aspectStats[aspect] = { match: 0, total: 0 };
                aspectStats[aspect].total++;
                if (sentiment === activeSummarySentiment) aspectStats[aspect].match++;
            }
        }
    });

    if (totalTarget === 0) {
        container.innerHTML = `<div class="alert py-2 mb-0 small"
            style="background-color: ${meta.bg}; border: 1px solid ${meta.border}; color: ${meta.color};">
            <i class="${meta.alertIcon} me-1" aria-hidden="true"></i> ${meta.emptyText}
        </div>`;
        return;
    }

    const byVolume = Object.entries(aspectStats)
        .filter(([_, s]) => s.match > 0)
        .sort((a, b) => b[1].match - a[1].match);

    const byRate = Object.entries(aspectStats)
        .filter(([_, s]) => s.total >= 3 && s.match > 0)
        .sort((a, b) => (b[1].match / b[1].total) - (a[1].match / a[1].total));

    const topPort = Object.entries(portCounts).sort((a, b) => b[1] - a[1])[0];

    container.innerHTML = `
        <div class="alert py-2 small fw-600 mb-3"
             style="background-color: ${meta.bg}; border: 1px solid ${meta.border}; color: ${meta.color};">
            <i class="${meta.alertIcon} me-1" aria-hidden="true"></i>
            ${totalTarget} ulasan ${meta.label} dari ${dataList.length} total
            (${((totalTarget / dataList.length) * 100).toFixed(0)}%)
        </div>
        <div class="mb-3 mt-4">
            <strong class="d-block mb-1" style="font-size: 14px; color: var(--primary);">${meta.lblVolume}</strong>
            <p class="text-muted mb-0" style="font-size: 13px;">
                ${byVolume[0] ? `<b>${escapeHtml(byVolume[0][0])}</b> (${byVolume[0][1].match} ${meta.lblVolumeUnit})` : "-"}
            </p>
        </div>
        <div class="mb-3">
            <strong class="d-block mb-1" style="font-size: 14px; color: var(--primary);">${meta.lblRate}</strong>
            <p class="text-muted mb-0" style="font-size: 13px;">
                ${byRate[0] ? `<b>${escapeHtml(byRate[0][0])}</b> (${((byRate[0][1].match / byRate[0][1].total) * 100).toFixed(0)}% ${meta.label}, minimal 3 ulasan)` : "-"}
            </p>
        </div>
        <div class="mb-3">
            <strong class="d-block mb-1" style="font-size: 14px; color: var(--primary);">${meta.lblPort}</strong>
            <p class="text-muted mb-0" style="font-size: 13px;">
                ${topPort ? `<b>${escapeHtml(topPort[0])}</b> (${topPort[1]} ${meta.lblVolumeUnit})` : "-"}
            </p>
        </div>
    `;
}

/* ============ HELPERS UMUM ============ */
const ASPECT_KEYWORDS = {
    "Kebersihan": ["kotor", "jorok", "sampah", "bau", "debu", "kumuh", "kumal", "bersih", "wangi", "rapi", "higienis"],
    "Fasilitas": ["toilet", "ac", "kursi", "wifi", "ruang tunggu", "musholla", "mushola", "tempat duduk", "dingin", "ventilasi", "lampu", "colok", "charger", "eskalator", "lift", "kantin", "food court", "tempat makan"],
    "Pelayanan": ["layan", "tugas", "staff", "staf", "ramah", "kasar", "respon", "responsif", "sigap", "cuek", "judes", "jutek", "helpful", "informasi", "tunjuk", "arah"],
    "Antrian & Waktu Tunggu": ["antri", "antre", "lama", "lambat", "nunggu", "tunggu", "delay", "telat", "molor", "panjang", "ramai"],
    "Harga & Tiket": ["harga", "tiket", "mahal", "murah", "biaya", "bayar", "tarif", "cash", "qris", "kartu"],
    "Keamanan": ["aman", "hilang", "copet", "curiga", "jaga", "satpam", "periksa", "skrining"],
    "Akses & Parkir": ["akses", "parkir", "jalan", "transportasi", "ojek", "taksi", "grab", "gojek", "lokasi", "sulit", "macet", "jauh", "turun", "naik"],
    "Kapal & Jadwal": ["kapal", "jadwal", "berangkat", "datang", "batal", "cancel", "reschedule", "booking"]
};

function escapeHtml(s) {
    return String(s ?? "").replace(/[&<>"']/g, c => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#039;"
    }[c]));
}

function getSentiment(row) {
    return (row.sentiment || row.sentimen || "").toString().trim().toUpperCase();
}

function getPortName(row) {
    const nama = (row.lokasi || "").toString().trim() || (row.pelabuhan || "").toString().trim() || "-";
    return nama === "-" ? "-" : normalisasiNamaPelabuhan(nama);
}

const BULAN_ID_JS = {
    januari: 1, februari: 2, maret: 3, april: 4, mei: 5, juni: 6,
    juli: 7, agustus: 8, september: 9, oktober: 10, november: 11, desember: 12,
    jan: 1, feb: 2, mar: 3, apr: 4, jun: 6, jul: 7, agu: 8, agt: 8,
    sep: 9, okt: 10, nov: 11, des: 12
};

function parseRelativeToDate(label, baseDate) {
    if (!label) return null;
    const base = baseDate instanceof Date && !isNaN(baseDate) ? baseDate : new Date();
    let text = String(label).toLowerCase().trim().replace(/\bdiedit\b/g, "").replace(/[()]/g, "").replace(/\s+/g, " ").trim();
    if (!text) return null;

    for (const [name, num] of Object.entries(BULAN_ID_JS)) {
        const m = text.match(new RegExp(`(\\d{1,2})\\s+${name}\\s+(\\d{4})`));
        if (m) return new Date(parseInt(m[2], 10), num - 1, parseInt(m[1], 10));
    }

    if (["baru", "new", "baru saja", "barusan"].includes(text)) return new Date(base);
    if (text === "kemarin" || text === "yesterday") { const d = new Date(base); d.setDate(d.getDate() - 1); return d; }

    const enToId = {
        minute: "menit", minutes: "menit", hour: "jam", hours: "jam",
        day: "hari", days: "hari", week: "minggu", weeks: "minggu",
        month: "bulan", months: "bulan", year: "tahun", years: "tahun"
    };
    for (const [en, idw] of Object.entries(enToId)) text = text.replace(new RegExp(`\\b${en}\\b`, "g"), idw);

    text = text.replace(/\ba\b|\ban\b/g, "1").replace(/\byesterday\b/g, "kemarin").replace(/\bago\b/g, "lalu")
               .replace(/\bsehari\b/g, "1 hari").replace(/\bseminggu\b/g, "1 minggu")
               .replace(/\bsebulan\b/g, "1 bulan").replace(/\bsetahun\b/g, "1 tahun")
               .replace(/\bsejam\b/g, "1 jam").replace(/\bsemenit\b/g, "1 menit")
               .replace(/\blebih dari\b/g, "").trim();

    const m = text.match(/(\d+)\s*(menit|jam|hari|minggu|bulan|tahun)/);
    if (!m) return null;
    const n = parseInt(m[1], 10), unit = m[2], d = new Date(base);
    if (unit === "menit") d.setMinutes(d.getMinutes() - n);
    else if (unit === "jam") d.setHours(d.getHours() - n);
    else if (unit === "hari") d.setDate(d.getDate() - n);
    else if (unit === "minggu") d.setDate(d.getDate() - n * 7);
    else if (unit === "bulan") d.setDate(d.getDate() - n * 30);
    else if (unit === "tahun") d.setDate(d.getDate() - n * 365);
    return d;
}

function toLocalISODate(d) {
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
}

function getReviewDateISO(row) {
    if (row.tanggal_estimasi) {
        const s = String(row.tanggal_estimasi).slice(0, 10);
        if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return s;
    }
    let base = new Date();
    if (row.scraped_at) {
        const p = new Date(String(row.scraped_at).replace(" ", "T"));
        if (!isNaN(p)) base = p;
    }
    const d = parseRelativeToDate(row.tanggal, base);
    return d ? toLocalISODate(d) : null;
}

/* ============ Skor Evaluasi Model (evaluation.json) ============ */
let evaluationLoaded = false;
let evaluationPromise = null;

const EVAL_CLASS_ORDER = ["POSITIF", "NETRAL", "NEGATIF"];
const EVAL_CLASS_META = {
    POSITIF: { label: "Positif", color: "var(--positif)" },
    NETRAL:  { label: "Netral",  color: "var(--netral)"  },
    NEGATIF: { label: "Negatif", color: "var(--negatif)" }
};

function fmtScore(v) {
    const n = Number(v);
    return Number.isFinite(n) ? fmtAngka(n * 100, 2) + "%" : "-";
}

function renderEvaluation(r) {
    const setText = (id, val) => {
        const el = document.getElementById(id);
        if (el) el.textContent = val;
    };
    const macro = r.macro_avg || {};
    const weighted = r.weighted_avg || {};
    const per = r.per_class || {};

    setText("evalAccuracy", fmtScore(r.accuracy));
    setText("evalAccuracySub", r.n_test ? `dari ${r.n_test} data uji` : "pada data uji");
    setText("evalPrecision", fmtScore(macro.precision));
    setText("evalRecall", fmtScore(macro.recall));
    setText("evalF1", fmtScore(macro.f1_score));

    const metaParts = [];
    if (r.n_test) metaParts.push(`${r.n_test} data uji`);
    if (r.config && r.config.svm && r.config.svm.kernel) metaParts.push(`SVM kernel ${r.config.svm.kernel} + TF-IDF`);
    if (r.generated_at) {
        const d = new Date(r.generated_at);
        if (!isNaN(d)) {
            metaParts.push("dihasilkan " + d.toLocaleString("id-ID", {
                day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit"
            }));
        }
    }
    const metaEl = document.getElementById("evalMeta");
    if (metaEl) {
        metaEl.className = "text-muted small mb-3";
        metaEl.textContent = metaParts.join(" • ") || "Hasil evaluasi model pada data uji.";
    }

    const classes = EVAL_CLASS_ORDER.filter(k => per[k])
        .concat(Object.keys(per).filter(k => !EVAL_CLASS_ORDER.includes(k)));

    const f1Cell = (f1, color) => {
        const width = Math.max(0, Math.min(100, (Number(f1) || 0) * 100));
        return `<div class="eval-f1"><span>${fmtScore(f1)}</span>
                    <div class="eval-bar"><span style="width:${width}%; background:${color};"></span></div></div>`;
    };

    let rows = classes.map(k => {
        const m = per[k];
        const meta = EVAL_CLASS_META[k] || { label: k, color: "var(--primary)" };
        return `<tr>
            <td><span class="eval-dot" style="background:${meta.color};"></span>${escapeHtml(meta.label)}</td>
            <td class="text-end">${fmtScore(m.precision)}</td>
            <td class="text-end">${fmtScore(m.recall)}</td>
            <td>${f1Cell(m.f1_score, meta.color)}</td>
            <td class="text-end">${escapeHtml(m.support ?? "-")}</td>
        </tr>`;
    }).join("");

    const avgRow = (label, m) => `<tr class="eval-avg">
            <td>${label}</td>
            <td class="text-end">${fmtScore(m.precision)}</td>
            <td class="text-end">${fmtScore(m.recall)}</td>
            <td>${f1Cell(m.f1_score, "var(--primary)")}</td>
            <td class="text-end">${escapeHtml(r.n_test ?? "-")}</td>
        </tr>`;
    rows += avgRow("Rata-rata makro", macro) + avgRow("Rata-rata tertimbang", weighted);

    const tbody = document.getElementById("evalTableBody");
    if (tbody) tbody.innerHTML = rows;

    const noteEl = document.getElementById("evalNote");
    if (noteEl && classes.length) {
        const weakest = classes.reduce((a, b) => (per[b].f1_score < per[a].f1_score ? b : a));
        const wMeta = EVAL_CLASS_META[weakest] || { label: weakest };
        let note = `Kelas paling lemah: <b>${escapeHtml(wMeta.label)}</b> `
                 + `(F1 ${fmtScore(per[weakest].f1_score)}, recall ${fmtScore(per[weakest].recall)}).`;

        const totalSupport = classes.reduce((sum, k) => sum + (Number(per[k].support) || 0), 0);
        const biggest = classes.reduce((a, b) => (per[b].support > per[a].support ? b : a));
        const share = totalSupport ? (Number(per[biggest].support) / totalSupport) : 0;
        if (share >= 0.5 && Number(r.accuracy) - Number(macro.f1_score) > 0.05) {
            const bMeta = EVAL_CLASS_META[biggest] || { label: biggest };
            note += ` Akurasi lebih tinggi dari F1 rata-rata makro karena kelas <b>${escapeHtml(bMeta.label)}</b> `
                  + `mendominasi data uji (${fmtAngka(share * 100, 1)}%).`;
        }
        noteEl.innerHTML = note;
        noteEl.classList.remove("d-none");
    }
}

function showEvaluationError(message) {
    const metaEl = document.getElementById("evalMeta");
    if (metaEl) {
        metaEl.className = "text-danger small mb-3";
        metaEl.textContent = (message || "Skor evaluasi belum dapat dimuat.") + " Latih model terlebih dahulu bila belum ada.";
    }
    const tbody = document.getElementById("evalTableBody");
    if (tbody) tbody.innerHTML = '<tr><td colspan="5" class="text-center text-muted">Skor evaluasi belum tersedia.</td></tr>';
}

function loadEvaluation() {
    if (evaluationLoaded) return Promise.resolve(true);
    if (evaluationPromise) return evaluationPromise;
    evaluationPromise = fetch("/get-evaluation")
        .then(res => res.json().then(data => ({ ok: res.ok, data })))
        .then(({ ok, data }) => {
            if (!ok || data.status !== "success" || !data.data) {
                throw new Error(data.message || "Laporan evaluasi belum ada.");
            }
            renderEvaluation(data.data);
            evaluationLoaded = true;
            return true;
        })
        .catch(err => {
            showEvaluationError(err.message);
            return false;
        })
        .finally(() => { evaluationPromise = null; });
    return evaluationPromise;
}

/* ============ Uji Sentimen ============ */
const MIN_KATA_UJI = 6;
let modelUjiSiap = false;
let modelUjiPromise = null;

function hitungKata(text) {
    const m = text.match(/\p{L}+/gu);
    return m ? m.length : 0;
}

function siapkanModelUji() {
    if (modelUjiSiap) return Promise.resolve(true);
    if (modelUjiPromise) return modelUjiPromise;
    const btn    = document.getElementById("btnUji");
    const status = document.getElementById("statusModelUji");
    if (btn) {
        btn.disabled = true;
        btn.classList.add("is-loading");
        btn.setAttribute("aria-busy", "true");
    }
    if (status) {
        status.className = "small text-muted mb-3";
        status.innerHTML = '<div class="spinner-border spinner-border-sm me-2" style="color: var(--primary);" aria-hidden="true"></div>Memuat model...';
    }
    modelUjiPromise = fetch("/load-model", { method: "POST" })
        .then(res => res.json())
        .then(data => {
            if (data.status !== "success") throw new Error(data.message || "Model gagal dimuat.");
            modelUjiSiap = true;
            if (status) status.innerHTML = "";
            return true;
        })
        .catch(err => {
            modelUjiPromise = null;
            if (status) {
                status.className = "small text-danger mb-3";
                status.textContent = "Model belum dapat dimuat: " + err.message;
            }
            return false;
        })
        .finally(() => {
            if (btn) {
                btn.disabled = false;
                btn.classList.remove("is-loading");
                btn.removeAttribute("aria-busy");
            }
        });
    return modelUjiPromise;
}

const ARTI_PREDIKSI = {
    POSITIF: "berisi pujian atau kepuasan",
    NETRAL:  "berisi informasi, atau campuran pujian dan keluhan",
    NEGATIF: "berisi keluhan atau kekecewaan"
};
const BATAS_YAKIN = 0.6;

document.addEventListener("DOMContentLoaded", () => {
    document.querySelectorAll(".contoh-btn").forEach(btn => btn.addEventListener("click", () => {
        const input = document.getElementById("inputReview");
        if (!input) return;
        input.value = btn.dataset.contoh;
        predictSingleText();
    }));
});

function barisProbabilitas(probabilities) {
    return ["POSITIF", "NETRAL", "NEGATIF"].filter(k => k in (probabilities || {})).map(k => {
        const persen = Number(probabilities[k]) * 100;
        return `<div class="prob-row"><span>${labelSentimen(k)}</span>
                    <div class="eval-bar"><span style="width:${persen}%; background:var(--${k.toLowerCase()});"></span></div>
                    <span class="text-end">${fmtAngka(persen, 1)}%</span></div>`;
    }).join("");
}

async function predictSingleText() {
    const inputEl   = document.getElementById("inputReview");
    const resultDiv = document.getElementById("singleResult");

    if (!inputEl || !resultDiv) return;

    const tampilkanError = (pesan) => {
        resultDiv.classList.remove("d-none");
        resultDiv.removeAttribute("style");
        resultDiv.setAttribute("role", "alert");
        resultDiv.className = "alert alert-danger mt-3 mb-0 shadow-sm";
        resultDiv.textContent = pesan;
    };

    const text = (inputEl.value || "").trim();
    if (!text) {
        tampilkanError("Teks ulasan tidak boleh kosong.");
        return;
    }
    const jumlahKata = hitungKata(text);
    if (jumlahKata < MIN_KATA_UJI) {
        tampilkanError(`Teks terlalu pendek: baru ${jumlahKata} kata. Tulis minimal ${MIN_KATA_UJI} kata agar model dapat menganalisis.`);
        return;
    }

    resultDiv.classList.remove("d-none");
    resultDiv.removeAttribute("style");
    resultDiv.setAttribute("role", "status");
    resultDiv.className = "alert alert-secondary mt-3 mb-0 shadow-sm";
    resultDiv.innerHTML = '<div class="spinner-border spinner-border-sm me-2" style="color: var(--primary);" aria-hidden="true"></div> Memproses...';

    if (!(await siapkanModelUji())) {
        tampilkanError("Model belum dapat dimuat. Pastikan model sudah dilatih, lalu coba lagi.");
        return;
    }

    try {
        const res = await fetch("/predict-single", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ text })
        });
        const data = await res.json();

        if (res.ok && data.status === "success" && data.prediction) {
            const pred = String(data.prediction).toUpperCase();
            const colorMap = {
                "POSITIF": COLORS.positif,
                "NEGATIF": COLORS.negatif,
                "NETRAL":  COLORS.netral
            };
            const bgMap = {
                "POSITIF": "rgba(0,184,9,0.10)",
                "NEGATIF": "rgba(157,0,3,0.08)",
                "NETRAL":  "rgba(255,204,0,0.15)"
            };
            const color = colorMap[pred] || COLORS.primary;
            const textColor = { "POSITIF": "var(--positif-text)", "NETRAL": "var(--netral-text)" }[pred] || color;
            const bg = bgMap[pred] || "rgba(13,71,161,0.08)";

            const yakin = Number(data.probabilities && data.probabilities[pred]);
            const arti = `<p class="mb-0 mt-2">Model menilai ulasan ini <strong>${ARTI_PREDIKSI[pred] || "tidak dikenal"}</strong>`
                + (Number.isFinite(yakin) ? ` dengan keyakinan ${fmtAngka(yakin * 100, 1)}%.` : ".")
                + (yakin < BATAS_YAKIN ? " Keyakinannya rendah, jadi sebaiknya baca ulang ulasannya." : "")
                + "</p>";

            resultDiv.setAttribute("role", "status");
            resultDiv.className = "alert mt-3 mb-0 shadow-sm";
            resultDiv.style.backgroundColor = bg;
            resultDiv.style.border = `1px solid ${color}`;
            resultDiv.style.color = textColor;
            const cleanText = String(data.clean_text || "");
            const detailId = "singleWordDetails";
            const wordScores = Array.isArray(data.word_scores) ? data.word_scores : [];
            const wordRows = wordScores.map(item => {
                const score = Number(item.score) || 0;
                const scoreClass = score > 0 ? "text-success" : (score < 0 ? "text-danger" : "text-muted");
                const meaning = score > 0 ? "positif" : (score < 0 ? "negatif" : "netral");
                return `<li class="d-flex justify-content-between gap-3 py-1"><span><strong>${escapeHtml(item.word)}</strong> <small class="text-muted">×${Number(item.count) || 1}</small></span><span class="${scoreClass}">${score > 0 ? "+" : ""}${fmtAngka(score * 100, 1)} % · ${meaning}</span></li>`;
            }).join("");
            resultDiv.innerHTML = `<strong>Hasil:</strong> <span class="badge fs-6" style="background-color:${textColor}; color:#fff;">${escapeHtml(labelSentimen(pred))}</span>` + arti +
                `<div class="mt-2">${barisProbabilitas(data.probabilities)}</div>` +
                (cleanText ? `<div class="mt-2"><strong>Teks bersih yang dianalisis:</strong> <span>${escapeHtml(cleanText)}</span></div>` : "") +
                `<div class="mt-2"><button type="button" class="btn btn-sm btn-outline-primary" data-detail-target="${detailId}" aria-expanded="false">Lihat detail per kata</button>` +
                `<div id="${detailId}" class="d-none mt-2"><p class="small mb-1">Perubahan probabilitas kelas <strong>${escapeHtml(labelSentimen(pred))}</strong> saat semua kemunculan kata dihapus satu per satu:</p>` +
                `<ul class="list-unstyled mb-1">${wordRows || '<li class="small text-muted">Tidak ada skor kata.</li>'}</ul>` +
                '<small class="text-muted">Skor positif berarti kata mendukung kelas hasil; skor negatif berarti kata mengurangi probabilitasnya. Skor ini menunjukkan sensitivitas model, bukan sebab-akibat, dan tidak dijumlahkan.</small></div></div>';

            const detailButton = resultDiv.querySelector("[data-detail-target]");
            const detailPanel  = document.getElementById(detailId);
            if (detailButton && detailPanel) {
                detailButton.addEventListener("click", () => {
                    const expanded = detailButton.getAttribute("aria-expanded") === "true";
                    detailButton.setAttribute("aria-expanded", String(!expanded));
                    detailButton.textContent = expanded ? "Lihat detail per kata" : "Sembunyikan detail";
                    detailPanel.classList.toggle("d-none", expanded);
                });
            }
        } else {
            resultDiv.setAttribute("role", "alert");
            resultDiv.className = "alert alert-danger mt-3 mb-0 shadow-sm";
            resultDiv.textContent = data.message || "Terjadi kesalahan pada server.";
        }
    } catch (err) {
        resultDiv.setAttribute("role", "alert");
        resultDiv.className = "alert alert-danger mt-3 mb-0 shadow-sm";
        resultDiv.textContent = "Gagal terhubung ke server.";
        console.error(err);
    }
}