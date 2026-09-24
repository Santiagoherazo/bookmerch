"""Router de libros — solo HTTP: valida, delega al use case, serializa.

FIX v37: Todos los endpoints usan execute_async() en lugar de execute() para
evitar el error "this event loop is already running". Los use cases async
llaman directamente a los métodos *_async del repositorio PostgreSQL, sin
necesidad de run_until_complete ni wrappers de thread.
"""

from fastapi import APIRouter, UploadFile, File, HTTPException, Depends, Body
from pydantic import BaseModel, field_validator
from typing import Optional as Opt
from container import get_container, WebContainer as Container
from config import settings
from api.schemas.brief import BriefSpec, resolve_analyze_brief
from core.use_cases.book_use_cases import DuplicateBookError, PipelineBusyError
import logging

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/books", tags=["books"])

MAX_UPLOAD_BYTES  = 50 * 1024 * 1024   # 50 MB hard limit
WARN_UPLOAD_BYTES = 10 * 1024 * 1024   # 10 MB — aviso en logs
ALLOWED_EXTENSIONS = {".pdf", ".txt"}
MAX_QUEUE_FOR_LARGE = 3

# D-G0-1 (FASE 1): tope del client_brief — constante de módulo (Pydantic reserva
# los atributos con guión bajo inicial en la clase para private attrs).
MAX_CLIENT_BRIEF_CHARS = 1000


def _book_response(book) -> dict:
    return {
        "book_id":  book.id,
        "filename": book.filename,
        "status":   book.status.value,
        "progress": book.progress,
        "error":    book.error,
        "analysis": (
            {
                "titulo":           book.analysis.titulo,
                "autor":            book.analysis.autor,
                "genero":           getattr(book.analysis, "genero", ""),
                "epoca":            getattr(book.analysis, "epoca", ""),
                "temas":            book.analysis.temas,
                "imagenes_iconicas":book.analysis.imagenes_iconicas,
                "citas":            book.analysis.citas,
                "mood":             book.analysis.mood,
                "paleta_sugerida":  book.analysis.paleta_sugerida,
                "personajes":       getattr(book.analysis, "personajes", []),
                "escenarios":       getattr(book.analysis, "escenarios", []),
                "situaciones":      getattr(book.analysis, "situaciones", []),
                "acciones":         getattr(book.analysis, "acciones", []),
                "frases_iconicas":  getattr(book.analysis, "frases_iconicas", []),
                "simbolos":         getattr(book.analysis, "simbolos", []),
                # v59: visibilidad de la lectura profunda — útil para confirmar
                # que el análisis realmente cubrió el libro completo y qué tono
                # se detectó (antes era opaco para el frontend).
                "tono_dominante":    getattr(book.analysis, "tono_dominante", ""),
                "tono_distribucion": getattr(book.analysis, "tono_distribucion", {}),
                "chunks_analizados": getattr(book.analysis, "chunks_analizados", 0),
                "cobertura_pct":     getattr(book.analysis, "cobertura_pct", 0.0),
            }
            if book.analysis else None
        ),
        "ideas": [
            {
                "nombre":           i.nombre,
                "tipo":             i.tipo,
                "descripcion":      i.descripcion,
                "elemento_central": i.elemento_central,
                "paleta":           i.paleta,
                "prompt_en":        i.prompt_en,
                "negative_prompt":  i.negative_prompt,
                # FIX v38-BAJO: incluir fuente_narrativa ausente en serialización
                "fuente_narrativa": getattr(i, "fuente_narrativa", ""),
                # FASE 0: salida ampliada opcional (brain-v2) — default vacío.
                "angulo":           getattr(i, "angulo", ""),
                "tension":          getattr(i, "tension", ""),
            }
            for i in book.ideas
        ],
    }


@router.post("/upload")
async def upload_book(
    file: UploadFile = File(...),
    c: Container = Depends(get_container),
):
    from pathlib import Path
    ext = Path(file.filename or "").suffix.lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Tipo de archivo no soportado: '{ext}'. Solo .pdf y .txt"
        )

    # Leer en chunks para no colapsar la RAM con archivos grandes
    content_chunks = []
    total_bytes    = 0
    CHUNK          = 256 * 1024  # 256 KB por chunk

    try:
        while True:
            chunk = await file.read(CHUNK)
            if not chunk:
                break
            total_bytes += len(chunk)
            if total_bytes > MAX_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail=f"Archivo demasiado grande (>{MAX_UPLOAD_BYTES//1024//1024} MB). "
                           f"Máximo permitido: {MAX_UPLOAD_BYTES//1024//1024} MB"
                )
            content_chunks.append(chunk)
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error leyendo el archivo: {e}")

    if total_bytes == 0:
        raise HTTPException(status_code=400, detail="El archivo está vacío")

    content = b"".join(content_chunks)
    del content_chunks

    file_mb = total_bytes / 1024 / 1024
    if total_bytes > WARN_UPLOAD_BYTES:
        logger.warning(
            f"Upload grande: {file.filename} ({file_mb:.1f} MB) — "
            f"el análisis puede tardar más de lo normal"
        )

    # Verificar estado de la cola para archivos grandes
    if total_bytes > WARN_UPLOAD_BYTES:
        try:
            queue_len = await c.job_repo.queue_length() if hasattr(c.job_repo, "queue_length") else 0
            if queue_len >= MAX_QUEUE_FOR_LARGE:
                raise HTTPException(
                    status_code=503,
                    detail=(
                        f"El servidor está procesando {queue_len} jobs. "
                        f"Para archivos grandes (>{WARN_UPLOAD_BYTES//1024//1024} MB) "
                        f"espera a que la cola se libere e intenta de nuevo."
                    )
                )
        except HTTPException:
            raise
        except Exception:
            pass

    # FIX v37: usar execute_async para no bloquear el event loop de uvicorn
    # v72: dedup por SHA-256 — si el mismo PDF/TXT ya está subido, no se crea
    # otra fila ni se re-analiza; se devuelve el libro previo (el frontend
    # puede forzar regeneración con force_regenerate=true en /analyze).
    try:
        book = await c.upload_book.execute_async(content, file.filename)
        deduplicated = False
    except DuplicateBookError as dup:
        book         = dup.book
        deduplicated = True
        logger.info(
            f"Subida duplicada detectada (hash) — reutilizando book_id={book.id} "
            f"filename={book.filename!r} status={book.status.value}"
        )
    logger.info(f"Libro subido: {file.filename} ({file_mb:.1f} MB) — book_id={book.id}")
    return {
        "book_id":   book.id,
        "filename":  book.filename,
        "status":    book.status.value,
        "file_mb":   round(file_mb, 1),
        "deduplicated": deduplicated,
    }


class AnalyzeRequest(BaseModel):
    client_brief: Opt[str] = None
    force_regenerate: bool = False  # v58.1: ignora caché y genera análisis/ideas nuevas
    brief: Opt[BriefSpec] = None    # FASE 0: brief estructurado (gate V2_BRIEF)

    # D-G0-1 (FASE 1): el brief del cliente es texto plano — se normaliza en la
    # frontera. Strip; vacío → None; máx 1000 chars; sin caracteres de control
    # (\u0000 y controles C0 → 422 claro en vez de basura en DB/prompts).
    @field_validator("client_brief")
    @classmethod
    def _normalizar_client_brief(cls, v):
        if v is None:
            return None
        s = v.strip()
        if not isinstance(s, str):
            return None
        if not s:
            return None
        if len(s) > MAX_CLIENT_BRIEF_CHARS:
            raise ValueError(
                f"client_brief no puede superar {MAX_CLIENT_BRIEF_CHARS} caracteres"
            )
        if any(ord(c) < 32 or ord(c) == 127 for c in s):
            raise ValueError("client_brief no puede contener caracteres de control")
        return s


@router.post("/{book_id}/analyze", status_code=202)
async def analyze_book(
    book_id: str,
    body: AnalyzeRequest = Body(default=AnalyzeRequest()),
    c: Container = Depends(get_container),
):
    """
    Encola análisis del libro.
    v58.1: force_regenerate=true ignora el caché de content_hash y fuerza
    un análisis y generación de ideas completamente nuevos, incluso si
    este mismo PDF ya fue analizado antes. Útil cuando las ideas anteriores
    no convencieron y se quiere un enfoque visual distinto.

    FASE 0: body.brief (BriefSpec) se aplica SOLO si settings.v2_brief=True
    (env V2_BRIEF=on). En OFF se ignora por completo → contrato idéntico.
    """
    try:
        book = await c.get_book.execute_async(book_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    # Gate del brief estructurado (V2_BRIEF off = comportamiento previo).
    _effective_brief = resolve_analyze_brief(
        body.brief.model_dump() if body.brief else None,
        settings.v2_brief,
    )
    if body.brief and _effective_brief is None:
        logger.warning(
            f"analyze {book_id}: brief estructurado recibido pero V2_BRIEF está en OFF — ignorado"
        )
    try:
        # FIX v37: usar execute_async
        await c.trigger_analysis.execute_async(
            book_id,
            client_brief     = body.client_brief,
            force_regenerate = body.force_regenerate,
            brief            = _effective_brief,
        )
    except PipelineBusyError:
        # v73.3: lock global de pipeline — ya hay un análisis/generación en
        # curso, no encolamos otro. 409 con el job que está ocupando el pipeline.
        ocupante = await c.pipeline_lock.owner()
        raise HTTPException(
            status_code=409,
            detail={
                "code":      "PIPELINE_BUSY",
                "active_id": ocupante,
                "message":   f"Ya hay un análisis/generación en curso (job={ocupante}). "
                              "Espera a que termine antes de iniciar otra operación.",
            },
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {
        "status": "queued",
        "book_id": book_id,
        "has_brief": bool(body.client_brief),
        "force_regenerate": body.force_regenerate,
        # FASE 0: reportar si el brief estructurado fue encolado o descartado por el gate.
        "brief_accepted": bool(_effective_brief),
    }


@router.get("/{book_id}/status")
async def book_status(book_id: str, c: Container = Depends(get_container)):
    try:
        # FIX v37: usar execute_async
        book = await c.get_book.execute_async(book_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    resp = _book_response(book)
    # v59.3: se quitó la consulta a c.setup_state.get_state() de acá — era una
    # llamada SÍNCRONA a Redis (socket_timeout=10s) dentro de un endpoint que
    # el frontend consulta cada 3 segundos durante todo el análisis. Si Redis
    # tenía la más mínima demora, bloqueaba el event loop hasta 10s completos,
    # coincidiendo justo con el timeout del cliente. Además, nada en el código
    # llama nunca a mark_ollama_ready()/mark_complete() — este flag nunca se
    # pone en True, así que no aportaba información real, solo riesgo.
    # La disponibilidad real del modelo ahora se chequea aparte con
    # GET /api/jobs/ping-ollama (ver ApiService.pingOllama en Flutter).
    resp["setup_ready"] = True
    return resp


class MoreIdeasRequest(BaseModel):
    client_brief: Opt[str] = None
    batch: int = 1


@router.post("/{book_id}/more-ideas", status_code=202)
async def more_ideas(
    book_id: str,
    body: MoreIdeasRequest = Body(default=MoreIdeasRequest()),
    c: Container = Depends(get_container),
):
    """Encola un job para generar 15 ideas adicionales sobre el mismo libro."""
    try:
        # FIX v37: usar execute_async
        book = await c.get_book.execute_async(book_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    if not book.analysis:
        raise HTTPException(status_code=400, detail="El libro aún no ha sido analizado")

    from core.domain.entities import GpuJob, JobType
    import uuid as _uuid
    job = GpuJob(
        id           = str(_uuid.uuid4()),
        type         = JobType.MORE_IDEAS,
        book_id      = book_id,
        client_brief = body.client_brief,
    )
    # v73.3: lock global de pipeline — rechazar 409 si hay otra operación activa.
    if not await c.pipeline_lock.acquire(job.id):
        ocupante = await c.pipeline_lock.owner()
        raise HTTPException(
            status_code=409,
            detail={
                "code":      "PIPELINE_BUSY",
                "active_id": ocupante,
                "message":   f"Ya hay un análisis/generación en curso (job={ocupante}). "
                              "Espera a que termine antes de iniciar otra operación.",
            },
        )
    try:
        await c.job_repo.enqueue(job)
    except Exception:
        await c.pipeline_lock.release(job.id)
        raise
    return {"status": "queued", "book_id": book_id, "current_ideas": len(book.ideas)}


class VariationsRequest(BaseModel):
    # FIX EJ-7 (mejora 3): idea_index también vine como path param — el body
    # NO debe exigirlo obligatorio, si no cualquier cliente que use la ruta
    # /ideas/{i}/variations sin repetirlo en el body recibe 422. Se mantiene
    # opcional para compatibilidad con clientes que SÍ lo mandan (el path gana).
    idea_index:   Opt[int] = None    # índice de la idea base en book.ideas
    n_variations: int = 3            # cuántas variaciones generar (default 3)


@router.post("/{book_id}/ideas/{idea_index}/variations", status_code=202)
async def generate_idea_variations(
    book_id: str,
    idea_index: int,
    body: VariationsRequest = Body(default=None),
    c: Container = Depends(get_container),
):
    """
    v58.2: Encola un job para generar variaciones de EJECUCIÓN visual de una
    idea ya elegida. El concepto se mantiene, cambia la técnica/encuadre/paleta.

    Las variaciones se agregan a book.ideas — quedan disponibles para
    seleccionar y generar diseño igual que cualquier otra idea.
    """
    try:
        book = await c.get_book.execute_async(book_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    if not book.analysis:
        raise HTTPException(status_code=400, detail="El libro aún no ha sido analizado")
    # FIX EJ-7: el body puede repetir idea_index (legacy) — el path es el que
    # manda, para que la ruta funcione sin exigir duplicarlo en el body.
    if body is not None and body.idea_index is not None and body.idea_index != idea_index:
        idea_index = body.idea_index
    if not (0 <= idea_index < len(book.ideas)):
        raise HTTPException(
            status_code=400,
            detail=f"idea_index inválido — el libro tiene {len(book.ideas)} ideas (0-{len(book.ideas)-1})",
        )

    n_variations = body.n_variations if body and body.n_variations else 3
    n_variations = max(1, min(n_variations, 6))  # límite razonable 1-6

    from core.domain.entities import GpuJob, JobType
    import uuid as _uuid
    job = GpuJob(
        id                 = str(_uuid.uuid4()),
        type               = JobType.VARIATIONS,
        book_id            = book_id,
        source_idea_index  = idea_index,
        n_variations       = n_variations,
    )
    # v73.3: lock global de pipeline — rechazar 409 si hay otra operación activa.
    if not await c.pipeline_lock.acquire(job.id):
        ocupante = await c.pipeline_lock.owner()
        raise HTTPException(
            status_code=409,
            detail={
                "code":      "PIPELINE_BUSY",
                "active_id": ocupante,
                "message":   f"Ya hay un análisis/generación en curso (job={ocupante}). "
                              "Espera a que termine antes de iniciar otra operación.",
            },
        )
    try:
        await c.job_repo.enqueue(job)
    except Exception:
        await c.pipeline_lock.release(job.id)
        raise
    return {
        "status":          "queued",
        "book_id":         book_id,
        "source_idea":     book.ideas[idea_index].nombre,
        "n_variations":    n_variations,
        "current_ideas":   len(book.ideas),
    }


@router.get("")
async def list_books(c: Container = Depends(get_container)):
    """Lista todos los libros — acceso libre, sin cuentas."""
    books = await c.book_repo.find_all_async()
    return [
        {
            "book_id":  b.id,
            "filename": b.filename,
            "status":   b.status.value,
            "progress": b.progress,
            "has_ideas": len(b.ideas) > 0,
            "ideas_count": len(b.ideas),
        }
        for b in books
    ]
