"""Redis caído no es "no hay nada corriendo": es "no puedo saberlo".

Bug encontrado por caos: con Redis reiniciado, `RedisPipelineLock.acquire()`
dejaba subir la ConnectionError hasta FastAPI y generate/analyze/build
devolvían 500 con traceback. Peor: el 500 no dice que la dependencia está caída,
así que el frontend lo trata como un error de la app. Y en el camino inverso,
un `release()` que fallaba tapaba la excepción original que estaba limpiando.
"""
import asyncio

import pytest
import redis as redis_lib

from core.use_cases.book_use_cases import PipelineLockUnavailableError
from infrastructure.redis import RedisPipelineLock


class _RedisMuerto:
    """Todo comando que no sea 'no existe nada' revienta, como un Redis caído."""

    def __getattr__(self, name):
        async def _boom(*a, **k):
            raise redis_lib.exceptions.ConnectionError("Connection closed by server.")
        return _boom


def _lock() -> RedisPipelineLock:
    lock = RedisPipelineLock.__new__(RedisPipelineLock)
    lock._r = _RedisMuerto()
    return lock


@pytest.mark.asyncio
async def test_acquire_con_redis_caido_no_dice_409_ni_500():
    with pytest.raises(PipelineLockUnavailableError):
        await _lock().acquire("job-1")


@pytest.mark.asyncio
async def test_preguntar_el_lock_caido_no_inventa_un_puesto_vacio():
    # is_busy() volviendo False con Redis caído haría que la app arranque una
    # generationala vez que no hay lock, que es justo lo que el lock previene.
    with pytest.raises(PipelineLockUnavailableError):
        await _lock().is_busy()

    with pytest.raises(PipelineLockUnavailableError):
        await _lock().owner()


@pytest.mark.asyncio
async def test_release_fallido_no_tapa_la_excepcion_original():
    # El cleanup se llama dentro de un except y después re-lanza. Si release()
    # explota, la excepción real (que es la que explica el fallo) se pierde.
    limpio = await _lock().release("job-1")
    assert limpio is False


@pytest.mark.asyncio
async def test_refresh_fallido_no_revienta_el_heartbeat():
    assert await _lock().refresh("job-1", ttl=60) is False


def test_el_503_se_registra_en_la_app():
    # El error sólo sirve si el cliente recibe 503 con un código que pueda
    # reintentar; sin handler FastAPI lo convierte en 500.
    from main import app

    handlers = app.exception_handlers
    assert PipelineLockUnavailableError in handlers