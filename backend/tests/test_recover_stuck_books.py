"""Tests v72 — _recover_stuck_books: rescata libros atascados en analyzing.

Caso real: el job ANALYZE muere con el worker, su key Redis expira (TTL 3600s)
y job_recovery (solo mira Redis) ya no lo encuentra → el libro queda en
'analyzing' para siempre. Este helper consulta la DB y reencola los huérfanos.
"""
import asyncio
import time

import pytest

from core.domain.entities import Book, BookStatus
from worker.gpu_worker import _recover_stuck_books

NOW = time.time()


class StubRedis:
    """Fake mínimo de redis-py (scan/get/set/rpush)."""

    def __init__(self, data: dict | None = None):
        self.data = dict(data or {})
        self.rpushed: list[tuple[str, str]] = []

    def scan(self, cursor, match: str, count: int = 100):
        prefix = match.rstrip("*")
        keys = [k for k in self.data if k.startswith(prefix)]
        return 0, sorted(keys)

    def get(self, key):
        return self.data.get(key)

    def set(self, key, value):
        self.data[key] = value

    def rpush(self, key, value):
        self.rpushed.append((key, value))
        return 1


class FakeBookRepo:
    def __init__(self, books: list[Book]):
        self.books = books
        self.status_updates: list[tuple[str, str, int]] = []

    def find_all(self, limit: int = 200):
        return self.books

    def update_status(self, book_id, status, progress=None):
        self.status_updates.append((book_id, status.value, progress))


def _stuck_book(book_id: str, status=BookStatus.ANALYZING, age_s: float = 7200) -> Book:
    return Book(
        id=book_id, filename=f"{book_id}.pdf", path="/uploads/x",
        status=status, created_at=NOW - age_s,
    )


def _make_c(repo) -> object:
    class C:
        pass
    c = C()
    c.book_repo = repo
    c.pipeline_lock = StubPipelineLock()  # v73.3: rebind del lock global
    return c


class StubPipelineLock:
    """v73.3 — fake mínimo del lock global (solo para el rebind en recovery)."""

    def __init__(self):
        self.owner_id: str | None = None
        self.force_sets: list[str] = []

    async def acquire(self, owner, ttl=5400):
        if self.owner_id is None:
            self.owner_id = owner
            return True
        return False

    async def is_busy(self):
        return self.owner_id is not None

    async def owner(self):
        return self.owner_id

    async def release(self, owner):
        if self.owner_id == owner:
            self.owner_id = None
            return True
        return False

    async def refresh(self, owner, ttl=5400):
        return self.owner_id == owner

    async def force_set(self, owner, ttl=5400):
        self.owner_id = owner
        self.force_sets.append(owner)

    async def force_clear(self):
        self.owner_id = None


class TestRecoverStuckBooks:
    def test_libro_colgado_se_reencola(self):
        repo = FakeBookRepo([_stuck_book("b1")])
        r = StubRedis()
        c = _make_c(repo)

        n = asyncio.run(_recover_stuck_books(c, r))

        assert n == 1
        # se pusheó exactamente un job ANALYZE de b1
        assert len(r.rpushed) == 1
        key, job_id = r.rpushed[0]
        assert key == "gpu:queue"
        # status reset a queued
        assert repo.status_updates == [("b1", "queued", 0)]
        # el job quedó en redis con book_id=b1 y status queued
        import json
        job = json.loads(r.data[f"bookmerch:job:{job_id}"])
        assert job["book_id"] == "b1"
        assert job["type"] == "analyze"
        assert job["status"] == "queued"

    def test_reciente_no_se_toca(self):
        repo = FakeBookRepo([_stuck_book("b2", age_s=60)])
        r = StubRedis()
        n = asyncio.run(_recover_stuck_books(_make_c(repo), r))
        assert n == 0
        assert r.rpushed == []
        assert repo.status_updates == []

    def test_con_job_vivo_no_se_toca(self):
        busy = _stuck_book("b3")
        r = StubRedis(data={"bookmerch:job:j9": '{"status": "processing", "book_id": "b3"}'})
        repo = FakeBookRepo([busy])
        n = asyncio.run(_recover_stuck_books(_make_c(repo), r))
        assert n == 0
        assert r.rpushed == []

    def test_estado_fuera_de_proceso_se_ignora(self):
        repo = FakeBookRepo([_stuck_book("b4", status=BookStatus.ERROR, age_s=7200)])
        r = StubRedis()
        n = asyncio.run(_recover_stuck_books(_make_c(repo), r))
        assert n == 0
        assert r.rpushed == []

    def test_lock_global_se_rebindea_al_job_recuperado(self):
        """v73.3 — el recovery toma el lock global con el job_id NUEVO."""
        repo = FakeBookRepo([_stuck_book("b5")])
        r = StubRedis()
        c = _make_c(repo)

        n = asyncio.run(_recover_stuck_books(c, r))

        assert n == 1
        # el lock quedó tomado por el job recién creado (no por uno viejo)
        _, job_id = r.rpushed[0]
        assert c.pipeline_lock.force_sets == [job_id]
        assert c.pipeline_lock.owner_id == job_id