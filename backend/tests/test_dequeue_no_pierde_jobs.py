"""BLPOP saca el id de la cola, pero los datos del job viven en otra key.

Si la lectura de esa key falla en medio, el job ya no está en la lista y nadie
lo tiene: el diseño queda en 'queued' para siempre, sin trabajo ni error que lo
explique. Pasó de verdad en esta sesión — un generate respondió 202 y su job
desapareció mientras el worker cerraba el job anterior contra un Redis que se
le había reiniciado por debajo.

El síntoma es indistinguible del que ya se arregló (design sin job), pero la
causa es otra: no es que el job se perdiera al encolar, es que se perdió al
desencolar.
"""
import asyncio
import json

import pytest

from core.domain.entities import GpuJob, JobType
from infrastructure.redis import RedisGpuJobRepository


class _Cola:
    """gpu:queue con el comportamiento de la lista real."""

    def __init__(self, items: list[str]):
        self.items = list(items)

    async def blpop(self, key, timeout=0):
        if not self.items:
            return None
        return (key, self.items.pop(0))

    async def rpushlpush(self, src, dst, value):
        self.items.insert(0, value)
        return len(self.items)


class _Muerto:
    def __init__(self, falla_get: bool, cola=None):
        self.falla_get = falla_get
        self.cola = cola

    async def get(self, key):
        if self.falla_get:
            raise ConnectionError("Connection closed by server.")
        return None

    async def rpushlpush(self, src, dst, value):
        # El cliente normal es el que reinserta, no el de BLPOP.
        if self.cola is None:
            raise ConnectionError("redis no responde")
        self.cola.items.insert(0, value)
        return len(self.cola.items)


def _repo(cola, falla_get=True) -> RedisGpuJobRepository:
    r = RedisGpuJobRepository.__new__(RedisGpuJobRepository)
    r._r_blocking = cola
    r._r = _Muerto(falla_get, cola)
    return r


class TestDequeueNoPierdeJobs:
    @pytest.mark.asyncio
    async def test_job_ilegible_vuelve_a_la_cola(self, monkeypatch):
        cola = _Cola(["job-1"])
        repo = _repo(cola)
        monkeypatch.setattr(asyncio, "sleep", _no_sleep)

        job = await repo.dequeue(timeout=1)

        assert job is None, "no se puede devolver un job que no se pudo leer"
        assert cola.items == ["job-1"], "el job se perdió: la cola quedó vacía"

    @pytest.mark.asyncio
    async def test_job_se_reinserta_primero_y_no_al_final(self, monkeypatch):
        # Si volviera al final, un job ya rendido pasa detrás de los que
        # llegaron después y el orden de la cola deja de importar.
        cola = _Cola(["job-1", "job-2"])
        repo = _repo(cola)
        monkeypatch.setattr(asyncio, "sleep", _no_sleep)

        await repo.dequeue(timeout=1)

        assert cola.items == ["job-1", "job-2"]

    @pytest.mark.asyncio
    async def test_redis_caido_tambien_reinserta(self, monkeypatch):
        class _ColaMuerta(_Cola):
            async def blpop(self, key, timeout=0):
                raise ConnectionError("Connection closed by server.")

        repo = _repo(_ColaMuerta([]))
        monkeypatch.setattr(asyncio, "sleep", _no_sleep)
        # El BLPOP en sí puede fallar: eso no pierde nada y debe propagarse para
        # que el loop principal lo logue, no tragárselo.
        with pytest.raises(ConnectionError):
            await repo.dequeue(timeout=1)

    @pytest.mark.asyncio
    async def test_camino_feliz_no_reinserta(self):
        job = GpuJob(id="job-1", type=JobType.GENERATE, status="queued",
                     book_id="b1", design_id="d1", prompt="p")
        cola = _Cola(["job-1"])

        class _ConDatos(_Muerto):
            async def get(self, key):
                return json.dumps(_job_dict(job))

            async def set(self, key, value, **k):
                return True

        r = RedisGpuJobRepository.__new__(RedisGpuJobRepository)
        r._r_blocking = cola
        r._r = _ConDatos(falla_get=False)

        out = await r.dequeue(timeout=1)

        assert out is not None and out.id == "job-1"
        assert cola.items == [], "el camino feliz no debe reinsertar nada"


async def _no_sleep(*a, **k):
    return None


def _job_dict(job: GpuJob) -> dict:
    from infrastructure.redis import _job_to_dict
    return _job_to_dict(job)