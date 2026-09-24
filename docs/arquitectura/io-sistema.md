# io-sistema.md — Mapeo formal de Entradas/Salidas del sistema

**Fase**: F0 del `plan-trabajo-brain-diseno.md` (I/O formal)
**Fecha**: 2026-09-20 · **Estado**: v1
**Rol**: data-analyst / IA-engineer (documentación y diseño — solo `docs/`)
**Fuente**: lectura del código real (backend, orchestrator, frontend_vue) + docker-compose
**Contrato de la fase**: NO se toca código ni datos en esta fase; este documento es la base de diseño del brief estructurado (`V2_BRIEF`) y del gate `gate-f0.md`.

---

## 1. Convenciones de nodo

Cada nodo se documenta como:

| Clave | Qué contiene |
|---|---|
| **Entrada** | tipo + esquema + origen |
| **Salida** | tipo + esquema + destino |
| **Efectos secundarios** | PostgreSQL / Redis / MinIO / disco |
| **Modo de falla** | comportamiento ante error (crítico = aborta el job → estado `error`; no crítico = continúa sin la pieza) |

Leyenda de rutas de código: `B:` = `backend/`, `O:` = `orchestrator/`, `F:` = `frontend_vue/src/`.

---

## 2. Mapa de alto nivel

```
cliente (libro) ──► POST /api/books/upload        (B:api/routers/books.py:76)
cliente (brief) ──► POST /api/books/{id}/analyze  (B:api/routers/books.py:159, body AnalyzeRequest)

Backend FastAPI (uvicorn --workers 2, limit-concurrency 20)
  ├─ Redis  : gpu:queue · bookmerch:job:{id} · bookmerch:generation:active_design_id ·
  │           bookmerch:worker:heartbeat · setup:flux_progress · stats:* · progress:{uuid}
  ├─ Postgres: books(+content_hash, client_brief) · designs · analysis_cache (hash→analysis+ideas)
  ├─ MinIO  : style references (aprende estilos) — NO crítico
  │
  ├─ gpu-worker (B:worker/gpu_worker.py) — 1 proceso, loop de cola
  │    ├─ RPC orchestrator /rpc  (O:main.py)  [pickle b64, timeout 1200s, retries DNS 4]
  │    │    ├─ lane OLLAMA: llm.analyze_book · llm.generate_ideas · llm.generate_variations ·
  │    │    │              llm.refine_prompt · llm.plan_complements
  │    │    └─ lane FLUX  : image.generate (→ ComfyUI flux1-schnell)
  │    ├─ post-proceso: LayerCompositor · ColorProfile(Pantone) · NarrativeCopy ·
  │    │                PrintSVG · MADWAYS compositor (frente/reverso)
  │    └─ Teacher en background (asyncio.create_task): Gemini o Self según Capa A
  └─ Teacher worker (B:infrastructure/gemini|self_teacher) → gemini_examples.json (DATA_DIR)
       └─ few-shots consumidos por infra/ollama en próximas generaciones
```

---

## 3. Bordes externos (HTTP / SSE / health)

### 3.1 Subida de libro — `POST /api/books/upload`
- **Entrada**: `multipart/form-data` `file` (.pdf o .txt, ≤ 50 MB hard / >10 MB warn + cola ≥3 → 503).
- **Salida** (200): `{book_id, filename, status:"uploaded", file_mb}`.
- **Efectos**: disco `uploads/{book_id}/{safe_name}` (sanitizado anti path-traversal, `B:storage:55`); fila book en Postgres (`UPLOADED/0`).
- **Modo de falla**: 400 extensión/vacío; 413 tamaño; 503 cola llena (solo grandes); 500 lectura. No analiza (solo guarda).
- **Pérdida relevante**: el content_hash se calcula después, en el worker (`B:gpu_worker:249`). No hay hash en el borde.

### 3.2 Disparador de análisis (donde vive el brief)
- **Entrada**: `POST /api/books/{id}/analyze`, cuerpo `AnalyzeRequest {client_brief?: str|null, force_regenerate?: bool=false}` (`B:books.py:154`).
- **Salida** (202): `{status:"queued", book_id, has_brief, force_regenerate}`.
- **Efectos**: `trigger_analysis.execute_async` (`B:book_use_cases:89`) → `book.client_brief` persistido si viene, `status→queued`, enqueue `GpuJob(ANALYZE, book_id, client_brief, force_regenerate)` en `gpu:queue`.
- **Modo de falla**: 404 libro; 400 si `idea out-of-range`; nota: si el libro ya está en progreso (`QUEUED/EXTRACTING/ANALYZING/GENERATING_IDEAS`) **retorna silenciosamente sin encolar** (no es error).
- **Brecha hoy**: el frontend **nunca envía `client_brief`** (`F:api.js:100`: solo `{force_regenerate}`), y la UI no expone el campo. El brief existe en el contrato y viaja hasta los seeds del proposer, pero no hay punto de entrada humano. → F0/F2.

### 3.3 Polling de estado del libro — `GET /api/books/{id}/status`
- **Salida**: `_book_response` (`B:books.py:25`): `book_id/filename/status/progress/error/analysis{...10+ campos...}/ideas[{nombre,tipo,descripcion,elemento_central,paleta,prompt_en,negative_prompt,fuente_narrativa}]` + `setup_ready:true` (hardcode, la disponibilidad real va por `ping-ollama`).
- **Efectos**: lectura Postgres; ya no consulta Redis por request (`v59.3`).
- **Modo de falla**: 404 libro.
- **Pérdida relevante**: la serialización de ideas NO expone `composicion` (campo v48 usado por teacher/compositor) ni `angulo`/`tension` (no existen aún — los agrega F0/F2). El status tampoco expone `web_research` ni `client_brief`.

### 3.4 Colección — `GET /api/books`

### 3.5 Ideas extra — `POST /api/books/{id}/more-ideas` (202, enqueue `MORE_IDEAS`, acepta `client_brief`+`batch`) y `POST /api/books/{id}/ideas/{i}/variations` (202, enqueue `VARIATIONS`).

### 3.6 Generación de diseño — `POST /api/designs/generate`
- **Entrada**: `GenerateRequest {book_id, idea_index, garment="tshirt", style="lineart", custom_prompt="", learned_style_id="", garment_color="1A1A1A", trend_key=""}` (`B:designs.py:82`).
- **Salida** (202): `{design_id, status}`.
- **Efectos**: lock atómico `SET NX EX 1500` en `bookmerch:generation:active_design_id` (por usuario, no global); `create_design` → fila design + `GpuJob(GENERATE, blueprint=JSON, garment_color, trend_key)`.
- **Modo de falla**: 409 `GENERATION_IN_PROGRESS` (gestión auto-heal de huérfanos); 404 libro; 400 idea_index.
- **Brecha**: el body NO tiene `position`/`text`/`reverso`; el layout del mockup lo decide el worker (ver 6).

### 3.7 Lectura de diseños
- `GET /api/designs?book_id=` · `GET /api/designs/{id}` → `_design_response` (`B:designs.py:93`): incluye `image_url`, `image_url_back`, `print_svg_url/layers/paths/mm`, `color_profile_svg_url/data`, `composed_url`, `print_asset_url`, `compositor_meta`, `narrative`, `prompt_used`, `learned_style_id`, aliases legacy (`id`, `garment_type`, `idea_nombre`).
- `GET /api/designs/{id}/image` y `/image/back` → PNG (FileResponse, path sanitizado).
- `GET /api/designs/file/{path}` → SVG/PNG/PDF desde outputs (whitelist extensiones + anti path-traversal).
- `GET /api/designs/generation/session` (lectura del lock).

### 3.8 Mockup a pedido — `GET /api/designs/{id}/mockup`
- **Entrada** (query): `color=1A1A1A, garment∈{tshirt,hoodie,longsleeve,totebag,cap,poster}, position∈{back_center,chest_left,full_back,center}, size∈[600,3000], text_line1/2/3, text_position∈{back_bottom,front_bottom,back_top}` (`B:designs.py:221`, `B:mockup.py:50/113`).
- **Salida**: PNG compuesto.
- **Brecha**: el frontend llama `designMockupUrl(id,garment,color)` **sin position ni texto** (`F:api.js:164`) → siempre `back_center` y texto default. El selector DTG (posiciones elegibles, espejo en back/sleeve) es deuda de F3.

### 3.9 Aprobación y catálogo
- `POST /api/designs/{id}/approve` (solo desde `awaiting_approval`): rembg (CPU-bound en thread) → `{design_id}/print_ready_{id12}.png` → `approve_async` → `DONE`. 400/404 si estado o imagen no válida.
- `POST /api/designs/{id}/catalog-preview`: preview 512px con marca de agua diagonal `BookMerch`.
- `POST /api/designs/catalog` (≤15 diseños): reportlab → `catalog_{uuid}_{ts}.pdf` (A4, una página por diseño, watermark diagonal, propuesta de venta). Salida `{filename, url, designs_count}`.
- `GET /api/designs/catalog/{filename}` y `DELETE /api/designs/{id}` (borra DB + `outputs/{design_id}/`).

### 3.10 SSE de progreso — `GET /api/designs/{id}/progress`
- **Salida**: `data: {"status","progress"}` cada cambio; cierre con evento final (imagen_url/error) si `done|error`; ventanas: `generate_deadline_secs+60` → `data:{"error":"timeout"}`; 3 None seguidos de DB → `data:{"error":"design_not_found"}`.

### 3.11 Sistema/health
- `/health` (versión) · `/health/deep` (redis/postgres/minio → `ok|degraded`).
- `/api/health/ollama` · `/api/health/comfyui` · `/api/health/minio` · `/api/health/worker` (heartbeat + cola).
- `/api/jobs`: `ping-ollama`, `ping-flux`, `vram`, `vram/clear-queue` (admin), `setup/status`, `flux/status`, `llm/status`, `llm/mode` GET/POST (admin), `/{job_id}` (404 si expiró).
- Gateways: CORS restringido; requests mutantes exigen `X-Api-Key` (`F:api.js`); rate-limit en gateway.

### 3.12 Docencia / knowledge (bordes del "cerebro")
- Skills: `GET /skills`, `GET /skills/trends` (+CRUD+reset+build-prompt), `GET /skills/learned-styles`, `POST /skills/learn-style` (multipart imágenes → StyleLearnerDB en MinIO/disco), `POST /skills/styles/match`, `GET /skills/styles/{id}/image/{side}`, `POST /skills/genre/route`, `GET /skills/genre/blocks`, `GET /skills/gemini/teacher/stats`, `GET /skills/gemini/examples` (+DELETE), `POST /skills/gemini/intensity-check`, `GET /skills/gemini/finetune/{status,export,modelfile}`, `POST /skills/gemini/finetune/{run,activate}`.
- Knowledge: `GET/POST /knowledge/backups` (+restore/restore-upload/delete/download) — respaldo de `gemini_examples.json` y learned_styles (`BM_BACKUP_DIR=/app/uploads/knowledge_backups`).
- TechnicalDocs: `GET /technical-docs`, `POST /technical-docs/upload`, `POST /technical-docs/match`, `GET /technical-docs/{id}/source`, `GET /technical-docs/{id}`.

---

## 4. Pipeline ANALYZE (worker, `B:worker/gpu_worker.py:207`)

Flujo por nodo con I/O, efectos y modo de falla. Progreso: `10→30→60→65→...→100`.

| # | Nodo | Entrada | Salida | Efectos | Falla |
|---|---|---|---|---|---|
| 1 | `validate_book` | `book_id` (job) | `Book` | — | descarta job si no existe |
| 2 | `extract_text` | `book.path` (disco) | `text: str` (PDF completo, paralelo, fallback OCR; `read_file` → `_truncate`) | `EXTRACTING/10` | crítico → `update_error`+raise |
| 3 | `cache` | SHA-256 del PDF | `content_hash` + `cached_analysis/ideas` si hit (o None) | `set_content_hash` (DB books) · `AnalysisCacheRepository.get/set` (Postgres, tabla `analysis_cache`) | no crítico (sigue sin caché) |
| 4 | `llm_analyze` | `text` (RPC `llm.analyze_book`, progreso por pub/sub `progress:{uuid}`) | `BookAnalysis` (v59: lectura multi-chunk, `cobertura_pct`, `tono_dominante`+distribución) | `ANALYZING/30→60` · Capa A `detect_content_intensity` · teacher de ANÁLISIS en background | crítico |
| 5 | `web_research` | `analysis` | `analysis.web_research` (`BookResearch.to_dict()` con `referencias_viz`, `tendencias_diseno`) — 2 llamadas en paralelo | re-guarda caché si nuevo | no crítico (best-effort) |
| 6 | `blueprint` | `analysis` | `DesignBlueprint` (`composition_mode`, `visual_tone`, `subgenre`, `confidence`) | — | no crítico (`blueprint=None`) |
| 7 | `seeds` | `analysis`, `client_brief` | `NarrativeMatrix.build(max_seeds=25)` × `PermutationSelector.select(n=15, brief)` → `narrative_seeds_section` + `research_visual_references` + `technical_brain` (scoring determinista sobre `technical_docs/index.json`) | — | no crítico (sin semillas) |
| 8 | `llm_generate_ideas` | `analysis` + `client_brief` + `blueprint` + seeds + technical | `list[DesignIdea]` — 2 lotes (8+7), `num_ctx=14336` con seeds / `10240` sin, `temp=0.97`, validator JSON con 3 retries | caché `analysis_cache` · teacher de IDEAS/COMPOSICIÓN/COMBINACIÓN en background (Gemini o Self según ruteo) | **crítico**: 0 ideas → `RuntimeError` → book `error` |
| 9 | `save_analysis` | `analysis`+`ideas` | `_metadata_fallback` (título/autor desde filename) + `_prune_analyze_ideas` (dedup nombre / `elemento_central` solapado ≥0.7 / nombre==tipo / `prompt_en` <60 palabras → descarta; red de seguridad: top-4 por prompt más largo) | `update_analysis` → **`DONE/100`** en DB | crítico |
| 10 | `stats` | ideas | — | Redis `stats:ideas:generated` (zset), `stats:ideas:types:generated` (hash), `stats:ideas:total_generated` | no crítico |

**Modo de falla global**: excepción → `update_error(book_id, e)` + re-raise (loop cuenta `jobs_failed`); al final `gpu_state.set_idle()` (el swap de VRAM lo decide el orquestador, no aquí).

**Brief — dónde entra hoy**: `job.client_brief or book.client_brief` se inyecta SOLO en (a) `PermutationSelector.select(seeds, brief=...)` y (b) `generate_ideas(client_brief=...)`. No altera el análisis (paso 4), no se refleja en `web_research`, ni llega a `refine_prompt` del diseño. → la espiga F1/F2.

---

## 5. Pipeline DESIGN (worker, `B:worker/gpu_worker.py:977`)

| # | Nodo | Entrada | Salida | Efectos | Falla |
|---|---|---|---|---|---|
| 1 | `validate_design` | `design_id` | `Design`, `analysis` del libro | — | descarta job |
| 2 | `refine_prompt` | `idea`+`garment`+`style`+`learned_style`+`blueprint_context`+`flux_tech_section`(web fresca)+`tono_dominante`+`technical_section` | `{prompt, negative_prompt, model_recommendation}` + enriquecido blueprint | `REFINING_PROMPT/10→35` · teacher de REFINE en background | no crítico (usa prompt original: "Refinamiento fallo ... usando prompt original") |
| 3 | `generate_image_flux` | `prompt/negative/w/h/design_dir` (RPC `image.generate`, lane FLUX) | `{design_id}/artwork_{id12}.png` | `GENERATING/40`, ticker 42→90 · `update_result` → **`AWAITING_APPROVAL/100`** | crítico (rembg-ready timeout 1200s) |
| 4-A | `layer_compositor` | `flux_path`+`blueprint`+`size`+`print_asset=True` | `ComposeResult{composed_png, print_asset_png (transparente), layers_applied, filters_applied}` | — | no crítico |
| 4-B | `color_profile` | `composed_png` | `ColorProfile` 5 tintas → `palette.svg` + `color_profile_data` (pantone con weight_pct) | disco `{design_id}/palette.svg` + storage + DB | no crítico |
| 4-C | `narrative_copy` | título+autor+blueprint+paleta | `{headline, tagline, body_copy, pitch_line, hashtags}` (Ollama, `OLLAMA_MODEL`) | DB `designs.narrative` | no crítico |
| 4-D | `print_svg` | `print_asset_png`+`color_profile` | `print.svg` (SVG serigrafía: ink_layers Pantone, paths, `canvas_mm`) | disco `{design_id}/print.svg` + storage + DB | no crítico |
| 4-E | `madways_compositor` | `flux_path`+`garment_color`+`garment` | **frente**: `back_center` sin texto · **reverso**: `full_back` + `TextConfig(título, autor, "MADWAYS", back_bottom)` → `mockup_front_{id12}.png`, `mockup_back_{id12}.png` | `update_result_back` · `update_result_composed` | no crítico (continúa sin mockup) |
| 4-F | `marcar_aprobacion_pendiente` | — | — | restaura **`AWAITING_APPROVAL/100`** (madways pisó a `GENERATING/95`) | no crítico |

**Modo de falla global**: `update_error(design_id)` + cancel ticker + raise; el lock de generación se libera desde aquí o por auto-heal del router.

---

## 6. Docencia (educación del modelo — 3 capas)

- **Capa A — `detect_content_intensity`** (`B:gemini`, local 100%): clasifica `{genero,mood,temas,simbolos}` → `route_to_gemini`. Si alta intensidad → Self Teacher (nunca se llama a Gemini con contenido que bloqueará de todos modos; falsos positivos baratos).
- **Capa B — `SelfTeacher`** (critica local con Ollama, `SELF_SCORE_THRESHOLD=6.5`, cooldown 300s): guarda en categorías `*_self_taught:*` del MISMO `gemini_examples.json`. En vivo `self_taught=0` (0%).
- **Capa C — `GeminiTeacher`** (`B:gemini`, `GEMINI_EVAL_MODEL=gemini-3.5-flash-lite`, `GEMINI_TEACH_MODEL=gemini-3.6-flash`): evalúa con rúbrica de 4 criterios (originalidad visual / especificidad / potencial comercial / calidad prompt); score 0–10; `SCORE_THRESHOLD=6.5`; bajo umbral → genera ejemplo ideal y lo guarda (`MAX_EXAMPLES_PER_TYPE=8`, `TEACH_COOLDOWN_SECS=300`); safety `BLOCK_ONLY_HIGH`; cobertura por dimensión: `generate_ideas`, `refine_prompt`, `composition`, `combination`, `analyze_book`, `research:*`.
- **Consumo de few-shots**: `ollama.generate_ideas` inyecta `get_few_shots("generate_ideas", genero)` + composición + combinación + Self; `refine_prompt` usa `_get_combined_refine_few_shots`. Filtrado estricto por género normalizado.
- **Normalización de género** (`_normalize_genero`): mapa macro (`fantasia→fantasia`, etc.), sin match → categoría aislada. **Bug moderno**: "Novela de fantasía" (tilde) NO matchea `fantasia` → book sin few-shots → topofilia/parrots.
- **Storage**: `GeminiExamplesDB` → `{DATA_DIR}/gemini_examples.json`. **Estado real verificado hoy**: `uploads/gemini_examples.json` (host root, montado en backend y gpu-worker) = **15 ejemplos** (rev 2026-09-20 16:04); `orchestrator/uploads/gemini_examples.json` = **12** (muerto: el orquestador no lo lee). → **Regla F4: única-fuente** (sin cambios en F0).
- **Finetune**: `check_finetune_ready` + export JSONL + modelfile + run/activate. En vivo `finetune_ready=true` pero `model_exists=false` (apunta a un modelo que no existe).
- **Learn-style/skills** (MinIO, no crítico): imágenes → estilo aprendido (frente+reverso) para `learned_style_id` en refinado.

---

## 7. Orquestador / GPU / cola

- **Worker loop** (`B:gpu_worker.py:1732`): dequeue `gpu:queue` → heartbeat `bookmerch:worker:heartbeat` → dispatch por `JobType` (ANALYZE/GENERATE/MORE_IDEAS/VARIATIONS) → `bookmerch:job:{id}` status `queued→processing→done|error` (TTL 86400; TTL de procesando 1h → expira si el worker murió).
- **RPC**: `O:orchestrator/main.py /rpc` — payload `{target, method, kwargs_b64(pickle), progress_channel, label}`; timeouts 1200s; reintentos SOLO en ConnectError/DNS (antes de transmitir nada, no doble-genera).
- **Scheduler** (`O:scheduler.py`): 2 carriles `ollama`/`flux`; ventana de batch `ORCH_BATCH_WINDOW_S=0.75` → junta jobs del mismo modelo y evita swaps inútiles (single swap por ráfaga).
- **VRAM** (`O:vram.py`, único dueño de carga/descarga): `ensure_ollama`/`ensure_flux`/`unload_*` con 3 intentos + verificación `_vram_status`; `gpu_state.owner ∈ {ollama,flux,libre}`.
- **Modo LLM**: `llm/mode local|remote` (`OLLAMA_LOCAL_URL` vs `OLLAMA_REMOTE_URL`), default `local`. `OLLAMA_MODEL=llama3.2:3b` (débil — todo el diseño de diversidad/ángulos debe degradar sin él).

---

## 8. Estados y transiciones (completas, hoy)

### BookStatus (B:entities.py:15)
```
uploaded ─► queued (analyze) ─► extracting (10) ─► analyzing (30→60) ─► generating_ideas (65→…) ─► done (100)
                ▲                    │                                                 │
                └──────── rebuild (trigger_analysis cuando status DONE/ERROR/UPLOADED) ─┘
                error ─┐ (update_error en cualquier paso crítico — EXTRACTING..GENERATING_IDEAS)
```
- **Faltantes para UI**: no hay estado "brief en cola" ni job-level para `MORE_IDEAS`/`VARIATIONS` en el `Book`; el progreso granular de ANÁLISIS solo es `30→60` (chunks) y `65→…` (ideas). El `client_brief` se persiste pero no se distingue una sesión con brief en el status.

### DesignStatus (B:entities.py:25)
```
queued ─► refining_prompt (10→35) ─► generating (40→95, ticker) ─► awaiting_approval (100)
   │                                                                    │
   │                                                                    ├─► done (approve: rembg → print_ready)
   │                                                                    └─► error (update_error)
   └─► error
```
- **Faltantes para UI**: no hay estado de "mockups generándose" aparte de `generating`; la aprobación es binaria (sin rechazo/iteración sobre la misma idea); el `DELETE` es inmediato (sin "archivado").

---

## 9. PUNTOS DE PÉRDIDA DE INFORMACIÓN (top, para F1–F5)

Cada fila: campo / origen (creador) / consumidor esperado / consumidor real / por qué se pierde / dónde conecta.

1. **`client_brief` nunca llega por UI** — `AnalyzeRequest.client_brief` y `Book.client_brief` existen, pero `F:api.js analyzeBook` solo manda `force_regenerate` y no hay input en el store. El dato "qué quiere el cliente" no existe en la práctica. → **F0**: agregar el campo de UI; **F1/F2**: hacerlo entrar a los seeds del proposer y al scoring `idea_score`.
2. **`angulo`/`tension` no existen** — el brain crea ideas "planas" (sin eje de tensión). `DesignIdea` no los serializa ni los genera. El gate F0 fuerza su aparición con brief. → **F2** (proposer v2 + best-of-K).
3. **`BookAnalysis.simbolos`, `web_research`, `tono_dominante` no se consumen aguas abajo** — se generan y se sirven al frontend, pero `generate_ideas` solo usa `simbolos` (topofilia) y ramas de `web_research` para seeds; `tono_dominante` solo elige la "voz creativa" y la paleta del blueprint. La riqueza analítica no alimenta la selección de idea (no hay `idea_score`). → **F1** (Capa A read-only `/api/v2/ideas/criterio`).
4. **`composicion` se genera pero no se expone** — el prompt de ideas la pide (`composicion: [ELEMENTO PRINCIPAL] ocupa [%]%...`), el teacher la evalúa, pero `_book_response` NO la serializa y `generate` no la inyecta al prompt de Flux (solo `refine` recibe el blueprint). El frontend no puede mostrarla. → **F0**: exponer en status.
5. **Posiciones de prenda DTG no elegibles** — hay 7 `PRINT_ZONES` (chest_center, chest_left_pocket, full_back, back_upper, sleeve_left, collar_back, full_front) y guía Printify con medidas reales, pero `PositionLiteral` soporta 4, el mockup es `back_center`/`full_back` fijos por el worker, y la UI no manda `position`. → **F3** (posiciones elegibles + reverso independiente + espejo).
6. **Espejo `gemini_examples.json` divergente** — 15 (live, root `./uploads`, leído/escrito por teacher) vs 12 (orquesta muerto). Escribir y leer de archivos distintos rompe el ciclo de aprendizaje. → **F4** (única-fuente + escritura única).
7. **Rechazo silencioso en analyze** — `trigger_analysis.execute_async` no informa si ya había un análisis en curso ("no op segun in_progress"). Una UI que re-encola sin saberlo pierde el brief nuevo. → **F0**: devolver estado explícito.
8. **`narrative`/`print_svg`/`palette` se calculan "no crítico"** — si fallan no hay retry ni aviso al usuario; el asset de impresión (print.svg) puede quedar ausente sin que el catálogo lo note (el catálogo usa `image_url`, no print.svg). → QA `gate-f0` + cobertura de monitorización.

---

*Anexo: archivos clave leídos para este mapeo* — `B:api/routers/{books,designs,jobs,skills,garments,knowledge,technical_docs,gpu_monitor}.py`, `B:worker/gpu_worker.py`, `B:core/domain/entities.py`, `B:core/use_cases/{book,design}_use_cases.py`, `B:infrastructure/{ollama,gemini,self_teacher,storage,postgres,redis,orchestrator_client}/__init__.py`, `O:{main,scheduler,vram}.py`, `F:services/api.js`, `F:stores/studio.js`, `docker-compose.yml`.