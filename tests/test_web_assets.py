"""Comprobaciones de los activos web de LectorPro (sin servidor ni navegador).

Verifica que la interfaz en `web/` está completa, que referencia las rutas de
la API del contrato y que no depende de ningún recurso externo (CDN, fuentes,
imágenes remotas). También valida `run.ps1` a nivel básico.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WEB = ROOT / "web"
SAMPLES = ROOT / "samples"

INDEX_HTML = WEB / "index.html"
APP_JS = WEB / "app.js"
STYLES_CSS = WEB / "styles.css"
RUN_PS1 = ROOT / "run.ps1"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


# --- Existencia y contenido básico -----------------------------------------


def test_web_files_exist_and_are_not_empty():
    for path in (INDEX_HTML, APP_JS, STYLES_CSS):
        assert path.is_file(), f"Falta {path}"
        assert path.stat().st_size > 1000, f"{path.name} parece vacío"


def test_index_html_is_spanish_and_loads_local_assets():
    html = _read(INDEX_HTML)
    assert '<html lang="es">' in html
    assert 'href="/web/styles.css"' in html
    assert 'src="/web/app.js"' in html
    assert "LectorPro" in html
    assert "Lo que ves" in html and "no es lo que se copia" in html
    # Se carga con defer para no bloquear el render.
    assert re.search(r"<script[^>]+src=\"/web/app\.js\"[^>]*defer", html)


def test_index_mentions_required_ui_and_limitations():
    html = _read(INDEX_HTML).lower()
    for text in (
        "analizar texto",
        "pega aquí el texto copiado",
        "probar con un ejemplo",
        "lo que se ve",
        "lo que se extrae",
        "texto invisible",
        "vista previa",
        "ocr",
        "metadatos",
    ):
        assert text in html, f"Falta en index.html: {text!r}"


def test_index_has_accessibility_hooks():
    html = _read(INDEX_HTML)
    assert 'aria-live="polite"' in html
    assert "role=\"alert\"" in html
    assert "aria-label" in html
    assert "type=\"file\"" in html
    # Acepta los formatos del contrato.
    assert ".pdf" in html and ".docx" in html and ".txt" in html
    # Etiquetas explícitas para el textarea y el selector de archivo.
    assert 'for="text-input"' in html
    assert 'role="tablist"' in html
    # Las pestañas se generan dinámicamente en app.js con role="tab" / aria-selected.
    js = _read(APP_JS)
    assert 'role="tab"' in js
    assert "aria-selected" in js


# --- Referencias a la API ---------------------------------------------------


def test_app_js_references_contract_api_paths():
    js = _read(APP_JS)
    for path in (
        "/api/analyze/file",
        "/api/analyze/text",
        "/api/health",
        "/api/preview/",
        "/samples/index.json",
        "/samples/",
    ):
        assert path in js, f"app.js no referencia {path}"


def test_app_js_uses_contract_fields_and_stats_keys():
    js = _read(APP_JS)
    for field in (
        "visible_text",
        "extracted_text",
        "hidden_text",
        "visual_only_text",
        "summary",
        "findings",
        "spans",
        "preview_id",
        "preview_pages",
        "page_size",
        "preview_dpi",
        "hidden_chars",
        "visible_chars",
        "has_hidden_text",
        "bbox",
        "risk",
        "counts",
    ):
        assert field in js, f"app.js no usa el campo {field!r}"


def test_app_js_handles_file_upload_validation_and_errors():
    js = _read(APP_JS)
    assert "FormData" in js
    assert 'fd.append("file"' in js or "append('file'" in js
    assert "MAX_FILE_BYTES" in js and "25 * 1024 * 1024" in js
    assert "ALLOWED_EXT" in js
    assert "detail" in js  # lectura de {"detail": ...} en errores
    assert "preview_id" in js and "preview_pages" in js


def test_app_js_escapes_html_in_user_content():
    js = _read(APP_JS)
    assert "function escapeHtml" in js
    # Todos los textos que vienen del informe pasan por escapeHtml o textContent.
    assert "escapeHtml(report.filename" in js
    assert "escapeHtml(f.title" in js
    assert "escapeHtml(f.detail" in js
    assert "JSON.stringify(evidence, null, 2)" in js


# --- Sin recursos externos --------------------------------------------------


def test_web_has_no_external_urls_or_cdn():
    for path in (INDEX_HTML, APP_JS, STYLES_CSS):
        text = _read(path)
        # No se permite ninguna URL http(s) ni protocolo-relativa (//host).
        assert not re.search(r"https?://", text, re.IGNORECASE), f"{path.name} contiene una URL externa"
        assert not re.search(r"""(?:src|href)\s*=\s*["']//""", text, re.IGNORECASE), f"{path.name} carga un recurso de red"
        assert not re.search(r"@import\s+url", text, re.IGNORECASE), f"{path.name} importa CSS externo"


def test_no_framework_or_bundler_references():
    for path in (INDEX_HTML, APP_JS):
        text = _read(path).lower()
        for banned in ("react", "vue.js", "angular", "jquery", "bootstrap", "tailwind"):
            assert banned not in text, f"{path.name} menciona {banned}"
    # En el HTML, todo src/href debe ser local (o SVG data: incrustado en el favicon).
    for match in re.finditer(r"""(?:src|href)\s*=\s*["']([^"']+)["']""", _read(INDEX_HTML)):
        target = match.group(1)
        assert target.startswith(("/", "#", "data:")), f"index.html carga un recurso no local: {target}"


def test_app_js_only_loads_local_urls():
    js = _read(APP_JS)
    # Construcciones de URL en JS: todas parten de rutas locales.
    for match in re.finditer(r"""["'](/[^"']*)["']""", js):
        target = match.group(1)
        assert target.startswith(("/api/", "/samples/", "/web/", "/")), f"URL inesperada en app.js: {target}"


def test_css_defines_verdict_risk_states():
    css = _read(STYLES_CSS)
    for risk in ("clean", "low", "medium", "high", "critical"):
        assert f".risk-{risk}" in css, f"styles.css no define el estado de riesgo {risk}"


# --- run.ps1 -----------------------------------------------------------------


def test_run_ps1_starts_uvicorn_on_loopback_port_8770():
    text = _read(RUN_PS1)
    assert "uvicorn" in text
    assert "app.main:app" in text
    assert "127.0.0.1" in text
    assert "8770" in text
    assert "-NoBrowser" in text
    assert "-Port" in text
    assert "Start-Process" in text
    # El puerto por defecto debe ser 8770 y no el 8765 (ocupado por otra app local).
    assert "[int]$Port = 8770" in text
    assert "[int]$Port = 8765" not in text


def test_readme_exists_and_is_spanish():
    readme = ROOT / "README.md"
    assert readme.is_file()
    text = readme.read_text(encoding="utf-8")
    assert "LectorPro" in text
    assert "run.ps1" in text
    assert "127.0.0.1:8770" in text
    assert "samples" in text
    assert "privacidad" in text.lower()
    # Las instrucciones de arranque deben apuntar al puerto por defecto 8770.
    assert "127.0.0.1:8765" not in text


# --- Ejemplos: coherencia entre samples/index.json y archivos ----------------


def test_samples_index_matches_files():
    index_path = SAMPLES / "index.json"
    assert index_path.is_file(), "Falta samples/index.json"
    data = json.loads(index_path.read_text(encoding="utf-8"))
    assert isinstance(data, list) and len(data) >= 5
    files = set()
    for item in data:
        assert set(item) >= {"file", "label", "desc", "kind"}, f"Entrada incompleta: {item}"
        assert item["kind"] in {"pdf", "docx", "text"}
        target = SAMPLES / item["file"]
        assert target.is_file(), f"index.json apunta a {item['file']} pero no existe"
        assert target.stat().st_size > 0
        assert item["label"] and item["desc"]
        files.add(item["file"])
    for required in (
        "examen_normal.pdf",
        "examen_trampa.pdf",
        "apuntes_oculto.docx",
        "pegado_unicode.txt",
    ):
        assert required in files, f"Falta el ejemplo obligatorio {required}"


def test_generic_nested_sample_paths_are_handled_by_app_js():
    """La interfaz construye /samples/{file} codificando cada segmento."""
    js = _read(APP_JS)
    assert '"/samples/" + item.file.split("/").map(encodeURIComponent).join("/")' in js
