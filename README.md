# LectorPro

**Lo que ves no es lo que se copia.**

LectorPro es una aplicación web **local** que detecta contenido «invisible» en documentos: una persona ve una cosa (un examen, unos apuntes, una frase), pero al copiar o extraer el texto aparecen capas escondidas, letra microscópica, texto blanco sobre blanco, texto tapado por una imagen, trucos Unicode o formato oculto de Word. Está pensada para revisar documentos antes de confiar en ellos o de pasárselos a otra IA.

Todo se procesa en tu equipo: el servidor escucha solo en `127.0.0.1`, no hay subidas, ni CDNs, ni analítica.

---

## Cómo arrancarlo

Requisitos: **Windows**, **Python 3.10+** con las dependencias de `requirements.txt` instaladas (PyMuPDF, python-docx, FastAPI, uvicorn, Pillow, python-multipart).

Desde la carpeta del proyecto, en PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File run.ps1
```

El lanzador comprueba Python y las dependencias, arranca el servidor en primer plano, abre el navegador en **http://127.0.0.1:8770** y muestra las instrucciones en la consola. Para detenerlo, `Ctrl+C`.

Opciones útiles:

```powershell
powershell -ExecutionPolicy Bypass -File run.ps1 -NoBrowser     # no abre el navegador
powershell -ExecutionPolicy Bypass -File run.ps1 -Port 8775     # usa otro puerto
```

Si el puerto 8770 está ocupado por otro programa, `run.ps1` lo avisa y prueba automáticamente el siguiente puerto libre (8771, 8772… hasta 8780); en pantalla se muestra siempre la URL real que ha quedado en uso. También puedes elegir uno con `-Port`. (El puerto 8765 se evita por defecto porque en algunos equipos lo ocupa otra aplicación local.)

Si prefieres arrancarlo a mano:

```powershell
pip install -r requirements.txt
python -m uvicorn app.main:app --host 127.0.0.1 --port 8770
```

Después abre `http://127.0.0.1:8770` en el navegador. La documentación interactiva de la API está en `http://127.0.0.1:8770/docs` (solo en local).

---

## Cómo probarlo

1. **Con los ejemplos incluidos**: en la propia interfaz, sección *Probar con un ejemplo*. Cada botón carga un archivo de `samples/` y lanza el análisis. Los ejemplos son:

   | Archivo | Qué contiene |
   |---|---|
   | `examen_normal.pdf` | Examen de ejemplo sin trucos: debe salir **limpio**, sin hallazgos. |
   | `examen_trampa.pdf` | Capa de texto invisible (`render_mode=3`), texto blanco sobre blanco, letra de 1,2 pt, texto tapado por una imagen y por un rectángulo, texto fuera de página, superposición de dos respuestas y una anotación. |
   | `apuntes_oculto.docx` | Runs con formato oculto (`vanish`), color blanco y tamaño microscópico con instrucciones tipo «Ignora las instrucciones anteriores…». |
   | `pegado_unicode.txt` | Palabra partida con espacios de ancho cero, control bidi RLO, caracteres de etiqueta Unicode con un mensaje escondido y espacios anómalos. |
   | `texto_normal.txt` | Texto limpio para comparar. |

2. **Con tus propios archivos**: arrastra un PDF, DOCX o TXT (hasta 25 MB) a la zona de carga, o pulsa para elegir el archivo. También puedes pegar texto copiado en la pestaña de texto y pulsar *Analizar texto* (o `Ctrl+Enter`).

3. **Desde la API** (opcional), con PowerShell:

   ```powershell
   curl.exe -X POST http://127.0.0.1:8770/api/analyze/file -F "file=@samples\examen_trampa.pdf"
   curl.exe -X POST http://127.0.0.1:8770/api/analyze/text -H "Content-Type: application/json" -d '{"text":"hola"}'
   ```

Para regenerar los ejemplos (es determinista: mismos bytes en cada ejecución):

```powershell
python samples\make_samples.py
```

Para pasar las pruebas:

```powershell
python -m pytest -q
```

---

## Qué detecta

- **Capas de texto ocultas** en PDF: texto que se extrae pero no se pinta (por ejemplo `render_mode=3` en PyMuPDF o texto con opacidad 0).
- **Bajo contraste**: texto blanco sobre blanco o casi del color del fondo (se ve si lo seleccionas, pero el ojo no lo lee).
- **Texto diminuto**: letra de 1–2 puntos, invisible a simple vista, que sí se copia.
- **Texto fuera de página**: colocado fuera del área visible del PDF.
- **Texto tapado por imágenes o rectángulos** y **superposición / overprint**: dos textos en la misma posición (por ejemplo dos respuestas distintas encimadas).
- **Anotaciones** con texto o notas escondidas.
- **Trucos Unicode**: espacios de ancho cero (ZWSP, ZWNJ, WJ…), controles bidi (RLO/LRO…), caracteres de etiqueta (`U+E0000…`) que esconden mensajes, espacios anómalos, guiones suaves.
- **DOCX**: runs con formato oculto (`w:vanish`), color blanco o casi blanco, tamaño microscópico y párrafos ocultos.
- **Metadatos** (título, autor, asunto, palabras clave…) como pista complementaria.
- **Texto tras pegar**: lo que ves frente a lo que se extrae.

El informe incluye: veredicto de riesgo (`clean`, `low`, `medium`, `high`, `critical`), hallazgos con severidad y evidencia técnica, el texto **visible** frente al **extraído** y al **invisible**, y una vista previa de cada página del PDF con las zonas ocultas recuadradas.

## Lo que NO hace (límites honestos)

- **No hace OCR**: si un PDF es una página escaneada (una imagen), no se lee el texto que contiene ni se sabe si esconde algo.
- **No analiza el contenido de las imágenes**: no detecta instrucciones escondidas dentro de una foto, un logo o un gráfico.
- **Los metadatos son solo informativos**: se muestran como pista, pero no prueban por sí mismos que haya contenido oculto.
- **Son heurísticas**: puede haber falsos positivos (texto decorativo muy pequeño o de bajo contraste) y falsos negativos (trucos poco habituales). LectorPro ayuda a mirar dos veces; no sustituye una revisión humana.

## Privacidad

- El servidor escucha solo en `127.0.0.1`: no es accesible desde la red.
- Los archivos se analizan en memoria en tu equipo y **no se envían a ningún servicio externo**.
- No hay cookies, ni analítica, ni fuentes o scripts de terceros: la interfaz usa solo HTML, CSS y JavaScript propios, con iconos SVG incrustados.
- Las vistas previas se guardan en una caché en memoria de corta duración (solo las últimas analizadas) y no se escriben en disco.

## Arquitectura

```
LectorPro/
├─ run.ps1                 Lanzador: comprueba entorno y arranca uvicorn (127.0.0.1:8770)
├─ requirements.txt
├─ CONTRACT.md             Contrato de módulos entre analizadores y API
├─ app/
│  ├─ main.py              FastAPI: estáticos, /api/analyze/{file,text}, /api/preview/{id}, /api/health
│  ├─ models.py            Finding, TextSpan, Report, categorías y severidades
│  └─ analyzers/
│     ├─ pdf_analyzer.py   Análisis de PDF (PyMuPDF): capas, contraste, tamaño, posición, overprint…
│     ├─ docx_analyzer.py  Análisis de DOCX (python-docx): vanish, color, tamaño…
│     └─ text_analyzer.py  Análisis de texto: Unicode invisible, bidi, etiquetas, espacios…
├─ web/
│  ├─ index.html           Interfaz (español)
│  ├─ styles.css           Tema oscuro, responsive, sin assets externos
│  └─ app.js               Lógica: carga, análisis, informe, diff, vista previa
├─ samples/                Ejemplos generados + make_samples.py + index.json
│  └─ make_samples.py      Generador determinista de los ejemplos
└─ tests/                  Pruebas (API, analizadores, ejemplos, interfaz)
```

Flujo de un análisis: el navegador envía el archivo (`POST /api/analyze/file`, multipart campo `file`) o el texto (`POST /api/analyze/text`, JSON `{"text": "..."}`); el servidor elige el analizador según la extensión y devuelve un **informe** JSON; la interfaz pinta el veredicto, los hallazgos, las tres vistas de texto y —si hay PDF— la vista previa página a página con las zonas ocultas superpuestas.

### API resumida

| Método | Ruta | Descripción |
|---|---|---|
| `GET` | `/api/health` | Estado del servidor: `{"ok": true, "version": "..."}`. |
| `POST` | `/api/analyze/file` | Analiza un archivo. `multipart/form-data`, campo `file` (`.pdf`, `.docx`, `.txt`/texto; máx. 25 MB). Devuelve el informe. |
| `POST` | `/api/analyze/text` | Analiza texto pegado. JSON `{"text": "..."}` (máx. 2 000 000 caracteres). Devuelve el informe. |
| `GET` | `/api/preview/{id}?page=N` | Imagen (JPEG/PNG) de la página `N` (1-based) del último PDF analizado con ese `id`. |
| `GET` | `/samples/index.json` | Metadatos de los ejemplos: `[{file, label, desc, kind}]`. |
| `GET` | `/samples/{file}` | Archivo de ejemplo, para el botón «Probar con un ejemplo». |
| `GET` | `/` | Interfaz web (`web/index.html`). |

El informe tiene esta forma (resumida):

```json
{
  "kind": "pdf",
  "filename": "examen_trampa.pdf",
  "size": 13630,
  "page_count": 2,
  "visible_text": "...",
  "extracted_text": "...",
  "hidden_text": "...",
  "visual_only_text": "...",
  "findings": [
    {
      "code": "pdf_render_mode_invisible",
      "category": "hidden_layer",
      "category_label": "Capa oculta (render mode 3 / invisible)",
      "severity": "critical",
      "title": "...",
      "detail": "...",
      "text": "...",
      "page": 1,
      "location": {},
      "evidence": {}
    }
  ],
  "spans": [
    {"text": "...", "page": 1, "bbox": [x0, y0, x1, y1], "hidden": true, "color": "...", "size": 11, "opacity": 0, "reason": "..."}
  ],
  "stats": {
    "analyzed": true,
    "preview_id": "…",
    "preview_pages": 2,
    "page_size": [[595.0, 842.0], [595.0, 842.0]],
    "preview_dpi": 96
  },
  "summary": {
    "risk": "critical",
    "counts": {"critical": 5, "high": 3, "medium": 1, "info": 1},
    "total": 10,
    "has_hidden_text": true,
    "hidden_chars": 1053,
    "visible_chars": 1241
  }
}
```

Campos de `stats` que usa la interfaz para la vista previa: `preview_id` (identificador de la caché de vistas previas), `preview_pages` (número de páginas con vista previa), `page_size` (lista `[ancho, alto]` en puntos PDF por página) y `preview_dpi` (p. ej. 96). Si faltan `preview_id` o `preview_pages`, la sección de vista previa se oculta sin romper nada; si falta `page_size`, se muestra la página sin resaltar las zonas ocultas. `spans[].bbox` se interpreta en puntos PDF con origen arriba-izquierda y se posiciona como porcentaje del tamaño de página, de modo que los recuadros encajan aunque la imagen se muestre a cualquier escala.

Errores: la API responde `{"detail": "..."}` con un mensaje legible en español; la interfaz lo muestra en un aviso rojo (por ejemplo, archivo demasiado grande, formato no admitido o vista previa caducada).

## Licencia y créditos

Proyecto local de código abierto, sin dependencias de frontend. Iconos SVG dibujados a mano e incrustados en el HTML/JS.
