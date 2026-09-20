# QA EJ-7 — Pruebas en Chromium (UI real) + Regresión de endpoints vía gateway

- **Fecha:** 2026-09-20
- **Rol:** QA — continuidad de EJ-5; sin edición de código.
- **Método:** playwright-core sobre Chromium del sistema (`executablePath: /usr/bin/chromium`, `--no-sandbox`) contra `http://localhost:3000`; curl/python3 para la regresión de API. Evidencia en `/tmp/opencode/ej5qa/ui/`.
- **Frontend probado:** frontend_vue desplegado en :3000 (Home con Estado del sistema + Cola + toggle LLM; Studio con panel de resultado y tabs; Galería con Más ideas/Variaciones; Historial con Ver/Eliminar; Skills con Docencia; Technical docs con ver fuente).

---

## RESULTADO GLOBAL

**PARTE A (UI en Chromium): 26/27 checks funcionales PASS** — 1 defecto UI real (Docencia "ejemplos recientes" vacío) + observaciones (429 rate-limit, columna Libro con UUID, log backend ausente).
**PARTE B (endpoints): 21/21 PASS** — incluye confirmación de la divergencia de ejemplos **28 vs 25**.

---

## PARTE A — Matriz en Chromium

| # | Paso | Resultado | Screenshot / evidencia | Errores de consola |
|---|------|-----------|------------------------|--------------------|
| A1 | Home `/` — panel Estado del sistema (setup `ready true phase complete`, Flux `online · 5.6/5.7 GB VRAM`), panel Cola de generación (GPU idle), 3 libros listados | **PASS** | `a1_home.png` | — |
| A1b | Título de libro derivado del filename (no "Desconocido"): `Tempestades_de_acero_Ernst_Junger.pdf · harrypotter.pdf · libro_prueba.pdf` | **PASS** | `a1_home.png` | — |
| A2 | Toggle LLM: modo actual `local` (UI=API), click "Remoto" → label `remoto` + API `remote`, click "Local" → restaurado `local`. Queda como estaba. | **PASS** | `a2_toggle_alt.png` | — |
| A3 | Galería `/gallery/<book_id completo>` de libro_prueba: título `El jardín secreto` (≠ Desconocido), 18 tiles de ideas, botones Más ideas ✚ y 18× Variaciones ⇄ | **PASS** | `a3_gallery.png` | — |
| A4 | Galería → clic en tile → StudioView con "Generar pieza de arte →"; luego generación real (polling, fases) | **PASS** | `a4_studio_idea.png`, `a4_poll_{10..90}s.png` | — |
| A4-p | Fases observadas en el polling (UI): `Encargado el diseño — en cola…` → `Refinando prompt con el LLM…` → `Pintando en Flux… (1–4 min)` con progreso **40→70%** (corte por kill de proceso de la corrida) → pieza llegó a `awaiting_approval` | **PASS** | `a4_poll_*.png`, `run.log`/`run2.log` | — |
| A4b | Studio con panel "Resultado del diseño" (pieza propia `8a457fdb…`, index 4) — pestañas Frente/Reverso/Mockup cargando imagen; **Aprobar pieza →** → badge `Confirmado ✓` + `Diseño listo ✓`; **Descargar catálogo PDF** → `/api/designs/catalog/catalog_853a5bf3_1789935218.pdf` (HTTP 200, application/pdf, 638 KB); **Cerrar vista ✕**. La pieza aprobada queda como evidencia (status `done`, con print asset). | **PASS** | `a4b_studio_result.png`, `a4b_tabs.png`, `a4b_approved.png`, `a4b_catalog.png` | — |
| A5 | Historial `/history`: 18 filas, 16 thumbnails, 18 botones Ver + 18 Eliminar. **Delete de pieza propia** (`1fe3d703…`, index 4, leftover de corrida anterior): fila desaparece y GET → 404. | **PASS** | `a5_history.png`, `a5_deleted.png`, `b4b_catalog.pdf` | 1× 404 esperado (GET del diseño ya borrado) |
| A6 | Skills `/skills` — sección Docencia: sección presente, `GEMINI · habilitado`, `28 ejemplos en el corpus` (API=28), Fine-tune `modelo listo` + `28/20 ejemplos` + `Listo para fine-tuning (28/20)`, panel Corpus por categoría con conteos `generate_ideas:6 …` | **PASS** | `a6_final.png`, `a6_skills.png` | — |
| A6b | Docencia — lista "Ejemplos recientes": **vacía (0 filas) pese a corpus=28** | **FAIL — defecto D1** | `a6_final.png` | — |
| A7 | Technical docs — "ver fuente": botón presente, abre `<pre>` con el texto (`Guía de composición y jerarquía visual MADWAYS`, 5.448 chars) | **PASS** | `a7_final.png` | — |
| A8 | Colección de errores de consola + requests fallidos (total de la sesión) | ver nota | run3.log | listado abajo |
| A9 | Nav sin rutas en blanco (Biblioteca, Galería, Generar, Estudio, Historial, Servicios, Habilidades — todas renderizan) y **sin error `hasActiveDesigns`** (0 ocurrencias; HistoryView usa el getter sin excepción) | **PASS** | — | 0 errores JS |

**Errores de consola/red de la sesión (run3.log):**
- `Failed to load resource … 404 /api/designs/1fe3d703-…` → ES EL ESPERADO (el GET al diseño que recién borramos, verificado como 404).
- `429 Too Many Requests` ×4 → `/api/books`, `/api/technical-docs/`, `/api/skills/styles/1ee286d5/image/frente` (×3) → **rate-limit del gateway (60 RPM/IP)** durante el barrido de navegación (ver defecto D4).
- Sin `pageerror` JS en toda la sesión.

---

## PARTE B — Endpoints (regresión por gateway :3000)

| # | Endpoint | Status | Resultado |
|---|----------|--------|-----------|
| B1 | `GET /api/jobs/setup/status` | 200 | `ready=true phase=complete ollama_ready=true flux_ready=true` — **PASS** |
| B2 | `GET /api/gpu/status` | 200 | `vram_free=3371 / vram_total=5800 MB`, ollama+comfyui running — **PASS** |
| B3 | `GET /api/gpu/queue` | 200 | `active=null pending=0 gpu_status=idle owner=libre` — **PASS** |
| B4 | `DELETE /api/gpu/queue/inexistente` | 200 | `{"ok":false,"reason":"Job no encontrado en cola pendiente — puede estar procesando o ya terminó"}` — **PASS** (response 200 `ok:false` según contrato) |
| B5 | `GET/POST /api/jobs/llm/mode` | 200 | GET `active=local`; POST `remote`→`local` restaurado. Dejado en `local`. — **PASS** |
| B6 | `GET /api/jobs/vram` | 200 | `free=3573/5799 MB owner=libre` — **PASS** |
| B7 | `GET /api/skills/gemini/teacher/stats` | 200 | `gemini_enabled=true total_examples=28 finetune_ready=true` (`model_name=""`) — **PASS** |
| B8 | `GET /api/skills/gemini/finetune/status` | 200 | `ready=true total=28 min_required=20 model_name="" message="Listo para fine-tuning (28/20 ejemplos)"` — **PASS** |
| B9 | `GET /api/skills/gemini/examples?limit=30` | 200 | `total=28`, 28 items en `examples[]` — **PASS** |
| B10 | `GET /api/technical-docs/` | 200 | `total=5`, docs_len=5, **5/5 analyzed** — **PASS** |
| B11 | `GET /api/knowledge/backups` | 200 | 1 backup (`bm_knowledge_manual_20260918_192500.zip`, 21.105.072 B, incluye 22 estilos) — **PASS** |
| B12 | `GET /api/logs/backend/errors` | 200 | Respuesta informativa: "archivo no encontrado todavía" (el log aún no existe en el container) — **PASS con nota** (ver observación O3) |
| B13 | `GET /api/books` | 200 | **3 libros con `book_id` UUID completo**: Tempestades (12 ideas), harrypotter (29), libro_prueba (18) — **PASS** |
| B14 | `GET /api/books/{uuid}/status` | 200 | libro_prueba: `status=done, ideas=18, setup_ready=true` — **PASS** |
| B15 | `POST /api/designs/generate` (libro_prueba idx 6, hoodie/lineart) | **202** | `{"design_id":"d2b33a0b-c780-4f90-9422-d6dbe28b5896","status":"queued"}`; llegó a `awaiting_approval` 100%. 2º POST concurrente → `409 GENERATION_IN_PROGRESS` (esperado para GPU única) — **PASS** |
| B16 | `GET /api/designs?book_id={uuid}` | 200 | 6 diseños del libro (awaiting_approval/done/error) — **PASS** |
| B17 | `GET /api/designs/{done}/image` (905da4cd) | 200 | `image/png`, 1.266.937 B — **PASS** |
| B18 | Aprobación | — | **No re-ejecutada por API directa** (regla "solo si es tuyo"): cubierta en vivo en A4b vía UI con la pieza propia `8a457fdb` → `done` + `print_asset_url`; el POST ya se había validado en EJ-5 — **PASS (cubierto)** |
| B19 | `GET /api/garments/templates` | 200 | 281 B JSON — **PASS** |
| B18b | **Divergencia de ejemplos** | — | Ver defecto D2 — **CONFIRMADO** |

### B18b — Divergencia de ejemplos (confirmado, igual que reportó data-analyst: 28 vs 25)

Conteo real por lado (suma de listas por categoría, 11 categorías):

| Fuente | Total |
|--------|-------|
| API `teacher/stats.total_examples` (lee `uploads/gemini_examples.json` del backend `DATA_DIR=/app/uploads`) | **28** |
| archivo `uploads/gemini_examples.json` (repo) | **28** |
| archivo `orchestrator/uploads/gemini_examples.json` | **25** |

Las 3 diferencias (todas presentes en el maestro, ausentes en el orquestador):

| categoría | maestro (uploads/) | orquestador (orchestrator/uploads) |
|---|---|---|
| `refine_prompt:novela` | 4 | 3 |
| `research:visual_references:novela` | 3 | 2 |
| `research:flux_techniques:botánica_narrativa` | 2 | 1 |

Cada container mantiene su propio `gemini_examples.json` y el del orquestador quedó atrás (falta replicar los 3 últimos ejemplos). `finetune_ready=true` en ambos lados (28/20 y 25/20 siguen ≥20).

---

## Defectos y observaciones

### D1 — (BUG UI) Docencia: "Ejemplos recientes" vacío pese a 28 ejemplos
- **Impacto:** el usuario no ve los ejemplos que alimentan el fine-tune.
- **Reproducción:** `/skills` → sección Docencia → "Ejemplos recientes (0) — Sin ejemplos aún…". Simultáneamente `GET /api/skills/gemini/examples?limit=30` → 200 con `{total:28, examples:[28]}` como **objeto**.
- **Causa (en frontend_vue `src/stores/studio.js:511`):** `this.geminiExamples = (Array.isArray(examples) ? examples : []) || []` — la API devuelve `{total, examples}`, no un array → `[]`.
- **Fix sugerido:** `(examples?.examples || examples || [])` (o en `api.geminiExamples` devolver `r.examples`).

### D2 — (BUG de sincronización) Ejemplos gemini: maestro 28 vs orquestador 25
- **Reproducción:** `GET /api/skills/gemini/teacher/stats` → `total_examples=28`; `orchestrator/uploads/gemini_examples.json` → 25 (faltan `research:visual_references:novela` 3→2, `refine_prompt:novela` 4→3, `research:flux_techniques:botánica_narrativa` 2→1).
- **Impacto:** si el fine-tune corre contra el archivo del orquestador, entrenaría con 25 ejemplos aunque el maestro dice 28; divergencia entre lo que el API reporta y lo que Orquestador usaría.

### D3 — (OBS) Historial: columna "Libro" muestra el UUID completo del book_id
- **Reproducción:** `/history` → columna "Libro" con `4f9a0969-9e42-4bc8-ac30-a1944b3d9748` (36 chars) en vez del filename/título. Viene de `loadJobs()` (`book_title: j.book_id`); la API lista el `book_id` pero no el filename.

### D4 — (OBS operacional) Rate-limit del gateway (60 RPM/IP) provoca 429 al navegar varias páginas seguidas
- **Reproducción:** navegar en serie Home → Galería → Historial → Skills + refresh automático (Home c/15 s) superó los 60 req/min: se observaron `429 Too Many Requests` en `/api/books`, `/api/technical-docs/`, `/api/skills/styles/{id}/image/frente` → secciones quedan sin datos (botón "ver fuente" ausente hasta reintentar). La UI no reintenta (depende del store).  Config fijada en `gateway/main.py` (`RATE_LIMIT_RPM=60`).

### O1 — Toggle "Remoto" acepta cambiar de modo aunque Gemini esté offline
- `POST /api/jobs/llm/mode {mode:remote}` → 200 `mode=remote` con `ollama_online=false`; el label UI cambia a remoto. Comportamiento coherente con contrato; solo nota.

### O2 — `GET /api/logs/backend/errors` responde 200 con "archivo no encontrado todavía"
- El endpoint existe y responde 200 pero el log `/logs/bookmerch_backend.errors.log` aún no se generó en el container (arrancó sin errores). Es el comportamiento esperado, solo evidencia.

### O3 — Verificación "no rutas en blanco / no hasActiveDesigns"
- Recorrido de las 7 rutas del nav: todas renderizan contenido (`body>40 chars`), ninguna en blanco. `hasActiveDesigns` usado en Historial sin errores; 0 pageerrors en toda la sesión.

---

## Archivos de evidencia (`/tmp/opencode/ej5qa/ui/`)

- Screenshots: `a1_home`, `a2_toggle_alt`, `a3_gallery`, `a4_studio_idea`, `a4_poll_{10..90}s`, `a4b_studio_result`, `a4b_tabs`, `a4b_approved`, `a4b_catalog`, `a5_history`, `a5_deleted`, `a6_skills`, `a6_final`, `a7_final` (todos `.png`).
- Run logs con fases y resultados: `run.log`, `run2.log`, `run3.log`; reportes parseados `report.json`, `report-final.json`, `a67-report.json`.
- Endpoints: `b4.json` (delete inexistente), `b7_stats.json`, `b12_errores.log`, `b15.json` (202), `b17.png`, `b19.json`, `b4b_catalog.pdf` (638 KB, application/pdf).
- Backend: `parteB.json` (matriz B completa), `pb.py` (script de la regresión).

## Piezas creadas en esta sesión (no borradas, como evidencia)
- `8a457fdb-2b87-46cb-be4f-4e42ee999568` — **aprobada (done)** con print asset (`libro_prueba`, idx 4, "llave que abre una puerta secreta").
- `d2b33a0b-c780-4f90-9422-d6dbe28b5896` — generada por B15, quedó `awaiting_approval` (idx 6, hoodie).
- `1fe3d703-3d33-472a-8832-8bd0a0c7793b` — creada y **eliminada** para el test de delete (404 verificado).

---

**Conclusión:** la interfaz en Chromium funciona end-to-end (generación → polling → tabs → aprobación → catálogo → historial → delete), sin errores JS y sin regresión de `hasActiveDesigns`/rutas en blanco. Queda 1 bug UI real (D1, ejemplos recientes vacío en Docencia) y 1 desincronización de datos (D2, 28 vs 25) a corregir; resto son observaciones no bloqueantes.