# CHANGELOG — BookMerch

> Consolidado a partir del historial en `docs/cambios/historial/`. Formato
> [Keep a Changelog](https://keepachangelog.com/) simplificado.
> Los documentos originales detallados permanecen archivados en
> `docs/cambios/historial/`.

## [v48.0.0] — Cerebro de ideas: creative brain + technical brain

### Nuevo: Cerebro técnico (`infrastructure/technical_brain/`)
- **`backend/infrastructure/technical_brain/__init__.py`** (nuevo): ingiere
  documentación de producción (PDF/TXT/MD de estampado, color, prendas,
  tipografía) y la convierte en reglas accionables.
  - `TechnicalDocsDB` — persistencia en `uploads/technical_docs/index.json` +
    fuentes en `uploads/technical_docs/<doc_id>/` (patrón StyleLearnerDB,
    read-modify-write para los 2 workers); dedup por `content_hash`.
  - `analyze_technical_doc` — Ollama `/api/chat` (temp 0.2, `num_ctx` 8192,
    timeout 180s) → JSON estructurado (categorías + reglas + prohibiciones).
  - Matching **determinista por tokens** (`match_docs_to_idea` /
    `match_docs_to_analysis`) — sin LLM en runtime; la prenda pesa doble.
  - `build_technical_section` → bloque "DIRECTIVA TÉCNICA — VIABILIDAD DE
    PRODUCCIÓN" en 7.3: `render del bloque`.
- **API** `backend/api/routers/technical_docs.py` (nuevo, registrado en
  `main.py`): `POST /upload`, `GET /`, `GET /{id}`, `GET /{id}/source`,
  `DELETE /{id}`, `POST /match`.
- **Inyección en el pipeline** (ambos espejos de Ollama + `OrchestratorLlmAdapter`):
  - `generate_ideas(... technical_section=None)` → `_technical_guide` después de
    `{research_section}`.
  - `refine_prompt(... technical_section=None)` → `technical_section_block`
    después de `{blueprint_section}`.
  - `gpu_worker.py`: `handle_analyze`, `handle_more_ideas` y `handle_generate`
    resuelven la directiva con `get_technical_section_for_analysis/idea`
    (nunca lanzan: excepción → sin directiva).
- **Backup/restore** `knowledge_sync.py` v2.2: incluye `technical_docs/index.json`
  + fuentes (`technical_docs/sources/<id>/`); estado expone `technical_docs`.
- **Docs**: `docs/arquitectura/cerebro_ideas.md` (diseño del brain) enlazado en
  `docs/index.md`.
- **Frontend Vue**: sección "Cerebro técnico" en `SkillsView.vue` (subida,
  estado, fuente, borrado) + endpoints en `services/api.js` + `loadTechDocs` en
  el store. Verificado con `npm run build` (38 módulos).
- Fallos tolerados: análisis LLM no-JSON → `status='failed'`; PDF escaneado →
  `status='extraction_error'` + HTTP 400; worker siempre degrada a sin-directiva.

## [Sesión 2026-09-19] — Frontend Vue + estabilidad + documentación

### Frontend Vue (`frontend_vue/` — desplegado en `:3000`)
- **Containerizado**: `Dockerfile` multi-stage (Node 20 → nginx) y `nginx.conf`
  (SPA + `/api`/`/outputs` → gateway:9000). El servicio `frontend` del compose
  ahora construye `./frontend_vue`; **el frontend Flutter fue retirado**
  (`frontend_flutter/` eliminado).
- **API real**: eliminadas rutas inexistentes (`/api/gallery`,
  `/api/designs/catalog` como lista, `/api/skills/genre/jobs`); `matchStyles`
  ahora es `POST /api/skills/styles/match`; las ideas se leen de
  `GET /api/books/{id}/status`. Alias heredados apuntan a `/api/designs`.
- **Store Pinia** reescrita con los métodos que pedían las vistas
  (`openGallery`, `loadJobs`, `loadGenreBlocks`, `loadTrends`, `loadSkills`,
  `loadPending`, `generateArt`) y normalización de las respuestas reales del
  backend (books, designs, skills dict→array, trends score→%, bloques A–E).
- **CSS**: se definieron `.elevated-button`, `.design-tile`,
  `.group-card-space`, `.btn-sm` (antes faltaban y rompían el layout).
- **Vistas** adaptadas a los datos reales: Home usa `ideas_count`/`status`;
  Gallery pinta swatch de `paleta[0]`; Studio muestra `fuente_narrativa`/
  `tipo` y la paleta real (no `pantone_name`, que no existe en ideas);
  History colorea `done`/`awaiting_approval`.
- **Verificado**: `npm run build` (38 módulos) + coincidencia de shapes
  contra el gateway `:9000` en ejecución.

### Backend
- **`infrastructure/skills/__init__.py` — `_save_index` read-modify-write**:
  con `--workers 2` cada worker tenía su copia de `_style_db` en memoria y al
  guardar sobreescribía los estilos del otro. Ahora mergea desde disco antes
  de escribir. (Requiere `docker compose restart backend` tras editar.)
- **`worker/gpu_worker.py` — swatches**: `pantone_name`/`visual_weight`
  reemplazados por `pantone_code`/`weight_pct` (los nombres reales de
  `ColorSwatch`).
- **Dedup de ideas** en `infrastructure/ollama/__init__.py` y
  `orchestrator/infrastructure/ollama/__init__.py` (evita ideas duplicadas de
  lote1/lote2).
- **Redis sin persistencia** (`--save ""`): el flag `setup:ready` se pierde al
  reiniciar el daemon; se república con
  `docker compose up -d --force-recreate --no-deps model-downloader`.
- **B2 — `_gemini_router` muerto eliminado** de `api/routers/skills.py`: la
  `gemini_teacher_stats` duplicada (en un router nunca montado) se eliminó;
  queda una sola ruta `/api/skills/gemini/teacher/stats`.
- **B3 — un solo router en `/api/designs`**: `GET /api/designs/{design_id}/mockup`
  se movió al router de `designs.py` (antes vivía en `mockup_router` aparte).
  `api/routers/mockup.py` quedó como librería de helpers
  (`get_mockup`, `compose_madways_mockup`, `TextConfig`) y ya no se monta en
  `main.py` ni se exporta desde `api/routers/__init__.py`.
- **Verificado**: restart limpio, 46 tests de `LayerCompositor` en verde,
  E2E completo (idea "La llave no abra", hoodie/lineart) → `done` con los 6
  artefactos vía URLs reales (`image`, `image_back`, `print_svg`, `palette`,
  `composed`, `print_asset`) y `/mockup` 200 PNG.
- **Regresión completa** registrada en
  `docs/pruebas/2026-09-19-regresion-completa.md`: 27/27 GET 200,
  catálogo PDF, validaciones 422, ciclo DELETE, SSE, GPU liberada.

### Documentación
- **Sitio VitePress** (`docs/`, v1.6.4): portada, guía (empezar/despliegue/
  operación), arquitectura, referencia de API, frontend, inventario y
  cambios (bugs B1–B9 + historial v36–v62). Los markdown planos
  (`ARQUITECTURA.md`, `API.md`, `DEPLOYMENT.md`, `FRONTEND.md`, `ESTRUCTURA.md`,
  `CREATIVIDAD.md`, `historial/*`) fueron migrados al sitio y eliminados.
- Obsoletos eliminados: `backend/INFORME_TECNICO.txt` (contenido migrado a
  `docs/cambios/conocidos.md`), `SESION_2026-09-18.md`,
  `scripts/continuar_subida_estilos.sh`.

## [v62] — Auditoría de producción

### Seguridad y despliegue
- **MinIO → `quay.io`**: el registro oficial evita el rate-limit anónimo de
  Docker Hub (`repository does not exist`).
- **Ollama y ComfyUI solo en `127.0.0.1`**: no se exponen a la red del host.
- **`HF_TOKEN`** ahora pasa al contenedor `model-downloader` → descargas
  autenticadas de HuggingFace (fin del loop de reinicios del downloader).
- **`OLLAMA_REMOTE_TOKEN` obligatorio** vía `.env` (sin fallback hardcodeado).
- **Límites de memoria** ajustados: downloader 1024M, ComfyUI 8G (equilibrio
  frente a OOM del host con WSL 12GB).
- **Migraciones Alembic en el `command` del backend** con fallback
  `alembic stamp head` para bases creadas con `create_all`.

## [v60] — Estabilidad de memoria
- Límite de memoria de ComfyUI elevado a 8G para reducir OOM-kill sin
  arriesgar la RAM física de la VM.

## [v59] — Lectura profunda multi-chunk
- `narrative_matrix.py`: lectura del **libro completo por fragmentos**.
- `tono_dominante` y `tono_distribucion` calculados objetivamente por
  agregación de la clasificación de cada chunk — fin de paletas forzadas
  ("oscuro y filosófico") en libros luminosos.
- `PDF_MAX_CHARS` ampliado a 60000.

## [v58] — Auto-mejora y variaciones
- **v58.6** `SelfTeacher` (capa B): auto-crítica local de Ollama para
  contenido de alta intensidad; ejemplos `_self_taught`.
- **v58.5** `GEMINI_SAFETY_THRESHOLD` (bloqueo de contenido configurable para
  literatura legítima de terror/novela negra/temas adultos).
- **v58.4** `_GENERO_MACRO_MAP` en Gemini.
- **v58.2** `generate_variations` — variaciones de ejecución visual de una
  idea ya elegida (`JobType.VARIATIONS`, `n_variations`, `source_idea_index`).
- **v58.1** `force_regenerate` — ignora caché de análisis/ideas.
- Gemini Teacher con few-shots (evalúa outputs de Ollama, score 0–10).

## [v57] — Doctrina de composición (diseño físico real)
- **PrintZone**: 7 zonas anatómicas de impresión con dimensiones reales (cm).
- **NarrativeDiptych**: 6 patrones de merch frente/espalda por bloque literario.
- **GarmentColorContext**: el color de tela es variable activa de contraste.
- **TypographyDirective**, **NegativeSpaceRatio** y **BLOCK_ANCHOR_REFERENCES**
  (referentes de marca/artista por bloque) por `CompositionMode`.

## [v54] — Estabilidad de sesión y galería
- **FIX-SESSION**: bloqueo de generación concurrente (`bookmerch:generation:
  active_design_id`) — un nuevo "Generar" ya no corrompe la imagen en curso
  (409 `GENERATION_IN_PROGRESS`); endpoints de sesión.
- **FIX-GALLERY**: URLs absolutas para `CachedNetworkImage` (galería).
- **FIX-IMGDIR**: artefactos organizados en `outputs/images/` y `outputs/files/`.
- Crashfix: `_wait_ready` extiende a 180s tras crash; detección de fallo
  anticipado; `VRAM_WARNING_MB` unificado a 1200.

## [v48] — Compositor MADWAYS
- **LayerCompositor** de 4 capas → `composed_png` + `print_asset`
  (fondo transparente listo para imprimir).
- **ColorProfileGenerator** (Pantone TPX desde la imagen compuesta),
  **NarrativeCopyGenerator** (copy editorial vía Ollama).
- **GarmentColor** variable en el blueprint; templates de prendas en
  `assets/garments/` (con sintetización automática si faltan).
- `APP_VERSION=48.0.0` centralizada (eliminadas versiones hardcodeadas).

## [v45]
- Prompt sistémico de Ollama como *art-director/creative* (temp 0.97).

## [v44] / [v43]
- Fix de sobrescritura de prompt en ComfyUI / fix del KSampler negative.

## [v40]
- Integración de LayerCompositor / ColorProfile / NarrativeCopy en el worker
  (antes vía patch aplicado manualmente).

## [v38] — Higiene y robustez del backend
- `APP_VERSION` centralizada; `Settings` valida valores `Literal`
  (`llm_default_mode`).
- Container pre-inicializado en el startup (fin del `time.sleep` bloqueante).
- Deadline unificado `GENERATE_DEADLINE_SECS` (SSE/worker/gateway sincronizados).
- Endpoints de health: `/health/deep`, `/api/health/worker`, etc.
- `REDIS_URL`/`LOG_DIR`/`MAX_PDF_PAGES`/`GARMENT_TEMPLATES_DIR`/`OUTPUTS_DIR`
  propagados al compose.

## [v37]
- Loop asyncio dedicado para el worker (`init_engine_for_worker`).
- Métodos faltantes añadidos a las interfaces (brechas repo/port).

## [v36] — Base de datos y arquitectura
- **PostgreSQL 16** (SQLAlchemy async) como persistencia principal; Redis
  queda solo para cola/estado/setup/config/rate-limit.
- **Caché de análisis por SHA-256** del PDF.
- **Rate limiting** con Redis sorted sets (sliding window 60s) en el gateway.
- **SSE** para progreso en tiempo real.
- **WebContainer / WorkerContainer** separados.
- **Job recovery** al arranque del worker (reencola huérfanos).
- **CORS restringido** configurable.

## [v32]–[v35]
- Iteraciones de la cola GPU, worker y monitor.

## [v28]–[v31]
- Sistema de cola/jobs GPU y estados.

## [v26]
- Eliminado alias `QWEN` de `GpuOwner` (ValueError en Python 3.11+).

## [v24] — MinIO
- Integración de **MinIO** para imágenes de style references; endpoint de
  imágenes por lado (`/api/skills/styles/{id}/image/{side}`).

## [v22]
- ComfyUI-GGUF con fallback de instalación git→zip en `provisioning.sh`.

## [v20]–[v23]
- Galería, watermark, cola de generación, barra de progreso 0–100.

## [v10] — Fundación
- PNG fondo blanco (negative prompt + rembg), resolución alta (3072px),
  skills system, CPU/GPU auto-detect, frontend Flutter (web+mobile).

---

## Próximos pasos (deuda técnica conocida)

Ver `docs/auditoria_tecnica.pdf` para el informe completo de la auditoría v62.
Áreas señaladas: rotación de secretos, límites de RAM en WSL2 y gestión de
memoria de ComfyUI durante generaciones largas.