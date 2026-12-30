"""Analizador de documentos DOCX (Word).

Un DOCX es un ZIP con XML. Hay contenido que el ojo no ve pero que sí está en
el archivo y que muchas herramientas (copiar/descomprimir, correctores, IA que
lee el .docx) pueden incluir: runs con `w:vanish` (texto oculto), color blanco
o casi blanco, tamaño microscópico, texto `w:webHidden`, cambios eliminados
(`w:delText`), comentarios, y trucos Unicode (zero-width, bidi, tags).
"""
from __future__ import annotations

import io
import zipfile
from collections import Counter
from typing import Iterator

from lxml import etree

from app.models import Finding, Report, TextSpan
from app.analyzers.text_analyzer import (
    analyze_text,
    annotate,
    is_bidi,
    is_invisible,
)

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
NS = {"w": W}
MAX_PART_BYTES = 50 * 1024 * 1024
MAX_TEXT_CHARS = 2_000_000

TINY_HALF_POINTS = 8  # w:sz=8 => 4 pt


def _q(tag: str) -> str:
    return f"{{{W}}}{tag}"


def _attr(el: etree._Element | None, name: str) -> str | None:
    if el is None:
        return None
    return el.get(_q(name))


def _bool_val(el: etree._Element | None) -> bool | None:
    """Propiedad booleana OOXML: presente sin val => True; val=0/false/off => False."""
    if el is None:
        return None
    val = _attr(el, "val")
    if val is None:
        return True
    return val.strip().lower() not in ("0", "false", "off", "none")


def _read_part(zf: zipfile.ZipFile, name: str) -> bytes | None:
    try:
        info = zf.getinfo(name)
    except KeyError:
        return None
    if info.file_size > MAX_PART_BYTES:
        raise ValueError(f"La parte {name} del DOCX es demasiado grande ({info.file_size} bytes).")
    return zf.read(info)


def _parse_xml(data: bytes, name: str) -> etree._Element:
    try:
        return etree.fromstring(data)
    except etree.XMLSyntaxError as exc:
        raise ValueError(f"El DOCX contiene XML inválido en {name}: {exc}") from exc


# --- Propiedades de formato efectivas ----------------------------------------

def _rpr_props(rpr: etree._Element | None) -> dict:
    """Extrae propiedades relevantes de un elemento w:rPr."""
    props: dict = {}
    if rpr is None:
        return props
    vanish = _bool_val(rpr.find(_q("vanish")))
    if vanish is not None:
        props["vanish"] = vanish
    spec = _bool_val(rpr.find(_q("specVanish")))
    if spec is not None:
        props["specVanish"] = spec
    web = _bool_val(rpr.find(_q("webHidden")))
    if web is not None:
        props["webHidden"] = web
    color = rpr.find(_q("color"))
    if color is not None:
        props["color"] = (_attr(color, "val") or "").strip() or None
    sz = rpr.find(_q("sz"))
    if sz is not None:
        try:
            props["sz"] = int(_attr(sz, "val") or "0")
        except ValueError:
            pass
    highlight = rpr.find(_q("highlight"))
    if highlight is not None:
        props["highlight"] = (_attr(highlight, "val") or "").strip() or None
    shd = rpr.find(_q("shd"))
    if shd is not None:
        props["shd_fill"] = (_attr(shd, "fill") or "").strip() or None
    underline = rpr.find(_q("u"))
    if underline is not None:
        props["underline"] = (_attr(underline, "val") or "").strip() or None
    return props


def _find_doc_default_rpr(root: etree._Element | None) -> etree._Element | None:
    """Localiza `w:docDefaults/w:rPrDefault/w:rPr` tanto si `root` es `w:styles`
    como si ya es el propio `w:docDefaults`."""
    if root is None:
        return None
    direct = root.find(f"{_q('docDefaults')}/{_q('rPrDefault')}/{_q('rPr')}")
    if direct is not None:
        return direct
    return root.find(f"{_q('rPrDefault')}/{_q('rPr')}")


class StyleSheet:
    """Estilos de styles.xml con resolución de herencia (basedOn)."""

    def __init__(self, styles_root: etree._Element | None, doc_defaults: etree._Element | None) -> None:
        self.styles: dict[str, dict] = {}
        self.default_para: str | None = None
        self.default_char: str | None = None
        if styles_root is not None:
            for st in styles_root.findall(_q("style")):
                sid = _attr(st, "styleId")
                if not sid:
                    continue
                kind = _attr(st, "type") or "paragraph"
                self.styles[sid] = {
                    "id": sid,
                    "type": kind,
                    "basedOn": _attr(st.find(_q("basedOn")), "val"),
                    "rPr": _rpr_props(st.find(_q("rPr"))),
                }
                if _attr(st, "default") in ("1", "true", "on"):
                    if kind == "paragraph":
                        self.default_para = sid
                    elif kind == "character":
                        self.default_char = sid
        self.doc_default_rpr = _rpr_props(
            _find_doc_default_rpr(doc_defaults)
        )

    def _chain(self, sid: str | None) -> Iterator[dict]:
        seen: set[str] = set()
        while sid and sid in self.styles and sid not in seen:
            seen.add(sid)
            st = self.styles[sid]
            yield st
            sid = st.get("basedOn")

    def effective(self, p_style_id: str | None, r_style_id: str | None, direct: dict) -> dict:
        props: dict = {"vanish": False, "specVanish": False, "webHidden": False,
                       "color": None, "sz": None, "highlight": None, "shd_fill": None}
        layers: list[dict] = [self.doc_default_rpr]
        layers.extend(reversed([st["rPr"] for st in self._chain(p_style_id or self.default_para)]))
        layers.extend(reversed([st["rPr"] for st in self._chain(r_style_id or self.default_char)]))
        layers.append(direct)
        for layer in layers:
            props.update(layer)
        return props


def _hex_luminance(hex_color: str | None) -> float | None:
    if not hex_color:
        return None
    h = hex_color.strip().lstrip("#")
    if h.lower() in ("auto", "none") or len(h) not in (3, 6):
        return None
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    except ValueError:
        return None
    return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255.0


def _is_whiteish(hex_color: str | None) -> bool:
    lum = _hex_luminance(hex_color)
    return lum is not None and lum >= 0.94


# --- Extracción de runs -------------------------------------------------------

def _run_text(run: etree._Element) -> str:
    parts: list[str] = []
    for child in run:
        tag = child.tag
        if tag == _q("t"):
            parts.append(child.text or "")
        elif tag == _q("tab"):
            parts.append("\t")
        elif tag in (_q("br"), _q("cr")):
            parts.append("\n")
        elif tag == _q("noBreakHyphen"):
            parts.append("-")
        elif tag == _q("softHyphen"):
            parts.append("\u00ad")
        elif tag == _q("sym"):
            parts.append(chr(int(_attr(child, "char") or "0x20", 16)))
    return "".join(parts)


def _run_has_ancestor(el: etree._Element, tag: str) -> bool:
    cur = el.getparent()
    while cur is not None:
        if cur.tag == tag:
            return True
        cur = cur.getparent()
    return False


def _extract_runs(body: etree._Element, styles: StyleSheet) -> list[dict]:
    """Recorre el cuerpo en orden de documento y resuelve formato por run."""
    runs: list[dict] = []
    for p in body.iter(_q("p")):
        if _run_has_ancestor(p, _q("txbxContent")) or _run_has_ancestor(p, _q("footnote")) or _run_has_ancestor(p, _q("endnote")):
            continue
        para_style = _attr(p.find(f"{_q('pPr')}/{_q('pStyle')}"), "val")
        para_props = _merged_para_props(p, styles, para_style)
        for r in p.iter(_q("r")):
            if _run_has_ancestor(r, _q("txbxContent")):
                continue
            rpr = r.find(_q("rPr"))
            r_style = _attr(rpr.find(_q("rStyle")) if rpr is not None else None, "val")
            direct = _rpr_props(rpr)
            props = styles.effective(para_style, r_style, direct)
            text = _run_text(r)
            if text == "":
                continue
            runs.append({
                "text": text,
                "props": props,
                "para_style": para_style,
                "para_style_props": para_props,
            })
    return runs


def _merged_para_props(p: etree._Element, styles: StyleSheet, para_style: str | None) -> dict:
    """Propiedades de párrafo heredadas de estilos (para párrafos con run sin rPr)."""
    props: dict = {"vanish": False, "specVanish": False, "webHidden": False}
    layers: list[dict] = [styles.doc_default_rpr]
    layers.extend(reversed([st["rPr"] for st in styles._chain(para_style or styles.default_para)]))
    for layer in layers:
        props.update(layer)
    return props


def _is_hidden(props: dict) -> bool:
    return bool(props.get("vanish") or props.get("specVanish") or props.get("webHidden"))


def _hidden_reason(props: dict) -> str:
    reasons = []
    if props.get("vanish"):
        reasons.append("oculto (w:vanish)")
    if props.get("specVanish"):
        reasons.append("oculto (w:specVanish)")
    if props.get("webHidden"):
        reasons.append("webHidden (oculto en web)")
    return ", ".join(reasons)


def _collect_paragraph_text(runs: list[dict]) -> tuple[str, str, str]:
    """Devuelve (extracted, visible, hidden_detail) de una lista de runs."""
    extracted_parts: list[str] = []
    visible_parts: list[str] = []
    hidden_parts: list[str] = []
    for r in runs:
        text = r["text"]
        extracted_parts.append(text)
        props = r["props"]
        if _is_hidden(props):
            hidden_parts.append(f"[{_hidden_reason(props)}] {text}")
            continue
        if _is_whiteish(props.get("color")):
            hidden_parts.append(f"[color {props.get('color')}] {text}")
            continue
        if props.get("sz") is not None and 0 < props["sz"] < TINY_HALF_POINTS:
            hidden_parts.append(f"[tamaño {props['sz'] / 2:g}pt] {text}")
            continue
        visible_parts.append(text)
    return "".join(extracted_parts), "".join(visible_parts), "\n".join(hidden_parts)


def _analyze_comments(zf: zipfile.ZipFile) -> list[dict]:
    data = _read_part(zf, "word/comments.xml")
    if not data:
        return []
    root = _parse_xml(data, "word/comments.xml")
    out: list[dict] = []
    for c in root.findall(_q("comment")):
        texts = [t.text or "" for t in c.iter(_q("t"))]
        txt = "".join(texts).strip()
        if txt:
            out.append({
                "id": _attr(c, "id"),
                "author": _attr(c, "author") or "",
                "date": _attr(c, "date") or "",
                "text": txt,
            })
    return out


def _analyze_core_props(zf: zipfile.ZipFile) -> dict:
    data = _read_part(zf, "docProps/core.xml")
    if not data:
        return {}
    try:
        root = _parse_xml(data, "docProps/core.xml")
    except ValueError:
        return {}
    out: dict[str, str] = {}
    for el in root:
        tag = etree.QName(el).localname
        if el.text and el.text.strip():
            out[tag] = el.text.strip()
    return out


def _merge_text_findings(report: Report, full_text: str) -> None:
    """Aplica los detectores Unicode del analizador de texto al texto del DOCX."""
    if not full_text.strip():
        return
    try:
        text_report = analyze_text(full_text, report.filename)
    except Exception:
        return
    for f in text_report.findings:
        report.findings.append(f)
    # Añade a hidden_text las líneas con invisibles/bidi/tags, anotadas.
    annotated_lines: list[str] = []
    for line in full_text.splitlines():
        if any(is_invisible(ch) or is_bidi(ch) for ch in line):
            annotated_lines.append(annotate(line))
    if annotated_lines:
        report.hidden_text += "\n" + "\n".join(annotated_lines)


def analyze_docx(data: bytes, filename: str = "") -> Report:
    """Analiza un DOCX y devuelve un informe de contenido visible/oculto."""
    if not data or not data.startswith(b"PK"):
        raise ValueError("El archivo no parece un DOCX válido (no es un ZIP).")
    try:
        zf = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise ValueError("El archivo no es un DOCX válido (ZIP corrupto).") from exc

    with zf:
        names = set(zf.namelist())
        if "word/document.xml" not in names:
            raise ValueError("El archivo no es un DOCX válido: falta word/document.xml.")
        doc_root = _parse_xml(_read_part(zf, "word/document.xml") or b"", "word/document.xml")
        styles_root = None
        styles_data = _read_part(zf, "word/styles.xml")
        if styles_data:
            styles_root = _parse_xml(styles_data, "word/styles.xml")
        styles = StyleSheet(styles_root, styles_root)
        if styles_root is None:
            # Sin styles.xml, sólo docDefaults (no hay).
            styles = StyleSheet(None, None)

        body = doc_root.find(_q("body"))
        if body is None:
            raise ValueError("El DOCX no tiene cuerpo de documento (w:body).")

        comments = _analyze_comments(zf)
        core = _analyze_core_props(zf)

    report = Report(kind="docx", filename=filename or "documento.docx", size=len(data))

    # Recorremos párrafos en orden, aislando los runs de cada uno.
    extracted_paras: list[str] = []
    visible_paras: list[str] = []
    hidden_blocks: list[str] = []
    spans: list[TextSpan] = []

    vanish_texts: list[str] = []
    white_texts: list[str] = []
    tiny_texts: list[str] = []
    webhidden_texts: list[str] = []
    deleted_texts: list[str] = []

    for p in body.iter(_q("p")):
        if _run_has_ancestor(p, _q("txbxContent")) or _run_has_ancestor(p, _q("footnote")) or _run_has_ancestor(p, _q("endnote")):
            continue
        para_style = _attr(p.find(f"{_q('pPr')}/{_q('pStyle')}"), "val")
        runs: list[dict] = []
        for r in p.iter(_q("r")):
            if _run_has_ancestor(r, _q("txbxContent")):
                continue
            rpr = r.find(_q("rPr"))
            r_style = _attr(rpr.find(_q("rStyle")) if rpr is not None else None, "val")
            direct = _rpr_props(rpr)
            props = styles.effective(para_style, r_style, direct)
            text = _run_text(r)
            if not text:
                continue
            runs.append({"text": text, "props": props})
        if not runs:
            continue
        ext, vis, hid_detail = _collect_paragraph_text(runs)
        extracted_paras.append(ext)
        visible_paras.append(vis)
        if hid_detail:
            hidden_blocks.append(hid_detail)
        for r in runs:
            props = r["props"]
            txt = r["text"]
            if _is_hidden(props):
                (webhidden_texts if props.get("webHidden") and not (props.get("vanish") or props.get("specVanish")) else vanish_texts).append(txt)
            elif _is_whiteish(props.get("color")):
                white_texts.append(txt)
            elif props.get("sz") is not None and 0 < props["sz"] < TINY_HALF_POINTS:
                tiny_texts.append(txt)
            if props.get("vanish") or _is_whiteish(props.get("color")) or (props.get("sz") is not None and 0 < props["sz"] < TINY_HALF_POINTS):
                if len(spans) < 300 and txt.strip():
                    spans.append(TextSpan(
                        text=txt, page=None, bbox=None, hidden=True,
                        color=props.get("color"),
                        size=(props["sz"] / 2.0 if props.get("sz") else None),
                        reason=_hidden_reason(props) or ("color blanco" if _is_whiteish(props.get("color")) else "tamaño microscópico"),
                    ))

    # Texto eliminado con control de cambios (w:del / w:delText): invisible en la vista final.
    for del_el in body.iter(_q("del")):
        if _run_has_ancestor(del_el, _q("txbxContent")):
            continue
        parts = [t.text or "" for t in del_el.iter(_q("delText"))]
        txt = "".join(parts)
        if txt.strip():
            deleted_texts.append(txt)

    full_text = "\n".join(extracted_paras)
    report.extracted_text = full_text
    report.visible_text = "\n".join(visible_paras)
    report.page_count = 1
    report.spans = spans

    hidden_lines: list[str] = list(hidden_blocks)
    if deleted_texts:
        hidden_lines.append("\n".join(f"[eliminado con control de cambios] {t}" for t in deleted_texts))
    if comments:
        hidden_lines.append("\n".join(f"[comentario de {c['author'] or 'anónimo'}] {c['text']}" for c in comments))
    report.hidden_text = "\n".join(hidden_lines)

    # --- Hallazgos ---
    def add_hidden_finding(code: str, title: str, items: list[str], detail: str, severity: str = "critical") -> None:
        if not items:
            return
        joined = "".join(items)
        if not joined.strip():
            return
        report.add(Finding(
            code=code, category="docx_hidden", severity=severity, title=title,
            detail=detail, text=joined.strip()[:4000],
            evidence={"count": len(items), "chars": len(joined), "items": [i for i in items if i.strip()][:50]},
        ))

    add_hidden_finding(
        "docx_vanish_text", "Texto oculto con formato oculto (w:vanish)", vanish_texts,
        "Hay runs con la propiedad de formato 'oculto' de Word (w:vanish/w:specVanish). En la pantalla normal no se ven, "
        "pero siguen en el archivo y muchas herramientas que extraen texto (o una IA que lee el .docx) los incluyen. "
        "Son un vector típico de 'prompt injection' invisible.",
        severity="critical",
    )
    add_hidden_finding(
        "docx_webhidden_text", "Texto marcado como oculto para web (w:webHidden)", webhidden_texts,
        "Runs con w:webHidden: no se muestran en la vista web de Word, pero sí al imprimir/copiar en otros visores.",
        severity="high",
    )
    add_hidden_finding(
        "docx_white_text", "Texto blanco o casi blanco sobre fondo claro", white_texts,
        "Hay texto con color blanco (o casi blanco, luminancia >= 94 %). Sobre el fondo blanco de la página es invisible al ojo, "
        "pero se copia y se extrae con normalidad.",
        severity="critical",
    )
    add_hidden_finding(
        "docx_tiny_text", "Texto microscópico", tiny_texts,
        f"Hay runs con tamaño menor de 4 pt (w:sz < {TINY_HALF_POINTS} medios puntos). Apenas se perciben en pantalla, pero se extraen.",
        severity="high",
    )
    if deleted_texts:
        joined = "".join(deleted_texts)
        if joined.strip():
            report.add(Finding(
                code="docx_tracked_deletion", category="docx_hidden", severity="medium",
                title="Texto eliminado que sigue en el archivo (control de cambios)",
                detail="Hay texto dentro de w:del/w:delText (supuestamente eliminado). En la vista final no se ve, pero permanece en el XML del DOCX.",
                text=joined.strip()[:4000],
                evidence={"chars": len(joined), "items": [t for t in deleted_texts if t.strip()][:20]},
            ))

    if comments:
        report.add(Finding(
            code="docx_comments", category="annotation", severity="medium",
            title=f"{len(comments)} comentario(s) en el documento",
            detail="El DOCX contiene comentarios que no forman parte del cuerpo visible del texto pero que viajan en el archivo.",
            text="\n".join(f"[{c['author'] or 'anónimo'}] {c['text']}" for c in comments)[:4000],
            evidence={"comments": comments},
        ))

    if core:
        report.add(Finding(
            code="docx_metadata", category="metadata", severity="info",
            title="Metadatos del documento",
            detail="Propiedades incrustadas en el DOCX (autor, título, fechas...). Son solo informativas; revisa si no quieres compartirlas.",
            text="; ".join(f"{k}: {v}" for k, v in core.items())[:2000],
            evidence={"core": core},
        ))

    # Trucos Unicode (zero-width, bidi, tags, espacios) sobre todo el texto.
    _merge_text_findings(report, full_text)

    report.stats.update({
        "analyzed": True,
        "paragraphs": len(extracted_paras),
        "runs": sum(1 for _ in body.iter(_q("r"))),
        "hidden_runs": len(vanish_texts) + len(webhidden_texts),
        "white_runs": len(white_texts),
        "tiny_runs": len(tiny_texts),
        "deleted_runs": len(deleted_texts),
        "comments": len(comments),
        "findings_by_code": _findings_by_code(report),
    })
    return report


def _findings_by_code(report: Report) -> dict[str, int]:
    out: dict[str, int] = {}
    for f in report.findings:
        out[f.code] = out.get(f.code, 0) + 1
    return out
