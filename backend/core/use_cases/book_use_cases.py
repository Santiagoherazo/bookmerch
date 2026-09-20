"""
Use Cases — lógica de aplicación pura.
Orquestan puertos, no saben nada de HTTP ni Redis ni archivos.

v37: Se agregan versiones async (execute_async) para cada use case,
     usadas por los routers FastAPI que ya corren en un event loop.
     Los métodos sync originales (execute) se mantienen para el worker.
"""

from __future__ import annotations
import uuid
from core.domain.entities import Book, BookStatus, GpuJob, JobType
from core.ports import BookRepository, FileStoragePort, GpuJobRepository


class UploadBookUseCase:
    def __init__(self, book_repo: BookRepository, storage: FileStoragePort):
        self._books   = book_repo
        self._storage = storage

    def execute(self, content: bytes, filename: str) -> Book:
        """Sync — usado por el worker."""
        book_id = str(uuid.uuid4())
        path    = self._storage.save_upload(content, filename, book_id)
        book    = Book(id=book_id, filename=filename, path=path)
        self._books.save(book)
        return book

    async def execute_async(self, content: bytes, filename: str) -> Book:
        """Async — usado por los endpoints FastAPI."""
        book_id = str(uuid.uuid4())
        path    = self._storage.save_upload(content, filename, book_id)
        book    = Book(id=book_id, filename=filename, path=path)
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

    def __init__(self, book_repo: BookRepository, job_repo: GpuJobRepository, cache_repo=None):
        self._books = book_repo
        self._jobs  = job_repo
        self._cache = cache_repo  # FIX BUG-NEW-13: almacenar cache_repo para consultar/escribir

    def execute(self, book_id: str, client_brief: str | None = None,
                force_regenerate: bool = False) -> None:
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
        )
        self._jobs.enqueue(job)  # FIXME: ya no funciona — enqueue() es async

    async def execute_async(self, book_id: str, client_brief: str | None = None,
                             force_regenerate: bool = False) -> None:
        """Async — usado por los endpoints FastAPI.
        force_regenerate: v58.1 — ignora caché y genera análisis/ideas nuevas.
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
        )
        await self._jobs.enqueue(job)
