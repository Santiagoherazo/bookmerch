---
title: Arquitectura del sistema
description: Visión general, capas, comunicación entre servicios, persistencia y flujo de jobs
---

# BookMerch — Arquitectura del Sistema

> Versión de referencia: v48.0.0 (`APP_VERSION` en `backend/config.py`)

## 1. Visión general

**BookMerch** es un estudio de diseño de merch literario impulsado por IA.
El usuario sube un PDF de un libro y el sistema:

1. **Analiza** la obra (Ollama: LLM + visión) extrayendo temas, personajes,
   escenarios, símbolos, tono dominante y contexto real de internet.
2. **Genera ideas de diseño** siguiendo una *Matriz Dinámica de Géneros*
   (`DesignBlueprint`).
3. **Compone** arte con **Flux** (via **ComfyUI**) aplicando estilos
   aprendidos, zonas de impresión anatómicas y paletas por tono.
4. **Entrega salidas de producción**: mockups frente/reverso sobre la prenda,
   SVG de paleta (Pantone), SVG de print listo para serigrafía y
   *print-ready* con fondo transparente.

El sistema aprende con el tiempo (estilos/tendencias en `learned_styles`,
*StyleLearner*, *Gemini Teacher*/`SelfTeacher` para destilación de
few-shots) y mantiene backups automáticos del conocimiento adquirido.

---

## 2. Estilo arquitectónico

**Arquitectura hexagonal (Ports & Adapters)** con **Composition Root**.

```
                    ┌───────────────────────────────┐
                    │      Frontend Vue (nginx)      │
                    │   MAD WAYS Studio · :3000      │
                    └──────────────┬────────────────┘
                                   │ HTTPS/JSON + SSE
                    ┌──────────────▼────────────────┐
                    │          Gateway :9000         │
                    │  proxy, CORS, rate-limit,      │
                    │  timeouts por endpoint (Redis) │
                    └──────────────┬────────────────┘
                    ┌──────────────▼────────────────┐
                    │         Backend FastAPI :8000  │  ← Adaptadores
                    │    api/routers ──► use_cases   │     del web
                    └──────────────┬────────────────┘
                                   │ llm / flux / repos
        ┌──────────────────────────┼──────────────────────────┐
        │                          │                          │
┌───────▼────────┐   ┌─────────────▼──────────┐   ┌───────────▼──────────┐
│ PostgreSQL 16   │   │         Redis           │   │  GPU Worker          │
│ Book / Design   │   │ cola gpu:queue, estado  │   │  (único proceso GPU) │
│ cache análisis  │   │ GPU, setup, llm config, │   └──────────┬──────────┘
│ (SQLAlchemy     │   │ heartbeat, rate-limit   │              │ vía RPC
│  async/asyncpg) │   └─────────────────────────┘   ┌──────────▼──────────┐
└─────────────────┘                                  │   Orchestrator :8500 │
                                                     │  ModelScheduler +    │
      ┌───────────────┐        ┌───────────────┐     │  VramManager        │
      │  Ollama :11434 │        │ ComfyUI :18188│     └─────┬────────┬──────┘
      │  LLM + vision  │        │  Flux + GGUF  │      LANE ollama │ LANE flux
      └───────────────┘        └───────────────┘           │      │
                 ┌────────────────────────────┐             │      │
                 │ MinIO :9000 (object store)  │◄────────────┘      │
                 │ imágenes style references   │────────────────────┘
                 └────────────────────────────┘
```

### Principios clave

- **El dominio no depende de nada**: `core/domain` (entidades, value
  objects, `DesignBlueprint`) no importa frameworks ni infraestructura.
- **Los puertos definen QUÉ** (`core/ports`): interfaces `LlmPort`,
  `ImageGeneratorPort`, `FileStoragePort`, repositorios, puertos de estado.
- **La infraestructura define CÓMO** (`infrastructure/`): adaptadores a
  Ollama, ComfyUI, MinIO, PostgreSQL, Redis, ORM, orquestador, Gemini,
  investigación web, validación de respuestas LLM.
- **Los casos de uso orquestan** (`core/use_cases`): lógica aplicada.
- **Composition Root** (`backend/container.py`): ensambla todo. Existen dos
  containers: `WebContainer` (backend HTTP) y `WorkerContainer` (GPU worker).
  Postgres se inicializa en el `@startup` de FastAPI; el worker crea un loop
  asyncio dedicado en un hilo (`init_engine_for_worker`).

---

## 3. Capas del backend

### 3.1 Capa de dominio — `backend/core/domain/`

| Archivo | Contenido |
|---|---|
| `entities.py` | Enums (`BookStatus`, `DesignStatus`, `GpuOwner`, `LlmMode`, `JobType`, `GarmentType`, `DesignStyle`) y agregados `BookAnalysis`, `DesignIdea`, `Book`, `Design`, `GpuJob`, `GpuState`, `SetupState`, `OllamaConfig`. |
| `design_blueprint.py` | `DesignBlueprint` — la *Matriz Dinámica de Géneros*: `LiteraryBlock` (A–E), `VisualTone`, `CompositionMode`, `GarmentColor`, `PrintZone` (7 zonas anatómicas), `NarrativeDiptych` (6 patrones frente/espalda), `TypographyDirective`, `NegativeSpaceRatio`, `BLOCK_ANCHOR_REFERENCES`. |
| `complements.py` | `ComplementPlan`, `FrontStrategy`, `WordmarkSpec`, `SealSpec`, `FrontDesignSpec` — plan de complementos (wordmark, sello, copy editorial). |

### 3.2 Puertos — `backend/core/ports/__init__.py`

Interfaces abstractas (ABC): `BookRepository`, `DesignRepository`,
`GpuJobRepository`, `LlmPort`, `ImageGeneratorPort`, `FileStoragePort`,
`LlmConfigPort`, `GpuStatePort`, `SetupStatePort`. Incluyen métodos `async`
para los routers y versiones `sync` para el worker.

### 3.3 Casos de uso — `backend/core/use_cases/`

| Módulo | Responsabilidad |
|---|---|
| `book_use_cases.py` | `UploadBook`, `GetBook`, `TriggerAnalysis` (encola `JobType.ANALYZE`) |
| `design_use_cases.py` | `CreateDesign`, `GetDesign` (encola `JobType.GENERATE`/`MORE_IDEAS`/`VARIATIONS`) |
| `gpu_use_cases.py` | Estado GPU, limpiar cola, estado de setup, modo LLM local/remoto |
| `genre_router.py` | Clasifica el género literario y aplica bloques A–E del blueprint |
| `layer_compositor.py` | Compositor de 4 capas → `composed_png` + `print_asset` (fondo transparente) |
| `print_svg.py` | Generador de SVG de impresión (capas de tinta, outline, canvas mm) |
| `color_profile.py` | `ColorProfileGenerator` — paleta Pantone TPX desde `composed_png` |
| `narrative_copy.py` | Copy editorial via Ollama |
| `narrative_matrix.py` | Lectura profunda multi-chunk del libro + cálculo objetivo del tono dominante |
| `blueprint_integration.py` | Serialización del blueprint en jobs y enriquecimiento de prompts |
| `permutation_selector.py` | Selección de variaciones generadas |
| `background_removal.py` | Post-proceso rembg (PNG fondo blanco) |

### 3.4 Infraestructura — `backend/infrastructure/`

| Módulo | Puertos implementados / rol |
|---|---|
| `ollama/` | `OllamaLlmAdapter(LlmPort)` — `analyze_book`, `generate_ideas`, `variations`, `refine_prompt`, `plan_complements` (llava), `ping`, `unload`. |
| `comfyui/` | `ComfyUIAdapter(ImageGeneratorPort)` — workflows Flux, subida de workflows, polling de cola, descarga de resultados. `STYLES`, `GARMENTS`, `PHANTOM_FRONT/BACK`, `DEFAULT_NEGATIVE`. |
| `orchestrator_client/` | `OrchestratorLlmAdapter`, `OrchestratorImageAdapter` — el worker habla con el orquestador por RPC (pickle+base64) en vez de directo. |
| `redis/` | `RedisGpuJobRepository`, `RedisGpuStatePort`, `RedisSetupStatePort`, `RedisLlmConfigPort` — cola, estado GPU, setup, configuración dinámica del LLM. |
| `postgres/` | `PostgresBookRepository`, `PostgresDesignRepository`, `AnalysisCacheRepository` (caché por SHA-256 del PDF), `init_engine`, `create_tables`, `init_engine_for_worker`. |
| `minio_storage.py` | Subir/descargar/eliminar imágenes de style references. No crítico para generación. |
| `storage/` | `LocalFileStorageAdapter(FileStoragePort)` — uploads de PDF y salidas en disco. |
| `skills/` | `StyleLearner`, `TrendsDB`, `StyleMatcher`, `LlmValidator` — aprendizaje de estilos desde imágenes de prendas. |
| `gemini/` | `GeminiTeacher` — evalúa salidas de Ollama (score 0–10), guarda few-shots; no-op sin `GEMINI_API_KEY`. |
| `self_teacher/` | `SelfTeacher` — auto-crítica local de Ollama (capa B) para contenido de alta intensidad. |
| `web_research/` | `BookResearch` — investigación en internet (DuckDuckGo) con caché en Postgres. |
| `validation/` | `LlmResponseValidator` + `validated_llm_call` — repara JSON truncado/markdown de respuestas LLM. |

### 3.5 API — `backend/api/routers/`

Routers FastAPI (ver [Referencia de API](/arquitectura/api)): `books`, `designs`,
`jobs`, `gpu_monitor`, `logs`, `skills`, `garments`, `knowledge`. Más
endpoints de health/SSE en `backend/main.py`. El mockup MADWAYS
(`GET /api/designs/{id}/mockup`) vive dentro del router de `designs`.

### 3.6 Worker — `backend/worker/gpu_worker.py`

Único proceso que toca la GPU de forma directa (coordina VRAM vía
orquestador). Procesa la cola Redis `gpu:queue`:

- **ANALYZE** → liberar Flux → cargar Ollama → analizar libro → descargar.
- **GENERATE** → refinar prompt → generar arte Flux → componer capas →
  mockups frente/reverso → paleta → SVG print → print-ready → reiniciar
  ComfyUI (libera ~7.5 GB de RAM caché).
- **Recovery de jobs**: al arrancar reencola jobs huérfanos (`processing`).
- **Deadlines**: `GENERATE_DEADLINE_SECS` (1200s) compartido con SSE y gateway.

---

## 4. Comunicación entre capas y servicios

### 4.1 Flujo de un job completo

```
Frontend ──► Gateway ──► Backend ──► Redis queue ──► GPU Worker ──► Orchestrator
                                                                       │
  1. POST /api/books/upload            (PDF → /app/uploads)            │
  2. POST /api/books/{id}/analyze      → GpuJob(ANALYZE) ──────────────┼───────────► LANE_OLLAMA
       worker: leer PDF → texto por chunks (multi-chunk lectura)        │  Ollama: análisis + ideas
       → caché por SHA-256 → BookAnalysis + DesignIdea list            │  + web_research (Postgres)
  3. POST /api/designs                  → GpuJob(GENERATE) ─────────────┼───────────► LANE_FLUX
       worker: refine_prompt (blueprint + estilo aprendido + tono)      │  ComfyUI/Flux: arte
       → background_removal (rembg)                                     │  + layer_compositor
       → mockups front/back (template o sintetizado)                    │  + color_profile (Pantone)
       → print_svg (capas de tinta)                                     │  + narrative_copy
       → print_ready (fondo transparente)                               │
  4. SSE /api/designs/{id}/progress    (progreso en tiempo real)        │
  5. POST /api/designs/{id}/approve    → print_asset final aprobado     ▼
```

### 4.2 Notas de comunicación

- **Frontend ↔ Gateway**: el frontend Vue (SPA servida por nginx) habla con
  `/api/*` en su mismo origen (`:3000`); nginx reenvía a `gateway:9000`.
  Progreso en tiempo real vía **SSE** (`text/event-stream`), con
  `X-Accel-Buffering: no`.
- **Gateway ↔ Backend**: proxy HTTP con timeouts por tipo de endpoint
  (`GENERATE=1260s`, `ANALYZE=300s`, `CATALOG=60s`), rate-limit con Redis
  (sliding window de 60s, `RATE_LIMIT_RPM=60`).
- **Backend ↔ Redis**: `gpu:queue` (cola de jobs), estado GPU
  (`gpu:owner`, `gpu:status`), setup, `bookmerch:generation:active_design_id`
  (sesión de generación), heartbeat del worker.
- **Worker ↔ Orchestrator**: RPC `POST /rpc` (pickle + base64), rutas
  `ollama` y `flux`. El **orquestador es el único que gestiona la VRAM**
  (swapea entre Ollama y Flux) y agrupa llamadas del mismo tipo en lotes
  (`ORCH_BATCH_WINDOW_S=0.75`).
- **Worker → ComfyUI restart**: tras cada generación el worker reinicia el
  contenedor ComfyUI vía `/var/run/docker.sock` para liberar RAM caché
  (solo local).

### 4.3 Layout físico del sistema (docker-compose)

| Servicio | Imagen / build | Puerto | Rol |
|---|---|---|---|
| `minio` | `quay.io/minio/minio` | 9002 (S3), 9003 (consola) | Object storage: style references |
| `redis` | `redis:7-alpine` | interno | Cola, estado, rate-limit, config |
| `postgres` | `postgres:16-alpine` | interno | Persistencia Book/Design, cachés |
| `ollama` | `ollama/ollama` | `127.0.0.1:11434` | LLM + visión local |
| `comfyui` | `ghcr.io/ai-dock/comfyui` | `127.0.0.1:8188` | Motor de generación Flux (GGUF) |
| `model-downloader` | build `./scripts` | — | Descarga modelos HuggingFace + Ollama (1 run) |
| `orchestrator` | build `./orchestrator` | interno 8500 | Scheduler de modelos + gestión VRAM |
| `gpu-worker` | build `./backend` | — | Procesa `gpu:queue` |
| `backend` | build `./backend` | interno 8000 | API FastAPI (uvicorn, 2 workers) |
| `gateway` | build `./gateway` | 9000 | API pública: proxy, CORS, rate-limit |
| `frontend` | build `./frontend_vue` | 3000 | App Vue 3 (MAD WAYS Studio) estática + nginx |

Orden de arranque: `redis → ollama/comfyui/postgres/minio → model-downloader
→ orchestrator → gpu-worker → backend → gateway → frontend`.

---

## 5. Persistencia

### PostgreSQL 16
- `Book` y `Design` (estados, análisis, ideas, resultados, tech pack outputs).
- `AnalysisCacheRepository` (análisis cacheados por SHA-256 del PDF).
- caché de `web_research`.
- Migraciones Alembic en `backend/alembic/versions/` (0001–0008: schema
  inicial, tech pack, color profile, compositor, web research, Gemini,
  users→removed).

### Redis
- Solo datos efímeros de coordinación: cola `gpu:queue`, estado GPU, setup,
  configuración del LLM (`LlmConfigPort` — switch local/remoto en caliente),
  heartbeat, sesión de generación activa, rate-limit, último log por servicio.

### MinIO
- `style_references/<style_id>/*` — imágenes de referencia de estilos
  aprendidos. **No es crítico**: la generación funciona sin MinIO.

### Disco (volúmenes bind-mount)
- `outputs/` — arte, mockups, SVGs y print-ready generados (expuestos vía
  `/outputs`).
- `uploads/` — PDFs subidos + `learned_styles/` (conocimiento aprendido:
  `index.json`, `trends.json`) + backups de conocimiento.
- `models/` — checkpoints GGUF/CLIP/VAE de Flux (descargados por
  `model-downloader`).

---

## 6. Frontend Vue

- Ver [Interfaz Vue (MAD WAYS Studio)](/frontend/vue) para la documentación
  completa de la interfaz: stack, rutas, store, cliente API y despliegue.
- **Stack**: Vue 3 + Pinia + Vue Router + Tailwind, construido con Vite y
  servido por nginx (imagen `frontend_vue`).
- **API base**: `/api` sobre el propio origen (`:3000`) → nginx → gateway.
- El frontend Flutter (`frontend_flutter/`) fue retirado en la sesión
  2026-09-19 al promover Vue como interfaz desplegada.

---

## 7. Orquestador de modelos — `orchestrator/`

| Archivo | Rol |
|---|---|
| `main.py` | RPC `POST /rpc`; rutas `ollama`/`flux`; `_wrap_progress` vía Redis |
| `scheduler.py` | `ModelScheduler` con `LANE_OLLAMA`/`LANE_FLUX` y `BATCH_WINDOW_S` |
| `vram.py` | `VramManager` — único punto de carga/descarga de VRAM; consulta `comfyui/system_stats` con fallback `nvidia-smi` |
| `bm_logger.py` | Logger con niveles custom y rotación |

---

## 8. Sistema de aprendizaje y conocimiento

- **StyleLearner** (`infrastructure/skills/`): aprende estilos desde fotos de
  camisetas (composición, tipografía, jerarquía visual, proporciones).
- **TrendsDB**: tendencias custom (65) gestionables desde el panel.
- **GeminiTeacher** (`infrastructure/gemini/`): evalúa salidas de Ollama y
  guarda few-shots ideales; `GEMINI_SAFETY_THRESHOLD` configura el filtro
  de contenido. Sin API key el sistema opera normal (no-op).
- **SelfTeacher** (capa B, local): auto-crítica de Ollama para contenido de
  alta intensidad; guarda ejemplos con sufijo `_self_taught`.
- **LLMResponseValidator**: repara JSON de respuestas LLM (hasta
  `LLM_PARSE_RETRIES=3`).
- **knowledge_sync.py**: motor de backup/restore del conocimiento
  (`learned_styles/`, `trends.json`, bucket MinIO) como zip. Ejecutado por
  `start.sh` y por los endpoints `/api/knowledge/*`.

---

## 9. Consideraciones para producción

1. **Secretos** ([Despliegue](/guia/despliegue)): rotar `OLLAMA_REMOTE_TOKEN`,
   `MINIO_SECRET_KEY`, `POSTGRES_PASSWORD` antes del primer deploy.
2. **Puertos solo-localhost**: ComfyUI y Ollama ya solo escuchan en
   `127.0.0.1` del host.
3. **Migraciones automatizadas**: el Dockerfile del backend corre
   `alembic upgrade head` con fallback `stamp head` para DBs pre-existentes.
4. **Health checks**: `/health` (liveness), `/health/deep` (redis/postgres/
   minio), `/api/health/{ollama,comfyui,minio,worker}`.
5. **Límites de memoria**: cada servicio tiene límites en compose
   (ComfyUI 8G, Ollama 6G, backend 1G, worker 2G, etc.).
6. **Backups**: `knowledge_sync` cada `start.sh`, conservando los últimos 20.

---

## 10. Historial de diseño

Los documentos de iteración previa (v36–v62) están archivados en
[Cambios · Historial de versiones](/cambios/historial); el resumen
consolidado de cambios en el [`CHANGELOG.md`](https://github.com/Santiagoherazo/bookmerch/blob/main/CHANGELOG.md)
de la raíz del repo.