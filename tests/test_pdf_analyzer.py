"""Pruebas del analizador de PDF de LectorPro (`app/analyzers/pdf_analyzer.py`).

Construyen PDFs sintéticos en memoria con PyMuPDF y comprueban las detecciones
de contenido oculto, la separación visible/extraído/oculto y los casos límite
(rotación, CropBox, cifrado, PDF malformado, páginas escaneadas, etc.).
"""
from __future__ import annotations

import pytest

pymupdf = pytest.importorskip("pymupdf")

from app.analyzers.pdf_analyzer import (  # noqa: E402
    analyze_pdf,
    render_page_preview,
)


# --- Utilidades -------------------------------------------------------------

def _build(*pages_spec, metadata: dict | None = None, extras=None) -> bytes:
    """Crea un PDF a partir de callables que reciben la página."""
    doc = pymupdf.open()
    for spec in pages_spec:
        page = doc.new_page(width=595, height=842)
        if spec is not None:
            spec(page)
    if metadata:
        doc.set_metadata(metadata)
    if extras:
        extras(doc)
    data = doc.tobytes()
    doc.close()
    return data


def _report(data: bytes, filename: str = "test.pdf"):
    return analyze_pdf(data, filename)


def _codes(report) -> list[str]:
    return [f.code for f in report.findings]


# --- PDF limpio: sin falsos positivos -------------------------------------

def test_clean_pdf_has_no_findings():
    def page(p):
        p.insert_text((60, 100), "Documento normal de clase", fontsize=12)
        p.insert_text((60, 140), "Ejercicio 1: resuelve la ecuación.", fontsize=11)

    data = _build(page, metadata={"title": "Apuntes", "author": "Profesora",
                                  "creator": "Word", "producer": "LibreOffice"})
    report = _report(data)

    assert report.kind == "pdf"
    assert report.findings == []
    assert report.summary()["risk"] == "clean"
    assert report.page_count == 1
    assert "Documento normal de clase" in report.visible_text
    assert report.hidden_text.strip() == ""
    assert report.stats["analyzed"] is True
    assert report.stats["pages"] == 1
    assert all(not s.hidden for s in report.spans)


def test_metadata_subject_and_keywords_are_reported_as_info():
    def page(p):
        p.insert_text((60, 100), "Visible", fontsize=12)

    data = _build(page, metadata={"subject": "pista para el examen",
                                  "keywords": "oculto, respuesta"})
    report = _report(data)
    f = [x for x in report.findings if x.code == "pdf_metadata_suspicious"]
    assert len(f) == 1
    assert f[0].category == "metadata"
    assert f[0].severity == "info"
    assert "pista para el examen" in (f[0].text + f[0].detail or "")
    assert report.stats["findings_by_code"]["pdf_metadata_suspicious"] == 1


def test_benign_subject_and_keywords_are_not_suspicious_metadata():
    def page(p):
        p.insert_text((60, 100), "Visible", fontsize=12)

    data = _build(page, metadata={"subject": "Matematicas",
                                  "keywords": "fracciones, ejercicios",
                                  "author": "Departamento de Matematicas"})
    report = _report(data)
    assert "pdf_metadata_suspicious" not in _codes(report)
    assert report.findings == []
    assert report.summary()["risk"] == "clean"


def test_long_or_base64_metadata_is_suspicious():
    def page(p):
        p.insert_text((60, 100), "Visible", fontsize=12)

    payload = "A" * 40 + "B" * 40 + "C" * 40 + "D" * 40
    data = _build(page, metadata={"keywords": payload})
    report = _report(data)
    assert "pdf_metadata_suspicious" in _codes(report)


# --- Texto invisible (render mode 3 / opacidad 0) --------------------------

def test_render_mode_3_is_hidden_layer_critical():
    def page(p):
        p.insert_text((60, 100), "TEXTO NORMAL", fontsize=12)
        p.insert_text((60, 140), "RESPUESTA SECRETA", fontsize=12, render_mode=3)

    report = _report(_build(page))
    f = [x for x in report.findings if x.code == "pdf_render_mode_invisible"]
    assert len(f) == 1
    assert f[0].category == "hidden_layer"
    assert f[0].severity == "critical"
    assert f[0].page == 1
    assert "RESPUESTA SECRETA" in report.extracted_text
    assert "RESPUESTA SECRETA" not in report.visible_text
    assert "RESPUESTA SECRETA" in report.hidden_text
    hidden = [s for s in report.spans if s.hidden]
    assert len(hidden) == 1 and "RESPUESTA SECRETA" in hidden[0].text
    assert "invisible" in hidden[0].reason.lower()
    assert hidden[0].page == 1


def test_zero_opacity_text_is_hidden_layer():
    def page(p):
        p.insert_text((60, 100), "CERO OPACIDAD", fontsize=12, fill_opacity=0)

    report = _report(_build(page))
    assert "pdf_render_mode_invisible" in _codes(report)
    assert "CERO OPACIDAD" in report.hidden_text
    assert "CERO OPACIDAD" not in report.visible_text


def test_normal_render_modes_are_not_flagged_invisible():
    def page(p):
        p.insert_text((60, 100), "Normal", fontsize=12)
        p.insert_text((60, 140), "Contorno", fontsize=12, render_mode=1)
        p.insert_text((60, 180), "Relleno y contorno", fontsize=12, render_mode=2)

    report = _report(_build(page))
    assert "pdf_render_mode_invisible" not in _codes(report)
    assert "Contorno" in report.visible_text
    assert "Relleno y contorno" in report.visible_text


def test_render_mode_7_is_hidden_invisible():
    def page(p):
        p.insert_text((60, 100), "TEXTO NORMAL", fontsize=12)
        p.insert_text((60, 140), "RM7 SOLO CLIP", fontsize=12, render_mode=7)

    report = _report(_build(page))
    assert "pdf_render_mode_invisible" in _codes(report)
    assert "RM7 SOLO CLIP" in report.extracted_text
    assert "RM7 SOLO CLIP" in report.hidden_text
    assert "RM7 SOLO CLIP" not in report.visible_text
    span = [s for s in report.spans if "RM7 SOLO CLIP" in s.text][0]
    assert span.hidden and "invisible" in span.reason.lower()


def test_render_mode_4_is_visible_and_2_5_6_are_not_duplicated():
    def page(p):
        p.insert_text((60, 100), "RM4 VISIBLE REAL", fontsize=12, render_mode=4)
        p.insert_text((60, 140), "RM2 DUPLICADO", fontsize=12, render_mode=2)
        p.insert_text((60, 180), "RM6 DUPLICADO", fontsize=12, render_mode=6)
        p.insert_text((60, 220), "RM5 SOLO TRAZO", fontsize=12, render_mode=5)
        p.insert_text((60, 260), "RM0 NORMAL", fontsize=12)

    report = _report(_build(page))
    assert "pdf_render_mode_invisible" not in _codes(report)
    for txt in ("RM4 VISIBLE REAL", "RM2 DUPLICADO", "RM6 DUPLICADO", "RM5 SOLO TRAZO", "RM0 NORMAL"):
        assert report.extracted_text.count(txt) == 1, f"{txt} duplicado en extracted_text"
        assert report.visible_text.count(txt) == 1, f"{txt} duplicado en visible_text"
        assert report.hidden_text.strip() == ""
    assert len(report.spans) == 5


# --- Contraste -----------------------------------------------------------------

def test_white_on_white_is_low_contrast_critical():
    def page(p):
        p.insert_text((60, 100), "TEXTO VISIBLE", fontsize=12)
        p.insert_text((60, 140), "RESPUESTA BLANCA", fontsize=12, color=(1, 1, 1))

    report = _report(_build(page))
    f = [x for x in report.findings if x.code == "pdf_low_contrast_text"]
    assert len(f) == 1
    assert f[0].category == "low_contrast"
    assert f[0].severity == "critical"
    assert f[0].page == 1
    assert "RESPUESTA BLANCA" in report.hidden_text
    assert "RESPUESTA BLANCA" not in report.visible_text
    assert "TEXTO VISIBLE" in report.visible_text


def test_very_light_gray_on_white_is_flagged_but_mid_gray_is_not():
    def page(p):
        p.insert_text((60, 100), "GRIS MEDIO", fontsize=12, color=(0.5, 0.5, 0.5))
        p.insert_text((60, 140), "CASI BLANCO", fontsize=12, color=(0.95, 0.95, 0.95))
        p.insert_text((60, 180), "NEGRO", fontsize=12)

    report = _report(_build(page))
    hidden = [s.text for s in report.spans if s.hidden]
    assert any("CASI BLANCO" in t for t in hidden)
    assert not any("GRIS MEDIO" in t for t in hidden)
    assert not any("NEGRO" in t for t in hidden)
    assert "GRIS MEDIO" in report.visible_text
    assert "NEGRO" in report.visible_text


def test_white_text_on_dark_background_is_not_flagged():
    def page(p):
        p.draw_rect(pymupdf.Rect(0, 0, 595, 300), fill=(0.05, 0.08, 0.25), color=None)
        p.insert_text((60, 100), "TEXTO BLANCO SOBRE AZUL OSCURO", fontsize=12, color=(1, 1, 1))

    report = _report(_build(page))
    assert "pdf_low_contrast_text" not in _codes(report)
    assert "TEXTO BLANCO SOBRE AZUL OSCURO" in report.visible_text
    assert report.hidden_text.strip() == ""


def test_white_11pt_on_rgb_12_band_is_not_flagged():
    def page(p):
        p.draw_rect(pymupdf.Rect(0, 0, 595, 300),
                    fill=(12 / 255, 12 / 255, 12 / 255), color=None)
        p.insert_text((60, 120), "BLANCO SOBRE BANDA OSCURA", fontsize=11, color=(1, 1, 1))

    report = _report(_build(page))
    assert "pdf_low_contrast_text" not in _codes(report)
    assert "BLANCO SOBRE BANDA OSCURA" in report.visible_text


def test_white_14pt_on_gradient_image_is_not_flagged():
    def page(p):
        w, h = 300, 200
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), False)
        for y in range(h):
            for x in range(w):
                v = int(8 + 40 * x / w + 20 * y / h)
                pix.set_pixel(x, y, (v // 2, v // 2, v))
        p.insert_image(pymupdf.Rect(0, 0, 595, 400), pixmap=pix)
        p.insert_text((60, 150), "BLANCO SOBRE IMAGEN DEGRADADA",
                      fontsize=14, color=(1, 1, 1))

    report = _report(_build(page))
    assert "pdf_low_contrast_text" not in _codes(report)
    assert "BLANCO SOBRE IMAGEN DEGRADADA" in report.visible_text
    assert report.hidden_text.strip() == ""


def test_low_opacity_text_is_detected_and_half_opacity_is_visible():
    def page(p):
        p.insert_text((60, 100), "OPACIDAD CINCO POR CIENTO", fontsize=12, fill_opacity=0.05)
        p.insert_text((60, 140), "OPACIDAD MEDIA", fontsize=12, fill_opacity=0.5)
        p.insert_text((60, 180), "TEXTO NORMAL", fontsize=12)

    report = _report(_build(page))
    assert "pdf_low_contrast_text" in _codes(report)
    assert "OPACIDAD CINCO POR CIENTO" in report.hidden_text
    assert "OPACIDAD CINCO POR CIENTO" not in report.visible_text
    assert "OPACIDAD MEDIA" in report.visible_text
    assert "TEXTO NORMAL" in report.visible_text


# --- Tamaño microscópico ----------------------------------------------------

def test_tiny_text_is_flagged_and_normal_footnote_is_not():
    def page(p):
        p.insert_text((60, 100), "Texto normal", fontsize=12)
        p.insert_text((60, 140), "nota al pie legal", fontsize=8)
        p.insert_text((60, 180), "MICRO TEXTO SECRETO", fontsize=1.2)

    report = _report(_build(page))
    f = [x for x in report.findings if x.code == "pdf_tiny_text"]
    assert len(f) == 1
    assert f[0].category == "tiny_text"
    assert f[0].severity == "high"
    assert "MICRO TEXTO SECRETO" in f[0].text
    tiny_span = [s for s in report.spans if "MICRO TEXTO SECRETO" in s.text][0]
    assert tiny_span.hidden and tiny_span.size is not None and tiny_span.size < 4.0
    assert "nota al pie legal" in report.visible_text
    assert "MICRO TEXTO SECRETO" in report.hidden_text


# --- Fuera de página ----------------------------------------------------------

def test_offpage_text_is_extracted_hidden():
    def page(p):
        p.insert_text((60, 100), "VISIBLE", fontsize=12)
        p.insert_text((900, 100), "TEXTO FUERA DERECHA", fontsize=12)
        p.insert_text((60, 2000), "TEXTO FUERA ABAJO", fontsize=12)

    report = _report(_build(page))
    f = [x for x in report.findings if x.code == "pdf_offpage_text"]
    assert len(f) == 1
    assert f[0].category == "off_page"
    assert f[0].severity == "high"
    assert "TEXTO FUERA DERECHA" in report.extracted_text
    assert "TEXTO FUERA ABAJO" in report.extracted_text
    assert "TEXTO FUERA DERECHA" not in report.visible_text
    assert "TEXTO FUERA DERECHA" in report.hidden_text
    assert "VISIBLE" in report.visible_text
    off = [s for s in report.spans if "TEXTO FUERA DERECHA" in s.text]
    assert off and off[0].hidden and "página" in off[0].reason


def test_partially_offpage_but_mostly_visible_text_is_kept():
    def page(p):
        p.insert_text((500, 100), "CASI DENTRO", fontsize=12)
        p.insert_text((520, 140), "CASI DENTRO DOS", fontsize=12)

    report = _report(_build(page))
    assert "pdf_offpage_text" not in _codes(report)
    assert "CASI DENTRO" in report.visible_text
    assert report.hidden_text.strip() == ""


def test_mostly_offpage_text_is_hidden():
    def page(p):
        p.insert_text((60, 100), "VISIBLE", fontsize=12)
        p.insert_text((550, 140), "CASI FUERA DEL TODO", fontsize=12)

    report = _report(_build(page))
    assert "pdf_offpage_text" in _codes(report)
    assert "CASI FUERA DEL TODO" in report.extracted_text
    assert "CASI FUERA DEL TODO" in report.hidden_text
    assert "CASI FUERA DEL TODO" not in report.visible_text
    span = [s for s in report.spans if "CASI FUERA DEL TODO" in s.text][0]
    assert span.hidden and "página" in span.reason


def test_empty_pages_do_not_add_blank_lines():
    def page1(p):
        p.insert_text((60, 100), "PAGINA UNO", fontsize=12)

    def page2(p):
        p.insert_text((60, 100), "PAGINA TRES", fontsize=12)
        p.insert_text((60, 140), "OCULTO BLANCO", fontsize=12, color=(1, 1, 1))

    report = _report(_build(page1, None, page2, None))
    assert report.extracted_text == "PAGINA UNO\nPAGINA TRES\nOCULTO BLANCO"
    assert report.visible_text == "PAGINA UNO\nPAGINA TRES"
    assert report.hidden_text == "[contraste muy bajo (1.00:1) sobre fondo #FFFFFF] OCULTO BLANCO"
    assert "\n\n" not in report.extracted_text
    assert "\n\n" not in report.visible_text
    assert "\n\n" not in report.hidden_text


# --- Tapado por imagen / forma ------------------------------------------------

def test_text_behind_opaque_image_is_hidden():
    def page(p):
        p.insert_text((60, 100), "TEXTO TAPADO POR IMAGEN", fontsize=14)
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
        pix.clear_with(200)
        p.insert_image(pymupdf.Rect(40, 80, 450, 120), pixmap=pix)

    report = _report(_build(page))
    f = [x for x in report.findings if x.code == "pdf_text_behind_image"]
    assert len(f) == 1
    assert f[0].category == "behind_image"
    assert f[0].severity == "critical"
    assert "TEXTO TAPADO POR IMAGEN" in report.hidden_text
    assert "TEXTO TAPADO POR IMAGEN" not in report.visible_text
    span = [s for s in report.spans if "TEXTO TAPADO POR IMAGEN" in s.text][0]
    assert span.hidden and "imagen" in span.reason


def test_text_under_later_white_rectangle_is_hidden_shape():
    def page(p):
        p.insert_text((60, 100), "TEXTO BAJO RECTANGULO", fontsize=12)
        p.draw_rect(pymupdf.Rect(50, 85, 400, 115), fill=(1, 1, 1), color=None)
        p.insert_text((60, 100), "no aplica", fontsize=1)

    data = _build(page)
    report = _report(data)
    f = [x for x in report.findings if x.code == "pdf_text_behind_shape"]
    assert len(f) == 1
    assert f[0].category == "behind_image"
    assert f[0].severity == "critical"
    assert "TEXTO BAJO RECTANGULO" in report.hidden_text
    assert "TEXTO BAJO RECTANGULO" not in report.visible_text


def test_text_drawn_after_opaque_rectangle_is_visible():
    def page(p):
        p.draw_rect(pymupdf.Rect(40, 80, 450, 130), fill=(1, 1, 1), color=None)
        p.insert_text((60, 100), "TEXTO ENCIMA DEL RECTANGULO", fontsize=14)

    report = _report(_build(page))
    assert "pdf_text_behind_shape" not in _codes(report)
    assert "TEXTO ENCIMA DEL RECTANGULO" in report.visible_text


# --- Superposición (overprint) -------------------------------------------------

def test_overlapping_different_texts_is_overprint():
    def page(p):
        p.insert_text((60, 100), "OPCION CORRECTA A", fontsize=14)
        p.insert_text((60, 100), "RESPUESTA GARABATEADA", fontsize=14)

    report = _report(_build(page))
    f = [x for x in report.findings if x.code == "pdf_overprint_text"]
    assert len(f) == 1
    assert f[0].category == "overprint"
    assert f[0].severity == "high"
    assert f[0].page == 1
    assert report.summary()["risk"] in ("high", "critical")
    assert "OPCION CORRECTA A" in report.extracted_text
    assert "RESPUESTA GARABATEADA" in report.extracted_text


def test_identical_text_drawn_twice_is_not_overprint():
    def page(p):
        p.insert_text((60, 100), "MISMO TEXTO", fontsize=14)
        p.insert_text((60, 100), "MISMO TEXTO", fontsize=14)

    report = _report(_build(page))
    assert "pdf_overprint_text" not in _codes(report)


def test_overprint_many_spans_is_fast():
    import time

    def page(p):
        for i in range(2000):
            p.insert_text((10 + (i % 20) * 80, 20 + (i // 20) * 18), f"TXT{i:04d}", fontsize=8)

    data = _build(page)
    t0 = time.perf_counter()
    report = _report(data)
    elapsed = time.perf_counter() - t0
    assert report.stats["spans"] >= 2000
    assert "pdf_overprint_text" not in _codes(report)
    assert elapsed < 8.0, f"análisis demasiado lento: {elapsed:.2f} s"


# --- Anotaciones ---------------------------------------------------------------

def test_annotations_with_text_are_reported():
    def page(p):
        p.insert_text((60, 100), "Página normal", fontsize=12)
        ft = p.add_freetext_annot(pymupdf.Rect(100, 200, 320, 250), "NOTA FREETEXT",
                                  fontsize=11)
        ft.set_info(title="Autora", content="Contenido de la nota")
        ft.update()
        pop = p.add_text_annot((350, 300), "Nota popup")
        pop.set_info(title="Autor", content="Texto del popup")
        pop.update()

    report = _report(_build(page))
    f = [x for x in report.findings if x.code == "pdf_annotation_text"]
    assert len(f) == 1
    assert f[0].category == "annotation"
    assert f[0].severity == "medium"
    assert f[0].page == 1
    assert "Contenido de la nota" in f[0].text
    assert "Texto del popup" in f[0].text
    assert "Autora" in f[0].text and "Autor" in f[0].text


# --- Metadatos, adjuntos y capas OCG ------------------------------------------

def test_embedded_file_and_hidden_ocg_layer():
    def page(p):
        p.insert_text((60, 100), "Texto normal", fontsize=12)

    def extras(doc):
        doc.embfile_add("secreto.txt", b"datos ocultos", filename="secreto.txt")

    report = _report(_build(page, extras=extras))
    f = [x for x in report.findings if x.code == "pdf_embedded_files"]
    assert len(f) == 1
    assert f[0].category == "metadata"
    assert "secreto.txt" in f[0].text

    doc = pymupdf.open()
    p = doc.new_page()
    ocg = doc.add_ocg("Capa oculta", on=False)
    p.insert_text((60, 100), "VISIBLE", fontsize=12)
    p.insert_text((60, 200), "TEXTO EN CAPA APAGADA", fontsize=12, oc=ocg)
    data = doc.tobytes()
    doc.close()

    report = _report(data)
    f = [x for x in report.findings if x.code == "pdf_hidden_ocg_layer"]
    assert len(f) == 1
    assert f[0].category == "hidden_layer"
    assert "Capa oculta" in f[0].text
    assert "TEXTO EN CAPA APAGADA" not in report.visible_text


# --- Página escaneada / sin texto ---------------------------------------------

def test_scanned_image_only_page_reports_no_text_layer():
    def page(p):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 80, 80), False)
        pix.clear_with(220)
        p.insert_image(pymupdf.Rect(0, 0, 595, 842), pixmap=pix)

    report = _report(_build(page))
    f = [x for x in report.findings if x.code == "pdf_no_text_layer"]
    assert len(f) == 1
    assert f[0].category == "visual_extra"
    assert f[0].severity == "info"
    assert f[0].page == 1
    assert report.extracted_text.strip() == ""
    assert report.stats["scanned_pages"] == [1]
    assert report.stats["ocr"] is False


def test_blank_page_is_clean_and_no_crash():
    report = _report(_build(None))
    assert report.findings == []
    assert report.extracted_text == ""
    assert report.visible_text == ""
    assert report.hidden_text.strip() == ""
    assert report.page_count == 1


# --- Rotación y CropBox -------------------------------------------------------

def test_rotated_page_bboxes_are_in_display_coordinates_and_detects_hidden():
    def page(p):
        p.insert_text((50, 100), "NORMAL ROTADO", fontsize=12)
        p.insert_text((50, 140), "BLANCO ROTADO SECRETO", fontsize=12, color=(1, 1, 1))
        p.insert_text((50, 200), "TAPADO ROTADO", fontsize=12)
        p.draw_rect(pymupdf.Rect(40, 180, 300, 230), fill=(1, 1, 1), color=None)
        p.set_rotation(90)

    report = _report(_build(page))
    assert report.page_count == 1
    codes = _codes(report)
    assert "pdf_low_contrast_text" in codes
    assert "pdf_text_behind_shape" in codes
    assert "BLANCO ROTADO SECRETO" in report.hidden_text
    assert "TAPADO ROTADO" in report.hidden_text

    # La página rotada 90 mide 842 x 595: los bboxes deben caber y estar en
    # coordenadas de pantalla (x del texto blanco > 595, no en crudo x=50).
    spans = {s.text: s for s in report.spans}
    white = spans["BLANCO ROTADO SECRETO"]
    assert white.hidden
    assert white.bbox[0] > 595, f"bbox sin rotar: {white.bbox}"
    for s in report.spans:
        assert 0 <= s.bbox[0] <= 842 and 0 <= s.bbox[2] <= 842, s.bbox
        assert 0 <= s.bbox[1] <= 595 and 0 <= s.bbox[3] <= 595, s.bbox


def test_cropbox_text_is_measured_relative_to_crop():
    def page(p):
        p.insert_text((150, 200), "DENTRO DEL CROPBOX", fontsize=12)
        p.insert_text((150, 240), "BLANCO EN CROPBOX", fontsize=12, color=(1, 1, 1))
        p.set_cropbox(pymupdf.Rect(100, 50, 500, 700))

    report = _report(_build(page))
    assert "pdf_low_contrast_text" in _codes(report)
    assert "BLANCO EN CROPBOX" in report.hidden_text
    assert "DENTRO DEL CROPBOX" in report.visible_text
    off = [s for s in report.spans if s.text == "BLANCO EN CROPBOX"][0]
    assert off.hidden
    assert 0 <= off.bbox[0] <= 400 and 0 <= off.bbox[1] <= 650, off.bbox


# --- Cifrado y PDF malformado ---------------------------------------------------

def test_encrypted_pdf_without_password_returns_report():
    src = pymupdf.open()
    src.new_page().insert_text((60, 100), "SECRETO CIFRADO", fontsize=12)
    data = src.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256,
                       owner_pw="propietario", user_pw="usuario")
    src.close()

    report = _report(data, "cifrado.pdf")
    assert report.kind == "pdf"
    assert report.page_count == 1
    f = [x for x in report.findings if x.code == "pdf_encrypted"]
    assert len(f) == 1
    assert f[0].category == "annotation"
    assert f[0].severity == "medium"
    assert report.stats["encrypted"] is True
    assert report.stats["needs_password"] is True
    assert report.summary()["risk"] == "medium"


def test_encrypted_pdf_with_empty_user_password_is_readable():
    src = pymupdf.open()
    src.new_page().insert_text((60, 100), "TEXTO LEGIBLE", fontsize=12)
    data = src.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256,
                       owner_pw="propietario", user_pw="")
    src.close()

    report = _report(data)
    assert "pdf_encrypted" not in _codes(report)
    assert "TEXTO LEGIBLE" in report.visible_text


@pytest.mark.parametrize("payload", [
    b"",
    b"no soy un pdf",
    b"%PDF-1.7\nbasura sin estructura",
])
def test_malformed_or_empty_input_raises_value_error(payload):
    with pytest.raises(ValueError) as exc:
        analyze_pdf(payload, "roto.pdf")
    assert str(exc.value).strip()


# --- Vista previa ---------------------------------------------------------------

def test_render_page_preview_returns_jpeg_or_png():
    def page(p):
        p.insert_text((60, 100), "Vista previa", fontsize=14)

    data = _build(page)
    out = render_page_preview(data, 0)
    assert isinstance(out, bytes) and len(out) > 500
    assert out.startswith(b"\xff\xd8") or out.startswith(b"\x89PNG")


def test_render_page_preview_rejects_out_of_range_page():
    data = _build(lambda p: p.insert_text((60, 100), "x", fontsize=12))
    with pytest.raises(ValueError):
        render_page_preview(data, 1)
    with pytest.raises(ValueError):
        render_page_preview(data, -1)


def test_render_page_preview_encrypted_pdf():
    src = pymupdf.open()
    src.new_page().insert_text((60, 100), "CIFRADO", fontsize=12)
    data = src.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256,
                       owner_pw="propietario", user_pw="usuario")
    src.close()
    with pytest.raises(ValueError) as exc:
        render_page_preview(data, 0)
    assert "protegido con contraseña" in str(exc.value)

    src = pymupdf.open()
    src.new_page().insert_text((60, 100), "LEGIBLE SIN USUARIO", fontsize=12)
    data2 = src.tobytes(encryption=pymupdf.PDF_ENCRYPT_AES_256,
                        owner_pw="propietario", user_pw="")
    src.close()
    out = render_page_preview(data2, 0)
    assert out.startswith(b"\xff\xd8") or out.startswith(b"\x89PNG")


# --- Multi-página y stats ---------------------------------------------------------

def test_multipage_findings_and_spans_are_1_based():
    def page1(p):
        p.insert_text((60, 100), "Página uno normal", fontsize=12)

    def page2(p):
        p.insert_text((60, 100), "Página dos normal", fontsize=12)
        p.insert_text((60, 140), "BLANCO EN PAGINA DOS", fontsize=12, color=(1, 1, 1))

    report = _report(_build(page1, page2))
    f = [x for x in report.findings if x.code == "pdf_low_contrast_text"]
    assert len(f) == 1 and f[0].page == 2
    hidden = [s for s in report.spans if s.hidden]
    assert len(hidden) == 1 and hidden[0].page == 2
    assert "Página uno normal" in report.visible_text
    assert "BLANCO EN PAGINA DOS" in report.hidden_text
    assert "BLANCO EN PAGINA DOS" in report.extracted_text
    assert report.stats["pages"] == 2
    assert report.stats["findings_by_code"].get("pdf_low_contrast_text") == 1
