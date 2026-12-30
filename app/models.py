"""LectorPro — modelo de datos y contrato de hallazgos.

La idea central: comparar lo que un humano *ve* (renderizando la página / el
aspecto normal del documento) con lo que un programa *extrae* (copiar texto,
`pdftotext`, pegar en un LLM). Todo lo que esté en la extracción pero no en lo
visual —o en una capa que el ojo no percibe— es un "contenido invisible".
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any, Optional


# Categorías de hallazgo. Las tres primeras son las más críticas para el caso
# "copio el texto y aparece x+y": capa 0 / contrast / off-page.
CATEGORIES: dict[str, dict[str, str]] = {
    "hidden_layer": {
        "label": "Capa oculta (render mode 3 / invisible)",
        "severity": "critical",
    },
    "low_contrast": {
        "label": "Contraste muy bajo / texto del color del fondo",
        "severity": "critical",
    },
    "tiny_text": {
        "label": "Texto microscópico",
        "severity": "high",
    },
    "off_page": {
        "label": "Texto fuera de la página visible",
        "severity": "high",
    },
    "behind_image": {
        "label": "Texto tapado por una imagen",
        "severity": "critical",
    },
    "overprint": {
        "label": "Texto superpuesto / garabateado",
        "severity": "high",
    },
    "invisible_unicode": {
        "label": "Caracteres Unicode invisibles",
        "severity": "high",
    },
    "whitespace_trick": {
        "label": "Espacios en blanco / sangrías anómalas",
        "severity": "medium",
    },
    "bidi_trick": {
        "label": "Control bidi / engaño de dirección de texto",
        "severity": "high",
    },
    "tag_characters": {
        "label": "Caracteres Unicode de etiquetas (datos ocultos)",
        "severity": "high",
    },
    "docx_hidden": {
        "label": "Texto oculto en DOCX (vanish / color / marca de agua)",
        "severity": "critical",
    },
    "annotation": {
        "label": "Anotaciones / comentarios con contenido",
        "severity": "medium",
    },
    "metadata": {
        "label": "Metadatos o datos adjuntos",
        "severity": "info",
    },
    "visual_extra": {
        "label": "Texto visible que la extracción no ve",
        "severity": "info",
    },
}

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}


@dataclass
class Finding:
    """Un hallazgo concreto. `code` es un identificador estable para tests."""

    code: str
    category: str
    severity: str
    title: str
    detail: str = ""
    text: str = ""
    page: Optional[int] = None
    location: Optional[dict[str, Any]] = None
    evidence: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["category_label"] = CATEGORIES.get(self.category, {}).get("label", self.category)
        return d


@dataclass
class TextSpan:
    """Fragmento de texto con su posición (para el informe visual)."""

    text: str
    page: int
    bbox: list[float]
    hidden: bool = False
    color: Optional[str] = None
    size: Optional[float] = None
    opacity: Optional[float] = None
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Report:
    kind: str  # "pdf" | "docx" | "text"
    filename: str = ""
    size: int = 0
    page_count: int = 0
    # Texto "visible" (lo que debería ver un humano al copiar con normalidad)
    visible_text: str = ""
    # Texto completo extraído (incluye capas invisibles)
    extracted_text: str = ""
    # Sólo la parte del texto extraído que no es visible
    hidden_text: str = ""
    # Texto que se ve pero no se extrae (p. ej. texto rasterizado)
    visual_only_text: str = ""
    findings: list[Finding] = field(default_factory=list)
    spans: list[TextSpan] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)

    def add(self, f: Finding) -> None:
        self.findings.append(f)

    def sorted_findings(self) -> list[Finding]:
        return sorted(
            self.findings,
            key=lambda f: (
                SEVERITY_ORDER.get(f.severity, 9),
                f.page if f.page is not None else 0,
                f.code,
            ),
        )

    def summary(self) -> dict[str, Any]:
        counts: dict[str, int] = {}
        for f in self.findings:
            counts[f.severity] = counts.get(f.severity, 0) + 1
        critical = counts.get("critical", 0)
        high = counts.get("high", 0)
        if critical:
            risk = "critical"
        elif high:
            risk = "high"
        elif self.findings:
            risk = "medium"
        else:
            risk = "clean"
        return {
            "risk": risk,
            "counts": counts,
            "total": len(self.findings),
            "has_hidden_text": bool(self.hidden_text.strip()),
            "hidden_chars": len(self.hidden_text),
            "visible_chars": len(self.visible_text),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "filename": self.filename,
            "size": self.size,
            "page_count": self.page_count,
            "visible_text": self.visible_text,
            "extracted_text": self.extracted_text,
            "hidden_text": self.hidden_text,
            "visual_only_text": self.visual_only_text,
            "findings": [f.to_dict() for f in self.sorted_findings()],
            "spans": [s.to_dict() for s in self.spans],
            "stats": self.stats,
            "summary": self.summary(),
        }
