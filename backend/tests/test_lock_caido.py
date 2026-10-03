"""El lock de generación no es un dato: es una pregunta a Redis.

Bug real encontrado por caos: `_set_active_generation` hacía
`except Exception: return False`, y el llamador leía False como "otro caller
ganó el lock". Con Redis caído, generate contestaba 409 GENERATION_IN_PROGRESS
para siempre, apuntando a una generación que no existía: la app quedaba
clavada y el mensaje señalaba al lugar equivocado. No bloquea, pero tampoco
puede decir que no bloquea.
"""
import asyncio

import pytest
from fastapi import HTTPException


class _RedisMuerto:
    async def set(self, *a, **k):
        raise ConnectionError("redis:6379 no responde")


def test_lock_caido_es_503_y_no_409(monkeypatch):
    import api.routers.designs as designs

    monkeypatch.setattr(designs, "_redis_client", _RedisMuerto())

    # Sin pytest-asyncio en el proyecto: se corre con asyncio.run.
    with pytest.raises(HTTPException) as exc:
        asyncio.run(designs._set_active_generation("x" * 8))
    assert exc.value.status_code == 503
    assert exc.value.detail["code"] == "LOCK_UNAVAILABLE"


def test_el_mensaje_no_señala_a_una_generacion_fantasma(monkeypatch):
    """El 503 tiene que decir que el bloqueo no responde, no que hay otra
    generación en curso: el 409 deja al usuario esperando un trabajo que no
    existe, y el mensaje lo manda a esperar en el lugar equivocado."""
    import api.routers.designs as designs

    monkeypatch.setattr(designs, "_redis_client", _RedisMuerto())

    with pytest.raises(HTTPException) as exc:
        asyncio.run(designs._set_active_generation("x" * 8))
    detalle = exc.value.detail
    assert detalle["code"] != "GENERATION_IN_PROGRESS"
    assert "generation_id" not in detalle and "design_id" not in detalle, (
        "no puede atribuir el bloqueo a un diseño que no se consultó")
    assert "bloqueo" in detalle["message"]


def test_lock_ocupado_sigue_siendo_409(monkeypatch):
    """El caso normal no se puede romper: si otro caller tiene el lock, es un
    409 y nada más."""
    import api.routers.designs as designs

    class _RedisOcupado:
        async def set(self, *a, **k):
            return False       # SET NX devolvió nil: el lock existe

    monkeypatch.setattr(designs, "_redis_client", _RedisOcupado())
    assert asyncio.run(designs._set_active_generation("x" * 8)) is False
