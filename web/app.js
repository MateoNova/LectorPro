/* ==========================================================================
   LectorPro — lógica del frontend (JavaScript puro, sin dependencias)
   Consume la API local de FastAPI:
     POST /api/analyze/file   (multipart, campo "file")
     POST /api/analyze/text   (JSON {"text": "..."})
     GET  /api/preview/{id}?page=N   (imagen JPEG/PNG, páginas 1-based)
     GET  /api/health
     GET  /samples/index.json
   ========================================================================== */
(function () {
  "use strict";

  /* ------------------------------ Constantes ------------------------------ */

  var MAX_FILE_BYTES = 25 * 1024 * 1024;
  var ALLOWED_EXT = ["pdf", "docx", "txt"];
  var PREVIEW_PAGE_SIZE = 4;

  var SEVERITIES = [
    { key: "critical", label: "Crítico" },
    { key: "high", label: "Alto" },
    { key: "medium", label: "Medio" },
    { key: "low", label: "Bajo" },
    { key: "info", label: "Info" }
  ];

  var RISK = {
    clean: {
      label: "Limpio",
      title: "Sin contenido oculto detectado",
      desc: "Lo que se ve coincide con lo que se copia. No se han encontrado capas ocultas, texto camuflado ni trucos Unicode.",
      icon: "shield-check"
    },
    low: {
      label: "Riesgo bajo",
      title: "Riesgo bajo",
      desc: "Hay indicios menores que conviene revisar, pero no parecen un intento de esconder información.",
      icon: "info"
    },
    medium: {
      label: "Riesgo medio",
      title: "Riesgo medio",
      desc: "Se han detectado detalles sospechosos. Revisa los hallazgos antes de confiar en el documento.",
      icon: "alert-triangle"
    },
    high: {
      label: "Riesgo alto",
      title: "Riesgo alto",
      desc: "Hay contenido oculto o manipulado: lo que copias no coincide con lo que se ve.",
      icon: "shield-alert"
    },
    critical: {
      label: "Riesgo crítico",
      title: "Riesgo crítico",
      desc: "Se ha detectado contenido claramente oculto. No confíes en este documento sin revisarlo a fondo.",
      icon: "alert-octagon"
    }
  };

  var KIND_LABEL = { pdf: "PDF", docx: "DOCX", text: "Texto pegado" };

  var TABS = [
    { key: "visible", label: "Lo que se ve", icon: "eye" },
    { key: "extracted", label: "Lo que se extrae / copia", icon: "clipboard" },
    { key: "hidden", label: "Texto invisible", icon: "eye-off", hidden: true },
    { key: "visual", label: "Solo visible", icon: "image", optional: true }
  ];

  var SPAN_LABELS = {
    red: "Texto oculto",
    orange: "Bajo contraste",
    amber: "Texto diminuto",
    violet: "Texto tapado",
    pink: "Superposición",
    sky: "Fuera de página"
  };

  var LEGEND_ORDER = [
    { key: "red", label: "Texto oculto" },
    { key: "orange", label: "Bajo contraste" },
    { key: "amber", label: "Texto diminuto" },
    { key: "violet", label: "Texto tapado" },
    { key: "pink", label: "Superposición" },
    { key: "sky", label: "Fuera de página" }
  ];

  /* Caracteres invisibles / de control que conviene hacer visibles en el texto extraído. */
  var INVISIBLE_RE = /[\u0000-\u0008\u000B\u000C\u000E-\u001F\u007F\u00AD\u034F\u061C\u180E\u200B-\u200F\u202A-\u202E\u2060-\u206F\uFEFF\uFFF9-\uFFFB\u{E0000}-\u{E007F}]/gu;

  /* ------------------------------- Iconos SVG ------------------------------ */

  var ICONS = {
    "check": '<path d="m5 12 5 5L20 7"/>',
    "check-circle": '<circle cx="12" cy="12" r="9"/><path d="m8.5 12.5 2.5 2.5 4.5-5"/>',
    "alert-triangle": '<path d="M12 3 2.5 20h19L12 3Z"/><path d="M12 9v5"/><circle cx="12" cy="17" r=".7" fill="currentColor"/>',
    "alert-octagon": '<path d="M8 2h8l6 6v8l-6 6H8l-6-6V8l6-6Z"/><path d="M12 8v5"/><circle cx="12" cy="16.5" r=".7" fill="currentColor"/>',
    "shield-alert": '<path d="M12 3 4 6v6c0 4.5 3.2 7.8 8 9 4.8-1.2 8-4.5 8-9V6l-8-3Z"/><path d="M12 8v5"/><circle cx="12" cy="16" r=".7" fill="currentColor"/>',
    "shield-check": '<path d="M12 3 4 6v6c0 4.5 3.2 7.8 8 9 4.8-1.2 8-4.5 8-9V6l-8-3Z"/><path d="m8.5 12 2.5 2.5 4.5-5"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 11v5"/><circle cx="12" cy="7.6" r=".7" fill="currentColor"/>',
    "x": '<path d="M6 6l12 12M18 6 6 18"/>',
    "copy": '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/>',
    "chevron-left": '<path d="m15 5-7 7 7 7"/>',
    "chevron-right": '<path d="m9 5 7 7-7 7"/>',
    "maximize": '<path d="M9 4H4v5"/><path d="M15 4h5v5"/><path d="M9 20H4v-5"/><path d="M15 20h5v-5"/>',
    "eye": '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12Z"/><circle cx="12" cy="12" r="3"/>',
    "eye-off": '<path d="M3 3l18 18"/><path d="M10.6 6.1A9.7 9.7 0 0 1 12 6c6 0 9.5 6 9.5 6a17 17 0 0 1-3.2 3.9"/><path d="M6.6 6.7A16.6 16.6 0 0 0 2.5 12S6 18 12 18c1.2 0 2.3-.2 3.3-.6"/><path d="M9.9 9.9a3 3 0 0 0 4.2 4.2"/>',
    "file-text": '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6Z"/><path d="M14 2v6h6"/><path d="M8 13h8M8 17h8"/>',
    "file": '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8l-6-6Z"/><path d="M14 2v6h6"/>',
    "upload": '<path d="M12 16V4"/><path d="m7 9 5-5 5 5"/><path d="M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3"/>',
    "sparkles": '<path d="m12 3 1.8 4.2L18 9l-4.2 1.8L12 15l-1.8-4.2L6 9l4.2-1.8L12 3Z"/><path d="m19 15 .9 2.1L22 18l-2.1.9L19 21l-.9-2.1L16 18l2.1-.9L19 15Z"/>',
    "refresh": '<path d="M20 11a8 8 0 0 0-14.9-3M4 5v4h4"/><path d="M4 13a8 8 0 0 0 14.9 3M20 19v-4h-4"/>',
    "search": '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    "image": '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8.5" cy="9.5" r="1.5"/><path d="m21 15-5-5L5 20"/>',
    "layers": '<path d="m12 3 9 5-9 5-9-5 9-5Z"/><path d="m3 13 9 5 9-5"/>',
    "arrow-right": '<path d="M4 12h16"/><path d="m14 6 6 6-6 6"/>',
    "lock": '<rect x="4" y="10" width="16" height="11" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>',
    "hash": '<path d="M5 9h14M5 15h14M10 4 8 20M16 4l-2 16"/>',
    "type": '<path d="M4 7V5h16v2"/><path d="M12 5v14"/><path d="M9 19h6"/>',
    "clipboard": '<rect x="6" y="4" width="12" height="17" rx="2"/><path d="M9 4V3h6v1"/><path d="M9 10h6M9 14h6"/>'
  };

  function icon(name, extraClass) {
    var body = ICONS[name] || "";
    return '<span class="icon' + (extraClass ? " " + extraClass : "") + '" aria-hidden="true">' +
      '<svg class="icon-svg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">' +
      body + "</svg></span>";
  }

  /* ------------------------------- Utilidades ------------------------------ */

  function $(id) {
    return document.getElementById(id);
  }

  function escapeHtml(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, function (ch) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch];
    });
  }

  function str(value) {
    return typeof value === "string" ? value : value == null ? "" : String(value);
  }

  function formatNumber(value) {
    var num = Number(value);
    if (!isFinite(num)) return "0";
    try {
      return num.toLocaleString("es-ES");
    } catch (err) {
      return String(num);
    }
  }

  function formatBytes(bytes) {
    var n = Number(bytes);
    if (!isFinite(n) || n <= 0) return "0 B";
    if (n < 1024) return n + " B";
    if (n < 1024 * 1024) return (n / 1024).toFixed(1).replace(".", ",") + " KB";
    return (n / (1024 * 1024)).toFixed(2).replace(".", ",") + " MB";
  }

  function clamp(value, min, max) {
    return Math.min(max, Math.max(min, value));
  }

  function truncate(text, max) {
    var s = String(text == null ? "" : text);
    if (s.length <= max) return s;
    return s.slice(0, max - 1) + "…";
  }

  function prefersReducedMotion() {
    return !!(window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches);
  }

  function normalizeKind(value) {
    var k = String(value || "").toLowerCase();
    if (k === "pdf" || k === "docx" || k === "text") return k;
    if (k === "txt") return "text";
    return "text";
  }

  function normalizeSeverity(value) {
    var s = String(value || "").toLowerCase();
    for (var i = 0; i < SEVERITIES.length; i++) {
      if (SEVERITIES[i].key === s) return s;
    }
    return "info";
  }

  function normalizeRisk(value, total) {
    var key = String(value || "").toLowerCase();
    if (Object.prototype.hasOwnProperty.call(RISK, key)) return key;
    return total > 0 ? "medium" : "clean";
  }

  function normalizePageSizes(raw) {
    if (!Array.isArray(raw)) return [];
    var out = [];
    for (var i = 0; i < raw.length; i++) {
      var item = raw[i];
      var w;
      var h;
      if (Array.isArray(item)) {
        w = Number(item[0]);
        h = Number(item[1]);
      } else if (item && typeof item === "object") {
        w = Number(item.width != null ? item.width : item.w);
        h = Number(item.height != null ? item.height : item.h);
      }
      if (isFinite(w) && isFinite(h) && w > 0 && h > 0) out.push([w, h]);
    }
    return out;
  }

  /* --------------------------- Caracteres invisibles ------------------------ */

  function countInvisible(text) {
    var matches = String(text || "").match(INVISIBLE_RE);
    return matches ? matches.length : 0;
  }

  function renderTextWithInvisible(text) {
    var value = str(text);
    var out = "";
    var last = 0;
    var match;
    INVISIBLE_RE.lastIndex = 0;
    while ((match = INVISIBLE_RE.exec(value)) !== null) {
      out += escapeHtml(value.slice(last, match.index));
      var cp = match[0].codePointAt(0);
      out += '<span class="inv">[U+' + cp.toString(16).toUpperCase().padStart(4, "0") + "]</span>";
      last = match.index + match[0].length;
    }
    out += escapeHtml(value.slice(last));
    return out;
  }

  /* --------------------------------- Estado -------------------------------- */

  var state = {
    busy: false,
    report: null,
    lastFile: null,
    activeTab: "visible",
    markInvisible: true,
    demoIndex: null,
    activeDemo: null,
    previewId: "",
    previewPages: 0,
    previewStart: 0,
    previewFailures: 0,
    pageSizes: [],
    previewDpi: 96,
    overlay: true,
    lastFocus: null
  };

  var els = {
    busybar: $("busybar"),
    apiStatus: $("api-status"),
    dropzone: $("dropzone"),
    dropzoneIdle: document.querySelector("#dropzone .dropzone-idle"),
    dropzoneBusy: document.querySelector("#dropzone .dropzone-busy"),
    dropzoneBusyName: $("dropzone-busy-name"),
    fileInput: $("file-input"),
    fileChip: $("file-chip"),
    fileChipName: $("file-chip-name"),
    fileChipMeta: $("file-chip-meta"),
    fileChipStatus: $("file-chip-status"),
    fileRetry: $("file-retry"),
    fileRemove: $("file-remove"),
    textInput: $("text-input"),
    textCount: $("text-count"),
    analyzeTextBtn: $("analyze-text-btn"),
    demoSection: $("demo-section"),
    demoGrid: $("demo-grid"),
    errorRegion: $("error-region"),
    errorMessage: $("error-message"),
    errorClose: $("error-close"),
    results: $("results"),
    resultMeta: $("result-meta"),
    newAnalysisBtn: $("new-analysis-btn"),
    verdict: $("verdict"),
    verdictIcon: $("verdict-icon"),
    verdictTitle: $("verdict-title"),
    verdictDesc: $("verdict-desc"),
    verdictFacts: $("verdict-facts"),
    verdictCounts: $("verdict-counts"),
    findingsCount: $("findings-count"),
    findingsSub: $("findings-sub"),
    findingsBody: $("findings-body"),
    textBalance: $("text-balance"),
    textTabs: $("text-tabs"),
    textPanels: $("text-panels"),
    diffContainer: $("diff-container"),
    previewSection: $("preview-section"),
    overlayToggle: $("overlay-toggle"),
    previewLegend: $("preview-legend"),
    previewNote: $("preview-note"),
    previewGrid: $("preview-grid"),
    previewPager: $("preview-pager"),
    pagerPrev: $("pager-prev"),
    pagerInfo: $("pager-info"),
    pagerNext: $("pager-next"),
    previewUnavailable: $("preview-unavailable"),
    lightbox: $("lightbox"),
    lightboxCaption: $("lightbox-caption"),
    lightboxClose: $("lightbox-close"),
    lightboxFrame: $("lightbox-frame"),
    toast: $("toast"),
    liveRegion: $("live-region")
  };

  var toastTimer = null;

  /* ------------------------------ Avisos / UI ------------------------------ */

  function showToast(message) {
    if (!els.toast) return;
    els.toast.textContent = message;
    els.toast.classList.add("show");
    if (toastTimer) window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(function () {
      els.toast.classList.remove("show");
    }, 2400);
  }

  function announce(message) {
    if (!els.liveRegion) return;
    els.liveRegion.textContent = "";
    window.setTimeout(function () {
      els.liveRegion.textContent = message;
    }, 40);
  }

  function showError(message) {
    els.errorMessage.textContent = message;
    els.errorRegion.hidden = false;
    announce("Error: " + message);
    try {
      els.errorRegion.scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "nearest" });
    } catch (err) {
      /* sin scrollIntoView con opciones: ignorar */
    }
  }

  function hideError() {
    els.errorRegion.hidden = true;
    els.errorMessage.textContent = "";
  }

  function setStatus(stateName, text) {
    els.apiStatus.dataset.state = stateName;
    var label = els.apiStatus.querySelector(".status-text");
    if (label) label.textContent = text;
    els.apiStatus.title = text;
  }

  function setBusy(busy, label) {
    state.busy = busy;
    els.busybar.classList.toggle("active", busy);
    els.busybar.setAttribute("aria-hidden", busy ? "false" : "true");
    els.dropzone.classList.toggle("busy", busy);
    els.dropzone.disabled = busy;
    if (els.dropzoneIdle) els.dropzoneIdle.hidden = busy;
    if (els.dropzoneBusy) els.dropzoneBusy.hidden = !busy;
    if (label && els.dropzoneBusyName) els.dropzoneBusyName.textContent = label;
    els.fileInput.disabled = busy;
    els.analyzeTextBtn.disabled = busy;
    var spinner = els.analyzeTextBtn.querySelector(".spinner");
    var btnIcon = els.analyzeTextBtn.querySelector(".btn-icon");
    var btnLabel = els.analyzeTextBtn.querySelector(".btn-label");
    if (spinner) spinner.hidden = !busy;
    if (btnIcon) btnIcon.hidden = busy;
    if (btnLabel) btnLabel.textContent = busy ? "Analizando…" : "Analizar texto";
    els.fileRetry.disabled = busy;
    var demoButtons = els.demoGrid.querySelectorAll(".demo-btn");
    for (var i = 0; i < demoButtons.length; i++) demoButtons[i].disabled = busy;
    els.results.setAttribute("aria-busy", busy ? "true" : "false");
  }

  function updateTextCount() {
    var value = els.textInput.value;
    var n = value.length;
    var inv = countInvisible(value);
    els.textCount.textContent = formatNumber(n) + (n === 1 ? " carácter" : " caracteres") +
      (inv ? " · " + formatNumber(inv) + " invisibles" : "");
  }

  function showFileChip(name, meta, status, cls) {
    els.fileChip.hidden = false;
    els.fileChip.className = "file-chip" + (cls ? " " + cls : "");
    els.fileChipName.textContent = name;
    els.fileChipMeta.textContent = meta;
    els.fileChipStatus.textContent = status;
    els.fileRetry.hidden = true;
  }

  function setFileChipStatus(status, cls) {
    els.fileChip.className = "file-chip" + (cls ? " " + cls : "");
    els.fileChipStatus.textContent = status;
    els.fileRetry.hidden = cls !== "err";
  }

  function clearFileChip() {
    els.fileChip.hidden = true;
    els.fileChip.className = "file-chip";
    els.fileChipName.textContent = "";
    els.fileChipMeta.textContent = "";
    els.fileChipStatus.textContent = "";
    els.fileRetry.hidden = true;
  }

  function setActiveDemo(index) {
    state.activeDemo = index;
    var buttons = els.demoGrid.querySelectorAll(".demo-btn");
    for (var i = 0; i < buttons.length; i++) {
      var on = index !== null && Number(buttons[i].dataset.demoIndex) === index;
      buttons[i].classList.toggle("active", on);
    }
  }

  /* ------------------------------- Portapapeles ---------------------------- */

  function fallbackCopy(text) {
    var ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.top = "0";
    ta.style.left = "-9999px";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    var ok = false;
    try {
      ok = document.execCommand("copy");
    } catch (err) {
      ok = false;
    }
    ta.remove();
    if (!ok) throw new Error("copy failed");
  }

  function copyText(text, okMessage) {
    var value = str(text);
    if (!value) {
      showToast("No hay texto que copiar");
      return;
    }
    var done = function () {
      showToast(okMessage || "Copiado al portapapeles");
    };
    if (navigator.clipboard && window.isSecureContext) {
      navigator.clipboard.writeText(value).then(done, function () {
        try {
          fallbackCopy(value);
          done();
        } catch (err) {
          showToast("No se pudo copiar. Selecciona el texto manualmente.");
        }
      });
    } else {
      try {
        fallbackCopy(value);
        done();
      } catch (err) {
        showToast("No se pudo copiar. Selecciona el texto manualmente.");
      }
    }
  }

  /* --------------------------------- API ----------------------------------- */

  function extractDetail(data) {
    if (!data) return "";
    var detail = data.detail;
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      return detail.map(function (item) {
        if (item && typeof item === "object") return item.msg || item.message || JSON.stringify(item);
        return String(item);
      }).join(" · ");
    }
    if (detail && typeof detail === "object") return detail.msg || JSON.stringify(detail);
    return "";
  }

  async function parseResponse(res) {
    if (!res.ok) {
      var detail = "";
      try {
        var data = await res.json();
        detail = extractDetail(data);
      } catch (err) {
        detail = "";
      }
      throw new Error(detail || "El servidor respondió con un error (HTTP " + res.status + ").");
    }
    try {
      return await res.json();
    } catch (err) {
      throw new Error("La respuesta del servidor no es un informe válido.");
    }
  }

  function friendlyError(err) {
    var msg = err && err.message ? String(err.message) : "";
    if (/failed to fetch|networkerror|load failed|network request failed/i.test(msg)) {
      return "No se pudo conectar con el servidor local. Comprueba que LectorPro está en marcha (run.ps1) e inténtalo de nuevo.";
    }
    return msg || "Ha ocurrido un error inesperado.";
  }

  async function checkHealth() {
    setStatus("checking", "Comprobando servidor…");
    var ctrl = new AbortController();
    var timer = window.setTimeout(function () {
      ctrl.abort();
    }, 4000);
    try {
      var res = await fetch("/api/health", { cache: "no-store", signal: ctrl.signal });
      if (!res.ok) throw new Error("bad status");
      var data = await res.json();
      if (data && data.ok) setStatus("ok", "Servidor local activo");
      else setStatus("offline", "Servidor no disponible");
    } catch (err) {
      setStatus("offline", "Servidor no disponible");
    } finally {
      window.clearTimeout(timer);
    }
  }

  async function analyzeFile(file) {
    if (!file || state.busy) return;
    var name = file.name || "documento";
    var ext = (name.split(".").pop() || "").toLowerCase();
    if (ALLOWED_EXT.indexOf(ext) === -1) {
      showError("Formato no admitido (." + (ext || "?") + "). Sube un PDF, DOCX o TXT.");
      return;
    }
    if (file.size === 0) {
      showError("El archivo está vacío. Elige otro documento.");
      return;
    }
    if (file.size > MAX_FILE_BYTES) {
      showError("El archivo pesa " + formatBytes(file.size) + " y supera el límite de 25 MB.");
      return;
    }
    hideError();
    state.lastFile = file;
    showFileChip(name, formatBytes(file.size) + " · " + (KIND_LABEL[ext] || ext.toUpperCase()), "Analizando…", "");
    setBusy(true, name);
    try {
      var fd = new FormData();
      fd.append("file", file, name);
      var res = await fetch("/api/analyze/file", { method: "POST", body: fd });
      var report = await parseResponse(res);
      setFileChipStatus("Analizado", "ok");
      renderReport(report);
    } catch (err) {
      setFileChipStatus("Error", "err");
      showError(friendlyError(err));
    } finally {
      setBusy(false);
    }
  }

  async function analyzeText(text) {
    if (state.busy) return;
    var value = typeof text === "string" ? text : "";
    if (!value || !value.trim()) {
      showError("Pega algún texto antes de analizar.");
      els.textInput.focus();
      return;
    }
    hideError();
    clearFileChip();
    state.lastFile = null;
    setBusy(true, "texto pegado");
    try {
      var res = await fetch("/api/analyze/text", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: value })
      });
      var report = await parseResponse(res);
      renderReport(report);
    } catch (err) {
      showError(friendlyError(err));
    } finally {
      setBusy(false);
    }
  }

  /* ------------------------------ Ejemplos demo ---------------------------- */

  function demoButtonHtml(item, index) {
    var kind = normalizeKind(item.kind || (item.file.split(".").pop() || ""));
    var iconName = kind === "text" ? "type" : "file-text";
    var label = item.label || item.file;
    var desc = item.desc || "";
    return '<button class="demo-btn" type="button" data-demo-index="' + index + '" data-kind="' + kind + '" title="' + escapeHtml(desc || label) + '">' +
      '<span class="demo-icon">' + icon(iconName) + "</span>" +
      '<span class="demo-copy"><span class="demo-label">' + escapeHtml(label) + '</span><span class="demo-desc">' + escapeHtml(desc) + "</span></span>" +
      '<span class="demo-arrow">' + icon("arrow-right") + "</span>" +
      "</button>";
  }

  async function loadDemoIndex() {
    try {
      var res = await fetch("/samples/index.json", { cache: "no-store" });
      if (!res.ok) throw new Error("no index");
      var data = await res.json();
      var items = Array.isArray(data) ? data.filter(function (it) {
        return it && typeof it.file === "string" && it.file;
      }) : [];
      if (!items.length) {
        els.demoSection.hidden = true;
        return;
      }
      state.demoIndex = items;
      els.demoGrid.innerHTML = items.map(demoButtonHtml).join("");
      els.demoSection.hidden = false;
    } catch (err) {
      state.demoIndex = null;
      els.demoSection.hidden = true;
    }
  }

  async function runDemo(index) {
    if (state.busy) return;
    var item = state.demoIndex && state.demoIndex[index];
    if (!item) return;
    hideError();
    setActiveDemo(index);
    var kind = normalizeKind(item.kind || (item.file.split(".").pop() || ""));
    var url = "/samples/" + item.file.split("/").map(encodeURIComponent).join("/");
    try {
      var res = await fetch(url, { cache: "no-store" });
      if (!res.ok) throw new Error("No se pudo descargar el ejemplo «" + (item.label || item.file) + "» (HTTP " + res.status + ").");
      if (kind === "text") {
        var text = await res.text();
        els.textInput.value = text;
        updateTextCount();
        await analyzeText(text);
      } else {
        var blob = await res.blob();
        var filename = item.file.split("/").pop() || "ejemplo";
        var mime = blob.type || (kind === "pdf" ? "application/pdf" : "application/vnd.openxmlformats-officedocument.wordprocessingml.document");
        var file = new File([blob], filename, { type: mime });
        await analyzeFile(file);
      }
    } catch (err) {
      showError(friendlyError(err));
    } finally {
      setActiveDemo(null);
    }
  }

  /* ------------------------------ Render informe --------------------------- */

  function renderReport(report) {
    if (!report || typeof report !== "object") {
      showError("El servidor devolvió un informe vacío o no válido.");
      return;
    }
    state.report = report;
    state.activeTab = "visible";
    state.markInvisible = true;
    els.results.hidden = false;
    renderMeta(report);
    renderVerdict(report);
    renderFindings(report);
    renderTextSection(report);
    renderPreview(report);
    var summary = report.summary || {};
    var total = isFinite(Number(summary.total)) ? Number(summary.total) : (Array.isArray(report.findings) ? report.findings.length : 0);
    var risk = normalizeRisk(summary.risk, total);
    if (risk === "clean") {
      announce("Análisis completado. Sin contenido oculto detectado.");
    } else {
      announce("Análisis completado. " + RISK[risk].label + ". " + total + (total === 1 ? " hallazgo." : " hallazgos."));
    }
    window.requestAnimationFrame(function () {
      try {
        els.results.scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "start" });
      } catch (err) {
        els.results.scrollIntoView();
      }
    });
  }

  function renderMeta(report) {
    var parts = [];
    parts.push('<span class="meta-chip">' + icon("file-text") + "<strong>" + escapeHtml(report.filename || "Documento") + "</strong></span>");
    parts.push('<span class="meta-chip">' + icon("layers") + escapeHtml(KIND_LABEL[report.kind] || String(report.kind || "documento").toUpperCase()) + "</span>");
    if (Number(report.size) > 0) parts.push('<span class="meta-chip">' + icon("hash") + escapeHtml(formatBytes(Number(report.size))) + "</span>");
    if (report.kind === "text") {
      var lines = Number(report.stats && report.stats.lines) || Number(report.page_count) || 0;
      if (lines > 0) parts.push('<span class="meta-chip">' + icon("file") + lines + (lines === 1 ? " línea" : " líneas") + "</span>");
    } else if (Number(report.page_count) > 0) {
      var pages = Number(report.page_count);
      parts.push('<span class="meta-chip">' + icon("file") + pages + (pages === 1 ? " página" : " páginas") + "</span>");
    }
    parts.push('<span class="meta-chip">' + icon("lock") + "Analizado en local</span>");
    els.resultMeta.innerHTML = parts.join("");
  }

  function renderVerdict(report) {
    var summary = report.summary || {};
    var counts = summary.counts || {};
    var findings = Array.isArray(report.findings) ? report.findings : [];
    var total = isFinite(Number(summary.total)) ? Number(summary.total) : findings.length;
    var risk = normalizeRisk(summary.risk, total);
    var meta = RISK[risk];
    var visible = str(report.visible_text);
    var extracted = str(report.extracted_text);
    var hidden = str(report.hidden_text);
    var hiddenChars = isFinite(Number(summary.hidden_chars)) ? Number(summary.hidden_chars) : hidden.length;
    var visibleChars = isFinite(Number(summary.visible_chars)) ? Number(summary.visible_chars) : visible.length;
    var hasHidden = typeof summary.has_hidden_text === "boolean" ? summary.has_hidden_text : hiddenChars > 0;
    if (!hasHidden) hiddenChars = 0;

    els.verdict.className = "verdict risk-" + risk;
    els.verdictIcon.innerHTML = icon(meta.icon);
    els.verdictTitle.textContent = meta.title;
    els.verdictDesc.textContent = meta.desc;

    var facts = [];
    facts.push('<span class="fact"><strong>' + formatNumber(total) + "</strong> " + (total === 1 ? "hallazgo" : "hallazgos") + "</span>");
    facts.push('<span class="fact' + (hasHidden ? " warn" : "") + '"><strong>' + formatNumber(hiddenChars) + "</strong> caracteres ocultos</span>");
    facts.push('<span class="fact"><strong>' + formatNumber(visibleChars) + "</strong> caracteres visibles</span>");
    if (extracted.length !== visible.length) {
      facts.push('<span class="fact"><strong>' + formatNumber(extracted.length) + "</strong> caracteres extraídos</span>");
    }
    els.verdictFacts.innerHTML = facts.join("");

    els.verdictCounts.innerHTML = SEVERITIES.map(function (s) {
      var n = Number(counts[s.key] || 0);
      return '<span class="count-item sev-' + s.key + (n === 0 ? " zero" : "") + '" title="' + s.label + ": " + n + '">' +
        '<span class="count-dot"></span><span class="count-num">' + n + '</span><span class="count-label">' + s.label + "</span></span>";
    }).join("");
  }

  function renderFinding(entry) {
    var f = entry.f || {};
    var idx = entry.idx;
    var sev = normalizeSeverity(f.severity);
    var sevMeta = SEVERITIES[SEVERITIES.length - 1];
    for (var i = 0; i < SEVERITIES.length; i++) {
      if (SEVERITIES[i].key === sev) sevMeta = SEVERITIES[i];
    }
    var top = [];
    top.push('<span class="badge sev-' + sev + '"><span class="badge-dot"></span>' + sevMeta.label + "</span>");
    if (f.category_label) top.push('<span class="chip">' + escapeHtml(f.category_label) + "</span>");
    if (f.code) top.push('<span class="chip chip-code">' + escapeHtml(f.code) + "</span>");
    var locParts = [];
    var pageShown = false;
    if (isFinite(Number(f.page)) && Number(f.page) > 0) {
      locParts.push("Página " + Number(f.page));
      pageShown = true;
    }
    var loc = f.location;
    if (typeof loc === "string" && loc.trim()) {
      if (!pageShown || loc.trim() !== "Página " + Number(f.page)) locParts.push(loc.trim());
    } else if (loc && typeof loc === "object") {
      if (!pageShown && isFinite(Number(loc.page)) && Number(loc.page) > 0) {
        locParts.push("Página " + Number(loc.page));
        pageShown = true;
      }
      var bbox = Array.isArray(loc.bbox) ? loc.bbox : null;
      if (bbox && bbox.length === 4 && bbox.every(function (v) { return isFinite(Number(v)); })) {
        locParts.push("zona (" + Math.round(Number(bbox[0])) + ", " + Math.round(Number(bbox[1])) + ")–(" +
          Math.round(Number(bbox[2])) + ", " + Math.round(Number(bbox[3])) + ")");
      } else if (typeof loc.label === "string" && loc.label.trim()) {
        locParts.push(loc.label.trim());
      } else if (typeof loc.description === "string" && loc.description.trim()) {
        locParts.push(loc.description.trim());
      } else {
        var extra = "";
        try { extra = JSON.stringify(loc); } catch (e) { extra = ""; }
        if (extra && extra !== "{}") locParts.push(extra.length > 90 ? extra.slice(0, 87) + "…" : extra);
      }
    }
    var locHtml = locParts.length ? '<span class="finding-loc">' + icon("file-text") + escapeHtml(locParts.join(" · ")) + "</span>" : "";

    var html = '<article class="finding sev-' + sev + '">';
    html += '<div class="finding-top">' + top.join("") + locHtml + "</div>";
    html += '<h4 class="finding-title">' + escapeHtml(f.title || f.code || "Hallazgo") + "</h4>";
    if (f.detail) html += '<p class="finding-detail">' + escapeHtml(f.detail) + "</p>";
    if (typeof f.text === "string" && f.text.length) {
      html += '<div class="finding-text-wrap"><pre class="finding-text">' + escapeHtml(f.text) + "</pre>" +
        '<button class="copy-btn" type="button" data-copy-index="' + idx + '" title="Copiar texto" aria-label="Copiar texto del hallazgo">' + icon("copy") + "</button></div>";
    }
    var evidence = f.evidence;
    if (evidence && typeof evidence === "object" && Object.keys(evidence).length) {
      var json = "";
      try {
        json = JSON.stringify(evidence, null, 2);
      } catch (err) {
        json = String(evidence);
      }
      html += '<details class="finding-evidence"><summary>Evidencia técnica</summary><pre class="evidence-json">' + escapeHtml(json) + "</pre></details>";
    } else if (typeof evidence === "string" && evidence.trim()) {
      html += '<details class="finding-evidence"><summary>Evidencia técnica</summary><pre class="evidence-json">' + escapeHtml(evidence) + "</pre></details>";
    }
    html += "</article>";
    return html;
  }

  function renderFindings(report) {
    var findings = Array.isArray(report.findings) ? report.findings : [];
    els.findingsCount.textContent = String(findings.length);
    els.findingsSub.textContent = findings.length ? "Agrupados por severidad" : "Sin hallazgos";
    if (!findings.length) {
      els.findingsBody.innerHTML = '<div class="empty-state good">' + icon("shield-check") +
        "<strong>Documento limpio</strong><span>No se ha detectado contenido oculto ni trucos Unicode. Lo que ves coincide con lo que se copia.</span></div>";
      return;
    }
    var groups = {};
    findings.forEach(function (f, idx) {
      var sev = normalizeSeverity(f && f.severity);
      if (!groups[sev]) groups[sev] = [];
      groups[sev].push({ f: f || {}, idx: idx });
    });
    var html = "";
    SEVERITIES.forEach(function (s) {
      var items = groups[s.key];
      if (!items || !items.length) return;
      items.sort(function (a, b) {
        var pa = isFinite(Number(a.f.page)) && Number(a.f.page) > 0 ? Number(a.f.page) : 1e9;
        var pb = isFinite(Number(b.f.page)) && Number(b.f.page) > 0 ? Number(b.f.page) : 1e9;
        if (pa !== pb) return pa - pb;
        return String(a.f.code || "").localeCompare(String(b.f.code || ""));
      });
      html += '<section class="finding-group sev-' + s.key + '" aria-label="Hallazgos ' + s.label + '">' +
        '<div class="group-head"><span class="group-dot"></span><span class="group-title">' + s.label + "</span>" +
        '<span class="group-count">' + items.length + '</span><span class="group-line"></span></div>' +
        items.map(renderFinding).join("") + "</section>";
    });
    els.findingsBody.innerHTML = html;
  }

  /* --------------------------- Sección de texto ---------------------------- */

  function balanceHtml(visible, extracted, hidden) {
    var parts = [];
    parts.push('<span class="balance-chip">Visible <strong>' + formatNumber(visible.length) + "</strong></span>");
    parts.push('<span class="balance-chip">Extraído <strong>' + formatNumber(extracted.length) + "</strong></span>");
    parts.push('<span class="balance-chip hidden">Oculto <strong>' + formatNumber(hidden.trim().length) + "</strong></span>");
    var delta = extracted.length - visible.length;
    if (delta !== 0) {
      parts.push('<span class="balance-chip delta">Δ <strong>' + (delta > 0 ? "+" : "") + formatNumber(delta) + "</strong></span>");
    }
    return parts.join("");
  }

  function visibleTabs(texts) {
    return TABS.filter(function (t) {
      return !t.optional || texts[t.key].length > 0;
    });
  }

  function textPanelHtml(tab, text) {
    var inv = countInvisible(text);
    var info;
    if (tab.key === "extracted") {
      info = "<strong>" + formatNumber(text.length) + "</strong> caracteres" +
        (inv ? " · <strong>" + formatNumber(inv) + "</strong> invisibles" : "");
    } else if (tab.key === "hidden") {
      info = "<strong>" + formatNumber(text.trim().length) + "</strong> caracteres ocultos";
    } else if (tab.key === "visual") {
      info = "<strong>" + formatNumber(text.length) + "</strong> caracteres visibles que no se extraen";
    } else {
      info = "<strong>" + formatNumber(text.length) + "</strong> caracteres";
    }
    var toggle = tab.key === "extracted"
      ? '<label class="toggle" for="mark-invisible"><input type="checkbox" id="mark-invisible"' + (state.markInvisible ? " checked" : "") +
        '><span class="toggle-track" aria-hidden="true"></span><span>Marcar invisibles</span></label>'
      : "";
    var copyBtn = '<button class="btn btn-ghost btn-sm" type="button" data-copy-text="' + tab.key + '"' + (text.length ? "" : " disabled") + ">" +
      icon("copy") + "<span>Copiar</span></button>";
    var body;
    if (!text.length) {
      var good = tab.key === "hidden";
      var msg = tab.key === "visible"
        ? "No se ha extraído texto visible de este documento."
        : tab.key === "extracted"
          ? "No se ha extraído texto."
          : "No se ha detectado texto invisible.";
      body = '<div class="text-empty' + (good ? " good" : "") + '">' + icon(good ? "check-circle" : "eye-off") + "<span>" + msg + "</span></div>";
    } else {
      var content = tab.key === "extracted" && state.markInvisible ? renderTextWithInvisible(text) : escapeHtml(text);
      body = '<pre class="text-view' + (tab.key === "hidden" ? " hidden-view" : "") + '">' + content + "</pre>";
    }
    return '<div class="text-panel" role="tabpanel" id="panel-' + tab.key + '" aria-labelledby="tab-' + tab.key + '"' +
      (tab.key === state.activeTab ? "" : " hidden") + ">" +
      '<div class="text-toolbar"><div class="text-toolbar-info">' + info + '</div><div class="text-toolbar-actions">' + toggle + copyBtn + "</div></div>" +
      body + "</div>";
  }

  function renderTextSection(report) {
    var visible = str(report.visible_text);
    var extracted = str(report.extracted_text);
    var hidden = str(report.hidden_text);
    var visualOnly = str(report.visual_only_text);
    var texts = { visible: visible, extracted: extracted, hidden: hidden, visual: visualOnly };
    var activeTabs = visibleTabs(texts);
    els.textTabs.innerHTML = activeTabs.map(function (t) {
      var on = t.key === state.activeTab;
      return '<button class="tab' + (t.hidden ? " tab-hidden" : "") + '" type="button" role="tab" id="tab-' + t.key + '" aria-controls="panel-' + t.key +
        '" aria-selected="' + (on ? "true" : "false") + '" tabindex="' + (on ? "0" : "-1") + '" data-tab="' + t.key + '">' +
        icon(t.icon) + "<span>" + t.label + '</span><span class="tab-count">' + formatNumber((t.key === "hidden" ? texts[t.key].trim() : texts[t.key]).length) + "</span></button>";
    }).join("");
    els.textPanels.innerHTML = activeTabs.map(function (t) {
      return textPanelHtml(t, texts[t.key]);
    }).join("");
    els.textBalance.innerHTML = balanceHtml(visible, extracted, hidden);
    els.diffContainer.innerHTML = diffHtml(visible, extracted, report.kind);
  }

  function setActiveTab(key) {
    state.activeTab = key;
    var tabs = els.textTabs.querySelectorAll(".tab");
    for (var i = 0; i < tabs.length; i++) {
      var on = tabs[i].dataset.tab === key;
      tabs[i].setAttribute("aria-selected", on ? "true" : "false");
      tabs[i].tabIndex = on ? 0 : -1;
    }
    var panels = els.textPanels.querySelectorAll(".text-panel");
    for (var j = 0; j < panels.length; j++) {
      panels[j].hidden = panels[j].id !== "panel-" + key;
    }
  }

  function updateExtractedView() {
    if (!state.report) return;
    var pre = els.textPanels.querySelector("#panel-extracted .text-view");
    if (!pre) return;
    var text = str(state.report.extracted_text);
    pre.innerHTML = state.markInvisible ? renderTextWithInvisible(text) : escapeHtml(text);
  }

  /* --------------------------------- Diff ---------------------------------- */

  function tokenize(text) {
    return text.match(/\s+|[^\s]+/g) || [];
  }

  function computeDiff(a, b) {
    if (a.length > 5000 || b.length > 5000) return null;
    var start = 0;
    while (start < a.length && start < b.length && a[start] === b[start]) start++;
    var endA = a.length;
    var endB = b.length;
    while (endA > start && endB > start && a[endA - 1] === b[endB - 1]) {
      endA--;
      endB--;
    }
    var midA = a.slice(start, endA);
    var midB = b.slice(start, endB);
    var n = midA.length;
    var m = midB.length;
    if (n * m > 1500000) return null;
    var width = m + 1;
    var dp = new Uint16Array((n + 1) * width);
    for (var i = n - 1; i >= 0; i--) {
      for (var j = m - 1; j >= 0; j--) {
        dp[i * width + j] = midA[i] === midB[j]
          ? dp[(i + 1) * width + j + 1] + 1
          : Math.max(dp[(i + 1) * width + j], dp[i * width + j + 1]);
      }
    }
    var ops = [];
    var x = 0;
    var y = 0;
    while (x < n && y < m) {
      if (midA[x] === midB[y]) {
        ops.push({ t: "same", v: midA[x] });
        x++;
        y++;
      } else if (dp[(x + 1) * width + y] >= dp[x * width + y + 1]) {
        ops.push({ t: "del", v: midA[x] });
        x++;
      } else {
        ops.push({ t: "ins", v: midB[y] });
        y++;
      }
    }
    while (x < n) ops.push({ t: "del", v: midA[x++] });
    while (y < m) ops.push({ t: "ins", v: midB[y++] });

    var prefix = a.slice(0, start).map(escapeHtml).join("");
    var suffix = a.slice(endA).map(escapeHtml).join("");
    var left = prefix;
    var right = prefix;
    for (var k = 0; k < ops.length; k++) {
      var op = ops[k];
      if (op.t === "same") {
        var h = escapeHtml(op.v);
        left += h;
        right += h;
      } else if (op.t === "del") {
        left += '<span class="diff-del">' + escapeHtml(op.v) + "</span>";
      } else {
        right += '<span class="diff-ins">' + escapeHtml(op.v) + "</span>";
      }
    }
    left += suffix;
    right += suffix;
    return { left: left, right: right };
  }

  function diffHtml(visible, extracted, kind) {
    if (!visible.length && !extracted.length) return "";
    if (visible === extracted) {
      var extra = kind === "text" ? " Los caracteres invisibles están resaltados en la pestaña «Texto invisible»." : "";
      return '<div class="diff"><div class="diff-note">' + icon("check-circle") +
        "<span>El texto visible y el extraído coinciden carácter a carácter." + extra + "</span></div></div>";
    }
    if (!visible.length || !extracted.length) {
      return '<div class="diff"><div class="diff-note">' + icon("info") +
        "<span>Uno de los dos textos está vacío, así que no hay comparación que mostrar. Revisa los recuentos de arriba.</span></div></div>";
    }
    var diff = computeDiff(tokenize(visible), tokenize(extracted));
    if (!diff) {
      return '<div class="diff"><div class="diff-note">' + icon("info") +
        "<span>Los textos son demasiado largos para mostrar el diff palabra a palabra. Revisa los recuentos y las pestañas.</span></div></div>";
    }
    return '<div class="diff"><div class="diff-head">' + icon("layers") +
      "<span>Diferencias entre lo que se ve y lo que se extrae</span>" +
      '<span class="diff-legend">tachado = solo visible · rojo = solo extraído</span></div>' +
      '<div class="diff-grid">' +
      '<div class="diff-col"><div class="diff-col-head del">' + icon("eye") + " Lo que se ve</div><div class=\"diff-body\">" + diff.left + "</div></div>" +
      '<div class="diff-col"><div class="diff-col-head ins">' + icon("clipboard") + " Lo que se extrae</div><div class=\"diff-body\">" + diff.right + "</div></div>" +
      "</div></div>";
  }

  /* ------------------------------ Vista previa ----------------------------- */

  function classifySpan(span) {
    var reason = String(span && span.reason ? span.reason : "").toLowerCase();
    if (/contrast|contraste|color|blanco|white|low/.test(reason)) return "orange";
    if (/tiny|diminut|peque|micro|size|tama/.test(reason)) return "amber";
    if (/behind|tapad|imagen|image|rect|cover|oculto por/.test(reason)) return "violet";
    if (/overprint|superp|overlap|encim/.test(reason)) return "pink";
    if (/off.?page|fuera|outside|margen/.test(reason)) return "sky";
    return "red";
  }

  function spansForPage(pageNumber) {
    var spans = state.report && Array.isArray(state.report.spans) ? state.report.spans : [];
    return spans.filter(function (s) {
      if (!s || Number(s.page) !== pageNumber) return false;
      if (s.hidden !== true) return false;
      if (!Array.isArray(s.bbox) || s.bbox.length !== 4) return false;
      for (var i = 0; i < 4; i++) {
        if (!isFinite(Number(s.bbox[i]))) return false;
      }
      return true;
    });
  }

  function spanDrawable(span, size) {
    if (!size || !(Number(size[0]) > 0 && Number(size[1]) > 0)) return false;
    if (!span || !Array.isArray(span.bbox) || span.bbox.length !== 4) return false;
    var x0 = Number(span.bbox[0]);
    var y0 = Number(span.bbox[1]);
    var x1 = Number(span.bbox[2]);
    var y1 = Number(span.bbox[3]);
    if (!(isFinite(x0) && isFinite(y0) && isFinite(x1) && isFinite(y1))) return false;
    return !(x1 <= 0 || y1 <= 0 || x0 >= Number(size[0]) || y0 >= Number(size[1]));
  }

  function spanBoxHtml(span, size) {
    var x0 = Number(span.bbox[0]);
    var y0 = Number(span.bbox[1]);
    var x1 = Number(span.bbox[2]);
    var y1 = Number(span.bbox[3]);
    var pw = size[0];
    var ph = size[1];
    if (!(pw > 0 && ph > 0)) return "";
    if (x1 <= 0 || y1 <= 0 || x0 >= pw || y0 >= ph) return "";
    var left = clamp((x0 / pw) * 100, 0, 100);
    var top = clamp((y0 / ph) * 100, 0, 100);
    var right = clamp((x1 / pw) * 100, 0, 100);
    var bottom = clamp((y1 / ph) * 100, 0, 100);
    var w = right - left;
    var h = bottom - top;
    if (w <= 0.05 || h <= 0.05) return "";
    var cls = classifySpan(span);
    var label = SPAN_LABELS[cls] || "Zona oculta";
    var text = truncate(String(span.text || "").replace(/\s+/g, " ").trim(), 90);
    var title = label + (text ? ": " + text : "") + (span.reason ? " (" + span.reason + ")" : "");
    return '<div class="span-box box-' + cls + '" style="left:' + left.toFixed(3) + "%;top:" + top.toFixed(3) +
      "%;width:" + w.toFixed(3) + "%;height:" + h.toFixed(3) + '%" title="' + escapeHtml(title) + '"></div>';
  }

  function frameHtml(pageNumber, size, spans, eager) {
    var src = "/api/preview/" + encodeURIComponent(state.previewId) + "?page=" + pageNumber;
    var ratioClass = size ? "ratio" : "";
    var ratioStyle = size ? ' style="aspect-ratio:' + size[0] + " / " + size[1] + ';"' : "";
    var overlay = "";
    if (size && spans.length) {
      var boxes = spans.map(function (s) {
        return spanBoxHtml(s, size);
      }).filter(Boolean).join("");
      if (boxes) overlay = '<div class="page-overlay"' + (state.overlay ? "" : " hidden") + ">" + boxes + "</div>";
    }
    return '<div class="page-frame ' + ratioClass + '"' + ratioStyle + ">" +
      '<img class="page-img" src="' + src + '" alt="Página ' + pageNumber + ' del documento" loading="' + (eager ? "eager" : "lazy") + '" decoding="async">' +
      overlay + "</div>";
  }

  function pageCardHtml(pageNumber) {
    var spans = spansForPage(pageNumber);
    var size = state.pageSizes[pageNumber - 1];
    var drawable = size ? spans.filter(function (s) { return spanDrawable(s, size); }) : [];
    var badge;
    if (drawable.length) {
      badge = '<span class="page-badge">' + drawable.length + (drawable.length === 1 ? " zona resaltada" : " zonas resaltadas") + "</span>";
    } else if (spans.length) {
      badge = '<span class="page-badge">' + spans.length + (spans.length === 1 ? " zona oculta" : " zonas ocultas") + (size ? " fuera de página" : "") + "</span>";
    } else {
      badge = '<span class="page-badge clean">Sin zonas ocultas</span>';
    }
    return '<article class="page-card"><div class="page-card-head"><span class="page-title">Página ' + pageNumber + "</span>" + badge +
      '<button class="icon-btn" type="button" data-zoom="' + pageNumber + '" title="Ampliar página ' + pageNumber + '" aria-label="Ampliar página ' + pageNumber + '">' +
      icon("maximize") + "</button></div>" + frameHtml(pageNumber, size, spans, false) + "</article>";
  }

  function onPreviewImageError(img) {
    var frame = img.closest(".page-frame");
    if (frame && !frame.querySelector(".page-error")) {
      frame.innerHTML = '<div class="page-error">' + icon("image") + "<span>No se pudo cargar la vista previa de esta página.</span></div>";
    }
    state.previewFailures++;
    var cards = els.previewGrid.querySelectorAll(".page-card").length;
    if (cards > 0 && state.previewFailures >= cards) {
      els.previewUnavailable.hidden = false;
    }
  }

  function renderPreviewPages() {
    var total = state.previewPages;
    var start = Math.max(0, Math.min(state.previewStart, Math.max(0, total - 1)));
    state.previewStart = start;
    var end = Math.min(start + PREVIEW_PAGE_SIZE, total);
    state.previewFailures = 0;
    var html = "";
    for (var n = start + 1; n <= end; n++) html += pageCardHtml(n);
    els.previewGrid.innerHTML = html;
    var images = els.previewGrid.querySelectorAll(".page-img");
    for (var i = 0; i < images.length; i++) {
      images[i].addEventListener("error", function (ev) {
        onPreviewImageError(ev.currentTarget);
      });
    }
    if (total > PREVIEW_PAGE_SIZE) {
      els.previewPager.hidden = false;
      els.pagerInfo.textContent = "Páginas " + (start + 1) + "–" + end + " de " + total;
      els.pagerPrev.disabled = start === 0;
      els.pagerNext.disabled = end >= total;
    } else {
      els.previewPager.hidden = true;
    }
    els.previewUnavailable.hidden = true;
  }

  function renderPreview(report) {
    var stats = report.stats || {};
    var previewId = stats.preview_id ? String(stats.preview_id) : "";
    var previewPages = Math.max(0, Math.floor(Number(stats.preview_pages) || 0));
    var pageSizes = normalizePageSizes(stats.page_size);
    var spans = Array.isArray(report.spans) ? report.spans : [];
    var spansWithBox = spans.filter(function (s) {
      if (!s || s.hidden !== true || !Array.isArray(s.bbox) || s.bbox.length !== 4) return false;
      for (var i = 0; i < 4; i++) {
        if (!isFinite(Number(s.bbox[i]))) return false;
      }
      return true;
    });
    var drawableSpans = spansWithBox.filter(function (s) {
      return spanDrawable(s, pageSizes[Number(s.page) - 1]);
    });

    state.previewId = previewId;
    state.previewPages = previewPages;
    state.pageSizes = pageSizes;
    state.previewDpi = Number(stats.preview_dpi) || 96;
    state.previewStart = 0;
    state.previewFailures = 0;

    if (!previewId || previewPages <= 0) {
      els.previewSection.hidden = true;
      els.previewGrid.innerHTML = "";
      els.previewPager.hidden = true;
      els.previewLegend.innerHTML = "";
      els.previewNote.hidden = true;
      return;
    }

    els.previewSection.hidden = false;
    var canOverlay = pageSizes.length >= previewPages && drawableSpans.length > 0;
    var toggleWrap = els.overlayToggle.closest(".toggle");
    if (toggleWrap) toggleWrap.hidden = !canOverlay;
    els.overlayToggle.checked = canOverlay;
    state.overlay = canOverlay;

    var classes = {};
    if (canOverlay) {
      drawableSpans.forEach(function (s) {
        classes[classifySpan(s)] = true;
      });
    }
    els.previewLegend.innerHTML = canOverlay
      ? LEGEND_ORDER.filter(function (c) {
          return classes[c.key];
        }).map(function (c) {
          return '<span class="legend-item"><span class="legend-dot ' + c.key + '"></span>' + c.label + "</span>";
        }).join("")
      : "";
    els.previewLegend.hidden = !canOverlay || !Object.keys(classes).length;

    if (spansWithBox.length > 0 && pageSizes.length < previewPages) {
      els.previewNote.hidden = false;
      els.previewNote.innerHTML = icon("info") + "<span>No se puede resaltar el texto oculto porque faltan datos de tamaño de página. Se muestra solo la página renderizada.</span>";
    } else if (spansWithBox.length === 0) {
      els.previewNote.hidden = false;
      els.previewNote.innerHTML = icon("info") + "<span>Este documento no tiene zonas ocultas con posición que resaltar.</span>";
    } else if (drawableSpans.length === 0) {
      els.previewNote.hidden = false;
      els.previewNote.innerHTML = icon("info") + "<span>Las zonas ocultas de este documento están fuera de la página y no se pueden resaltar en la vista previa.</span>";
    } else {
      els.previewNote.hidden = true;
      els.previewNote.innerHTML = "";
    }

    els.previewUnavailable.hidden = true;
    renderPreviewPages();
  }

  function openLightbox(pageNumber) {
    var spans = spansForPage(pageNumber);
    var size = state.pageSizes[pageNumber - 1];
    els.lightboxCaption.textContent = "Página " + pageNumber + " de " + state.previewPages;
    els.lightboxFrame.innerHTML = frameHtml(pageNumber, size, spans, true);
    var img = els.lightboxFrame.querySelector(".page-img");
    if (img) {
      img.addEventListener("error", function () {
        els.lightboxFrame.innerHTML = '<div class="page-error">' + icon("image") + "<span>No se pudo cargar la vista previa de esta página.</span></div>";
      });
    }
    state.lastFocus = document.activeElement;
    els.lightbox.hidden = false;
    document.body.classList.add("no-scroll");
    try {
      els.lightboxClose.focus();
    } catch (err) {
      /* ignorar */
    }
  }

  function closeLightbox() {
    if (els.lightbox.hidden) return;
    els.lightbox.hidden = true;
    document.body.classList.remove("no-scroll");
    els.lightboxFrame.innerHTML = "";
    var target = state.lastFocus;
    state.lastFocus = null;
    if (target && typeof target.focus === "function") {
      try {
        target.focus();
      } catch (err) {
        /* ignorar */
      }
    }
  }

  /* -------------------------------- Eventos -------------------------------- */

  function resetAll() {
    els.results.hidden = true;
    state.report = null;
    clearFileChip();
    state.lastFile = null;
    els.textInput.value = "";
    updateTextCount();
    hideError();
    setActiveDemo(null);
    closeLightbox();
    try {
      els.dropzone.focus({ preventScroll: true });
    } catch (err) {
      els.dropzone.focus();
    }
    var target = document.getElementById("analizar");
    if (target) {
      try {
        target.scrollIntoView({ behavior: prefersReducedMotion() ? "auto" : "smooth", block: "start" });
      } catch (err) {
        target.scrollIntoView();
      }
    }
  }

  function bindEvents() {
    /* Archivo */
    els.dropzone.addEventListener("click", function () {
      if (!state.busy) els.fileInput.click();
    });
    els.fileInput.addEventListener("change", function () {
      var file = els.fileInput.files && els.fileInput.files[0];
      els.fileInput.value = "";
      if (!file) return;
      setActiveDemo(null);
      analyzeFile(file);
    });
    ["dragenter", "dragover"].forEach(function (evt) {
      els.dropzone.addEventListener(evt, function (e) {
        e.preventDefault();
        e.stopPropagation();
        if (!state.busy) els.dropzone.classList.add("dragover");
      });
    });
    els.dropzone.addEventListener("dragleave", function (e) {
      e.preventDefault();
      if (!els.dropzone.contains(e.relatedTarget)) els.dropzone.classList.remove("dragover");
    });
    els.dropzone.addEventListener("drop", function (e) {
      e.preventDefault();
      e.stopPropagation();
      els.dropzone.classList.remove("dragover");
      if (state.busy) return;
      var files = e.dataTransfer && e.dataTransfer.files;
      if (files && files.length) {
        setActiveDemo(null);
        analyzeFile(files[0]);
      }
    });
    window.addEventListener("dragover", function (e) {
      e.preventDefault();
    });
    window.addEventListener("drop", function (e) {
      e.preventDefault();
    });
    els.fileRemove.addEventListener("click", function () {
      clearFileChip();
      state.lastFile = null;
      hideError();
    });
    els.fileRetry.addEventListener("click", function () {
      if (state.lastFile && !state.busy) {
        setActiveDemo(null);
        analyzeFile(state.lastFile);
      }
    });

    /* Texto */
    els.textInput.addEventListener("input", updateTextCount);
    els.textInput.addEventListener("keydown", function (e) {
      if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
        e.preventDefault();
        if (!state.busy) {
          setActiveDemo(null);
          analyzeText(els.textInput.value);
        }
      }
    });
    els.analyzeTextBtn.addEventListener("click", function () {
      if (state.busy) return;
      setActiveDemo(null);
      analyzeText(els.textInput.value);
    });

    /* Demo */
    els.demoGrid.addEventListener("click", function (e) {
      var btn = e.target.closest(".demo-btn");
      if (!btn || state.busy) return;
      runDemo(Number(btn.dataset.demoIndex));
    });

    /* Error */
    els.errorClose.addEventListener("click", hideError);

    /* Resultados */
    els.newAnalysisBtn.addEventListener("click", resetAll);
    els.findingsBody.addEventListener("click", function (e) {
      var btn = e.target.closest("[data-copy-index]");
      if (!btn) return;
      var idx = Number(btn.dataset.copyIndex);
      var f = state.report && Array.isArray(state.report.findings) ? state.report.findings[idx] : null;
      if (f && typeof f.text === "string") copyText(f.text, "Texto del hallazgo copiado");
    });

    /* Pestañas de texto */
    els.textTabs.addEventListener("click", function (e) {
      var btn = e.target.closest(".tab");
      if (!btn) return;
      setActiveTab(btn.dataset.tab);
    });
    els.textTabs.addEventListener("keydown", function (e) {
      var keys = ["ArrowLeft", "ArrowRight", "Home", "End"];
      if (keys.indexOf(e.key) === -1) return;
      var tabs = Array.prototype.slice.call(els.textTabs.querySelectorAll(".tab"));
      var current = -1;
      for (var i = 0; i < tabs.length; i++) {
        if (tabs[i].dataset.tab === state.activeTab) current = i;
      }
      if (current < 0) return;
      var next = current;
      if (e.key === "ArrowLeft") next = (current - 1 + tabs.length) % tabs.length;
      else if (e.key === "ArrowRight") next = (current + 1) % tabs.length;
      else if (e.key === "Home") next = 0;
      else if (e.key === "End") next = tabs.length - 1;
      e.preventDefault();
      setActiveTab(tabs[next].dataset.tab);
      tabs[next].focus();
    });
    els.textPanels.addEventListener("click", function (e) {
      var btn = e.target.closest("[data-copy-text]");
      if (!btn || !state.report) return;
      var key = btn.dataset.copyText;
      var map = {
        visible: state.report.visible_text,
        extracted: state.report.extracted_text,
        hidden: state.report.hidden_text,
        visual: state.report.visual_only_text
      };
      var labels = {
        visible: "Texto visible copiado",
        extracted: "Texto extraído copiado",
        hidden: "Texto invisible copiado",
        visual: "Texto solo visible copiado"
      };
      copyText(str(map[key]), labels[key] || "Copiado");
    });
    els.textPanels.addEventListener("change", function (e) {
      if (e.target && e.target.id === "mark-invisible") {
        state.markInvisible = !!e.target.checked;
        updateExtractedView();
      }
    });

    /* Vista previa */
    els.overlayToggle.addEventListener("change", function () {
      state.overlay = els.overlayToggle.checked;
      var overlays = els.previewGrid.querySelectorAll(".page-overlay");
      for (var i = 0; i < overlays.length; i++) overlays[i].hidden = !state.overlay;
      var lightOverlays = els.lightboxFrame.querySelectorAll(".page-overlay");
      for (var j = 0; j < lightOverlays.length; j++) lightOverlays[j].hidden = !state.overlay;
    });
    els.pagerPrev.addEventListener("click", function () {
      state.previewStart = Math.max(0, state.previewStart - PREVIEW_PAGE_SIZE);
      renderPreviewPages();
    });
    els.pagerNext.addEventListener("click", function () {
      state.previewStart = Math.min(Math.max(0, state.previewPages - 1), state.previewStart + PREVIEW_PAGE_SIZE);
      renderPreviewPages();
    });
    els.previewGrid.addEventListener("click", function (e) {
      var btn = e.target.closest("[data-zoom]");
      if (!btn) return;
      openLightbox(Number(btn.dataset.zoom));
    });
    els.lightboxClose.addEventListener("click", closeLightbox);
    els.lightbox.addEventListener("click", function (e) {
      if (e.target === els.lightbox) closeLightbox();
    });
    document.addEventListener("keydown", function (e) {
      if (e.key === "Escape" && !els.lightbox.hidden) closeLightbox();
    });
  }

  /* --------------------------------- Init ---------------------------------- */

  function init() {
    bindEvents();
    updateTextCount();
    checkHealth();
    loadDemoIndex();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
