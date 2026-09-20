# QA EJ-5 — Matriz E2E vía gateway público :3000

- **Fecha:** 2026-09-20
- **Rol:** QA — solo pruebas E2E por gateway público `http://localhost:3000` (sin edición de código).
- **Stack en ejecución:** gateway/orchestrator/postgres/redis/minio/ollama up ~1h; backend healthy; comfyui/gpu-worker/frontend up (0-6 min previos).
- **Método:** curl + python3 para parseo; evidencia en `/tmp/opencode/ej5qa/`.
- **Entidad clave:** `book_id` en API es el **UUID completo** (p.ej. `4f9a0969-9e42-4bc8-ac30-a1944b3d9748`), no el prefijo corto.

## Resumen ejecutivo

| # | Ítem | Resultado | Evidencia mínima |
|---|------|-----------|------------------|
| 1 | Setup | **PASS** | 200 `ready:true phase:complete ollama_ready:true flux_ready:true` |
| 2 | GET /api/books | **PASS** | 200; 3 libros `status=done` (Tempestades, harrypotter, libro_prueba); ideas_count 12/29/7 |
| 3 | GET book status / ideas | **PASS** | 200 ×3; `done`; ideas 12 / 29 / 7; ideas con nombre, tipo, elemento_central, descripcion, prompt_en, paleta |
| 4 | Arte idea_index 1 | **PASS** | POST 202 → `queued`, design `905da4cd-6af9-48be-98dc-319ee44af35a` |
| 4 | Regeneración caso DNS (idea 3) | **PASS** | POST 202 → `queued`, design `98153929-77a8-4b98-85cf-ae97b484db72`; NO quedó trabado → `awaiting_approval` |
| 5 | Polling estados | **PASS** | secuencia observada `queued→refining_prompt→generating→awaiting_approval`; < 6 min por diseño |
| 6 | Imagen / detalle / file | **PASS** | image 200 `image/png` (1.27 MB / 1.43 MB); detail con image_url, image_url_back, print_svg_url, composed_url; file palette.svg/mockup/print.svg/back → 200 |
| 7 | Skills | **PASS (con defectos)** | GET skills 200 (con `/`); learned-styles 200; learn-style 200 → style `1ee286d5` persistido |
| 8 | Technical docs | **PASS** | 5/5 analyzed |
| 9 | Gemini/teacher | **PASS** | 21 ejemplos, `finetune_ready:true` (sin ejecutar finetune) |
| 10 | Aprobación | **PASS** | POST approve 200 → status `done` + print_asset RGBA PNG 1.42 MB servible |
| 11 | UI/chunks | **PASS** | index 200; chunk `studio-BpVpt-Zq.js` contiene "Pintando en Flux" y "Encargado el diseño" |
| — | Defectos | **3** | ver §Defectos |

**PASS: 11/11 ítems. Defectos reportados: 3 (no bloqueantes para E2E).**

---

## Evidencia por ítem

### 1. Setup — PASS
`GET /api/jobs/setup/status` → **HTTP 200**
```json
{"ready":true,"phase":"complete","ollama_ready":true,"flux_ready":true,"flux_progress":""}
```

### 2. Lista de libros — PASS
`GET /api/books` → **200**, 3 libros `done`:

| book_id (UUID completo) | filename | status | ideas_count |
|---|---|---|---|
| `9644b225-ea1b-45fb-ac26-0c78b80e9fa1` | Tempestades_de_acero_Ernst_Junger.pdf | done | 12 |
| `70ecf7e6-fdb4-49cf-99c0-f13c5d6a55b0` | harrypotter.pdf | done | 29 |
| `4f9a0969-9e42-4bc8-ac30-a1944b3d9748` | libro_prueba.pdf | done | 7 |

### 3. Status por libro / ideas — PASS
`GET /api/books/{uuid}/status` → **200** ×3, `status=done`.

Conteo de ideas por libro: **Tempestades 12 · harrypotter 29 · libro_prueba 7**.
Estructura de idea verificada (libro_prueba, idea_index 1): claves `nombre, tipo, elemento_central, descripcion, prompt_en, paleta, fuentes` — todas presentes (paleta: true, prompt_en: true).

### 4. Generación de arte — PASS
- **Normal (idea_index 1, tshirt/lineart):** `POST /api/designs/generate` `{"book_id":"4f9a0969-…","idea_index":1,"garment":"tshirt","style":"lineart"}` → **HTTP 202**, `status=queued`, **design_id `905da4cd-6af9-48be-98dc-319ee44af35a`**.
- **Lock de GPU:** al intentar lanzar la 2ª generación mientras la 1ª corría → **HTTP 409** `{"detail":{"code":"GENERATION_IN_PROGRESS","design_id":"905da4cd-…","message":"Ya hay una generación activa…"}}` (comportamiento esperado; 1 job Flux a la vez).
- **Regeneración del caso histórico DNS (idea_index 3):** `POST /api/designs/generate` → **HTTP 202**, `status=queued`, **design_id `98153929-77a8-4b98-85cf-ae97b484db72`**. Terminó en `awaiting_approval` sin quedar trabado.
  - Confirmación del bug histórico: `6d474157-…` (Tempestades, idea 13) quedó en `error` con `[Errno -3] Temporary failure in name resolution`. La regeneración nueva **no** reproduce el error → fix de retry DNS vigente.

### 5. Polling de estados — PASS
Sondeo cada ~15 s vía `GET /api/designs?book_id=…` y `GET /api/designs/{id}`.

| Diseño | Secuencia observada | Ventana |
|---|---|---|
| `905da4cd` (idea 1) | queued → generating → **awaiting_approval** | ~30 s |
| `98153929` (idea 3 / regen DNS) | queued → refining_prompt → generating → **awaiting_approval** | ~165 s |

Tiempo promedio por diseño: **~97 s** (rango 30–165 s), sin superar el límite de 6 min. Progreso visible (progress 74→78→…→100).

### 6. Imagen, detalle y archivos — PASS
- `GET /api/designs/{id}/image` → **200** `image/png`, **1024×1024**: `905da4cd` = **1,266,937 B**; `98153929` = **1,434,975 B**.
- `GET /api/designs/{id}` → detail con `image_url`, `image_url_back` (`/image/back`), `print_svg_url` (`/file/…/print.svg`), `composed_url` (`/file/…/mockup_front_…png`, `color_profile_svg_url`).
- Archivos servibles por `GET /api/designs/file/<path>`:

| Recurso | HTTP | Tipo | Size |
|---|---|---|---|
| `palette.svg` (905da4cd) | 200 | image/svg+xml | 3,331 B |
| `mockup_front_…png` (98153929) | 200 | image/png 1024×1024 | 571,710 B |
| `image/back` (905da4cd) | 200 | image/png | 752,641 B |
| `image/back` (98153929) | 200 | image/png | 784,013 B |
| `print.svg` (905da4cd) | 200 | image/svg+xml | 1,195,307 B |
| `print.svg` (98153929) | 200 | image/svg+xml | 1,496,783 B |

### 7. Skills — PASS (con defectos de ruteo, ver §Defectos)
- `GET /api/skills/` (trailing slash) → **200**, skills no vacío: `trend_analyzer`, `style_learner`, `commercial_designer` (+ otros). `GET /api/skills` sin slash → **307** a hostname interno (defecto D2).
- `GET /api/skills/learned-styles` → **200** `{"styles":[]}` inicialmente.
- `POST /api/skills/learn-style` multipart (`name=qa-ej5-1789931054`, `garment_type=tshirt`, `front=<image del diseño 905da4cd>`) → **HTTP 200**, `style_id=1ee286d5`; dio "learned" con prompt_modifier/negative/key_colors/composition/visual hierarchy.
- Verificación: tras ~10 s `GET /api/skills/learned-styles` → contiene el estilo **`id=1ee286d5`, `name=qa-ej5-1789931054`**, garment tshirt, sides `["frente"]` (persistencia con eventual consistency ~pocos segundos). No se borra (remanente de QA por instrucción).

### 8. Technical docs — PASS
`GET /api/technical-docs/` → **200**, `total=5`, `docs_len=5`, **5/5 `analyzed`** (9076fadb, d9f991cc, 87ad3deb, ad666216, 335cd5ee).

### 9. Gemini/teacher — PASS (sin acciones pagas)
- `GET /api/skills/gemini/teacher/stats` → **200**: `gemini_enabled:true`, **`total_examples:21`**, `by_category` poblada (novela 6, fantasia 2, …), `source_breakdown.gemini_teacher_examples=21`, **`finetune_ready:true`**, mensaje "Listo para fine-tuning (21/20 ejemplos)", `model_exists:false`, `model_name:""`.
- No se ejecutó `finetune/run` ni `activate` (revisión de rutas vía `skills.py`: `/api/skills/gemini/finetune/{run,activate}` no invocadas).
- Nota: `GET /api/teacher/stats` y `GET /api/finetune/status` → **404** (rutas reales bajo `/api/skills/gemini/…`).

### 10. Aprobación — PASS
- `POST /api/designs/905da4cd…/approve` → **HTTP 200** `{"design_id":"905da4cd…","status":"done","print_asset_url":"/api/designs/file/905da4cd…/print_ready_905da4cd-6af.png"}`.
- Re-verificación `GET /api/designs/905da4cd…` → `status=done`.
- Nota de diseño: el enum `DesignStatus` no tiene estado `approved`; el flujo correcto es `awaiting_approval → approve → done` (el approve genera el print asset con fondo transparente). `GET print_ready_…png` → **200** `image/png` RGBA 1024×1024, **1,421,612 B**.

### 11. UI / chunks (anti-regresión) — PASS
- `GET http://localhost:3000/` → **200 HTML**, referencia a `/assets/index-Dra-4GQ8.js`.
- El chunk index lazy-importa los chunks con hash: `GenerateView-C0cBDCwG.js`, `StudioView-Dd6aHH2d.js`, `SkillsView-CYti9zOX.js`, **`studio-BpVpt-Zq.js`**, etc.
- Strings de los fixes presentes en el JS de hoy (dist):

| Chunk | "Pintando en Flux" | "Encargado el diseño" |
|---|---|---|
| `studio-BpVpt-Zq.js` | ✅ 1 | ✅ 1 |
| resto de chunks | 0 | 0 |

→ Los fixes UI (polling/resultado) están compilados en el dist servido.

---

## Defectos encontrados (reproducción exacta)

### D1 — API solo acepta UUID completo; prefijos cortos del runbook → 404
- **Reproducción:** con los IDs del contexto (9644b225, 70ecf7e6, 4f9a0969):
  ```
  GET http://localhost:3000/api/books/9644b225/status
  → HTTP 404  {"detail":"Book 9644b225 not found"}
  ```
  Con el UUID completo funciona (200). **Impacto:** documentación/runbook engañosa para integraciones; no es error de fondo. Sugerir resolver prefijo o documentar UUID completo.

### D2 — `/api/skills` sin trailing slash → 307 a hostname interno
- **Reproducción:**
  ```
  curl -s -i http://localhost:3000/api/skills
  → HTTP/1.1 307 Temporary Redirect
  → location: http://backend:8000/api/skills/
  ```
  El Location apunta a `backend:8000` (hostname interno de Docker, sin resolver fuera del compose). Al seguir el redirect (`-L`) el cliente `curl: could not resolve host: backend` → respuesta vacía/errores de parseo. `GET /api/skills/` (con slash) responde 200. **Impacto:** consumidores externos que no usen trailing slash fallan; leaks de infraestructura interna en Location.

### D3 — Persistencia de learned-style con retardo observable (~10 s)
- **Reproducción:** `POST /api/skills/learn-style` → 200 con `style_id=1ee286d5`; `GET /api/skills/learned-styles` inmediatamente después → `{"styles":[]}` (estilo ausente); ~10 s después → presente. **Impacto:** baja; la UI puede no reflejar el estilo al instante. Posible consistencia eventual por listing de referencia/algún cache; requiere revisión del backend si se quiere inline.

### Observaciones no defectos
- `GENERATION_IN_PROGRESS` (409) al lanzar 2 generaciones simultáneas: diseño intencional (GPU única 6 GB).
- Grupo `8cbd731e` en `error` (`orchestrator RPC image.generate falló: ComfyUI execution_error`) y `6d474157` en `error` (`[Errno -3] name resolution`) son **históricos** (previos a este EJ); los reruns de este EJ-5 terminaron OK.
- `GET /api/teacher/stats` y `GET /api/finetune/status` → 404; rutas reales bajo `/api/skills/gemini/…` (documentación de runbook a actualizar).

---

## Archivos de evidencia
Todos en `/tmp/opencode/ej5qa/`:
- `01_setup_status.json`, `02_books.json`, `03_status_{9644b225,70ecf7e6,4f9a0969}.json`
- `04_generate_i1.json`, `04_generate_i3.json` (202 regen), `04_generate_i3_hist_dns.json` (409 lock)
- `05_poll_d1.json.seq` / `05_poll_regen.json.seq` (secuencias de estados con timestamps)
- `06_design_i1.png` (1.27 MB), `06_design_regen.png` (1.43 MB), `06_palette.svg`, `06_mockup.png`, `06_design_detail.json`, `06_design_regen_detail.json`
- `07_skills.json`, `07_learned_styles_final.json`, `07_learn_style_resp.json`, `qa_style_name.txt`
- `08_technical_docs.json`, `09_teacher_stats.json`
- `10_approve.json`, `10_print_asset.png` (RGBA 1.42 MB)
- `11_index.html`, `11_chunk_index.js`, `chunk_studio-BpVpt-Zq.js` (+ resto de chunks)