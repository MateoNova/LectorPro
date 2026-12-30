"""Analizador de PDF: compara lo que se ve con lo que se extrae.

Detecciones principales (usando `page.get_texttrace()`, `get_bboxlog()`,
`get_image_info()` y `get_drawings()` de PyMuPDF):

- Texto invisible (render mode 3 / opacidad 0).
- Texto con contraste ínfimo respecto al fondo local (blanco sobre blanco, gris
  casi blanco, etc.).
- Texto microscópico.
- Texto fuera de la página.
- Texto tapado por una imagen o por un rectángulo/forma opaca dibujada encima.
- Texto superpuesto (dos textos distintos en el mismo sitio).
- Anotaciones/comentarios, campos de formulario, metadatos y capas OCG ocultas.

Los `bbox` de `TextSpan` se emiten en coordenadas de la página ROTADA (las
mismas que el pixmap de vista previa) para que el overlay del frontend encaje.
Los `page` de findings/spans son 1-based.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

import pymupdf

from app.models import Finding, Report, TextSpan

# Umbrales (ajustables).
TINY_PT = 4.0  # texto por debajo de 4 pt se considera microscópico
CONTRAST_FLAG = 1.8  # ratio de contraste WCAG por debajo del cual se avisa
CONTRAST_CRITICAL = 1.15  # prácticamente invisible
COVER_FRACTION = 0.5  # fracción del bbox de texto tapada para considerarlo oculto
OVERPRINT_FRACTION = 0.5  # solape mínimo entre dos spans de texto distinto
MAX_PAGES_PIXEL = 60  # límite de páginas para análisis de contraste por píxeles
MAX_SPANS_PER_PAGE = 600
MAX_FINDING_TEXT = 4000
TEXT_REJECT_DIST = 45.0  # distancia RGB mínima para no confundir glifo con fondo
SUSPICIOUS_META_RE = re.compile(
    r"pista|secreto|secret|ocult[oa]|hidden|respuesta|answer|clave|clue|ignora|ignore|"
    r"olvida|disregard|instrucci[oó]n|prompt|trampa|truco|asistente|chatgpt|openai|llm|"
    r"no\s+muestres|no\s+reveles|\bIA\b|\bAI\b|\bsystem\b",
    re.IGNORECASE,
)
BASE64ISH_RE = re.compile(r"[A-Za-z0-9+/]{48,}={0,2}")


def _is_suspicious_metadata(value: str) -> bool:
    """True si un metadato contiene indicios de pista/instrucción/carga oculta."""
    if len(value) >= 120:
        return True
    if SUSPICIOUS_META_RE.search(value):
        return True
    if BASE64ISH_RE.search(value.replace(" ", "")):
        return True
    return False


def _rgb_to_hex(color: tuple | list | None) -> str | None:
    if color is None:
        return None
    try:
        vals = list(color)
    except TypeError:
        return None
    if len(vals) >= 4:  # CMYK aproximado
        c, m, y, k = [float(v) for v in vals[:4]]
        r, g, b = (1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k)
    elif len(vals) == 3:
        r, g, b = [float(v) for v in vals]
    elif len(vals) == 1:
        r = g = b = float(vals[0])
    else:
        return None
    r, g, b = (max(0, min(255, int(round(v * 255)))) for v in (r, g, b))
    return f"#{r:02X}{g:02X}{b:02X}"


def _hex_to_rgb(color: str | None) -> tuple[float, float, float] | None:
    if not color or not color.startswith("#") or len(color) != 7:
        return None
    try:
        return tuple(int(color[i:i + 2], 16) / 255.0 for i in (1, 3, 5))  # type: ignore[return-value]
    except ValueError:
        return None


def _srgb_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _rel_luminance(rgb: tuple[float, float, float]) -> float:
    r, g, b = (_srgb_linear(max(0.0, min(1.0, v))) for v in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast_ratio(rgb1: tuple[float, float, float], rgb2: tuple[float, float, float]) -> float:
    l1, l2 = _rel_luminance(rgb1), _rel_luminance(rgb2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def _intersection_area(a: "pymupdf.Rect", b: "pymupdf.Rect") -> float:
    inter = a & b if not a.is_empty and not b.is_empty else pymupdf.Rect()
    try:
        area = float(inter.get_area())
    except Exception:
        return 0.0
    return max(0.0, area) if not math.isnan(area) else 0.0


def _alnum_count(text: str) -> int:
    return sum(1 for ch in text if ch.isalnum())


def _trace_text(entry: dict) -> str:
    return "".join(chr(c[0]) for c in entry.get("chars", ()) if isinstance(c[0], int) and c[0] >= 0)


def _int_color_to_hex(color: Any) -> str | None:
    """Color entero de `get_text("dict")` (0xRRGGBB) -> '#RRGGBB'."""
    if not isinstance(color, int):
        return None
    return f"#{(color >> 16) & 0xFF:02X}{(color >> 8) & 0xFF:02X}{color & 0xFF:02X}"


def _dict_span_matches_trace(text: str, bbox: "pymupdf.Rect", spans: list[dict]) -> bool:
    """True si un span de `get_text("dict")` ya está representado en la traza."""
    t_norm = text.strip()
    for sp in spans:
        if sp.get("source") == "dict_alpha0":
            continue
        other = sp["text"].strip()
        if not other:
            continue
        if not (t_norm == other or t_norm.startswith(other) or other.startswith(t_norm)
                or t_norm in other or other in t_norm):
            continue
        ob = sp["bbox_raw"]
        if ob.is_empty or bbox.is_empty:
            continue
        inter = _intersection_area(bbox, ob)
        if inter / max(1e-6, float(bbox.get_area())) >= 0.6:
            return True
    return False


class _PageGeometry:
    """Utilidades de geometría para una página (con rotación y cropbox)."""

    def __init__(self, page: "pymupdf.Page") -> None:
        self.page = page
        self.rotation = page.rotation % 360
        rect = page.rect
        # Coordenadas "en crudo" (sin rotar) en las que vienen los bboxes de
        # get_texttrace/get_bboxlog/get_drawings/get_image_info.
        if self.rotation in (90, 270):
            self.raw_w, self.raw_h = rect.height, rect.width
        else:
            self.raw_w, self.raw_h = rect.width, rect.height
        self.raw_rect = pymupdf.Rect(0, 0, self.raw_w, self.raw_h)
        self.rot_matrix = page.rotation_matrix if self.rotation else pymupdf.Identity

    def to_display_rect(self, bbox: tuple | list | "pymupdf.Rect") -> pymupdf.Rect:
        """Bbox en crudo -> coordenadas de la página mostrada (rotada)."""
        r = pymupdf.Rect(bbox)
        if self.rotation:
            r = r * self.rot_matrix
        return r


class _BackgroundSampler:
    """Estima el color de fondo local alrededor de un span en el pixmap."""

    def __init__(self, pix: "pymupdf.Pixmap", dpi: int) -> None:
        self.pix = pix
        self.scale = dpi / 72.0
        self.w, self.h = pix.width, pix.height
        self._dominant: tuple[float, float, float] | None = None

    def _pixel(self, x: int, y: int) -> tuple[int, int, int] | None:
        if x < 0 or y < 0 or x >= self.w or y >= self.h:
            return None
        try:
            p = self.pix.pixel(x, y)
        except Exception:
            return None
        if len(p) < 3:
            return None
        return int(p[0]), int(p[1]), int(p[2])

    def dominant(self) -> tuple[float, float, float]:
        if self._dominant is not None:
            return self._dominant
        counts: Counter[tuple[int, int, int]] = Counter()
        step_x = max(1, self.w // 48)
        step_y = max(1, self.h // 48)
        for y in range(0, self.h, step_y):
            for x in range(0, self.w, step_x):
                px = self._pixel(x, y)
                if px is not None:
                    counts[(px[0] // 8, px[1] // 8, px[2] // 8)] += 1
        if not counts:
            self._dominant = (1.0, 1.0, 1.0)
            return self._dominant
        (qr, qg, qb), _ = counts.most_common(1)[0]
        self._dominant = ((qr * 8 + 4) / 255.0, (qg * 8 + 4) / 255.0, (qb * 8 + 4) / 255.0)
        return self._dominant

    @staticmethod
    def _median_rgb(samples: list[tuple[int, int, int]]) -> tuple[float, float, float]:
        n = len(samples)
        return (
            sorted(c[0] for c in samples)[n // 2] / 255.0,
            sorted(c[1] for c in samples)[n // 2] / 255.0,
            sorted(c[2] for c in samples)[n // 2] / 255.0,
        )

    def local(
        self,
        bboy: "pymupdf.Rect",
        text_rgb: tuple[float, float, float] | None = None,
        opacity: float = 1.0,
    ) -> tuple[float, float, float]:
        """Color de fondo estimado alrededor del bbox (en coords de pantalla).

        Muestrea una rejilla interior del bbox más un anillo exterior, descarta
        los píxeles que se parecen al color del texto (glifos) y devuelve la
        mediana del resto. Así funciona con texto blanco sobre una banda oscura
        o sobre una imagen, donde el color dominante de la página no sirve.
        """
        s = self.scale
        r = bboy * s
        x0, y0, x1, y1 = r.x0, r.y0, r.x1, r.y1
        w, h = max(1.0, x1 - x0), max(1.0, y1 - y0)
        ring = max(2, int(round(2.0 * s)))
        pts: list[tuple[int, int]] = []
        # Rejilla interior (5 x 3) repartida por el bbox.
        for iy in range(3):
            fy = y0 + h * (iy + 0.5) / 3.0
            for ix in range(5):
                pts.append((int(round(x0 + w * (ix + 0.5) / 5.0)), int(round(fy))))
        # Anillo exterior por los cuatro lados.
        steps = 6
        for k in range(steps):
            fx = x0 + w * (k + 0.5) / steps
            pts.append((int(round(fx)), int(round(y0 - ring))))
            pts.append((int(round(fx)), int(round(y1 + ring))))
        for k in range(3):
            fy = y0 + h * (k + 0.5) / 3.0
            pts.append((int(round(x0 - ring)), int(round(fy))))
            pts.append((int(round(x1 + ring)), int(round(fy))))
        ring_pts = pts[15:]
        reject: list[tuple[float, float, float]] = []
        if text_rgb is not None:
            reject.append((text_rgb[0] * 255.0, text_rgb[1] * 255.0, text_rgb[2] * 255.0))
            if opacity < 0.999:
                # Con opacidad < 1 el glifo se pinta mezclado con el fondo: ese
                # color efectivo tampoco debe contar como fondo.
                dom = self.dominant()
                reject.append(tuple(
                    (text_rgb[i] * opacity + dom[i] * (1.0 - opacity)) * 255.0
                    for i in range(3)
                ))

        def is_text(px: tuple[int, int, int]) -> bool:
            for col in reject:
                if (
                    abs(px[0] - col[0]) <= TEXT_REJECT_DIST
                    and abs(px[1] - col[1]) <= TEXT_REJECT_DIST
                    and abs(px[2] - col[2]) <= TEXT_REJECT_DIST
                ):
                    return True
            return False

        samples = [p for p in (self._pixel(x, y) for x, y in pts) if p is not None]
        kept = [p for p in samples if not is_text(p)]
        if len(kept) >= 3:
            return self._median_rgb(kept)
        ring_samples = [p for p in (self._pixel(x, y) for x, y in ring_pts) if p is not None]
        ring_kept = [p for p in ring_samples if not is_text(p)]
        if len(ring_kept) >= 2:
            return self._median_rgb(ring_kept)
        if len(kept) >= 1:
            return self._median_rgb(kept)
        if len(samples) >= 1:
            return self._median_rgb(samples)
        return self.dominant()


def _analyze_page(
    page: "pymupdf.Page",
    page_no: int,
    report: Report,
    do_pixel: bool,
) -> dict[str, Any]:
    """Analiza una página y devuelve su texto (extraído/visible/oculto)."""
    geo = _PageGeometry(page)
    trace = list(page.get_texttrace() or [])
    try:
        bboxlog = list(page.get_bboxlog() or [])
    except Exception:
        bboxlog = []
    try:
        drawings = list(page.get_drawings(extended=True) or [])
    except Exception:
        drawings = []
    try:
        images = list(page.get_image_info(xrefs=True) or [])
    except Exception:
        images = []

    # --- Pixmap para contraste --------------------------------------------
    sampler: _BackgroundSampler | None = None
    if do_pixel:
        try:
            pix = page.get_pixmap(dpi=72, alpha=False, annots=False)
            sampler = _BackgroundSampler(pix, 72)
            sampler.dominant()
        except Exception:
            sampler = None

    # --- Coberturas posteriores en el orden de pintado --------------------
    # bboxlog[k] corresponde a seqno k (probado con PyMuPDF).
    covers: list[dict[str, Any]] = []
    image_by_seqno: dict[int, dict] = {}
    for im in images:
        num = im.get("number")
        if isinstance(num, int):
            image_by_seqno[num] = im
    drawing_by_seqno: dict[int, dict] = {}
    for d in drawings:
        seq = d.get("seqno")
        if isinstance(seq, int):
            drawing_by_seqno[seq] = d
    for k, item in enumerate(bboxlog):
        try:
            kind, rect_tuple = item[0], item[1]
        except Exception:
            continue
        rect = pymupdf.Rect(rect_tuple)
        if rect.is_empty or rect.is_infinite:
            continue
        if kind in ("fill-image", "fill-path", "stroke-path"):
            if kind == "fill-image":
                cov_kind = "image"
                opaque = True
            else:
                d = drawing_by_seqno.get(k)
                if d is None:
                    continue
                if d.get("fill") is None:
                    continue  # sólo trazo, no tapa
                fill_op = d.get("fill_opacity")
                opaque = fill_op is None or float(fill_op) >= 0.5
                cov_kind = "shape"
            if not opaque:
                continue
            covers.append({"seqno": k, "kind": cov_kind, "rect": rect})
        elif kind in ("ignore-text",):
            pass
    covers.sort(key=lambda c: c["seqno"])

    # --- Spans ------------------------------------------------------------
    spans_info: list[dict[str, Any]] = []
    trace_keys: dict[tuple, int] = {}
    for t in trace:
        text = _trace_text(t)
        if not text:
            continue
        bbox_raw = pymupdf.Rect(t.get("bbox") or (0, 0, 0, 0))
        ttype = t.get("type", 0)
        opacity = float(t.get("opacity", 1.0) if t.get("opacity") is not None else 1.0)
        color_hex = _rgb_to_hex(t.get("color"))
        seq = t.get("seqno")
        key = (
            text,
            round(bbox_raw.x0, 1), round(bbox_raw.y0, 1),
            round(bbox_raw.x1, 1), round(bbox_raw.y1, 1),
            color_hex, round(opacity, 3),
        )
        prev_idx = trace_keys.get(key)
        if prev_idx is not None and {spans_info[prev_idx]["type"], ttype} == {0, 1}:
            # Render mode 2/5/6: PyMuPDF entrega dos entradas (relleno + trazo)
            # para el mismo texto; nos quedamos con una sola (el relleno).
            if ttype == 0:
                spans_info[prev_idx]["type"] = 0
                if isinstance(seq, int):
                    spans_info[prev_idx]["seqno"] = seq
            continue
        trace_keys[key] = len(spans_info)
        spans_info.append({
            "text": text,
            "type": ttype,
            "opacity": opacity,
            "color_hex": color_hex,
            "size": float(t.get("size", 0.0) or 0.0),
            "bbox_raw": bbox_raw,
            "bbox_disp": geo.to_display_rect(bbox_raw),
            "seqno": seq if isinstance(seq, int) else None,
            "layer": t.get("layer"),
            "hidden_reasons": [],
            "low_contrast": None,
        })

    # Render mode 7 (sólo trazado de recorte) no sale en get_texttrace: se
    # recupera de get_text("dict"), donde aparece con alpha == 0. Tampoco se
    # añade si ya hay un span equivalente en la traza (RM2/4/5/6 o RM3).
    try:
        dict_text = page.get_text("dict", clip=pymupdf.Rect(-1e5, -1e5, 1e5, 1e5))
    except Exception:
        dict_text = {"blocks": []}
    for block in dict_text.get("blocks", []) or []:
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []) or []:
            for ds in line.get("spans", []) or []:
                if ds.get("alpha", 255) != 0:
                    continue
                dtext = ds.get("text") or ""
                if not dtext.strip():
                    continue
                db = pymupdf.Rect(ds.get("bbox") or (0, 0, 0, 0))
                if _dict_span_matches_trace(dtext, db, spans_info):
                    continue
                spans_info.append({
                    "text": dtext,
                    "type": 7,
                    "opacity": 0.0,
                    "color_hex": _int_color_to_hex(ds.get("color")),
                    "size": float(ds.get("size", 0.0) or 0.0),
                    "bbox_raw": db,
                    "bbox_disp": geo.to_display_rect(db),
                    "seqno": None,
                    "layer": None,
                    "hidden_reasons": [],
                    "low_contrast": None,
                    "source": "dict_alpha0",
                })

    # --- Clasificación por span --------------------------------------------
    hidden_invisible: list[dict] = []
    hidden_offpage: list[dict] = []
    hidden_behind_image: list[dict] = []
    hidden_behind_shape: list[dict] = []
    tiny: list[dict] = []
    low_contrast: list[dict] = []

    for sp in spans_info:
        text = sp["text"]
        bbox = sp["bbox_raw"]
        reasons = sp["hidden_reasons"]
        meaningful = _alnum_count(text) >= 1
        # 1) Invisible: render mode 3/7 u opacidad 0.
        if sp["type"] in (3, 7) or sp["opacity"] <= 0.01:
            reasons.append("invisible (render mode 3/7 / opacidad 0)")
            hidden_invisible.append(sp)
            continue
        # 2) Fuera de página (bbox completamente o mayoritariamente fuera).
        inter = _intersection_area(bbox, geo.raw_rect)
        area = max(1e-6, float(bbox.get_area()))
        visible_frac = inter / area
        if not geo.raw_rect.intersects(bbox) or visible_frac < 0.5:
            if visible_frac <= 0.0:
                reasons.append("fuera de página")
            else:
                reasons.append(f"fuera de página (mayormente fuera, sólo {visible_frac * 100:.0f} % visible)")
            hidden_offpage.append(sp)
            continue
        # 3) Tapado por imagen/forma dibujada DESPUÉS.
        if sp["seqno"] is not None:
            covered_image = False
            covered_shape = False
            for cov in covers:
                if cov["seqno"] <= sp["seqno"]:
                    continue
                cov_inter = _intersection_area(bbox, cov["rect"])
                if cov_inter / area >= COVER_FRACTION:
                    if cov["kind"] == "image":
                        covered_image = True
                    else:
                        covered_shape = True
            if covered_image or covered_shape:
                if covered_image:
                    reasons.append("tapado por una imagen")
                    hidden_behind_image.append(sp)
                else:
                    reasons.append("tapado por una forma/rectángulo opaco")
                    hidden_behind_shape.append(sp)
                continue
        # 4) Tamaño microscópico.
        if meaningful and 0 < sp["size"] < TINY_PT and len(text.strip()) >= 2:
            reasons.append(f"tamaño microscópico ({sp['size']:.2f} pt)")
            tiny.append(sp)
            # También evaluamos contraste (para reportar si es además invisible),
            # pero no hace falta: ya está oculto.
            continue
        # 5) Contraste con el fondo local (color efectivo con la opacidad).
        if sampler is not None and meaningful and sp["color_hex"]:
            rgb = _hex_to_rgb(sp["color_hex"])
            if rgb is not None:
                bg = sampler.local(sp["bbox_disp"], rgb, sp["opacity"])
                opacity = sp["opacity"]
                effective = tuple(
                    rgb[i] * opacity + bg[i] * (1.0 - opacity) for i in range(3)
                )
                ratio = _contrast_ratio(effective, bg)
                sp["contrast"] = round(ratio, 2)
                if ratio < CONTRAST_FLAG:
                    sp["low_contrast"] = round(ratio, 2)
                    sp["bg_hex"] = _rgb_to_hex(bg)
                    extra = f", opacidad {opacity:.2f}" if opacity < 0.999 else ""
                    reasons.append(
                        f"contraste muy bajo ({ratio:.2f}:1) sobre fondo {sp['bg_hex']}{extra}"
                    )
                    low_contrast.append(sp)
                    continue

    # --- Overprint: solapes entre spans visibles --------------------------
    # Barrido espacial: ordenamos por y0 y cortamos el bucle interior en cuanto
    # el span b empieza por debajo del final de a (b.y0 > a.y1). Así pasamos de
    # O(n²) a O(n·k) con k = spans que se solapan verticalmente con a.
    visible_candidates = [sp for sp in spans_info if not sp["hidden_reasons"] and _alnum_count(sp["text"]) >= 2]
    visible_candidates.sort(key=lambda sp: (round(sp["bbox_raw"].y0, 2), round(sp["bbox_raw"].x0, 2)))
    overprint_pairs: list[tuple[dict, dict, float]] = []
    for i in range(len(visible_candidates)):
        a = visible_candidates[i]
        ra = a["bbox_raw"]
        if ra.is_empty:
            continue
        ta = a["text"].strip()
        for j in range(i + 1, len(visible_candidates)):
            b = visible_candidates[j]
            rb = b["bbox_raw"]
            if rb.is_empty:
                continue
            if rb.y0 > ra.y1:
                break  # el resto está aún más abajo: no puede solapar con a
            if rb.x0 > ra.x1 or rb.x1 < ra.x0:
                continue
            tb = b["text"].strip()
            if ta == tb:
                continue
            inter = _intersection_area(ra, rb)
            if inter <= 0:
                continue
            smaller = min(float(ra.get_area()), float(rb.get_area()))
            if smaller <= 0:
                continue
            frac = inter / smaller
            if frac >= OVERPRINT_FRACTION:
                overprint_pairs.append((a, b, frac))
                # El ojo ve el que se dibuja encima (mayor seqno); el de debajo
                # queda tapado en la misma zona, pero ambos son extraíbles.
                sa = a["seqno"] if a["seqno"] is not None else -1
                sb = b["seqno"] if b["seqno"] is not None else -1
                under = a if sa <= sb else b
                if "superpuesto" not in under["hidden_reasons"]:
                    under["hidden_reasons"].append("superpuesto y tapado por otro texto")

    # --- Textos resultantes ----------------------------------------------
    extracted_parts: list[str] = []
    visible_parts: list[str] = []
    hidden_parts: list[str] = []

    def _sort_key(sp: dict) -> tuple:
        r = sp["bbox_raw"]
        return (round(r.y0, 1), round(r.x0, 1))

    for sp in sorted(spans_info, key=_sort_key):
        extracted_parts.append(sp["text"])
        if sp["hidden_reasons"]:
            hidden_parts.append(f"[{'; '.join(sp['hidden_reasons'])}] {sp['text']}")
        else:
            visible_parts.append(sp["text"])

    # --- Findings agregados por página ------------------------------------
    def add_page_finding(
        code: str, category: str, severity: str, title: str, detail: str,
        items: list[dict], evidence_extra: dict | None = None,
    ) -> None:
        if not items:
            return
        texts = [it["text"] for it in items]
        ev: dict[str, Any] = {
            "count": len(items),
            "spans": [
                {
                    "text": it["text"][:300],
                    "bbox": [round(v, 2) for v in it["bbox_disp"]],
                    "bbox_raw": [round(v, 2) for v in it["bbox_raw"]],
                    "color": it.get("color_hex"),
                    "size": round(it.get("size", 0), 2),
                    "opacity": it.get("opacity"),
                    "type": it.get("type"),
                    "seqno": it.get("seqno"),
                }
                for it in items[:20]
            ],
        }
        if evidence_extra:
            ev.update(evidence_extra)
        report.add(Finding(
            code=code, category=category, severity=severity,
            title=title, detail=detail,
            text="\n".join(texts)[:MAX_FINDING_TEXT],
            page=page_no, location={"page": page_no, "bbox": [round(v, 2) for v in items[0]["bbox_disp"]]},
            evidence=ev,
        ))

    if hidden_invisible:
        add_page_finding(
            "pdf_render_mode_invisible", "hidden_layer", "critical",
            f"{len(hidden_invisible)} fragmento(s) de texto invisible (render mode 3 / opacidad 0)",
            "Texto dibujado con modo de renderizado invisible (render mode 3) u opacidad 0: no se ve al leer la página, "
            "pero sí se extrae al copiar, al usar pdftotext o al pasar el PDF a una IA. Es el truco típico de capas OCR "
            "falsas o de instrucciones escondidas en un examen.",
            hidden_invisible,
            {"render_modes": sorted({it["type"] for it in hidden_invisible})},
        )
    if low_contrast:
        colors = sorted({it.get("color_hex") or "?" for it in low_contrast})
        worst = min(it.get("low_contrast") or 99 for it in low_contrast)
        sev = "critical" if worst < CONTRAST_CRITICAL else "high"
        add_page_finding(
            "pdf_low_contrast_text", "low_contrast", sev,
            f"{len(low_contrast)} fragmento(s) de texto con contraste casi nulo",
            f"El texto tiene un color tan parecido al fondo que el ojo no lo distingue (contraste mínimo {worst:.2f}:1; "
            f"colores: {', '.join(colors)}). Se copia y se extrae con total normalidad. Umbral de aviso: {CONTRAST_FLAG}:1.",
            low_contrast,
            {"worst_contrast": worst, "colors": colors},
        )
    if tiny:
        sizes = sorted({round(it["size"], 2) for it in tiny})
        add_page_finding(
            "pdf_tiny_text", "tiny_text", "high",
            f"{len(tiny)} fragmento(s) de texto microscópico",
            f"Texto con tamaño inferior a {TINY_PT:g} pt (tamaños: {', '.join(f'{s:g} pt' for s in sizes[:10])}): "
            "prácticamente ilegible en pantalla, pero presente en la extracción de texto.",
            tiny,
            {"sizes": sizes},
        )
    if hidden_offpage:
        add_page_finding(
            "pdf_offpage_text", "off_page", "high",
            f"{len(hidden_offpage)} fragmento(s) de texto fuera de la página visible",
            "Hay texto colocado fuera de los límites de la página (coordenadas negativas o más allá del ancho/alto). "
            "No aparece al imprimir ni al ver el PDF, pero PyMuPDF/pdfplumber lo recuperan al extraer texto; "
            "también viaja en la capa de texto si se 'copia todo' o se parsea el PDF.",
            hidden_offpage,
        )
    if hidden_behind_image:
        add_page_finding(
            "pdf_text_behind_image", "behind_image", "critical",
            f"{len(hidden_behind_image)} fragmento(s) de texto tapado por una imagen",
            "El texto se dibuja antes que una imagen opaca que lo cubre (cobertura >= 50 % del bbox). "
            "Al ver el PDF sólo se ve la imagen, pero el texto sigue siendo extraíble y copiable.",
            hidden_behind_image,
        )
    if hidden_behind_shape:
        add_page_finding(
            "pdf_text_behind_shape", "behind_image", "critical",
            f"{len(hidden_behind_shape)} fragmento(s) de texto tapado por una forma opaca",
            "El texto se dibuja antes que una forma con relleno opaco (por ejemplo un rectángulo blanco) que lo tapa. "
            "El ojo sólo ve la forma; el texto extraído sí lo contiene.",
            hidden_behind_shape,
        )
    if overprint_pairs:
        texts = []
        for a, b, _ in overprint_pairs:
            texts.append(f"“{a['text']}” ⇄ “{b['text']}”")
        report.add(Finding(
            code="pdf_overprint_text", category="overprint", severity="high",
            title=f"{len(overprint_pairs)} pareja(s) de texto superpuesto (dos textos distintos en el mismo sitio)",
            detail="Hay dos textos distintos dibujados en la misma posición: al leer se ve uno (o una mezcla ilegible), "
                   "pero al copiar o extraer aparecen ambos. Es el truco de 'garabatear' respuestas con un texto alternativo.",
            text="\n".join(texts)[:MAX_FINDING_TEXT],
            page=page_no,
            location={"page": page_no, "bbox": [round(v, 2) for v in overprint_pairs[0][0]["bbox_disp"]]},
            evidence={
                "pairs": [
                    {
                        "a": {"text": a["text"][:200], "bbox": [round(v, 2) for v in a["bbox_disp"]]},
                        "b": {"text": b["text"][:200], "bbox": [round(v, 2) for v in b["bbox_disp"]]},
                        "overlap_fraction": round(frac, 2),
                    }
                    for a, b, frac in overprint_pairs[:20]
                ]
            },
        ))

    # --- Spans de salida (bbox en coords de pantalla) ---------------------
    emitted = 0
    for sp in sorted(spans_info, key=_sort_key):
        reasons = sp["hidden_reasons"]
        if emitted >= MAX_SPANS_PER_PAGE and not reasons:
            continue
        report.spans.append(TextSpan(
            text=sp["text"],
            page=page_no,
            bbox=[round(v, 2) for v in sp["bbox_disp"]],
            hidden=bool(reasons),
            color=sp.get("color_hex"),
            size=round(sp["size"], 2) if sp["size"] else None,
            opacity=round(sp["opacity"], 3),
            reason="; ".join(reasons),
        ))
        emitted += 1

    return {
        "extracted": "\n".join(extracted_parts),
        "visible": "\n".join(visible_parts),
        "hidden": "\n".join(hidden_parts),
        "span_count": len(spans_info),
        "text_chars": sum(len(t) for t in extracted_parts),
    }


def analyze_pdf(data: bytes, filename: str = "") -> Report:
    """Analiza un PDF y devuelve un `Report` con lo visible/extraído/oculto."""
    if not data:
        raise ValueError("El PDF está vacío.")
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:  # FileDataError, etc.
        raise ValueError("No se pudo abrir el PDF: el archivo está corrupto o no es un PDF válido.") from exc
    if not doc.is_pdf:
        doc.close()
        raise ValueError("El archivo no es un PDF válido.")

    report = Report(kind="pdf", filename=filename or "documento.pdf", size=len(data))

    # Documento cifrado que exige contraseña.
    if doc.needs_pass:
        try:
            authenticated = doc.authenticate("")
        except Exception:
            authenticated = 0
        if not authenticated:
            page_count = 0
            try:
                page_count = doc.page_count
            except Exception:
                pass
            try:
                doc.close()
            except Exception:
                pass
            report.page_count = page_count
            report.stats.update({"analyzed": True, "encrypted": True, "needs_password": True,
                                 "pages": page_count, "findings_by_code": {}})
            report.add(Finding(
                code="pdf_encrypted", category="annotation", severity="medium",
                title="PDF protegido con contraseña",
                detail="El documento está cifrado y pide contraseña de apertura: no se puede leer su contenido "
                       "(texto, capas ocultas ni metadatos) sin ella. Prueba a abrirlo con la contraseña y exportarlo "
                       "de nuevo, o quita la protección antes de analizarlo.",
                evidence={"needs_password": True, "page_count": page_count},
            ))
            report.stats["findings_by_code"] = {"pdf_encrypted": 1}
            return report

    try:
        page_count = doc.page_count
        report.page_count = page_count

        # --- Metadatos y estructura del documento -------------------------
        findings_by_code: dict[str, int] = {}
        try:
            meta = doc.metadata or {}
        except Exception:
            meta = {}
        suspicious_meta: list[str] = []
        for k in ("subject", "keywords"):
            v = (meta.get(k) or "").strip()
            if v and _is_suspicious_metadata(v):
                suspicious_meta.append(f"{k}: {v}")
        if suspicious_meta:
            report.add(Finding(
                code="pdf_metadata_suspicious", category="metadata", severity="info",
                title="Metadatos del PDF con contenido sospechoso",
                detail="El PDF guarda en sus propiedades campos como 'subject' o 'keywords' con texto que parece "
                       "una pista, instrucción o carga oculta. No se ve al leer el documento, pero viaja con el "
                       "archivo y puede influir en quien lo procese. Revisa estos campos antes de compartirlo.",
                text="; ".join(suspicious_meta)[:2000],
                evidence={"metadata": {k: v for k, v in meta.items() if v}},
            ))

        # Archivos adjuntos incrustados.
        try:
            embfiles = list(doc.embfile_names() or [])
        except Exception:
            embfiles = []
        if embfiles:
            report.add(Finding(
                code="pdf_embedded_files", category="metadata", severity="medium",
                title=f"{len(embfiles)} archivo(s) adjunto(s) incrustado(s) en el PDF",
                detail="El PDF lleva archivos adjuntos dentro (no se ven en la página). Pueden contener información "
                       "adicional o instrucciones; ábrelos solo si confías en el documento.",
                text="\n".join(embfiles)[:2000],
                evidence={"files": embfiles},
            ))

        # Capas OCG (Optional Content Groups) apagadas.
        try:
            ocgs = doc.get_ocgs() or {}
        except Exception:
            ocgs = {}
        hidden_ocgs = [info for info in ocgs.values() if isinstance(info, dict) and info.get("on") is False]
        if hidden_ocgs:
            names = [str(info.get("name") or "capa") for info in hidden_ocgs]
            report.add(Finding(
                code="pdf_hidden_ocg_layer", category="hidden_layer", severity="high",
                title=f"{len(hidden_ocgs)} capa(s) opcional(es) desactivada(s) en el PDF",
                detail="El PDF usa capas opcionales (OCG) y algunas están desactivadas: su contenido no se ve ni se extrae "
                       "mientras estén apagadas, pero puede aparecer al activarlas en un lector. LectorPro no puede "
                       "mostrar su texto sin activar la capa, pero sí avisarte de que existe.",
                text="\n".join(f"{info.get('name') or 'capa'} (xref {xref})" for xref, info in ocgs.items()
                               if isinstance(info, dict) and info.get("on") is False)[:2000],
                evidence={"ocgs": [{"xref": xref, **info} for xref, info in ocgs.items() if isinstance(info, dict)]},
            ))

        # --- Páginas -------------------------------------------------------
        extracted_pages: list[str] = []
        visible_pages: list[str] = []
        hidden_pages: list[str] = []
        annotated_pages: list[int] = []
        scanned_pages: list[int] = []
        total_spans = 0
        total_chars = 0

        for idx in range(page_count):
            try:
                page = doc[idx]
            except Exception:
                report.add(Finding(
                    code="pdf_page_unreadable", category="annotation", severity="medium",
                    title=f"No se pudo leer la página {idx + 1}",
                    detail="La página lanza un error al abrirla (posible daño en el PDF).",
                    page=idx + 1,
                ))
                continue
            try:
                info = _analyze_page(page, idx + 1, report, do_pixel=(idx < MAX_PAGES_PIXEL))
            except Exception as exc:  # noqa: BLE001
                report.add(Finding(
                    code="pdf_page_unreadable", category="annotation", severity="medium",
                    title=f"Error analizando la página {idx + 1}",
                    detail=f"No se pudo analizar esta página: {type(exc).__name__}: {exc}",
                    page=idx + 1,
                ))
                continue
            extracted_pages.append(info["extracted"])
            visible_pages.append(info["visible"])
            hidden_pages.append(info["hidden"])
            total_spans += info["span_count"]
            total_chars += info["text_chars"]

            # Anotaciones y campos de formulario con contenido.
            annot_items: list[str] = []
            try:
                for annot in page.annots() or []:
                    atype = annot.type[1] if isinstance(annot.type, (tuple, list)) else str(annot.type)
                    ainfo = annot.info or {}
                    content = (ainfo.get("content") or "").strip()
                    title = (ainfo.get("title") or "").strip()
                    subject = (ainfo.get("subject") or "").strip()
                    if content or subject or title:
                        label = "comentario" if atype in ("Text", "FreeText") else f"anotación {atype}"
                        annot_items.append(
                            f"[{label}{(' de ' + title) if title else ''}] {content or subject or '(sin texto)'}"
                        )
            except Exception:
                pass
            try:
                for widget in page.widgets() or []:
                    val = (widget.field_value or "").strip() if isinstance(widget.field_value, str) else ""
                    name = (widget.field_name or "").strip()
                    if val or name:
                        annot_items.append(f"[campo de formulario '{name or '?'}'] {val or '(vacío)'}")
            except Exception:
                pass
            if annot_items:
                annotated_pages.append(idx + 1)
                report.add(Finding(
                    code="pdf_annotation_text", category="annotation", severity="medium",
                    title=f"{len(annot_items)} anotación(es)/comentario(s) con contenido en la página {idx + 1}",
                    detail="El PDF incluye comentarios, notas o campos de formulario con texto. Algunos visores los ocultan "
                           "por defecto; pueden contener información que no forma parte del texto de la página. "
                           "(Los comentarios de tipo popup no son texto extraíble normal; las notas FreeText sí se dibujan.)",
                    text="\n".join(annot_items)[:MAX_FINDING_TEXT],
                    page=idx + 1,
                    evidence={"items": annot_items[:50]},
                ))

            # Página sin texto extraíble pero con imágenes: probable escaneo.
            if info["span_count"] == 0:
                try:
                    has_images = len(page.get_image_info() or []) > 0
                except Exception:
                    has_images = False
                if has_images:
                    scanned_pages.append(idx + 1)
                    report.add(Finding(
                        code="pdf_no_text_layer", category="visual_extra", severity="info",
                        title=f"Página {idx + 1} sin texto extraíble (parece escaneada)",
                        detail="La página tiene imágenes pero ningún texto extraíble. LectorPro no hace OCR: "
                               "no puede comparar lo que se ve con lo que se copia en páginas escaneadas. "
                               "El texto visible de esa página no se puede copiar tal cual.",
                        page=idx + 1,
                    ))

        report.extracted_text = "\n".join(c for c in extracted_pages if c and c.strip())
        report.visible_text = "\n".join(c for c in visible_pages if c and c.strip())
        report.hidden_text = "\n".join(c for c in hidden_pages if c and c.strip())

        for f in report.findings:
            findings_by_code[f.code] = findings_by_code.get(f.code, 0) + 1

        report.stats.update({
            "analyzed": True,
            "pages": page_count,
            "spans": total_spans,
            "text_chars": total_chars,
            "annotated_pages": annotated_pages,
            "scanned_pages": scanned_pages,
            "pixel_analysis_pages": min(page_count, MAX_PAGES_PIXEL),
            "ocr": False,
            "findings_by_code": findings_by_code,
        })
        return report
    finally:
        try:
            doc.close()
        except Exception:
            pass


def render_page_preview(data: bytes, page_no: int, dpi: int = 96) -> bytes:
    """Renderiza una página (0-based) a JPEG para la vista previa del frontend."""
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise ValueError("No se pudo abrir el PDF para la vista previa.") from exc
    try:
        if doc.needs_pass:
            try:
                authenticated = doc.authenticate("")
            except Exception:
                authenticated = 0
            if not authenticated:
                raise ValueError(
                    "El PDF está protegido con contraseña y no se puede generar la vista previa."
                )
        if page_no < 0 or page_no >= doc.page_count:
            raise ValueError("Página fuera de rango.")
        page = doc[page_no]
        pix = page.get_pixmap(dpi=dpi, alpha=False, annots=True)
        try:
            return pix.tobytes("jpeg", jpg_quality=82)
        except Exception:
            return pix.tobytes("png")
    finally:
        try:
            doc.close()
        except Exception:
            pass
