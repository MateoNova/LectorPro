# LectorPro — contrato de módulos (para trabajo en paralelo)

App local: FastAPI (`app/main.py`) + web estática (`web/`). No usa CDNs ni servicios externos.

## Modelo de datos `app/models.py` (NO modificar sin avisar al lead)

- `Finding`: `code`, `category`, `severity` (`critical|high|medium|low|info`), `title`, `detail`, `text`, `page`, `location` (dict libre), `evidence` (dict libre).
- `TextSpan`: `text`, `page`, `bbox` (`[x0,y0,x1,y1]` en puntos PDF o `None` para DOCX/texto), `hidden` (bool), `color`, `size`, `opacity`, `reason`.
- `Report`: `kind` (`pdf|docx|text`), `filename`, `size`, `page_count`, `visible_text`, `extracted_text`, `hidden_text`, `visual_only_text`, `findings`, `spans`, `stats`.
- Categorías existentes en `CATEGORIES` (`models.py`): `hidden_layer`, `low_contrast`, `tiny_text`, `off_page`, `behind_image`, `overprint`, `invisible_unicode`, `whitespace_trick`, `bidi_trick`, `tag_characters`, `docx_hidden`, `annotation`, `metadata`, `visual_extra`.

## Firma de cada analizador

```python
# app/analyzers/pdf_analyzer.py
def analyze_pdf(data: bytes, filename: str = "") -> Report: ...

# app/analyzers/docx_analyzer.py
def analyze_docx(data: bytes, filename: str = "") -> Report: ...

# app/analyzers/text_analyzer.py
def analyze_text(text: str, filename: str = "") -> Report: ...
```

Cada uno rellena: `extracted_text`, `visible_text`, `hidden_text`, `findings`, `spans`, `page_count`, `stats`, `size`.
- `hidden_text`: concatenación (por página/línea) de lo extraíble que NO es visible, con suficiente decoración legible en `Findings[].text` y `evidence`.
- `visible_text`: lo que un humano vería/esperaría al copiar.
- `stats`: incluir al menos `{"analyzed": True}`; libre para extras (`findings_by_code`, etc.).

## API (ya definida por el lead en `app/main.py`, no la toquéis)

- `POST /api/analyze/file` (multipart `file`) → JSON del Report.
- `POST /api/analyze/text` (JSON `{"text": "..."}`) → JSON del Report.
- `GET /api/health` → `{"ok": true}`.
- `GET /api/preview/{id}` → bytes JPEG de vista previa (sólo PDF; el lead lo conecta al PDF analyzer, exponer `render_page_preview(page, dpi)` en `pdf_analyzer` si queréis).
- Estático: `GET /` sirve `web/index.html`; `/web/*` sirve el resto.

## Frontend `web/` (sólo HTML/CSS/JS puro, sin frameworks ni CDN)

- Arrastrar y soltar / seleccionar PDF, DOCX o `.txt`, o pegar texto en un textarea → llamar a `/api/analyze/{file,text}`.
- Mostrar: veredicto (riesgo), resumen de hallazgos agrupados por severidad, lista de hallazgos con texto en `code`, pestañas `Lo que se ve`, `Lo que se extrae/copia`, `Invisible`, vista previa de PDF por página (pide `/api/preview/0`... si están disponibles en el report `stats.pages_preview`), y nota honesta de limitaciones.
- Tono en español, interfaz limpia, responsive. Debe funcionar abriendo `http://127.0.0.1:8765`.

## Reglas

- Python 3.10, dependencias ya instaladas: `pymupdf` (import `pymupdf`), `python-docx`, `fastapi`, `uvicorn`, `python-multipart`, `pytest`, `httpx`, `pillow`.
- No levantar servidores en `:8765` desde los subagentes (el lead lo hará). Probar importando directamente los módulos con pytest.
- Añadir tests propios en `tests/test_*.py` y ejecutarlos con `python -m pytest -q`.
- Escribir en español los mensajes de usuario; código e identificadores en inglés.
- Cada cual sólo escribe en sus ficheros asignados. Si necesitáis un cambio en `app/models.py`, decidlo al lead por mensaje.
