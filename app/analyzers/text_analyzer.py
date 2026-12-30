"""Analizador de texto pegado / archivos de texto plano.

Busca caracteres Unicode invisibles, controles bidi, caracteres de etiqueta
(ASCII smuggling) y espacios anómalos: trucos que hacen que un texto "se vea"
normal pero que al copiarlo o pasarlo a una IA contenga contenido adicional.
"""
from __future__ import annotations

import re
import unicodedata
from collections import Counter
from typing import Iterable

from app.models import Finding, Report, TextSpan

# --- Tablas de caracteres ------------------------------------------------------

# Caracteres que no se dibujan (o apenas) pero que viajan en el texto copiado.
INVISIBLE_CHARS: dict[int, str] = {
    0x00AD: "SOFT HYPHEN",
    0x034F: "COMBINING GRAPHEME JOINER",
    0x061C: "ARABIC LETTER MARK (ALM)",
    0x115F: "HANGUL CHOSEONG FILLER",
    0x1160: "HANGUL JUNGSEONG FILLER",
    0x17B4: "KHMER VOWEL INHERENT AQ",
    0x17B5: "KHMER VOWEL INHERENT AA",
    0x180B: "MONGOLIAN FREE VARIATION SELECTOR ONE",
    0x180C: "MONGOLIAN FREE VARIATION SELECTOR TWO",
    0x180D: "MONGOLIAN FREE VARIATION SELECTOR THREE",
    0x180E: "MONGOLIAN VOWEL SEPARATOR",
    0x200B: "ZERO WIDTH SPACE",
    0x200C: "ZERO WIDTH NON-JOINER",
    0x200D: "ZERO WIDTH JOINER",
    0x200E: "LEFT-TO-RIGHT MARK",
    0x200F: "RIGHT-TO-LEFT MARK",
    0x202A: "LEFT-TO-RIGHT EMBEDDING",
    0x202B: "RIGHT-TO-LEFT EMBEDDING",
    0x202C: "POP DIRECTIONAL FORMATTING",
    0x202D: "LEFT-TO-RIGHT OVERRIDE",
    0x202E: "RIGHT-TO-LEFT OVERRIDE",
    0x2060: "WORD JOINER",
    0x2061: "FUNCTION APPLICATION",
    0x2062: "INVISIBLE TIMES",
    0x2063: "INVISIBLE SEPARATOR",
    0x2064: "INVISIBLE PLUS",
    0x2066: "LEFT-TO-RIGHT ISOLATE",
    0x2067: "RIGHT-TO-LEFT ISOLATE",
    0x2068: "FIRST STRONG ISOLATE",
    0x2069: "POP DIRECTIONAL ISOLATE",
    0x3164: "HANGUL FILLER",
    0xFEFF: "ZERO WIDTH NO-BREAK SPACE / BOM",
    0xFFA0: "HALFWIDTH HANGUL FILLER",
}

BIDI_CHARS = {
    0x061C, 0x200E, 0x200F,
    0x202A, 0x202B, 0x202C, 0x202D, 0x202E,
    0x2066, 0x2067, 0x2068, 0x2069,
}

# Espacios "raros" que se ven (o casi) pero no son el espacio normal.
TRICKY_SPACES: dict[int, str] = {
    0x00A0: "NO-BREAK SPACE",
    0x1680: "OGHAM SPACE MARK",
    0x2000: "EN QUAD",
    0x2001: "EM QUAD",
    0x2002: "EN SPACE",
    0x2003: "EM SPACE",
    0x2004: "THREE-PER-EM SPACE",
    0x2005: "FOUR-PER-EM SPACE",
    0x2006: "SIX-PER-EM SPACE",
    0x2007: "FIGURE SPACE",
    0x2008: "PUNCTUATION SPACE",
    0x2009: "THIN SPACE",
    0x200A: "HAIR SPACE",
    0x202F: "NARROW NO-BREAK SPACE",
    0x205F: "MEDIUM MATHEMATICAL SPACE",
    0x3000: "IDEOGRAPHIC SPACE",
}

TAG_START, TAG_END = 0xE0000, 0xE007F
VARIATION_SELECTORS = set(range(0xFE00, 0xFE10)) | set(range(0xE0100, 0xE01F0))


def is_tag_char(ch: str) -> bool:
    return TAG_START <= ord(ch) <= TAG_END


def is_invisible(ch: str) -> bool:
    cp = ord(ch)
    return cp in INVISIBLE_CHARS or is_tag_char(ch) or cp in VARIATION_SELECTORS


def is_bidi(ch: str) -> bool:
    return ord(ch) in BIDI_CHARS


def decode_tag_message(chars: Iterable[str]) -> str:
    """Decodifica una secuencia de caracteres de etiqueta Unicode a ASCII."""
    out: list[str] = []
    for ch in chars:
        cp = ord(ch)
        if 0xE0020 <= cp <= 0xE007E:
            out.append(chr(cp - 0xE0000))
        elif cp == 0xE0001:
            out.append(" [LANGUAGE TAG] ")
        elif cp == 0xE007F:
            out.append(" [CANCEL TAG] ")
    return "".join(out).strip()


def annotate(text: str) -> str:
    """Representación visible de un texto: sustituye invisibles por [U+XXXX]."""
    out: list[str] = []
    for ch in text:
        cp = ord(ch)
        if cp in INVISIBLE_CHARS or is_tag_char(ch) or cp in VARIATION_SELECTORS:
            name = INVISIBLE_CHARS.get(cp) or ("UNICODE TAG" if is_tag_char(ch) else "VARIATION SELECTOR")
            out.append(f"[U+{cp:04X} {name}]")
        else:
            out.append(ch)
    return "".join(out)


def strip_invisibles(text: str) -> str:
    """Quita invisibles y controles bidi para obtener el texto 'visible'."""
    return "".join(ch for ch in text if not is_invisible(ch) and not is_bidi(ch))


def _codepoint_name(cp: int) -> str:
    if cp in INVISIBLE_CHARS:
        return INVISIBLE_CHARS[cp]
    if cp in TRICKY_SPACES:
        return TRICKY_SPACES[cp]
    try:
        return unicodedata.name(chr(cp))
    except ValueError:
        return "UNKNOWN"


def _line_col(text: str, pos: int) -> tuple[int, int]:
    """Devuelve (línea 1-based, columna 1-based) de una posición en el texto."""
    line = text.count("\n", 0, pos) + 1
    last_nl = text.rfind("\n", 0, pos)
    col = pos - last_nl
    return line, col


def _build_visible(text: str) -> str:
    """Texto que se ve: sin invisibles, sin bidi y con espacios raros normalizados."""
    out: list[str] = []
    for ch in text:
        if is_invisible(ch) or is_bidi(ch):
            continue
        cp = ord(ch)
        if cp in TRICKY_SPACES:
            out.append(" ")
        else:
            out.append(ch)
    return "".join(out)


def _build_hidden(text: str) -> str:
    """Solo el texto 'oculto': líneas con invisibles/bidi/tags (anotadas) y
    líneas con espacios anómalos. No incluye el texto visible normal."""
    out: list[str] = []
    for line in text.splitlines():
        if any(is_invisible(ch) or is_bidi(ch) for ch in line):
            out.append(annotate(line))
        elif re.search(r"[ \t]{4,}", line) or re.search(r"[ \t]{3,}$", line):
            annotated = re.sub(r"[ ]{4,}", lambda m: f"[{len(m.group(0))} espacios]", line)
            annotated = re.sub(r"\t{2,}", lambda m: f"[{len(m.group(0))} tabuladores]", annotated)
            annotated = re.sub(r"([ \t]{3,})$", lambda m: f"[{len(m.group(0))} espacios finales]", annotated)
            out.append(annotated)
    return "\n".join(out)


# --- Detectores ----------------------------------------------------------------

def _suspicious_variation_selectors(text: str) -> bool:
    """True si los selectores de variación forman un posible canal encubierto.

    Un VS16 suelto es normal (presentación de emoji); en cambio, los selectores
    del bloque suplementario (U+E0100–U+E01EF) no tienen uso visible legítimo y
    una racha larga de selectores se usa para esconder datos (esteganografía).
    """
    vs = sum(1 for ch in text if ord(ch) in VARIATION_SELECTORS)
    if vs == 0:
        return False
    if any(0xE0100 <= ord(ch) <= 0xE01EF for ch in text):
        return True
    return vs >= 8


def _detect_invisible(text: str, report: Report) -> None:
    counts: Counter[int] = Counter()
    positions: dict[int, list[int]] = {}
    flag_variation = _suspicious_variation_selectors(text)
    for i, ch in enumerate(text):
        cp = ord(ch)
        if cp in INVISIBLE_CHARS and cp not in BIDI_CHARS:
            counts[cp] += 1
            positions.setdefault(cp, []).append(i)
        elif flag_variation and cp in VARIATION_SELECTORS:
            counts[cp] += 1
            positions.setdefault(cp, []).append(i)
    total = sum(counts.values())
    if not total:
        return
    detail_parts = [f"U+{cp:04X} {_codepoint_name(cp)} x{n}" for cp, n in counts.most_common()]
    # Búsqueda de zonas con concentración de invisibles (posible payload).
    max_run = 0
    cur = 0
    for ch in text:
        invisible_here = (ord(ch) in INVISIBLE_CHARS and ord(ch) not in BIDI_CHARS) or (
            flag_variation and ord(ch) in VARIATION_SELECTORS
        )
        if invisible_here:
            cur += 1
            max_run = max(max_run, cur)
        else:
            cur = 0

    severity = "critical" if max_run >= 20 or total >= 40 else "high"
    report.add(
        Finding(
            code="text_invisible_unicode",
            category="invisible_unicode",
            severity=severity,
            title=f"{total} carácter(es) invisible(s) en el texto",
            detail=(
                "Se han encontrado caracteres Unicode que no se ven pero que se copian con el texto: "
                + "; ".join(detail_parts)
                + (f". Mayor racha seguida: {max_run} caracteres invisibles." if max_run >= 3 else ".")
            ),
            text=annotate(text),
            evidence={
                "counts": {f"U+{cp:04X}": {"name": _codepoint_name(cp), "count": n} for cp, n in counts.most_common()},
                "total": total,
                "max_run": max_run,
                "positions": {f"U+{cp:04X}": positions[cp][:20] for cp in counts},
            },
        )
    )


def _detect_bidi(text: str, report: Report) -> None:
    found = [(i, ch) for i, ch in enumerate(text) if is_bidi(ch)]
    if not found:
        return
    counts: Counter[int] = Counter(ord(ch) for _, ch in found)
    rlo = counts.get(0x202E, 0) + counts.get(0x202B, 0) + counts.get(0x2067, 0)
    contexts: list[dict] = []
    for pos, ch in found[:20]:
        line, col = _line_col(text, pos)
        start, end = max(0, pos - 25), min(len(text), pos + 35)
        contexts.append({"pos": pos, "line": line, "col": col, "char": f"U+{ord(ch):04X}",
                         "name": _codepoint_name(ord(ch)), "context": repr(text[start:end])})
    severity = "critical" if rlo else "high"
    report.add(
        Finding(
            code="text_bidi_controls",
            category="bidi_trick",
            severity=severity,
            title=f"{len(found)} control(es) de dirección de texto (bidi)",
            detail=(
                "Hay caracteres de control bidi que pueden hacer que el texto se lea en un orden distinto del que se copia. "
                + "Con RLO (U+202E) se puede mostrar un texto completamente diferente al real. "
                + "Recuento: " + ", ".join(f"U+{cp:04X} {_codepoint_name(cp)} x{n}" for cp, n in counts.most_common())
            ),
            text=annotate(text),
            evidence={"counts": {f"U+{cp:04X}": n for cp, n in counts.items()}, "contexts": contexts, "dangerous_override": rlo},
        )
    )


def _detect_tags(text: str, report: Report) -> None:
    runs: list[tuple[int, int, str]] = []
    cur: list[str] = []
    start = -1
    for i, ch in enumerate(text):
        if is_tag_char(ch):
            if not cur:
                start = i
            cur.append(ch)
        else:
            if cur:
                runs.append((start, i, "".join(cur)))
                cur = []
    if cur:
        runs.append((start, len(text), "".join(cur)))
    if not runs:
        return
    total = sum(len(r[2]) for r in runs)
    decoded = [decode_tag_message(r[2]) for r in runs]
    decoded_nonempty = [d for d in decoded if d]
    report.add(
        Finding(
            code="text_unicode_tag_payload",
            category="tag_characters",
            severity="critical",
            title=f"Mensaje oculto en caracteres de etiqueta Unicode ({total} caracteres)",
            detail=(
                "El texto contiene caracteres del bloque Unicode Tags (U+E0000–U+E007F), que no se ven pero codifican ASCII. "
                "Es el truco conocido como 'ASCII smuggling': el mensaje puede pasar desapercibido al ojo humano pero viaja al copiar."
                + (f" Mensaje decodificado: “{decoded_nonempty[0][:200]}”" if decoded_nonempty else "")
            ),
            text="\n".join(f"[{d or '(vacío)'}]" for d in decoded),
            evidence={
                "runs": [{"start": s, "end": e, "count": len(r), "decoded": d} for (s, e, r), d in zip(runs, decoded)],
                "decoded": decoded_nonempty,
                "total": total,
            },
        )
    )


def _detect_spaces(text: str, report: Report) -> None:
    findings: list[dict] = []
    # Tandas de espacios ASCII (>= 4) o tabulaciones (>= 2).
    for m in re.finditer(r"[ ]{4,}", text):
        line, col = _line_col(text, m.start())
        findings.append({"kind": "space_run", "line": line, "col": col, "length": len(m.group(0)),
                         "context": repr(text[max(0, m.start() - 15):m.end() + 15])})
    for m in re.finditer(r"\t{2,}", text):
        line, col = _line_col(text, m.start())
        findings.append({"kind": "tab_run", "line": line, "col": col, "length": len(m.group(0))})
    # Espacios al final de línea (>= 3).
    for m in re.finditer(r"[ \t]{3,}(?=\r?$)", text, re.MULTILINE):
        line, col = _line_col(text, m.start())
        findings.append({"kind": "trailing_spaces", "line": line, "col": col, "length": len(m.group(0))})

    # Espacios "raros" (NBSP, en/em, hair, etc.).
    tricky_counts: Counter[int] = Counter()
    tricky_positions: list[dict] = []
    for i, ch in enumerate(text):
        cp = ord(ch)
        if cp in TRICKY_SPACES:
            tricky_counts[cp] += 1
            if len(tricky_positions) < 30:
                line, col = _line_col(text, i)
                tricky_positions.append({"line": line, "col": col, "char": f"U+{cp:04X}", "name": TRICKY_SPACES[cp]})

    if not findings and not tricky_counts:
        return
    severity = "medium"
    parts = []
    if findings:
        parts.append(f"{len(findings)} racha(s) de espacios/tabuladores anómalos")
    for cp, n in tricky_counts.most_common():
        parts.append(f"U+{cp:04X} {TRICKY_SPACES[cp]} x{n}")
    # Señal fuerte: espacios usados para alinear/ocultar una palabra tras un "hueco".
    detail = " · ".join(parts) + ". Los espacios extra también viajan al copiar y pueden usarse para alinear texto engañosamente."
    if any(f["kind"] == "space_run" and f["length"] >= 20 for f in findings):
        severity = "high"
    report.add(
        Finding(
            code="text_whitespace_trick",
            category="whitespace_trick",
            severity=severity,
            title="Espacios en blanco anómalos",
            detail=detail,
            text="\n".join(
                f"línea {f['line']}, col {f['col']}: {f['kind']} de {f['length']} {f.get('context', '')}".strip()
                for f in findings[:20]
            ),
            evidence={
                "runs": findings[:50],
                "tricky_spaces": {f"U+{cp:04X}": {"name": TRICKY_SPACES[cp], "count": n} for cp, n in tricky_counts.items()},
                "tricky_positions": tricky_positions,
            },
        )
    )


def _make_spans(text: str, report: Report) -> None:
    """Spans (sin bbox) para resaltar líneas/posiciones con contenido invisible."""
    spans: list[TextSpan] = []
    # Línea a línea: marcamos como hidden las líneas con invisibles/bidi/tags.
    for ln in text.splitlines():
        visible = strip_invisibles(ln)
        hidden_flag = any(is_invisible(c) or is_bidi(c) for c in ln)
        if hidden_flag and visible.strip():
            spans.append(TextSpan(text=visible, page=0, bbox=[], hidden=True,
                                  reason="Línea con caracteres invisibles"))
    report.spans = spans[:300]


def analyze_text(text: str, filename: str = "") -> Report:
    """Analiza un texto pegado o un archivo de texto plano."""
    if text is None:
        text = ""
    report = Report(kind="text", filename=filename or "texto pegado", size=len(text.encode("utf-8")))
    report.extracted_text = text
    report.visible_text = _build_visible(text)

    _detect_tags(text, report)
    _detect_invisible(text, report)
    _detect_bidi(text, report)
    _detect_spaces(text, report)
    _make_spans(text, report)
    report.hidden_text = _build_hidden(text)

    report.stats.update(
        {
            "analyzed": True,
            "chars": len(text),
            "lines": (text.count("\n") + 1) if text else 0,
            "invisible_count": sum(
                1 for ch in text if is_invisible(ch) and not is_tag_char(ch) and not is_bidi(ch)
            ),
            "bidi_count": sum(1 for ch in text if is_bidi(ch)),
            "tag_count": sum(1 for ch in text if is_tag_char(ch)),
            "tricky_space_count": sum(1 for ch in text if ord(ch) in TRICKY_SPACES),
            "findings_by_code": _findings_by_code(report),
        }
    )
    return report


def _findings_by_code(report: Report) -> dict[str, int]:
    out: dict[str, int] = {}
    for f in report.findings:
        out[f.code] = out.get(f.code, 0) + 1
    return out
