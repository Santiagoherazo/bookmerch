# CHANGELOG — BookMerch

> Consolidado a partir del historial en `docs/historial/`. Formato
> [Keep a Changelog](https://keepachangelog.com/) simplificado.
> Los documentos originales detallados permanecen archivados en
> `docs/historial/`.

## [v62] — Auditoría de producción (actual)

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