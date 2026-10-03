"""
BookMerch API — entrypoint FastAPI.
Mejoras v36:
  - PostgreSQL inicializado al arranque
  - SSE endpoint para progreso en tiempo real
  - CORS restringido (configurable por ENV)
  - Rate limiting movido al gateway (Redis)
"""

import os
import asyncio
import logging
import json as _json
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.middleware.cors import CORSMiddleware

from api.routers import books_router, designs_router, jobs_router, v2_router
from api.routers.logs import router as logs_router
from api.routers.skills import router as skills_router
from api.routers.gpu_monitor import router as gpu_monitor_router
from api.routers.garments import router as garments_router
from api.routers.knowledge import router as knowledge_router
from api.routers.technical_docs import router as technical_docs_router
from config import settings, APP_VERSION
from core.use_cases.book_use_cases import PipelineLockUnavailableError

log = logging.getLogger(__name__)

app = FastAPI(
    title="BookMerch API",
    description="Genera merch de libros con IA — arquitectura hexagonal",
    version=APP_VERSION,
)

# CORS — restringido por defecto, configurable via env ALLOWED_ORIGINS
_allowed_origins = os.getenv("ALLOWED_ORIGINS", "http://localhost:3000,http://localhost:9000").split(",")

app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type"],
)


@app.exception_handler(RecursionError)
async def recursion_handler(request: Request, exc: RecursionError):
    """Un json con cientos de niveles de anidamiento revienta con RecursionError.
    Es contenido hostil o corrupto, no una caída del servicio: se responde 422
    para que el cliente sepa que su payload es el problema. Antes caía en el
    handler de RuntimeError (RecursionError es subclase) y devolvía 503, que
    hace que el frontend muestre "servicio caído" y lo reintente solo."""
    return JSONResponse(status_code=422, content={"detail": "payload demasiado anidado"})


@app.exception_handler(RuntimeError)
async def runtime_error_handler(request: Request, exc: RuntimeError):
    return JSONResponse(status_code=503, content={"detail": str(exc)})


@app.exception_handler(PipelineLockUnavailableError)
async def pipeline_lock_unavailable_handler(request: Request, exc: PipelineLockUnavailableError):
    """Redis no responde y el lock global no se puede leer ni tomar.

    Se responde 503 y no 500: no es un error de la request ni un bug de la
    app, es una dependencia caída, y es la única respuesta que le permite al
    cliente reintentar. El 500 anterior además se comía el mensaje real.
    """
    return JSONResponse(
        status_code=503,
        content={
            "detail": {
                "code":    "LOCK_UNAVAILABLE",
                "message": "No se puede verificar si hay una operación en curso porque el "
                           "servicio de bloqueo no responde. Reintentá en un momento.",
            }
        },
    )


@app.on_event("startup")
async def startup_event():
    """Inicializa PostgreSQL y MinIO al arrancar."""
    # ── PostgreSQL — reintentos para tolerar arranque lento del contenedor ──
    from infrastructure.postgres import init_engine, create_tables
    last_err = None
    for attempt in range(1, 6):
        try:
            init_engine(settings.postgres_url)
            await create_tables()
            log.info(f"PostgreSQL inicializado y tablas creadas (intento {attempt}).")
            last_err = None
            break
        except Exception as e:
            last_err = e
            wait = 2 ** attempt
            log.warning(f"PostgreSQL no disponible (intento {attempt}/5): {e} — reintentando en {wait}s")
            await asyncio.sleep(wait)
    if last_err:
        # Todos los reintentos fallaron — el app arranca pero las rutas DB fallarán.
        # Se loguea como error crítico; en producción Docker reiniciará el contenedor.
        log.error(f"PostgreSQL no pudo inicializarse tras 5 intentos: {last_err}")

    # ── Directorios de outputs y uploads ─────────────────────────────────
    # FIX v38-MED: movido aquí desde nivel de módulo para que errores de permisos
    # se manejen en startup con logging claro en lugar de abortar el import.
    # FIX BUG-13: también montar StaticFiles aquí DESPUÉS de crear el directorio,
    # para evitar RuntimeError si el directorio no existe aún al importar el módulo.
    Path(settings.outputs_dir).mkdir(parents=True, exist_ok=True)
    Path(settings.uploads_dir).mkdir(parents=True, exist_ok=True)
    Path(settings.garment_templates_dir).mkdir(parents=True, exist_ok=True)  # v48 MADWAYS
    log.info(f"Directorios de almacenamiento listos: {settings.outputs_dir}, {settings.uploads_dir}")

    # Montar StaticFiles ahora que el directorio garantizadamente existe
    # BUG-10 FIX: con --workers 2 el startup se llama en cada proceso pero el objeto
    # app puede compartir el router interno — verificar antes de montar para evitar
    # "Mount name already exists" en el segundo worker.
    from fastapi.staticfiles import StaticFiles as _StaticFiles
    _already_mounted = any(
        getattr(r, "name", None) == "outputs"
        for r in getattr(app, "routes", [])
    )
    if not _already_mounted:
        app.mount("/outputs", _StaticFiles(directory=settings.outputs_dir), name="outputs")

    from infrastructure.minio_storage import ensure_bucket
    minio_ok = ensure_bucket()
    if minio_ok:
        log.info("MinIO disponible — style references habilitados.")
    else:
        log.warning(
            "MinIO no disponible — generación de imágenes FUNCIONA IGUAL. "
            "Solo 'Skills/style references' requiere MinIO."
        )

    # BAJO-5 FIX: pre-inicializar el WebContainer en startup.
    # Sin esto, get_container() se llama lazy en el primer Depends() de un endpoint,
    # usando time.sleep() bloqueante (hasta 15s de retries) que paraliza todo uvicorn.
    # Al inicializarlo aquí (context async, antes de servir tráfico) el sleep es asyncio.sleep.
    try:
        from container import get_container as _gc
        _gc()
        log.info("WebContainer pre-inicializado correctamente en startup.")
    except Exception as _ce:
        log.error(f"WebContainer no pudo pre-inicializarse: {_ce} — los endpoints intentarán al primer request.")


# ── Routers ───────────────────────────────────────────────────────────────
app.include_router(books_router)
app.include_router(designs_router)
app.include_router(jobs_router)
app.include_router(logs_router)
app.include_router(skills_router)
app.include_router(gpu_monitor_router)
app.include_router(garments_router)
app.include_router(knowledge_router)
app.include_router(technical_docs_router)
app.include_router(v2_router)  # FASE 1: criterio offline /api/v2 (gate V2_IDEA_SCORE)

# ── Static files ──────────────────────────────────────────────────────────
# FIX BUG-13: StaticFiles se monta en el evento startup (después de que el
# directorio es creado con mkdir), no aquí a nivel de módulo.
# Si se montara aquí, lanzaría RuntimeError cuando outputs_dir no existe aún.


# ── SSE — progreso en tiempo real ─────────────────────────────────────────

@app.get("/api/designs/{design_id}/progress")
async def design_progress_sse(design_id: str):
    """
    Server-Sent Events: emite el progreso del diseño en tiempo real.
    El cliente abre una conexión y recibe eventos sin polling.

    Formato SSE:
        data: {"status": "generating", "progress": 42}\n\n

    La conexión se cierra automáticamente cuando el diseño termina (done/error).

    Acceso libre — sin cuentas: cualquiera con el design_id puede seguir
    su progreso, no se exige token ni se filtra por dueño.
    """
    from container import get_container

    async def event_stream():
        c = get_container()
        prev_progress = -1
        # CRIT-3 FIX: usar variable local en lugar de atributo de función (event_stream._none_count).
        # El patrón anterior con atributo de función es frágil: se reinicia en cada reconexión
        # del cliente y no está garantizado entre implementaciones de Python.
        consecutive_none = 0
        # FIX v58.3: alineado con settings.generate_deadline_secs (el mismo número
        # que usa el worker/ComfyUI como deadline real de generación), más un
        # colchón de 60s. Antes el SSE cortaba a los 600s mientras el worker
        # seguía trabajando hasta 1200s — el usuario veía "timeout" con el job
        # todavía vivo en el backend.
        max_seconds   = settings.generate_deadline_secs + 60
        elapsed       = 0
        interval      = 1.5   # segundos entre polls

        try:
            while elapsed < max_seconds:
                try:
                    design = await c.design_repo.find_by_id_async(design_id)
                except Exception:
                    design = None

                # BUG-11 FIX: un error transitorio de DB no debe cerrar el SSE como
                # "design_not_found" — solo None persistente (3+ fallos seguidos) es real.
                if design is None:
                    consecutive_none += 1
                    if consecutive_none >= 3:
                        yield f"data: {{\"error\": \"design_not_found\"}}\n\n"
                        return
                    await asyncio.sleep(interval)
                    elapsed += interval
                    continue
                consecutive_none = 0

                if design.progress != prev_progress:
                    prev_progress = design.progress
                    yield (
                        f"data: {{\"status\": \"{design.status.value}\", "
                        f"\"progress\": {design.progress}}}\n\n"
                    )

                if design.status.value in ("done", "error"):
                    # Emitir estado final con image_url si está disponible
                    image_url = f"/api/designs/{design_id}/image" if design.image_url else None
                    # FIX v38-CRIT-1: usar _json.dumps() en lugar de repr().
                    # repr() produce comillas simples de Python → JSON inválido.
                    # json.dumps(None) → "null", json.dumps("str") → '"str"' (comillas dobles).
                    yield (
                        f"data: {{\"status\": \"{design.status.value}\", "
                        f"\"progress\": {design.progress}, "
                        f"\"image_url\": {_json.dumps(image_url)}, "
                        f"\"error\": {_json.dumps(design.error)}}}\n\n"
                    )
                    return

                await asyncio.sleep(interval)
                elapsed += interval

            yield "data: {\"error\": \"timeout\"}\n\n"

        except asyncio.CancelledError:
            # Cliente desconectado — FastAPI cancela el generador. Salir limpiamente.
            return

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",  # Nginx: desactiva buffering para SSE
        },
    )


# ── Health ─────────────────────────────────────────────────────────────────

@app.get("/health")
async def health():
    return {"status": "ok", "version": APP_VERSION}


@app.get("/health/deep")
async def health_deep():
    import redis.asyncio as redis_async_lib
    results = {"version": APP_VERSION}

    # Redis
    try:
        r = redis_async_lib.from_url(settings.redis_url, socket_connect_timeout=2)
        await r.ping()
        results["redis"] = "ok"
    except Exception as e:
        results["redis"] = f"error: {e}"

    # PostgreSQL
    try:
        from infrastructure.postgres import get_session
        from sqlalchemy import text
        async with get_session() as s:
            await s.execute(text("SELECT 1"))
        results["postgres"] = "ok"
    except Exception as e:
        results["postgres"] = f"error: {e}"

    # MinIO — opcional, no crítico
    try:
        from infrastructure.minio_storage import is_available
        results["minio"] = "ok" if is_available() else "unavailable (non-critical)"
    except Exception as e:
        results["minio"] = f"error: {e}"

    # Status general: degraded solo si Redis o Postgres fallan (MinIO no es crítico)
    critical_ok = all(
        results.get(k) == "ok" for k in ("redis", "postgres")
    )
    results["status"] = "ok" if critical_ok else "degraded"
    return results


@app.get("/api/health/ollama")
async def health_ollama():
    import httpx
    try:
        async with httpx.AsyncClient(timeout=4) as client:
            r = await client.get(f"{settings.ollama_local_url}/api/tags")
            if r.status_code == 200:
                models = [m["name"] for m in r.json().get("models", [])]
                return {"running": True, "models": models}
    except Exception:
        pass
    return {"running": False, "models": []}


@app.get("/api/health/comfyui")
async def health_comfyui():
    import httpx
    try:
        async with httpx.AsyncClient(timeout=5) as client:
            r = await client.get(f"{settings.comfyui_url}/queue")
            if r.status_code == 200:
                data = r.json()
                pending = len(data.get("queue_pending", []))
                running = len(data.get("queue_running", []))
                return {"running": True, "queue_remaining": pending + running}
    except Exception:
        pass
    return {"running": False, "queue_remaining": None}



@app.get("/api/health/minio")
async def health_minio():
    """Comprueba si MinIO está accesible. No afecta la generación de imágenes."""
    from infrastructure.minio_storage import is_available, MINIO_BUCKET, MINIO_ENDPOINT
    available = is_available()
    return {
        "running": available,
        "endpoint": MINIO_ENDPOINT,
        "bucket": MINIO_BUCKET,
        "note": "MinIO solo es requerido para Skills (style references). La generación de imágenes usa disco local.",
    }


@app.get("/api/health/worker")
async def health_worker():
    import redis.asyncio as redis_async_lib
    import subprocess

    worker_alive = False
    pending      = 0
    processing   = 0
    redis_ok     = False
    detail       = "Worker detenido"

    try:
        r = redis_async_lib.from_url(settings.redis_url, socket_connect_timeout=2, socket_timeout=2)
        await r.ping()
        redis_ok = True
        pending  = await r.llen("gpu:queue") or 0
        # FIX v38-ALTO-5: "bookmerch:jobs:processing" nunca se escribía →
        # siempre 0. Ahora contamos jobs con status="processing" en Redis
        # escaneando las claves bookmerch:job:* (escritas por dequeue()).
        import json as _json_health
        processing = 0
        try:
            cursor = 0
            while True:
                cursor, keys = await r.scan(cursor, match="bookmerch:job:*", count=100)
                for key in keys:
                    raw = await r.get(key)
                    if raw:
                        try:
                            if _json_health.loads(raw).get("status") == "processing":
                                processing += 1
                        except Exception:
                            pass
                if cursor == 0:
                    break
        except Exception:
            pass
        heartbeat = await r.get("bookmerch:worker:heartbeat")
        if heartbeat is not None:
            worker_alive = True
            detail = f"{int(processing)} activo(s) · {int(pending)} en cola"
    except Exception:
        redis_ok = False

    if not worker_alive:
        try:
            out = subprocess.check_output(["pgrep", "-f", "gpu_worker.py"], timeout=3, text=True).strip()
            if out:
                worker_alive = True
                detail = "Worker activo (Redis no disponible)"
        except Exception:
            pass

    if not redis_ok and not worker_alive:
        detail = "Redis offline — estado del worker indeterminado"

    return {
        "running": worker_alive, "pending": int(pending),
        "processing": int(processing), "redis_ok": redis_ok, "detail": detail,
    }
