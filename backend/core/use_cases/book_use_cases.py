"""
Use Cases — lógica de aplicación pura.
Orquestan puertos, no saben nada de HTTP ni Redis ni archivos.

v37: Se agregan versiones async (execute_async) para cada use case,
     usadas por los routers FastAPI que ya corren en un event loop.
     Los métodos sync originales (execute) se mantienen para el worker.
"""

from __future__ import annotations
import hashlib
import uuid
from core.domain.entities import Book, BookStatus, GpuJob, JobType
from core.ports import BookRepository, FileStoragePort, GpuJobRepository, PipelineLockPort


class DuplicateBookError(Exception):
    """Se intentó subir un libro cuyo SHA-256 ya existe en la base.

    v72 — dedup por content_hash: en vez de duplicar la fila y re-analizar
    (gastando decenas de minutos de LLM), se reutiliza el libro existente.
    El router devuelve el book_id previo (HTTP 200 + `deduplicated: true`).
    """

    def __init__(self, book: Book):
        self.book = book
        super().__init__(f"Libro ya subido previamente (book_id={book.id})")


class PipelineBusyError(Exception):
    """v73.3 — Ya hay un análisis/generación en curso (lock global de pipeline).

    Se lanza cuando un nuevo job ANALYZE intenta encolarse mientras otro
    pipeline (ANALYZE / MORE_IDEAS / VARIATIONS / GENERATE) sigue activo.
    El router lo traduce a HTTP 409 — el cliente debe esperar a que el
    pipeline termine antes de pedir otra operación.
    """

    pass


class PipelineLockUnavailableError(Exception):
    """No se puede ni preguntar si hay un pipeline en curso (Redis caído).

    Distinto de PipelineBusyError a propósito: busy significa "esperá, hay
    algo corriendo" y se responde 409; esto significa "no puedo verificarlo" y
    se responde 503. Antes, un Redis caído dejaba la ConnectionError-escapeada
    y el router devolvía 500 con traceback, que el frontend lee como un bug
    de la app y no como una dependencia caída.
    """

    pass


def _content_hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


class UploadBookUseCase:
    def __init__(self, book_repo: BookRepository, storage: FileStoragePort):
        self._books   = book_repo
        self._storage = storage

    def execute(self, content: bytes, filename: str) -> Book:
        """Sync — usado por el worker."""
        existing = self._books.find_by_hash(_content_hash(content))
        if existing:
            raise DuplicateBookError(existing)
        book_id = str(uuid.uuid4())
        path    = self._storage.save_upload(content, filename, book_id)
        book    = Book(id=book_id, filename=filename, path=path,
                       content_hash=_content_hash(content))
        self._books.save(book)
        return book

    async def execute_async(self, content: bytes, filename: str) -> Book:
        """Async — usado por los endpoints FastAPI."""
        existing = await self._books.find_by_hash_async(_content_hash(content))
        if existing:
            raise DuplicateBookError(existing)
        book_id = str(uuid.uuid4())
        path    = self._storage.save_upload(content, filename, book_id)
        book    = Book(id=book_id, filename=filename, path=path,
                       content_hash=_content_hash(content))
        await self._books.save_async(book)
        return book


class GetBookUseCase:
    def __init__(self, book_repo: BookRepository):
        self._books = book_repo

    def execute(self, book_id: str) -> Book:
        """Sync — usado por el worker."""
        book = self._books.find_by_id(book_id)
        if not book:
            raise ValueError(f"Libro no encontrado ({book_id})")
        return book

    async def execute_async(self, book_id: str) -> Book:
        """Async — usado por los endpoints FastAPI."""
        book = await self._books.find_by_id_async(book_id)
        if not book:
            raise ValueError(f"Libro no encontrado ({book_id})")
        return book


class TriggerAnalysisUseCase:
    """Encola un job de análisis — el worker lo procesa de forma asíncrona."""

    def __init__(self, book_repo: BookRepository, job_repo: GpuJobRepository, cache_repo=None,
                 pipeline_lock: PipelineLockPort | None = None):
        self._books = book_repo
        self._jobs  = job_repo
        self._cache = cache_repo  # FIX BUG-NEW-13: almacenar cache_repo para consultar/escribir
        self._pipeline = pipeline_lock  # v73.3: lock global de pipeline

    async def _acquire_checked(self, job: GpuJob) -> None:
        """v73.3: tomar el lock global de pipeline antes de encolar.

        Sin pipeline_lock inyectado (tests/ensamblaje) el lock no aplica:
        se deja encolar sin restricción, comportamiento previo.
        """
        if self._pipeline is None:
            return
        if not await self._pipeline.acquire(job.id):
            raise PipelineBusyError()

    def execute(self, book_id: str, client_brief: str | None = None,
                force_regenerate: bool = False, brief: dict | None = None) -> None:
        """Sync — DEPRECADO, no se usa en ningún lugar del código actual
        (job_repo es async-only desde v59.4). Ver execute_async."""
        book = self._books.find_by_id(book_id)
        if not book:
            raise ValueError(f"Libro no encontrado ({book_id})")
        in_progress = (BookStatus.QUEUED, BookStatus.EXTRACTING,
                       BookStatus.ANALYZING, BookStatus.GENERATING_IDEAS)
        if book.status in in_progress:
            return
        if client_brief:
            book.client_brief = client_brief
            self._books.save(book)
        self._books.update_status(book_id, BookStatus.QUEUED, progress=0)
        job = GpuJob(
            id               = str(uuid.uuid4()),
            type             = JobType.ANALYZE,
            book_id          = book_id,
            client_brief     = client_brief,
            force_regenerate = force_regenerate,
            brief            = brief,  # FASE 0: brief estructurado (viaja en el job)
        )
        self._jobs.enqueue(job)  # FIXME: ya no funciona — enqueue() es async

    async def execute_async(self, book_id: str, client_brief: str | None = None,
                             force_regenerate: bool = False,
                             brief: dict | None = None) -> None:
        """Async — usado por los endpoints FastAPI.
        force_regenerate: v58.1 — ignora caché y genera análisis/ideas nuevas.
        brief: FASE 0 — brief estructurado BriefSpec; se persiste en el job y
        viaja hasta generate_ideas (solo si V2_BRIEF=on en el router).
        """
        book = await self._books.find_by_id_async(book_id)
        if not book:
            raise ValueError(f"Libro no encontrado ({book_id})")
        in_progress = (BookStatus.QUEUED, BookStatus.EXTRACTING,
                       BookStatus.ANALYZING, BookStatus.GENERATING_IDEAS)
        if book.status in in_progress:
            return
        if client_brief:
            book.client_brief = client_brief
            await self._books.save_async(book)
        await self._books.update_status_async(book_id, BookStatus.QUEUED, progress=0)
        job = GpuJob(
            id               = str(uuid.uuid4()),
            type             = JobType.ANALYZE,
            book_id          = book_id,
            client_brief     = client_brief,
            force_regenerate = force_regenerate,
            brief            = brief,  # FASE 0: brief estructurado (viaja en el job)
        )
        # v73.3: lock global de pipeline — tomar ANTES de encolar, liberar si
        # el enqueue falla (si no, quedaría tomado sin job que lo respalde).
        await self._acquire_checked(job)
        try:
            await self._jobs.enqueue(job)
        except Exception:
            if self._pipeline is not None:
                await self._pipeline.release(job.id)
            raise
