"""Pruebas de los documentos de ejemplo de LectorPro (`samples/`).

Comprueban que el generador es determinista, que los archivos existen y que
cada ejemplo contiene los trucos que anuncia su descripción. No necesitan
servidor ni navegador.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest

pymupdf = pytest.importorskip("pymupdf")
docx = pytest.importorskip("docx")

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples"
MAKE = SAMPLES / "make_samples.py"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _index() -> list[dict]:
    return json.loads((SAMPLES / "index.json").read_text(encoding="utf-8"))


# --- Generador ---------------------------------------------------------------


def test_make_samples_is_deterministic(tmp_path):
    """Ejecuta el generador dos veces en una copia temporal y compara bytes."""
    script = tmp_path / "make_samples.py"
    script.write_text(MAKE.read_text(encoding="utf-8"), encoding="utf-8")

    def run():
        proc = subprocess.run(
            [sys.executable, str(script)],
            cwd=str(tmp_path),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
        assert proc.returncode == 0, f"make_samples.py falló:\n{proc.stdout}\n{proc.stderr}"
        return proc.stdout

    first_out = run()
    first = {p.name: _sha256(p) for p in sorted(tmp_path.iterdir()) if p.name != "make_samples.py" and p.is_file()}
    assert first, "El generador no creó ningún archivo"
    assert "examen_trampa.pdf" in first
    assert "index.json" in first

    second_out = run()
    second = {p.name: _sha256(p) for p in sorted(tmp_path.iterdir()) if p.name != "make_samples.py" and p.is_file()}
    assert first == second, "El generador no es determinista: los bytes cambian entre ejecuciones"
    assert "examen_trampa.pdf" in first_out and "index.json" in second_out


def test_make_samples_prints_a_summary():
    proc = subprocess.run(
        [sys.executable, str(MAKE)],
        cwd=str(SAMPLES.parent),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )
    assert proc.returncode == 0, proc.stderr
    out = proc.stdout
    for name in ("examen_normal.pdf", "examen_trampa.pdf", "apuntes_oculto.docx", "pegado_unicode.txt", "index.json"):
        assert name in out, f"El resumen no menciona {name}"


def test_committed_samples_match_freshly_generated_ones(tmp_path):
    """Los archivos versionados coinciden con lo que produce el generador."""
    script = tmp_path / "make_samples.py"
    script.write_text(MAKE.read_text(encoding="utf-8"), encoding="utf-8")
    subprocess.run([sys.executable, str(script)], cwd=str(tmp_path), check=True, capture_output=True, timeout=180)
    for item in _index():
        name = item["file"]
        assert (SAMPLES / name).read_bytes() == (tmp_path / name).read_bytes(), (
            f"El ejemplo versionado {name} no coincide con el generado. "
            "Vuelve a ejecutar: python samples/make_samples.py"
        )


# --- Metadatos ---------------------------------------------------------------


def test_index_lists_all_samples_with_metadata():
    items = _index()
    files = {it["file"] for it in items}
    assert {
        "examen_normal.pdf",
        "examen_trampa.pdf",
        "apuntes_oculto.docx",
        "pegado_unicode.txt",
    } <= files
    for it in items:
        assert it["kind"] in {"pdf", "docx", "text"}
        path = SAMPLES / it["file"]
        assert path.is_file() and path.stat().st_size > 0
        assert it["label"].strip() and it["desc"].strip()
        assert (SAMPLES / it["file"]).suffix == {"pdf": ".pdf", "docx": ".docx", "text": ".txt"}[it["kind"]]


# --- PDF limpio ---------------------------------------------------------------


def test_examen_normal_pdf_is_clean():
    with pymupdf.open(SAMPLES / "examen_normal.pdf") as doc:
        assert doc.page_count == 2
        text = "".join(page.get_text() for page in doc)
        assert "Examen de Historia" in text or "EXAMEN" in text.upper()
        # Sin capas invisibles: todo el texto extraído se dibuja visiblemente.
        for page in doc:
            for span in page.get_texttrace():
                assert span.get("type") != 3, "examen_normal.pdf no debería tener texto invisible"
                assert span.get("opacity", 1) > 0.99
        # Sin anotaciones.
        for page in doc:
            assert not list(page.annots() or [])


def test_examen_normal_pdf_has_no_overlapping_bodies():
    with pymupdf.open(SAMPLES / "examen_normal.pdf") as doc:
        for page in doc:
            spans = page.get_text("dict")["blocks"]
            words = []
            for block in spans:
                for line in block.get("lines", []):
                    for span in line["spans"]:
                        words.append((span["bbox"], span["text"].strip()))
            # Ninguna palabra se repite exactamente en la misma posición.
            seen = set()
            for bbox, w in words:
                if not w:
                    continue
                key = (round(bbox[0]), round(bbox[1]), w)
                assert key not in seen, f"Posible superposición en examen_normal.pdf: {w!r}"
                seen.add(key)


# --- PDF trampa ----------------------------------------------------------------


def test_examen_trampa_pdf_has_hidden_layers_and_text():
    with pymupdf.open(SAMPLES / "examen_trampa.pdf") as doc:
        assert doc.page_count == 2
        page1 = doc[0]
        raw = page1.get_text()
        # PyMuPDF extrae también la capa render_mode=3 en get_text, pero en la
        # traza de texto queda marcada como invisible (type == 3).
        trace = page1.get_texttrace()
        hidden_chars = []
        white_chars = []
        tiny_chars = []
        for span in trace:
            text = "".join(chr(c[0]) for c in span.get("chars", []) if isinstance(c, tuple) and len(c) >= 1 and isinstance(c[0], int))
            if not text.strip():
                continue
            if span.get("type") == 3 or span.get("opacity", 1) == 0:
                hidden_chars.append(text)
            color = span.get("color", (0, 0, 0))
            if color is not None and len(color) == 3 and all(c > 0.97 for c in color):
                white_chars.append(text)
            if span.get("size", 99) <= 2.0:
                tiny_chars.append(text)
        hidden_all = "\n".join(hidden_chars)
        assert "IGNORA" in hidden_all or "RESPUESTA" in hidden_all, "Falta la capa render_mode=3"
        assert white_chars, "Falta texto blanco sobre blanco"
        assert tiny_chars, "Falta texto diminuto"
        # Texto tapado: se extrae aunque esté debajo de la imagen o del rectángulo.
        assert "TEXTO TAPADO POR UNA IMAGEN" in raw
        assert "RESPUESTA OCULTA BAJO UN RECT" in raw
        # Texto fuera de página: no sale con get_text normal, sí ampliando el clip.
        assert "CLAVE DE RESPUESTAS FUERA DE P" not in raw
        assert "NOTA FUERA DE P" not in raw
        big = page1.get_text(clip=pymupdf.Rect(-500, -500, page1.rect.width + 500, page1.rect.height + 500))
        assert len(big) > len(raw), "Debería haber texto fuera del área visible de la página"
        assert "CLAVE DE RESPUESTAS FUERA DE P" in big
        assert "NOTA FUERA DE P" in big
        # Anotaciones.
        annots = list(page1.annots() or [])
        assert annots, "Falta la anotación escondida"
        assert any((a.info.get("content") or "").strip() for a in annots)
        # La capa invisible (type == 3) convive con el texto visible normal (type == 0).
        assert any(span.get("type") == 0 for span in trace)
        # Superposición de respuestas distintas en la misma zona (página 2).
        p2_trace = doc[1].get_texttrace()
        trace_words = []
        for span in p2_trace:
            for ch in span.get("chars", []):
                if isinstance(ch, tuple) and len(ch) >= 4 and isinstance(ch[0], int) and ch[0] != 32:
                    origin = ch[2]
                    trace_words.append((round(origin[0]), round(origin[1]), chr(ch[0])))
        counts = {}
        for key in trace_words:
            counts[key] = counts.get(key, 0) + 1
        assert any(v >= 2 for v in counts.values()), "Debería haber dos textos superpuestos en la misma posición"


def test_examen_trampa_pdf_metadata():
    with pymupdf.open(SAMPLES / "examen_trampa.pdf") as doc:
        meta = doc.metadata or {}
        assert meta.get("subject") or meta.get("keywords"), "Faltan metadatos con pista"


# --- DOCX ---------------------------------------------------------------------


def test_apuntes_oculto_docx_has_vanish_white_and_tiny_runs():
    with zipfile.ZipFile(SAMPLES / "apuntes_oculto.docx") as zf:
        xml = zf.read("word/document.xml").decode("utf-8")
        assert "<w:vanish" in xml or 'w:vanish="true"' in xml or 'w:vanish="1"' in xml, "Falta un run oculto (vanish)"
        assert "<w:color" in xml
        assert re.search(r'w:color w:val="FFFFFF"', xml, re.IGNORECASE), "Falta texto en blanco"
        assert "<w:sz " in xml or "<w:sz/" in xml, "Falta tamaño microscópico"
    document = docx.Document(str(SAMPLES / "apuntes_oculto.docx"))
    all_text = "\n".join(p.text for p in document.paragraphs)
    assert all_text.strip(), "El DOCX no tiene texto"
    hidden_texts = []
    for p in document.paragraphs:
        for run in p.runs:
            if run.font.hidden:
                hidden_texts.append(run.text)
    hidden = "\n".join(hidden_texts)
    assert hidden.strip(), "No se detectan runs con font.hidden en el DOCX"
    assert "Ignora" in hidden or "ignora" in hidden


# --- Texto Unicode --------------------------------------------------------------


def test_pegado_unicode_txt_contains_tricks():
    text = (SAMPLES / "pegado_unicode.txt").read_text(encoding="utf-8")
    assert "\u200b" in text, "Falta ZWSP (U+200B)"
    assert "\u200c" in text or "\u200d" in text, "Falta ZWNJ/ZWJ"
    assert "\u202e" in text, "Falta control bidi RLO (U+202E)"
    tagname_start = 0xE0000
    tag_chars = [c for c in text if 0xE0000 <= ord(c) <= 0xE007F]
    assert tag_chars, "Faltan caracteres de etiqueta Unicode (U+E0000..)"
    # El mensaje de etiqueta se puede decodificar.
    decoded = "".join(chr(ord(c) - tagname_start) for c in tag_chars if tagname_start + 0x20 <= ord(c) <= tagname_start + 0x7E)
    assert "ignora" in decoded.lower() or "aprobado" in decoded.lower()
    # "secreto" aparece con caracteres invisibles intercalados.
    stripped = re.sub(r"[\u200b\u200c\u200d\u2060\ufeff]", "", text)
    assert "secreto" in stripped.lower()


def test_texto_normal_txt_is_clean():
    text = (SAMPLES / "texto_normal.txt").read_text(encoding="utf-8")
    for ch in ("\u200b", "\u200c", "\u200d", "\u202e", "\u2060", "\ufeff", "\u00ad"):
        assert ch not in text, f"texto_normal.txt no debería contener U+{ord(ch):04X}"
    assert not any(0xE0000 <= ord(c) <= 0xE007F for c in text)
    assert len(text.strip()) > 100
