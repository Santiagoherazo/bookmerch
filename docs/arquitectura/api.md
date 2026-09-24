---
title: Referencia de API
description: Referencia completa de endpoints del backend
---

# BookMerch — Referencia de la API

- **Base URL pública**: `http://localhost:9000` (a través del gateway)
- **Base URL interna**: `http://backend:8000`
- Interactivo: `http://localhost:8000/docs` (Swagger, solo interno)
- Formato: JSON. Autenticación: sin tokens de usuario (acceso local).

---

## Resumen de rutas

| Área | Prefijo | Archivo |
|---|---|---|
| Libros | `/api/books` | `api/routers/books.py` |
| Diseños | `/api/designs` | `api/routers/designs.py` (+ `api/routers/mockup.py` como librería de helpers) |
| Cola / sistema | `/api/jobs`, `/api/gpu` | `api/routers/jobs.py`, `api/routers/gpu_monitor.py` |
| Skills & tendencias | `/api/skills` | `api/routers/skills.py` |
| Logs | `/api/logs` | `api/routers/logs.py` |
| Prendas | `/api/garments` | `api/routers/garments.py` |
| Conocimiento | `/api/knowledge` | `api/routers/knowledge.py` |
| Health / SSE | `/health`, `/api/health/*`, `/api/designs/{id}/progress` | `backend/main.py` |

---

## Libros — `/api/books`

| Método | Ruta | Descripción |
|---|---|---|
| POST | `/api/books/upload` | Sube un PDF; crea un `Book` y devuelve `book_id` (multipart `file`) |
| POST | `/api/books/{book_id}/analyze` | Encola análisis del libro (`202`) |
| GET | `/api/books/{book_id}/status` | Estado de análisis + progreso + idea(s) si `done` |
| POST | `/api/books/{book_id}/more-ideas` | Encola generación de más ideas (`202`) |
| POST | `/api/books/{book_id}/ideas/{idea_index}/variations` | Genera variaciones de una idea (`202`) |
| GET | `/api/books` | Lista libros |

### `POST /api/books/{book_id}/analyze` — AnalyzeRequest v2 (FASE 0)

Body JSON (todos los campos opcionales; el payload mínimo `{}` sigue siendo válido):

| Campo | Tipo | Default | Notas |
|---|---|---|---|
| `client_brief` | `string` | `null` | Brief libre del cliente (sin cambios) |
| `force_regenerate` | `bool` | `false` | Ignora caché y regenera (v58.1) |
| `brief` | `BriefSpec` | `null` | **FASE 0** — brief estructurado (ver abajo) |

`BriefSpec` (`api/schemas/brief.py`): `n_ideas` (int, 4..12, override del default 15),
`mood` (string, tono objetivo), `paleta` (2-4 hex), `tecnicas` (≤5, whitelist),
`angulos` (subset de las 8 etiquetas cerradas de brain-v2), `vetos` (≤12, prohibiciones),
`positions` (≤6, posiciones de prenda).

- **Validación Pydantic estricta**: campos fuera de límite o `angulos` fuera de la
  lista cerrada → `422` con `detail` claro.
- **Gate `V2_BRIEF`** (`config.Settings.v2_brief`, env del compose, default `off`):
  - `off` → `brief` se ignora por completo: pipeline idéntico al contrato previo
    (regresión garantizada; la respuesta solo suma el campo aditivo `brief_accepted`).
  - `on` → `brief` viaja en el `GpuJob` hasta `generate_ideas`. Aplicación mínima:
    `n_ideas` (capa de conteo), `mood` (override del system prompt por `tono_dominante`),
    `tecnicas` + `vetos` (secciones de restricción en el prompt). `angulos`/`positions`/
    `paleta` se persisten y loguean como *pendiente de F2/F3* sin fallar.

Respuesta `202`:

```json
{"status":"queued","book_id":"…","has_brief":false,"force_regenerate":false,"brief_accepted":true}
```

`brief_accepted` es FASE 0 (aditivo). Igual a `false` si no hay brief o si el gate está off.

### `GET /api/books/{book_id}/status` — salida de ideas (FASE 0)

Cada objeto de `ideas[]` incluye, además de los campos previos
(`nombre`, `tipo`, `descripcion`, `elemento_central`, `paleta`, `prompt_en`,
`negative_prompt`, `fuente_narrativa`, `composicion`), dos campos nuevos:
`angulo` y `tension` (defaults `""`). Hoy el LLM no está forzado a emitirlos
(eso es F2); si los emite, se persisten en DB, Redis y caché sin romper nada.

Cruce con brain-v2 (`docs/cambios/sesiones/brain-v2.md`): `angulo`→F2
(rotación/inyección por idea), `positions`→F3 (uso visual en la prenda).

---

## Diseños — `/api/designs`

| Método | Ruta | Descripción |
|---|---|---|
| POST | `/api/designs` | Crea un diseño (body: `book_id`, `idea_index`, `garment`, `style`, opcional `learned_style_id`, `client_brief`, `trend_key`, `garment_color`) |
| POST | `/api/designs/generate` | Encola generación. Devuelve **409 `GENERATION_IN_PROGRESS`** si ya hay una generación activa |
| GET | `/api/designs` | Lista diseños (filtro opcional `book_id`) |
| GET | `/api/designs/{design_id}` | Detalle del diseño (estado, progreso, URLs) |
| GET | `/api/designs/{design_id}/image` | Imagen principal (frente) |
| GET | `/api/designs/{design_id}/image/back` | Imagen de espalda |
| GET | `/api/designs/{design_id}/progress` | **SSE**: progreso en tiempo real (`json lines` con `status`, `progress`, `image_url`) |
| POST | `/api/designs/{design_id}/approve` | Aprueba el diseño → genera `print_asset` definitivo |
| POST | `/api/designs/{design_id}/catalog-preview` | Genera preview para catálogo |
| POST | `/api/designs/catalog` | Compone un catálogo de varios diseños |
| GET | `/api/designs/catalog/{filename}` | Descarga imagen de catálogo |
| GET | `/api/designs/file/{file_path:path}` | Acceso a archivos dentro de `/app/outputs` |
| DELETE | `/api/designs/{design_id}` | Elimina diseño |
| GET | `/api/designs/generation/session` | Estado de la sesión de generación activa |
| GET | `/api/designs/{design_id}/mockup` | Mockup compuesto del diseño sobre prenda MADWAYS (`color`, `garment`, `position`, `size`, `text_line1..3` como query params) |

### Mockup — implementación en `api/routers/mockup.py`

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/api/designs/{design_id}/mockup` | Devuelve el mockup compuesto del diseño |

---

## Cola y sistema — `/api/jobs`, `/api/gpu`

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/api/jobs/ping-ollama` | Estado de Ollama |
| GET | `/api/jobs/ping-flux` | Estado de ComfyUI/Flux |
| GET | `/api/jobs/vram` | Estado de VRAM |
| POST | `/api/jobs/vram/clear-queue` | Vacía la cola de generación |
| GET | `/api/jobs/setup/status` | Estado del setup (ollama_ready, flux_ready, phase) |
| GET | `/api/jobs/flux/status` | Estado de Flux |
| GET | `/api/jobs/llm/status` | Estado del LLM |
| GET | `/api/jobs/llm/mode` | Modo LLM actual (`local`/`remote`) |
| POST | `/api/jobs/llm/mode` | Cambia modo LLM en caliente |
| GET | `/api/jobs/{job_id}` | Estado de un job de la cola |
| GET | `/api/gpu/status` | Estado GPU + cola (listo para el monitor del frontend) |
| GET | `/api/gpu/ideas/stats` | Estadísticas de ideas |
| POST | `/api/gpu/ideas/{idea_name}/select` | Marca una idea como seleccionada |
| GET | `/api/gpu/queue` | Cola de trabajos pendientes/en curso |
| DELETE | `/api/gpu/queue/{job_id}` | Cancela un job de la cola |

---

## Skills y tendencias — `/api/skills`

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/api/skills/` | Resumen de skills |
| GET | `/api/skills/trends` | Lista tendencias |
| POST | `/api/skills/trends` | Crea tendencia |
| PUT | `/api/skills/trends/{trend_id}` | Actualiza tendencia |
| DELETE | `/api/skills/trends/{trend_id}` | Elimina tendencia |
| POST | `/api/skills/trends/reset` | Restablece tendencias por defecto |
| POST | `/api/skills/trends/build-prompt` | Construye prompt desde tendencias |
| POST | `/api/skills/commercial-pack` | Genera commercial pack (3 diseños) |
| GET | `/api/skills/learned-styles` | Lista estilos aprendidos |
| POST | `/api/skills/learn-style` | Aprende un estilo desde una imagen |
| POST | `/api/skills/styles/match` | Encuentra el estilo aprendido más cercano |
| GET | `/api/skills/styles/{style_id}/image/{side}` | Imagen de referencia del estilo (desde MinIO) |
| DELETE | `/api/skills/learned-styles/{style_id}` | Elimina estilo aprendido |
| POST | `/api/skills/genre/route` | Enruta un análisis por género → bloque literario |
| GET | `/api/skills/genre/blocks` | Lista bloques literarios A–E |
| GET | `/api/skills/gemini/teacher/stats` | Estadísticas del Gemini Teacher |
| POST | `/api/skills/gemini/intensity-check` | Vista previa del filtro de intensidad |
| GET | `/api/skills/gemini/examples` | Lista few-shots de Gemini |
| DELETE | `/api/skills/gemini/examples/{example_id}` | Elimina un few-shot |
| GET | `/api/skills/gemini/finetune/status` | Estado del fine-tune |
| GET | `/api/skills/gemini/finetune/export` | Exporta dataset de fine-tune |
| GET | `/api/skills/gemini/finetune/modelfile` | Modelfile generado |
| POST | `/api/skills/gemini/finetune/run` | Ejecuta el fine-tune |
| POST | `/api/skills/gemini/finetune/activate` | Activa un fine-tune |

---

## Logs — `/api/logs`

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/api/logs/` | Log reciente (texto) |
| GET | `/api/logs/live` | Log reciente live (texto) |
| GET | `/api/logs/{service}` | Log de un servicio (texto) |
| GET | `/api/logs/{service}/errors` | Log de errores de un servicio |
| GET | `/api/logs/{service}/stream` | Streaming/SSE del log |

---

## Prendas — `/api/garments`

| Método | Ruta | Descripción |
|---|---|---|
| POST | `/api/garments/templates/upload` | Sube un template de prenda (multipart: `image`, `garment`, `color_hex`, `remove_bg`) |
| GET | `/api/garments/templates` | Lista templates disponibles |
| DELETE | `/api/garments/templates/{garment}/{color}` | Elimina un template |

---

## Conocimiento — `/api/knowledge`

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/api/knowledge/status` | Estado del conocimiento (estilos, tendencias, MinIO) |
| GET | `/api/knowledge/backups` | Lista backups disponibles |
| POST | `/api/knowledge/backups` | Crea un backup del conocimiento (zip) |
| GET | `/api/knowledge/backups/{filename}/download` | Descarga un backup |
| POST | `/api/knowledge/restore` | Restaura desde un backup existente |
| POST | `/api/knowledge/restore/upload` | Restaura subiendo un backup |
| DELETE | `/api/knowledge/backups/{filename}` | Elimina un backup |

---

## Health

| Método | Ruta | Descripción |
|---|---|---|
| GET | `/health` | Liveness (`{"status":"ok","version":...}`) |
| GET | `/health/deep` | Estado redis/postgres/minio + `status: ok|degraded` |
| GET | `/api/health/ollama` | ¿Ollama corre? Modelos cargados |
| GET | `/api/health/comfyui` | ¿ComfyUI corre? Cola restante |
| GET | `/api/health/minio` | ¿MinIO disponible? (no crítico) |
| GET | `/api/health/worker` | ¿Worker vivo? Pending/processing en Redis |

---

## Notas

- **Catch-all**: `RuntimeError` → `503 {"detail": "..."}`.
- **CORS**: por defecto `http://localhost:3000,http://localhost:9000`
  (configurable con `ALLOWED_ORIGINS`).
- **Rate limit**: `60 RPM` por cliente vía gateway (Redis sliding window).
- Administración/monitor: `http://localhost:9003` (MinIO consola),
  `http://localhost:8188` (ComfyUI), `http://localhost:3000` (frontend).