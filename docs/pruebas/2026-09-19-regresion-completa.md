# Pruebas 2026-09-19 — Regresión completa post-limpieza B2/B3

Fecha de ejecución: **Sat 2026-09-19**. Alcance: verificar el stack completo
(infraestructura, sitio VitePress, frontend Vue, API, worker/GPU, generación
E2E y tests unitarios) tras la limpieza de backend **B2** (router muerto en
`skills.py`) y **B3** (consolidación del mockup en el router de `/api/designs`).

**Resultado global: TODO verde** salvo dos 422 esperados por body/schema
incorrecto en peticiones de prueba (documentados en Observaciones) y un 404
de `logs/gateway` que es comportamiento esperado.

---

## 1. Cambios bajo prueba

| ID | Cambio | Archivos |
|---|---|---|
| B2 | Eliminado el router `_gemini_router` muerto + `gemini_teacher_stats` duplicada | `backend/api/routers/skills.py` |
| B3 | `GET /api/designs/{id}/mockup` movido al router de `designs.py`; `mockup.py` como librería | `backend/api/routers/{designs,mockup,__init__}.py`, `backend/main.py` |
| nginx | Bloques de proxy `/api/` y `/outputs/` con `^~` (fix 404 de assets .svg/.png) | `frontend_vue/nginx.conf` |
| docs | Sitio VitePress en `docs/` | `docs/**` |

---

## 2. Infraestructura (`docker compose ps`)

| Servicio | Estado |
|---|---|
| `backend` | running — **healthy** |
| `comfyui` | running — **healthy** |
| `frontend` | running |
| `gateway` | running — **healthy** |
| `gpu-worker` | running |
| `minio` | running — **healthy** |
| `ollama` | running — **healthy** |
| `orchestrator` | running — **healthy** |
| `postgres` | running — **healthy** |
| `redis` | running — **healthy** |

- `redis MGET setup:ready` → **1** (setup completado).
- `model-downloader` (one-shot): verificado exit 0 en sesión previa (no aparece
  en `ps` por estar `--rm`; se lista con `docker compose ps -a`).
- Backend arrancado tras B2/B3: `Application startup complete` sin errores de
  import ni rutas duplicadas.

---

## 3. Sitio VitePress (`docs/`)

- `npm run build` → limpio (2.16s).
- `npx vitepress preview` + `curl` → **17/17 páginas HTTP 200**:

```
/  /404/  /arquitectura/api/  /arquitectura/creatividad/  /arquitectura/vision/
/cambios/conocidos/  /cambios/historial/  /cambios/historial/fixes-v54/
/cambios/historial/fixes-v58/  /cambios/historial/mejoras-v36/
/cambios/historial/mejoras-v57/  /cambios/historial/optimizaciones-rtx4050/
/estructura/inventario/  /frontend/vue/  /guia/despliegue/  /guia/empezar/  /guia/operacion/
```

- Assets estáticos servidos 200 (`style.css`, `app.js`, fuentes woff2, chunk).

---

## 4. Regresión API (vía gateway `:3000`, con el fix nginx activo)

### 4.1 Superficie de rutas

80 rutas en OpenAPI. Rutas de la limpieza B2/B3 verificadas en el arranque:

```
GET /api/designs/{design_id}/mockup                (1 única ruta)
GET /api/skills/gemini/teacher/stats               (1 única ruta)
```

> Lista completa de las 80 rutas en el Anexo (al final de este documento).

### 4.2 GET — 27/27 con HTTP 200

```
/api/books
/api/books/{book_id}/status
/api/designs
/api/designs/{design_id}                      (x2 diseños)
/api/designs/{design_id}/image
/api/designs/{design_id}/image/back
/api/designs/generation/session
/api/skills/
/api/skills/trends
/api/skills/gemini/teacher/stats
/api/skills/genre/blocks
/api/skills/learned-styles
/api/garments/templates
/api/gpu/status
/api/gpu/ideas/stats
/api/gpu/queue
/api/jobs/setup/status
/api/jobs/flux/status
/api/jobs/llm/status
/api/jobs/vram
/api/jobs/ping-flux
/api/jobs/ping-ollama
/api/knowledge/status
/api/logs/
/health
/health/deep
```

- `GET /api/designs?book_id={id}` → 4 diseños del libro de prueba.
- `GET /api/logs/{downloaders,worker,backend,ollama,comfyui,redis}` → 200.
- `GET /api/logs/gateway` → **404** (el servicio `gateway` no está en la lista
  soportada: `downloader, worker, backend, ollama, comfyui, redis`). **Esperado**.

### 4.3 POST / validaciones

| Prueba | Resultado |
|---|---|
| `POST /api/skills/styles/match` con `idea` (dict) | **200** — match real (`Estilo de prueba 075349`, score 85) |
| `POST /api/designs/{id}/catalog-preview` | **200** |
| `POST /api/designs/catalog` (2 diseños) | **200** → `catalog_2ca009ea_1789835805.pdf`, `designs_count=2` |
| Descarga `GET /api/designs/catalog/{filename}` | **200** — `application/pdf`, 1.86 MB |
| `GET /api/designs/{id}/mockup?size=10` | **422** (validación: `size` 600–3000) |
| `GET /api/designs/{id}/mockup?garment=bogus` | **422** (garment inválido) |
| `GET /api/designs/{id}/mockup?size=2500` | **200** image/png |
| `GET /api/designs/{id}/mockup` (defaults) | **200** image/png |
| `DELETE /api/designs/00000000-...` | **404** (no existe) |
| `DELETE /api/designs/08c9...` (diseño de prueba) | **200** `{"deleted":true,"files_deleted":true,...}` |

Tras el DELETE, el diseño desaparece de `GET /api/designs` (7 diseños restantes)
y el directorio `/app/outputs/{id}` se elimina.

### 4.4 SSE progreso

`GET /api/designs/{id}/progress` emite `data: {"status":"done","progress":100}`.

---

## 5. Generación E2E (2 ejecuciones completas)

| | Ejecución 1 | Ejecución 2 |
|---|---|---|
| Libro | `70ecf7e6-...` (harrypotter.pdf) | `70ecf7e6-...` |
| Idea | «Raíz visible» (index 0) | «La llave no abra» (index 1) |
| Prenda / estilo | tshirt / lineart | hoodie / lineart |
| Diseño | `c6b077d2-...` | `08c9ee15-...` (borrado tras las pruebas) |
| Flujo | queued → generating (40→90%) → awaiting_approval → approve → **done** | idéntico |

Artefactos (ambos, vía URLs reales del diseño, todos **200**):

| Artefacto | Ej. 1 | Ej. 2 |
|---|---|---|
| `image` (frente) | 617 KB png | 956 KB png |
| `image_back` | 424 KB png | 483 KB png |
| `print_svg` | 364 KB svg (86.7×86.7 mm, 6 capas Pantone) | 460 KB svg |
| `palette.svg` | 200 | 200 |
| `composed` (mockup real MADWAYS) | 200 | 361 KB png |
| `print_asset` | 658 KB png | 1005 KB png |

Narrative completo generado (tagline, hashes, body_copy, pitch_line) en ambos.

> Nota: tras `approve`, los artefactos `image_back`/`print_asset` pueden tardar
> unos segundos en existir (escritura asíncrona del worker). Los 404 iniciales
> en la prueba fueron por esa carrera + una URL de prueba mal construida; con
> las URLs oficiales del `GET /api/designs/{id}` todos respondieron 200.

---

## 6. Worker / GPU

- `POST /api/designs/generate` → `{"design_id":..., "status":"queued"}`.
- `generation/session` → `{"active":false}` al terminar.
- `jobs/vram` → `{"gpu_owner":"libre","status":"idle","queue_len":0}`.
- `gpu/status` → ollama sin modelo cargado (VRAM 0 MB para ollama), comfyui
  con `queue_pending=0`, `queue_running=0`, GPU `vram_used_mb=91` (libre).
- `setup/status` → `{"ready":true,"phase":"complete","ollama_ready":true,"flux_ready":true}`.

La GPU queda liberada tras cada job.

---

## 7. Tests unitarios

`LayerCompositor` (`backend/tests/test_layer_compositor.py`):

```
46 passed, 1542 warnings in 1.27s
```

(pytest instalado en el contenedor de forma efímera para la prueba; el warning
es un `DeprecationWarning` de Pillow `Image.getdata`, no funcional.)

---

## 8. Observaciones

1. **`POST /api/skills/styles/match`** requiere `idea` como **diccionario**
   (no string). `{"idea":"texto"}` → 422. `{"idea":{"texto":..., "tipo":...}}` → 200.
2. **`GET /api/logs/gateway` → 404** es el comportamiento previsto (servicio no
   soportado por el router de logs).
3. La **carrera tras `approve`** (artefactos aún no escritos) es normal y
   auto-resuelve en segundos; el estado del dashboard refleja `done` de forma
   inmediata y los archivos completan su escritura en background.
4. Ninguna de las comprobaciones requirió reactivar la generación ni
   modificar datos de producción: el único diseño borrado durante las pruebas
   fue un artefacto generado en esta misma sesión (`08c9ee15-...`).

---

## 9. Pendiente

- Nada de lo verificado está **commiteado** todavía (rama `main`, commit
  `21ea1b6`). Pendiente del visto bueno final del usuario.

---

## Anexo — Superficie de rutas OpenAPI (80)

```
GET    /api/books
POST   /api/books/upload
POST   /api/books/{book_id}/analyze
POST   /api/books/{book_id}/ideas/{idea_index}/variations
POST   /api/books/{book_id}/more-ideas
GET    /api/books/{book_id}/status
GET    /api/designs
POST   /api/designs/catalog
GET    /api/designs/catalog/{filename}
GET    /api/designs/file/{file_path}
POST   /api/designs/generate
GET    /api/designs/generation/session
GET    /api/designs/{design_id}
DELETE /api/designs/{design_id}
POST   /api/designs/{design_id}/approve
POST   /api/designs/{design_id}/catalog-preview
GET    /api/designs/{design_id}/image
GET    /api/designs/{design_id}/image/back
GET    /api/designs/{design_id}/mockup
GET    /api/designs/{design_id}/progress
GET    /api/garments/templates
POST   /api/garments/templates/upload
DELETE /api/garments/templates/{garment}/{color}
GET    /api/gpu/ideas/stats
POST   /api/gpu/ideas/{idea_name}/select
GET    /api/gpu/queue
DELETE /api/gpu/queue/{job_id}
GET    /api/gpu/status
GET    /api/health/comfyui
GET    /api/health/minio
GET    /api/health/ollama
GET    /api/health/worker
GET    /api/jobs/flux/status
GET    /api/jobs/llm/mode
POST   /api/jobs/llm/mode
GET    /api/jobs/llm/status
GET    /api/jobs/ping-flux
GET    /api/jobs/ping-ollama
GET    /api/jobs/setup/status
GET    /api/jobs/vram
POST   /api/jobs/vram/clear-queue
GET    /api/jobs/{job_id}
GET    /api/knowledge/backups
POST   /api/knowledge/backups
DELETE /api/knowledge/backups/{filename}
GET    /api/knowledge/backups/{filename}/download
POST   /api/knowledge/restore
POST   /api/knowledge/restore/upload
GET    /api/knowledge/status
GET    /api/logs/
GET    /api/logs/live
GET    /api/logs/{service}
GET    /api/logs/{service}/errors
GET    /api/logs/{service}/stream
GET    /api/skills/
POST   /api/skills/commercial-pack
GET    /api/skills/gemini/examples
DELETE /api/skills/gemini/examples/{example_id}
POST   /api/skills/gemini/finetune/activate
GET    /api/skills/gemini/finetune/export
GET    /api/skills/gemini/finetune/modelfile
POST   /api/skills/gemini/finetune/run
GET    /api/skills/gemini/finetune/status
POST   /api/skills/gemini/intensity-check
GET    /api/skills/gemini/teacher/stats
GET    /api/skills/genre/blocks
POST   /api/skills/genre/route
POST   /api/skills/learn-style
GET    /api/skills/learned-styles
DELETE /api/skills/learned-styles/{style_id}
POST   /api/skills/styles/match
GET    /api/skills/styles/{style_id}/image/{side}
GET    /api/skills/trends
POST   /api/skills/trends
POST   /api/skills/trends/build-prompt
POST   /api/skills/trends/reset
PUT    /api/skills/trends/{trend_id}
DELETE /api/skills/trends/{trend_id}
GET    /health
GET    /health/deep
```