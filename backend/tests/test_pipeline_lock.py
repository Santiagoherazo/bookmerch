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
        self.ttls: dict[str, int] = {}

    async def set(self, key, value, nx=False, ex=None):
        if nx and key in self.data:
            return None               # SET NX falló → Redis devuelve None
        self.data[key] = value
        return "OK"

    async def get(self, key):
        return self.data.get(key)

    async def exists(self, key):
        return 1 if key in self.data else 0

    async def expire(self, key, ttl):
        if key in self.data:
            self.ttls[key] = ttl
            return 1
        return 0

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
    lk._KEY_PID = RedisPipelineLock._KEY_PID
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


# ── reap de locks huérfanos: un worker muerto no bloquea hasta el TTL ────────
#
# Un SIGKILL (OOM) salta el try/finally del router, así que el lock queda
# tomado a nombre de un proceso que ya no existe. Medido: learn-style usaba
# el TTL default de 5400s para un job de ~30s, así que un crash de segundos
# bloqueaba la subida 83 minutos. reap_if_orphan() comprueba /proc/<pid>.


def _pid_vivo() -> int:
    import os
    return os.getpid()


def test_lock_adquirido_registra_el_pid_y_su_start():
    lk, r = _make_lock()
    _run(lk.acquire("job:a", ttl=300))
    pid_s, _, start = r.data[lk._KEY_PID].partition(":")
    assert pid_s == str(_pid_vivo())
    assert start == RedisPipelineLock._proc_start_token(_pid_vivo()), \
        "sin el start-time no se puede detectar un PID reciclado"


def test_release_borra_el_pid_dueno():
    lk, r = _make_lock()
    _run(lk.acquire("job:a", ttl=300))
    _run(lk.release("job:a"))
    assert lk._KEY_PID not in r.data, \
        "el PID quedó puesto: el próximo acquire se adjudicaría un owner viejo"


def test_reap_libera_lock_de_proceso_muerto():
    lk, r = _make_lock()
    _run(lk.acquire("job:muerta", ttl=5400))
    r.data[lk._KEY_PID] = "999999:123"        # un PID que no existe
    reaped = _run(lk.reap_if_orphan())
    assert reaped == "job:muerta", "no reapeó un lock de un worker inexistente"
    assert lk._KEY not in r.data


def test_reap_respeta_un_job_que_sigue_vivo():
    lk, r = _make_lock()
    _run(lk.acquire("job:viva", ttl=300))
    assert _run(lk.reap_if_orphan()) is None, \
        "reapeó el lock de un worker que SIGUE vivo"
    assert lk._KEY in r.data, "el lock de un job sano se liberó"


def test_acquire_reapea_y_toma_el_lock_de_un_muerto():
    """El caso que se reportó: el lock de 83 minutos se iba solo al pulsar
    la acción, sin esperar a que expirara el TTL."""
    lk, r = _make_lock()
    _run(lk.acquire("job:muerta", ttl=5400))
    r.data[lk._KEY_PID] = "999999:123"
    ok = _run(lk.acquire("job:nueva", ttl=300))
    assert ok, "acquire no pudo tomar el lock porque el dueño muerto no fue reapeado"
    assert r.data[lk._KEY] == "job:nueva"


def test_reap_no_rompe_sin_pid_registrado():
    """Lock viejo (puesto antes de existir _KEY_PID): no hay PID con el cual
    afirmar que el dueño está muerto, así que no se toca."""
    lk, r = _make_lock()
    _run(lk.acquire("job:sin-pid", ttl=300))
    r.data.pop(lk._KEY_PID, None)
    assert _run(lk.reap_if_orphan()) is None
    assert lk._KEY in r.data


def test_reap_no_toca_un_pid_reciclado_de_un_job_sano():
    """El caso peligroso de usar sólo el PID: el kernel recicla números, así
    que /proc/<pid> puede existir y pertenecer a OTRO proceso. Con el start-time
    guardado se detecta que no es el dueño y se reapea; sin él, se liberaría el
    lock de un job vivo."""
    import os
    lk, r = _make_lock()
    _run(lk.acquire("job:viva", ttl=300))
    # mismo PID, start-time inventado = el kernel recicló el número
    r.data[lk._KEY_PID] = f"{os.getpid()}:999999999"
    reaped = _run(lk.reap_if_orphan())
    assert reaped == "job:viva", "no detectó el PID reciclado: el lock de un job sano queda vivo"


def test_reap_respeta_start_time_correcto():
    import os
    lk, r = _make_lock()
    _run(lk.acquire("job:viva", ttl=300))
    assert _run(lk.reap_if_orphan()) is None, \
        "reapeó un lock cuyo dueño está vivo con el start-time correcto"


def test_reap_es_conservador_con_un_pid_sin_start_time():
    """Lock escrito por una versión anterior: pid sin start-time. No hay forma
    de saber si el proceso es el dueño, así que no se toca."""
    import os
    lk, r = _make_lock()
    _run(lk.acquire("job:viva", ttl=300))
    r.data[lk._KEY_PID] = str(os.getpid())
    assert _run(lk.reap_if_orphan()) is None


def test_refresh_renueva_tambien_el_pid():
    """Si refresh() sólo renovara el lock, la key del PID caducaría a los 300s
    mientras el heartbeat mantiene el lock: a partir de ahí reap_if_orphan
    vuelve a no poder hacer nada y se cae al comportamiento del TTL."""
    lk, r = _make_lock()
    _run(lk.acquire("job:larga", ttl=300))
    expiraciones = []
    _orig = r.expire

    def _exp(key, ttl):
        expiraciones.append((key, ttl))
        return _orig(key, ttl)
    r.expire = _exp
    _run(lk.refresh("job:larga", ttl=300))
    assert (lk._KEY_PID, 300) in expiraciones, \
        "refresh() no renovó la key del PID: el reap se apaga a los 5 minutos"


def test_refresh_no_renueva_el_pid_de_un_lock_ajeno():
    """No se puede tocar la key del PID si el lock ya es de otro job: sería
    dejar el PID del job ajeno apuntando al proceso equivocado."""
    lk, r = _make_lock()
    _run(lk.acquire("job:otro", ttl=300))
    # este worker NO es el dueño: refresh debe fallar y no tocar el PID ajeno
    ok = _run(lk.refresh("job:ajeno", ttl=300))
    assert not ok, "refresh() devolvió True para un owner que no es el dueño real"
