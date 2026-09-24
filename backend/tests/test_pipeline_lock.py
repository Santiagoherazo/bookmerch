"""Tests v73.3 — RedisPipelineLock: lock GLOBAL de pipeline (una clave Redis).

Requisito del usuario (v73):
  «que no se puedan analizar más libros ni generar más nada hasta que el
  análisis del libro actual termine por completo».

El worker es SERIAL y RedisPipelineLock es el candado de esa serialidad:
Solo UN job de pipeline (ANALYZE / MORE_IDEAS / VARIATIONS / GENERATE)
tiene el lock en un instante dado — el PRIMERO que gane la carrera con
SET NX EX (atómico). Cualquier job posterior queda rechazado → la API
devuelve 409 PIPELINE_BUSY hasta que el poseedor haga release().

Crash y carreras (la causa real de la bug reportada):
  - release() es compare-and-del (Lua): un job NO libera el lock si su TTL
    expiró y OTRO job ya lo tomó — nunca pisa un lock ajeno. (Casón real
    v73: job J1 muere, su lock expira, J2 gana; un release atrasado de J1
    no debe tumbar el lock de J2.)
  - refresh() es compare-and-expire: el worker extiende el TTL SOLO si sigue
    siendo el owner. Un job colgado en background no extiende lock ajeno.
  - force_set()/force_clear(): recovery — si un crash dejó jobs huérfanos con
    job_id NUEVO, job_recovery rebindea el lock con force_set(job_nuevo); si
    no hay job que avale el lock, force_clear() lo limpia al arranque.

Estos tests usan un StubAsyncRedis (emula SET NX EX + los dos eval Lua del
lock con compare-and-*); NO tocan Redis real — mismo patrón que los demás
tests del proyecto.
"""
from __future__ import annotations

import asyncio
from typing import Optional

from core.ports import PipelineLockPort
from infrastructure.redis import RedisPipelineLock

J1, J2, J3   = "job-1", "job-2", "job-3"
_KEY         = RedisPipelineLock._KEY
_KEYV        = "bookmerch:pipeline:busy" if not _KEY else _KEY
TTL          = 5400
TTL2         = 2700

# los dos Lua del lock: refresh (compare-and-expire) vs release
# (compare-and-del). Los distinguimos por la palabra clave del script que
# se pasa a eval: RedisPipelineLock._REFRESH_LUA contiene "expire" y
# _RELEASE_LUA "del ".
_REF_DELIM = "expire"
_REL_DELIM = "del"


class StubAsyncRedis:
    """Emula el subset de redis-py async que usa RedisPipelineLock:
    set(SET NX EX), get, exists, delete y eval de los dos Lua."""

    def __init__(self):
        self.data: dict[str, str] = {}

    async def set(self, key, value, nx=False, ex=None):
        if nx and key in self.data:
            return None               # SET NX falló → Redis devuelve None
        self.data[key] = value
        return "OK"

    async def get(self, key):
        return self.data.get(key)

    async def exists(self, key):
        return 1 if key in self.data else 0

    async def delete(self, key):
        self.data.pop(key, None)
        return 1

    async def eval(self, script, numkeys, *args):
        key, owner = args[0], args[1]
        # compare-and-entendido: solo actúa si el valor actual == owner
        if self.data.get(key) != owner:
            return 0
        if _REF_DELIM in script:      # refresh → solo extiende TTL (no borra)
            return 1
        self.data.pop(key, None)      # release → compare-and-del
        return 1


def _make_lock() -> tuple[RedisPipelineLock, StubAsyncRedis]:
    r  = StubAsyncRedis()
    lk = RedisPipelineLock.__new__(RedisPipelineLock)  # sin Redis real
    lk._r = r
    lk._KEY = RedisPipelineLock._KEY
    return lk, r


_LOOP = asyncio.new_event_loop()
asyncio.set_event_loop(_LOOP)   # TODO el proceso comparte este loop


def _run(coro):
    # Un loop único por proceso: las coroutines se enlazan todas a este loop,
    # así un segundo _run() de la MISMA coroutine/serie funciona en py3.14.
    task = asyncio.ensure_future(coro, loop=_LOOP)
    return _LOOP.run_until_complete(task)


class TestAcquire:
    def test_primer_job_gana_el_lock(self):
        lk, r = _make_lock()
        assert _run(lk.acquire(J1, ttl=TTL)) is True
        assert _run(lk.owner()) == J1

    def test_segundo_job_rechazado(self):
        lk, r = _make_lock()
        _run(lk.acquire(J1, ttl=TTL))
        assert _run(lk.acquire(J2, ttl=TTL)) is False  # SET NX falla
        assert r.data[lk._KEY] == J1                   # lock intacto (J1)

    def test_is_busy(self):
        lk, _ = _make_lock()
        assert _run(lk.is_busy()) is False
        _run(lk.acquire(J1, ttl=TTL))
        assert _run(lk.is_busy()) is True

    def test_owner_es_quien_lo_tomo(self):
        lk, _ = _make_lock()
        _run(lk.acquire(J1, ttl=TTL))
        assert _run(lk.owner()) == J1


class TestRelease:
    def test_solo_el_owner_libera(self):
        lk, _ = _make_lock()
        _run(lk.acquire(J1, ttl=TTL))
        assert _run(lk.release(J2)) is False   # Lua: owner≠J2 → 0
        assert _run(lk.is_busy()) is True      # lock NO se pisó
        assert _run(lk.release(J1)) is True
        assert _run(lk.is_busy()) is False

    def test_release_tardio_no_pisa_lock_ajeno(self):
        """El caso crash real v73: J1 tomó el lock, su job murió y el TTL
        expiró; J2 (reencolado) lo tomó. Un release atrasado de J1 NO debe
        liberar el lock de J2."""
        lk, r = _make_lock()
        _run(lk.acquire(J1, ttl=TTL))
        r.data.pop(lk._KEY, None)              # expiró el lock de J1 (crash)
        _run(lk.acquire(J2, ttl=TTL))          # J2 gana
        assert _run(lk.release(J1)) is False   # compare: owner=J2 ≠ J1 → 0
        assert r.data[lk._KEY] == J2           # J2 sigue con el lock

    def test_release_sin_lock_es_noop(self):
        lk, _ = _make_lock()
        assert _run(lk.release(J1)) is False   # sin lock → Lua devuelve 0


class TestRefresh:
    def test_solo_el_owner_extiende(self):
        lk, r = _make_lock()
        _run(lk.acquire(J1, ttl=TTL))
        assert _run(lk.refresh(J1, ttl=TTL2)) is True
        assert _run(lk.refresh(J2, ttl=TTL2)) is False  # no extiende lock ajeno
        assert r.data[lk._KEY] == J1


class TestForce:
    def test_force_set_rebindea_lock_a_job_nuevo(self):
        """v73.3 — recovery: job_recovery reencola con job_id NUEVO (j1→j2).
        force_set rebindea el lock al nuevo job; el release atrasado del job
        viejo no lo toca."""
        lk, r = _make_lock()
        _run(lk.acquire(J1, ttl=TTL))
        _run(lk.force_set(J2, ttl=TTL))
        assert r.data[lk._KEY] == J2           # lock REBINDEADO
        assert _run(lk.owner()) == J2
        assert _run(lk.release(J1)) is False    # release viejo no pisa

    def test_force_clear_limpia_lock_huerfano(self):
        lk, _ = _make_lock()
        _run(lk.acquire(J1, ttl=TTL))
        _run(lk.force_clear())
        assert _run(lk.is_busy()) is False


class TestPortContract:
    def test_es_un_PipelineLockPort(self):
        lk, _ = _make_lock()
        assert isinstance(lk, PipelineLockPort)


class TestWorkerUse:
    """v73.3 — el worker procesa job_análisis y libera el lock solo al
    terminar por completo (done/error), soltándolo SOLO si sigue suyo."""

    def test_job_que_toma_lock_y_no_libera_bloquea_posteriores(self):
        lk, _ = _make_lock()
        _run(lk.acquire(J1, ttl=TTL))
        # un ANALYZE nuevo en la cola → no puede tomar el lock → rechazado
        assert _run(lk.acquire(J2, ttl=TTL)) is False
        assert _run(lk.owner()) == J1
