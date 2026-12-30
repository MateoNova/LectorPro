"""LectorPro — API local para detectar contenido invisible en documentos.

Expone:
  POST /api/analyze/file   -> analiza un PDF, DOCX o TXT subido
  POST /api/analyze/text   -> analiza texto pegado
  GET  /api/preview/{id}   -> vista previa JPEG de una página del PDF analizado
  GET  /api/health         -> comprobación de estado
  GET  /                   -> interfaz web
"""
from __future__ import annotations

import logging
import threading
import uuid
from collections import OrderedDict
from pathlib import Path

import pymupdf
from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from app.analyzers import analyze_docx, analyze_pdf, analyze_text, render_page_preview
from app.models import Report

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("lectorpro")

BASE_DIR = Path(__file__).resolve().parent.parent
WEB_DIR = BASE_DIR / "web"
SAMPLES_DIR = BASE_DIR / "samples"

MAX_UPLOAD_BYTES = 25 * 1024 * 1024  # 25 MB
MAX_TEXT_CHARS = 2_000_000
PREVIEW_DPI = 96
PREVIEW_CACHE_SIZE = 6

TEXT_EXTENSIONS = {".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".log", ".text", ".yaml", ".yml"}


class PreviewStore:
    """Pequeña caché en memoria de los bytes de los últimos PDF analizados."""

    def __init__(self, max_items: int = PREVIEW_CACHE_SIZE) -> None:
        self._items: OrderedDict[str, tuple[bytes, int]] = OrderedDict()
        self._lock = threading.Lock()
        self._max = max_items

    def put(self, data: bytes, page_count: int) -> str:
        pid = uuid.uuid4().hex
        with self._lock:
            self._items[pid] = (data, page_count)
            self._items.move_to_end(pid)
            while len(self._items) > self._max:
                self._items.popitem(last=False)
        return pid

    def get(self, pid: str) -> tuple[bytes, int] | None:
        with self._lock:
            item = self._items.get(pid)
            if item is None:
                return None
            self._items.move_to_end(pid)
            return item

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


previews = PreviewStore()

app = FastAPI(
    title="LectorPro",
    description="Detector local de contenido invisible en PDF, DOCX y texto pegado.",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


class TextRequest(BaseModel):
    text: str = Field(default="", max_length=MAX_TEXT_CHARS, description="Texto pegado a analizar")
    filename: str = Field(default="", max_length=300)


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": message})


def _is_docx_zip(data: bytes) -> bool:
    """Comprueba si unos bytes ZIP contienen `word/document.xml`."""
    if not data.startswith(b"PK"):
        return False
    import io
    import zipfile

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as zf:
            return "word/document.xml" in zf.namelist()
    except Exception:
        return False


def _decode_text_bytes(data: bytes) -> str | None:
    """Intenta decodificar bytes como texto; devuelve None si parece binario."""
    if not data:
        return ""
    # Un archivo con muchos NUL es binario, no texto.
    sample = data[:4096]
    if sample.count(b"\x00") > max(2, len(sample) // 50):
        # UTF-16 tiene NUL frecuentes: probar primero con BOM.
        if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
            try:
                return data.decode("utf-16")
            except Exception:
                return None
        return None
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def _looks_like_text(data: bytes) -> bool:
    """True si el contenido parece texto legible (para extensiones desconocidas)."""
    try:
        text = _decode_text_bytes(data)
    except Exception:
        return False
    if not text:
        return False
    # Proporción de caracteres de control (excepto tabulador, salto de línea y CR).
    printable = sum(1 for ch in text[:2048] if ch.isprintable() or ch in "\n\r\t")
    return printable / max(1, len(text[:2048])) > 0.9


def _pdf_stats(report: Report, data: bytes) -> None:
    """Añade a `stats` la información de vistas previas que usa el frontend."""
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception:
        return
    try:
        page_count = doc.page_count
        sizes: list[list[float]] = []
        if not doc.needs_pass:
            for p in doc:
                sizes.append([round(p.rect.width, 2), round(p.rect.height, 2)])
    except Exception:
        sizes = []
        page_count = report.page_count or 0
    finally:
        try:
            doc.close()
        except Exception:
            pass
    page_count = report.page_count or page_count
    if not page_count:
        return
    pid = previews.put(data, page_count)
    report.stats["preview_id"] = pid
    report.stats["preview_pages"] = page_count
    report.stats["page_size"] = sizes
    report.stats["preview_dpi"] = PREVIEW_DPI


def _safe_report(report: Report) -> dict:
    d = report.to_dict()
    # Garantiza tipos JSON seguros (sin sets/tuplas extrañas).
    d["stats"].setdefault("analyzed", True)
    return d


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "version": app.version}


@app.get("/favicon.ico")
def favicon() -> Response:
    return Response(status_code=204)


@app.post("/api/analyze/file")
async def analyze_file(file: UploadFile = File(...)) -> JSONResponse:
    filename = (file.filename or "").strip()
    if not filename:
        return _error(422, "El archivo no tiene nombre.")

    data = await file.read(MAX_UPLOAD_BYTES + 1)
    if len(data) > MAX_UPLOAD_BYTES:
        return _error(413, "El archivo supera el límite de 25 MB.")
    if not data:
        return _error(422, "El archivo está vacío.")

    ext = Path(filename).suffix.lower()
    report: Report | None = None
    try:
        if ext == ".doc":
            return _error(415, "El formato .doc antiguo no está soportado. Guarda el documento como .docx o .pdf y vuelve a intentarlo.")
        if ext == ".pdf" or data[:5] == b"%PDF-":
            report = analyze_pdf(data, filename)
            _pdf_stats(report, data)
        elif ext == ".docx":
            if not _is_docx_zip(data):
                return _error(422, "El archivo no es un DOCX válido (no contiene word/document.xml).")
            report = analyze_docx(data, filename)
        elif _is_docx_zip(data):
            report = analyze_docx(data, filename)
        elif ext in TEXT_EXTENSIONS or _looks_like_text(data):
            text = _decode_text_bytes(data)
            if text is None:
                return _error(422, "No se pudo leer el archivo como texto. Prueba con PDF, DOCX o TXT.")
            report = analyze_text(text, filename)
        else:
            return _error(415, "Formato no soportado. LectorPro admite PDF, DOCX y archivos de texto (.txt, .md, .csv, .json...).")
    except ValueError as exc:
        return _error(422, f"No se pudo analizar el archivo: {exc}")
    except Exception as exc:  # noqa: BLE001
        logger.exception("Error analizando %s", filename)
        return _error(500, f"Error inesperado al analizar el archivo: {type(exc).__name__}: {exc}")

    return JSONResponse(content=_safe_report(report))


@app.post("/api/analyze/text")
def analyze_pasted_text(req: TextRequest) -> JSONResponse:
    if not req.text or not req.text.strip():
        return _error(422, "El texto está vacío.")
    try:
        report = analyze_text(req.text, req.filename or "texto pegado")
    except ValueError as exc:
        return _error(422, f"No se pudo analizar el texto: {exc}")
    except Exception as exc:  # noqa: BLE001
        logger.exception("Error analizando texto pegado")
        return _error(500, f"Error inesperado al analizar el texto: {type(exc).__name__}: {exc}")
    return JSONResponse(content=_safe_report(report))


@app.get("/api/preview/{preview_id}")
def preview(preview_id: str, page: int = Query(1, ge=1)) -> Response:
    """Devuelve la vista previa de una página. `page` es 1-based (1..N)."""
    item = previews.get(preview_id)
    if item is None:
        return _error(404, "La vista previa ya no está disponible. Vuelve a analizar el documento.")
    data, page_count = item
    if page > page_count:
        return _error(404, "La página solicitada no existe.")
    try:
        img = render_page_preview(data, page - 1, dpi=PREVIEW_DPI)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Error generando vista previa")
        return _error(500, f"No se pudo generar la vista previa: {exc}")
    media_type = "image/png" if img[:4] == b"\x89PNG" else "image/jpeg"
    return Response(
        content=img,
        media_type=media_type,
        headers={"Cache-Control": "private, max-age=300"},
    )


# --- Archivos estáticos -----------------------------------------------------
if WEB_DIR.is_dir():
    app.mount("/web", StaticFiles(directory=str(WEB_DIR)), name="web")
if SAMPLES_DIR.is_dir():
    app.mount("/samples", StaticFiles(directory=str(SAMPLES_DIR)), name="samples")


@app.get("/")
def index() -> Response:
    index_file = WEB_DIR / "index.html"
    if not index_file.is_file():
        return _error(503, "La interfaz web todavía no está instalada.")
    return FileResponse(str(index_file), media_type="text/html; charset=utf-8")


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


if __name__ == "__main__":  # pragma: no cover
    import uvicorn

    uvicorn.run("app.main:app", host="127.0.0.1", port=8770, reload=False)
