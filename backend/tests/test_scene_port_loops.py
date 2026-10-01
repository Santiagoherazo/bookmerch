"""Regresión: el puerto de escena en vivo se usa desde DOS event loops.

El worker (que publica y, antes de consultar al agente, vuelve a leer el grafo)
y el backend (que lo lee para la SSE) son procesos distintos, pero en cada
proceso el mismo puerto se creaba con un cliente de redis.asyncio atado al loop
de arranque. Esperarlo desde otro loop reventaba con "got Future attached to a
different loop" y el paso del agente se degradaba en silencio a "no crítico":
el copiloto no refinaba nada y nadie se enteraba.

Estos tests usan un loop distinto para cada llamada sobre la MISMA instancia,
que es exactamente el escenario que fallaba.
"""
from __future__ import annotations

import asyncio
import os

import pytest

redis = pytest.importorskip("redis")

from infrastructure.redis import RedisLiveScenePort  # noqa: E402


REDIS_URL = os.getenv("TEST_REDIS_URL", "redis://localhost:6379")


def _puerto() -> RedisLiveScenePort | None:
    try:
        p = RedisLiveScenePort(REDIS_URL)
        p._r.ping()
        return p
    except Exception:
        return None


PUERTO = _puerto()
requires_redis = pytest.mark.skipif(
    PUERTO is None, reason="sin Redis disponible (TEST_REDIS_URL)"
)


@requires_redis
def test_leer_desde_un_segundo_loop_no_revienta():
    """El fallo original: publish en un loop, read en otro."""
    p = PUERTO
    did = "test-cross-loop-read"

    # Loop A: publicar (como el worker).
    p.publish(did, {"layers": [{"id": "hero"}]}, status="live")

    # Loop B: leer (como el agente). Antes esto lanzaba RuntimeError.
    leido = asyncio.run(p.read_async(did))
    assert leido is not None, "el segundo loop no pudo leer el canal vivo"
    assert [l["id"] for l in leido["scene"]["layers"]] == ["hero"]
    assert leido["status"] == "live"


@requires_redis
def test_lock_cruza_loops():
    """El lock tiene que cruzar procesos, y por lo tanto loops."""
    p = PUERTO
    did = "test-cross-loop-lock"

    took = asyncio.run(p.acquire_mutation_async(did, "worker"))
    assert took is True, "el primer loop no pudo tomar el lock"

    # Mientras lo tiene el worker, el backend tiene que rebotar (no robárselo).
    segundo = asyncio.run(p.acquire_mutation_async(did, "backend"))
    assert segundo is False, "el lock cedió: dos mutaciones simultáneas"

    asyncio.run(p.release_mutation_async(did, "worker"))

    # Liberado desde otro loop, el tercero tiene que poder tomarlo.
    assert asyncio.run(p.acquire_mutation_async(did, "otro")) is True
    asyncio.run(p.release_mutation_async(did, "otro"))


@requires_redis
def test_clear_async_desde_otro_loop():
    p = PUERTO
    did = "test-cross-loop-clear"
    p.publish(did, {"layers": []})
    asyncio.run(p.clear_async(did))
    assert asyncio.run(p.read_async(did)) is None

# ── El caso de uso, con el repo declarando qué vía espera ──────────────────
# Sin Redis ni Postgres: dobles falsos que anotan qué método se llamó. Lo que
# se fija es que el caso de uso RESPETA la declaración del repo, porque si se
# equivoca de vía el paso del agente del worker revienta con "attached to a
# different loop" y se degrada en silencio a "no crítico".

class _FakeRepo:
    def __init__(self, requires_sync: bool):
        self.requires_sync_calls = requires_sync
        self.llamadas: list[str] = []
        self.escena = {"canvas": 1024, "layers": [
            {"id": "hero", "kind": "image", "z": 0, "visible": True,
             "transform": {"x": 0.5, "y": 0.5, "scale": 1.0, "rotation": 0},
             "asset": "a.png"},
            {"id": "wordmark", "kind": "text", "z": 1, "visible": True,
             "text": "Flora", "font_size": 1.0,
             "transform": {"x": 0.5, "y": 0.8, "scale": 1.0, "rotation": 0}},
        ]}

    def _design(self):
        from types import SimpleNamespace
        return SimpleNamespace(id="d1", compositor_meta={"scene": self.escena})

    def find_by_id(self, design_id):
        self.llamadas.append("find_by_id");  return self._design()

    async def find_by_id_async(self, design_id):
        self.llamadas.append("find_by_id_async");  return self._design()

    def update_scene(self, design_id, scene):
        self.llamadas.append("update_scene");  self.escena = scene

    async def update_scene_async(self, design_id, scene):
        self.llamadas.append("update_scene_async");  self.escena = scene


class _FakeLive:
    def __init__(self):
        self.publicado = None
    async def read_async(self, design_id):
        return None                      # sin canal: se usa lo persistido
    def publish(self, design_id, scene, status="", done=False, notes=None):
        self.publicado = {"scene": scene, "status": status, "notes": notes}
    async def acquire_mutation_async(self, design_id, owner):
        return True
    async def release_mutation_async(self, design_id, owner):
        return None


DELTA_MOVER = {"op": "update_layer",
               "payload": {"id": "hero", "set": {"transform": {"x": 0.4}}},
               "reason": "lo corro un poco"}


def test_worker_usa_la_via_sync_que_declara_el_repo():
    """Worker: el engine está en otro loop → wrappers sync, nunca los *_async."""
    from core.use_cases.scene_mutation import MutateSceneUseCase
    repo, live = _FakeRepo(requires_sync=True), _FakeLive()
    uc = MutateSceneUseCase(repo, live)
    res = asyncio.run(uc.execute_async("d1", [DELTA_MOVER], source="agente"))
    # Ni una llamada async: es exactamente el crash que se cazó.
    assert "find_by_id_async" not in repo.llamadas, repo.llamadas
    assert "update_scene_async" not in repo.llamadas, repo.llamadas
    assert repo.llamadas.count("find_by_id") == 2, repo.llamadas   # relee bajo el lock
    assert repo.llamadas.count("update_scene") == 1, repo.llamadas
    hero = [l for l in res["scene"]["layers"] if l["id"] == "hero"][0]
    assert hero["transform"]["x"] == 0.4  # serializado como dict
    assert live.publicado["notes"][0]["source"] == "agente"


def test_backend_usa_la_via_async():
    """FastAPI: el engine vive en el loop de uvicorn → await, no hilos."""
    from core.use_cases.scene_mutation import MutateSceneUseCase
    repo, live = _FakeRepo(requires_sync=False), _FakeLive()
    uc = MutateSceneUseCase(repo, live)
    res = asyncio.run(uc.execute_async("d1", [DELTA_MOVER], source="manual"))
    assert "find_by_id" not in repo.llamadas, repo.llamadas
    assert "update_scene" not in repo.llamadas, repo.llamadas
    assert repo.llamadas.count("find_by_id_async") == 2, repo.llamadas
    assert repo.llamadas.count("update_scene_async") == 1, repo.llamadas
    hero = [l for l in res["scene"]["layers"] if l["id"] == "hero"][0]
    assert hero["transform"]["x"] == 0.4  # serializado como dict


def test_repo_sin_declarar_usa_async():
    """Un repo viejo, sin la propiedad, sigue funcionando por la vía async."""
    from core.use_cases.scene_mutation import MutateSceneUseCase
    repo, live = _FakeRepo(requires_sync=True), _FakeLive()
    del repo.requires_sync_calls          # simula el repo previo a este fix
    uc = MutateSceneUseCase(repo, live)
    asyncio.run(uc.execute_async("d1", [DELTA_MOVER]))
    assert repo.llamadas.count("find_by_id_async") == 2, repo.llamadas
    assert repo.llamadas.count("update_scene_async") == 1, repo.llamadas
    assert "find_by_id" not in repo.llamadas, repo.llamadas


def test_apply_dice_si_cambio_de_verdad():
    """`apply` no miente: un id que no existe es False, no un Applied más."""
    from core.domain.scene import Delta, SceneGraph
    g = SceneGraph.from_dict(_FakeRepo(requires_sync=False).escena)

    ok = g.apply(Delta.from_dict(
        {"op": "update_layer", "payload": {"id": "hero", "set": {"transform": {"x": 0.4}}}}))
    assert ok is True
    assert g.by_id("hero").transform.x == 0.4

    fantasma = Delta.from_dict(
        {"op": "update_layer", "payload": {"id": "no_existe", "set": {"transform": {"x": 0.1}}}})
    assert g.apply(fantasma) is False, "una capa inexistente no puede decir que se aplicó"

    vacio = Delta.from_dict({"op": "update_layer", "payload": {"id": "hero", "set": {}}})
    assert g.apply(vacio) is False, "un set vacío no cambia nada"

    remover = Delta.from_dict({"op": "remove_layer", "payload": {"id": "no_existe"}})
    assert g.apply(remover) is False
    assert g.apply(Delta.from_dict({"op": "remove_layer", "payload": {"id": "hero"}})) is True
    assert g.by_id("hero") is None


def test_lo_ignorado_no_se_publica_ni_aparece_en_applied():
    """La bitácora sólo habla de cambios que existen."""
    from core.use_cases.scene_mutation import MutateSceneUseCase
    repo, live = _FakeRepo(requires_sync=True), _FakeLive()
    uc = MutateSceneUseCase(repo, live)
    res = asyncio.run(uc.execute_async("d1", [
        DELTA_MOVER,
        {"op": "update_layer", "payload": {"id": "fantasma", "set": {"transform": {"x": 0.9}}},
         "reason": "mover la que no existe"},
    ], source="agente"))

    assert len(res["applied"]) == 1
    assert res["applied"][0]["payload"]["id"] == "hero"
    assert [i["payload"]["id"] for i in res["ignored"]] == ["fantasma"]
    # La nota que ve la persona menciona sólo la capa que se movió de verdad.
    assert [n["layer"] for n in live.publicado["notes"]] == ["hero"]
    assert live.publicado["notes"][0]["reason"] == "lo corro un poco"
