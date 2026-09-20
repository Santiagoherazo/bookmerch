---
title: Inventario por archivo
description: Mapa del repositorio, archivo por archivo
---

# BookMerch — Estructura del repositorio (inventario)

Mapa completo del repositorio, archivo por archivo, levantado en la sesión
2026-09-19. Se excluyen `node_modules/`, `docs/node_modules/`, `.vitepress/cache`,
`.git/`, `__pycache__/`, `*.pyc`, y los directorios de datos/estado (`logs/`,
`models/`, `outputs/`, `uploads/`).

> Documentos de referencia paralelos en este sitio:
> [Arquitectura](/arquitectura/vision) · [API](/arquitectura/api) ·
> [Frontend Vue](/frontend/vue) · [Despliegue](/guia/despliegue) ·
> [Creatividad](/arquitectura/creatividad).

---

## Raíz

| Archivo | Descripción |
|---|---|
| `README.md` | Vista general de MAD WAYS Studio — BookMerch: stack, arranque, servicios, docs. |
| `CHANGELOG.md` | Historial de versiones v36 → v62 (+ sesiones posteriores). |
| `docker-compose.yml` | Orquestación (11 servicios), orden de arranque, healthchecks, límites de RAM/CPU, volúmenes. |
| `.env` | Config + secretos locales (NO versionado). |
| `.env.example` | Plantilla documentada: modelos de Ollama/Flux, timeouts, credenciales. |
| `.gitignore` | Excluye `.env`, directorios de datos, artefactos Python, logs. |
| `.wslconfig` | Config WSL2: 12 GB RAM, 6 CPUs, 4 GB swap, `gpuSupport=true`. |
| `build.sh` | Build BuildKit + `docker compose build --parallel` + `up -d`. |
| `detect_gpu.sh` | Autodetección GPU → exporta `GPU_MODE`, `OLLAMA_NUM_GPU`, `COMFYUI_CPU_FLAG`. |
| `logs.sh` | Visor de logs por servicio (downloader / worker / all / docker). |
| `start.sh` | Arranque optimizado RTX 4050: verifica toolkit NVIDIA, RAM y backup de knowledge. |

## docs/ (sitio VitePress)

Documentación completa y profesional generada con **VitePress 1.6.4**
(sesión 2026-09-19). Construcción y preview:

```
cd docs && npm install && npm run dev      # desarrollo :5173
cd docs && npm run build                   # estático → docs/.vitepress/dist
```

| Ruta | Descripción |
|---|---|
| `docs/index.md` | Portada del sitio (hero + tarjetas). |
| `docs/guia/empezar.md` | Primer arranque y URLs de servicios. |
| `docs/guia/despliegue.md` | Despliegue, migraciones, seguridad, backup, troubleshooting. |
| `docs/guia/operacion.md` | Operación diaria: Docker-WSL2, Redis, health checks, logs. |
| `docs/arquitectura/vision.md` | Arquitectura hexagonal, diagrama de capas, flujo de jobs. |
| `docs/arquitectura/api.md` | Referencia de rutas de la API. |
| `docs/arquitectura/creatividad.md` | Sistema de creatividad: PDF → ideas → diseño, con knobs y diagnóstico. |
| `docs/frontend/vue.md` | Interfaz Vue (MAD WAYS Studio): stack, rutas, store, cliente API, despliegue. |
| `docs/estructura/inventario.md` | Este inventario. |
| `docs/cambios/conocidos.md` | Bugs B1–B9, corregidos 2026-09-19 y deuda pendiente. |
| `docs/cambios/historial.md` | Índice del historial de versiones v36–v62. |
| `docs/cambios/historial/*.md` | Notas originales: MEJORAS_v36, MEJORAS_v57, FIXES_v54, FIXES_v58, OPTIMIZACIONES_RTX4050. |
| `docs/pruebas/2026-09-19-regresion-completa.md` | Reporte de regresión post B2/B3: infra, 17/17 páginas, 27/27 GET, catálogo, DELETE, E2E, GPU, 46 tests. |
| `docs/public/auditoria_tecnica.pdf` | Informe de auditoría técnica v62 (PDF). |
| `docs/public/bookmark.svg` | Logo del sitio. |
| `docs/.vitepress/config.mjs` | Config: nav, sidebar, búsqueda local, `markdown.linkify=false`. |
| `docs/.vitepress/theme/` | Tema custom (custom.css + index.js). |

> Los antiguos `docs/ARQUITECTURA.md`, `API.md`, `DEPLOYMENT.md`, `FRONTEND.md`,
> `ESTRUCTURA.md`, `CREATIVIDAD.md` y `docs/historial/*` fueron migrados a esta
> estructura y **eliminados**. `backend/INFORME_TECNICO.txt`, `SESION_2026-09-18.md`
> y `scripts/continuar_subida_estilos.sh` se borraron por obsoletos.

## backend/

| Archivo | Descripción |
|---|---|
| `backend/Dockerfile` | Imagen del backend: migraciones + uvicorn. |
| `backend/requirements.txt` | Dependencias Python. |
| `backend/alembic.ini` | Config Alembic (URL asyncpg). |
| `backend/bm_logger.py` | Logger centralizado: `SESSION_ID`/`STEP_ID`, niveles + OK(25), rotación, integración Redis. |
| `backend/config.py` | Settings Pydantic: `APP_VERSION="48.0.0"`, URLs Redis/Postgres/Ollama/ComfyUI/MinIO. |
| `backend/container.py` | `WebContainer` (async par FastAPI) y `WorkerContainer` (loop dedicado). |
| `backend/main.py` | App FastAPI: CORS, manejo `RuntimeError`→503, startup (sync/knowledge), montaje de routers. |
| `backend/knowledge_sync.py` | Backup/restore del conocimiento (learned_styles/trends) + Gemini, standalone y router. |

### `backend/alembic/`

| Archivo | Descripción |
|---|---|
| `backend/alembic/env.py` | Contexto de entorno Alembic (conexión async). |
| `backend/alembic/versions/0001_initial_schema.py` | Esquema inicial. |
| `backend/alembic/versions/0002_tech_pack_columns.py` | Columnas Tech Pack. |
| `backend/alembic/versions/0003_color_profile_columns.py` | Columnas Color Profile. |
| `backend/alembic/versions/0004_madways_compositor_columns.py` | Columnas compositor MADWAYS. |
| `backend/alembic/versions/0005_web_research.py` | Web research. |
| `backend/alembic/versions/0006_gemini_teacher.py` | Gemini Teacher. |
| `backend/alembic/versions/0007_users.py` | Tabla de usuarios (creada). |
| `backend/alembic/versions/0008_remove_users.py` | Tabla de usuarios (eliminada). |

### `backend/api/`

| Archivo | Descripción |
|---|---|
| `backend/api/__init__.py` | Paquete de la capa API. |
| `backend/api/dependencies/__init__.py` | Dependencias FastAPI (vacío). |
| `backend/api/routers/__init__.py` | Agregación/exportación de routers. |
| `backend/api/routers/books.py` | Upload PDF/txt (50 MB), análisis, más ideas, variaciones, status de libros. |
| `backend/api/routers/designs.py` | Crear/aprobar/listar diseños; lock de generación Redis (`SET NX`, TTL 1500s); `/file`; `/catalog`. |
| `backend/api/routers/gpu_monitor.py` | Estado GPU (polling 5s; ollama/comfyui/VRAM). |
| `backend/api/routers/jobs.py` | `ping-ollama`, `ping-flux`, `vram`, `vram/clear-queue`, `setup/status`, `llm/mode`. |
| `backend/api/routers/logs.py` | Listado/live/errores y stream SSE de logs por servicio. |
| `backend/api/routers/skills.py` | Skills, trends, estilos aprendidos, match, imágenes MinIO, gemini teacher/finetune. |
| `backend/api/routers/mockup.py` | Librería de helpers del mockup MADWAYS (`get_mockup`, `compose_madways_mockup`, `TextConfig`); la ruta vive en `designs.py` (B3). |
| `backend/api/routers/knowledge.py` | Backup/restore del conocimiento (`_safe_backup_name` anti path-traversal). |
| `backend/api/routers/garments.py` | Templates de prendas (upload/list/delete) y colores MADWAYS. |

### `backend/core/`

| Archivo | Descripción |
|---|---|
| `backend/core/__init__.py` | Intro del módulo core. |
| `backend/core/ports/__init__.py` | Puertos abstractos: repositorios, `LlmPort`, `ImageGeneratorPort`, `FileStoragePort`, estado. |
| `backend/core/domain/__init__.py` | Paquete de dominio. |
| `backend/core/domain/entities.py` | Entidades puras: `Book`, `Design`, `GpuJob`, enums (`BookStatus`, `DesignStatus`, `GpuOwner`, `LlmMode`, `JobType`, `GarmentType`). |
| `backend/core/domain/design_blueprint.py` | Matriz Dinámica de Géneros: bloques A–E, `VisualTone`, `CompositionMode`, `PrintZone`, `NarrativeDiptych`, tipografía (≈868 líneas). |
| `backend/core/domain/complements.py` | `ComplementPlan`: decisión creativa post-render (wordmark, sello, copy). |

### `backend/core/use_cases/`

| Archivo | Descripción |
|---|---|
| `backend/core/use_cases/__init__.py` | Exporta los casos de uso. |
| `backend/core/use_cases/book_use_cases.py` | Upload/Get/List/Analyze de libros (sync worker + async FastAPI). |
| `backend/core/use_cases/design_use_cases.py` | Crear/aprobar/listar diseños; `design_id` pre-generado para lock atómico. |
| `backend/core/use_cases/gpu_use_cases.py` | Estado GPU/VRAM, setup y configuración del LLM. |
| `backend/core/use_cases/genre_router.py` | `BookAnalysis` → `DesignBlueprint` determinista + scoring de keywords, fallback bloque C (≈759 líneas). |
| `backend/core/use_cases/layer_compositor.py` | Compositor de capas v51: 6 modos, tipografía, blends, PNG 300 DPI (≈1324 líneas). |
| `backend/core/use_cases/background_removal.py` | Umbral (rápido, previews) + rembg ONNX (print-ready transparente). |
| `backend/core/use_cases/narrative_matrix.py` | DeepExtractor + PermutationEngine: semillas creativas por 6 ejes. |
| `backend/core/use_cases/permutation_selector.py` | Selección/scoring de semillas: diversidad de ejes, brief, rotación controlada. |
| `backend/core/use_cases/narrative_copy.py` | Tech Pack #3: copy editorial (headline, tagline, body, hashtags, tallas, lavado). |
| `backend/core/use_cases/color_profile.py` | Tech Pack #2: colores dominantes → Pantone TPX (k-means Lab), swatches, ink count, SVG. |
| `backend/core/use_cases/print_svg.py` | Tech Pack #4: SVG serigrafía con capas por tinta, texto en outlines, registration marks (≈1342 líneas). |
| `backend/core/use_cases/blueprint_integration.py` | Integración del GenreRouter con el pipeline sin modificar archivos originales. |

### `backend/infrastructure/`

| Archivo | Descripción |
|---|---|
| `backend/infrastructure/__init__.py` | Paquete de infraestructura. |
| `backend/infrastructure/minio_storage.py` | Adaptador MinIO (style references). |
| `backend/infrastructure/storage/__init__.py` | `LocalFileStorageAdapter`; análisis PDF paralelo (4 workers), `MAX_CHARS` 60000, fallback OCR. |
| `backend/infrastructure/postgres/__init__.py` | Repos Postgres; async en WebContainer, loop dedicado en WorkerContainer. |
| `backend/infrastructure/ollama/__init__.py` | Cliente Ollama (local/remoto), analyze/generate/variations, reporte VRAM. |
| `backend/infrastructure/comfyui/__init__.py` | Cliente ComfyUI/Flux vía orquestador. |
| `backend/infrastructure/redis/__init__.py` | Puertos Redis: cola `gpu:queue`, estado GPU, setup, config LLM, rate-limit. |
| `backend/infrastructure/skills/__init__.py` | Estilos aprendidos / skills / trends, con imágenes en MinIO. |
| `backend/infrastructure/gemini/__init__.py` | Gemini Teacher: few-shots y evaluación (ideas/refine). |
| `backend/infrastructure/self_teacher/__init__.py` | Auto-aprendizaje local (Ollama) para contenido de alta intensidad. |
| `backend/infrastructure/validation/__init__.py` | `LlmResponseValidator` + `validated_llm_call` (repara JSON). |
| `backend/infrastructure/web_research/__init__.py` | Research web (DuckDuckGo) con caché en Postgres. |
| `backend/infrastructure/orchestrator_client/__init__.py` | Implementan `LlmPort`/`ImageGeneratorPort` vía RPC del orquestador. |

### `backend/worker/` y `backend/tests/`

| Archivo | Descripción |
|---|---|
| `backend/worker/__init__.py` | Paquete del worker. |
| `backend/worker/gpu_worker.py` | GPU worker: consume `gpu:queue` (ANALYZE/GENERATE/VARIATIONS), `wait_for_setup`, reinicia ComfyUI tras cada job (≈1500 líneas). |
| `backend/tests/test_layer_compositor.py` | Tests del LayerCompositor (46 pasan). |

## orchestrator/

| Archivo | Descripción |
|---|---|
| `orchestrator/Dockerfile` | Imagen del orquestador. |
| `orchestrator/requirements.txt` | Dependencias Python. |
| `orchestrator/main.py` | FastAPI: RPC `POST /rpc` (pickle+base64), rutas ollama/flux, progress vía Redis. |
| `orchestrator/scheduler.py` | `ModelScheduler`: carriles ollama/flux, batch window 0.75s, un swap de VRAM por tanda. |
| `orchestrator/vram.py` | `VramManager`: único lugar que carga/descarga modelos de VRAM. |
| `orchestrator/bm_logger.py` | Logger espejo del backend. |
| `orchestrator/core/__init__.py` | Paquete core. |
| `orchestrator/core/ports/__init__.py` | Puertos (LlmPort, ImageGeneratorPort). |
| `orchestrator/core/domain/__init__.py` | Paquete de dominio. |
| `orchestrator/core/domain/entities.py` | Espejo 1:1 del dominio del backend. |
| `orchestrator/core/domain/complements.py` | Espejo de complements. |
| `orchestrator/core/domain/design_blueprint.py` | Espejo del blueprint. |
| `orchestrator/infrastructure/__init__.py` | Paquete de infraestructura. |
| `orchestrator/infrastructure/ollama/__init__.py` | `OllamaLlmAdapter` (local/remoto). |
| `orchestrator/infrastructure/comfyui/__init__.py` | `ComfyUIAdapter` (Flux). |
| `orchestrator/infrastructure/redis/__init__.py` | `RedisLlmConfigPort`, `RedisGpuStatePort`. |
| `orchestrator/infrastructure/gemini/__init__.py` | Gemini teacher espejo. |
| `orchestrator/infrastructure/self_teacher/__init__.py` | Self-teacher espejo. |
| `orchestrator/infrastructure/validation/__init__.py` | Validación espejo. |
| `orchestrator/infrastructure/web_research/__init__.py` | Web research espejo. |

## gateway/

| Archivo | Descripción |
|---|---|
| `gateway/Dockerfile` | Imagen del gateway. |
| `gateway/requirements.txt` | Dependencias Python (httpx, redis, fastapi). |
| `gateway/main.py` | Gateway v36: rate-limit Redis (60 RPM sliding window), timeouts por ruta (generate 1260s, analyze 300s), propagación `X-User-Id`, CORS. |

## scripts/

| Archivo | Descripción |
|---|---|
| `scripts/Dockerfile` | Imagen del descargador de modelos. |
| `scripts/download_models.py` | Descarga modelos (Ollama + Flux GGUF), publica setup en Redis, espera nodo GGUF (≈53 KB). |
| `scripts/bm_logger.py` | Logger espejo. |

## comfyui/

| Archivo | Descripción |
|---|---|
| `comfyui/provisioning.sh` | Provisioning ai-dock: instala ComfyUI-GGUF (git con fallback zip) + paquete `gguf`. |
| `comfyui/extra_model_paths.yaml` | Rutas extra de modelos (unet/vae/clip/checkpoints/loras). |
| `comfyui/custom_nodes/ComfyUI-GGUF/` | Custom node de terceros (city96, Apache-2.0) para GGUF. |

## frontend_vue/ (interfaz desplegada — servicio `frontend` del compose)

| Archivo | Descripción |
|---|---|
| `frontend_vue/Dockerfile` | Build multi-stage: Node 20 (`npm ci` + `vite build`) → nginx. |
| `frontend_vue/nginx.conf` | SPA + `/api` y `/outputs` → gateway:9000, `proxy_read_timeout` 1300s, gzip. |
| `frontend_vue/.dockerignore` | Excluye `node_modules`, `dist`, `.git`. |
| `frontend_vue/package.json` | Vue 3 + pinia + vue-router + vite + tailwind. |
| `frontend_vue/index.html` | Host SPA "MAD WAYS Studio — BookMerch". |
| `frontend_vue/vite.config.js` | Dev :3000 con proxy `/api` → localhost:9000. |
| `frontend_vue/tailwind.config.js` | Tailwind v3. |
| `frontend_vue/postcss.config.js` | PostCSS (tailwind + autoprefixer). |
| `frontend_vue/src/main.js` | Bootstrap (pinia + router + style). |
| `frontend_vue/src/App.vue` | Layout (sidebar + RouterView). |
| `frontend_vue/src/style.css` | Base + clases custom (`.card`, `.btn`, `.elevated-button`, `.design-tile`, `.group-card-space`). |
| `frontend_vue/src/services/api.js` | Cliente API centralizado. |
| `frontend_vue/src/router/index.js` | Rutas SPA. |
| `frontend_vue/src/stores/studio.js` | Store Pinia global (normaliza datos del API). |
| `frontend_vue/src/views/HomeView.vue` | Biblioteca de libros. |
| `frontend_vue/src/views/GalleryView.vue` | Ideas de un libro. |
| `frontend_vue/src/views/GenerateView.vue` | Upload/análisis + generar ideas. |
| `frontend_vue/src/views/StudioView.vue` | Detalle de idea + generar pieza. |
| `frontend_vue/src/views/HistoryView.vue` | Historial (tabla de diseños). |
| `frontend_vue/src/views/ServicesView.vue` | Bloques de género. |
| `frontend_vue/src/views/SkillsView.vue` | Tendencias y skills. |

---

## Números clave de la sesión 2026-09-19

- 170 archivos inventariados (excluyendo datos, builds, caches y node_modules).
- 10 servicios Docker `healthy` + `model-downloader` one-shot (exit 0).
- API: 73 endpoints documentados por ruta (ver [Referencia de API](/arquitectura/api)).
- Tests: `test_layer_compositor.py` — 46 passed.
- DB: 2 libros, 6 diseños, 22 estilos aprendidos.