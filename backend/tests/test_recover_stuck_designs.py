"""Un design al que se le pierde el job no puede quedar "en cola" para siempre.

Caso real de esta sesión: Redis se reinició durante el caos, la cola de jobs
vive en Redis (`gpu:queue`) y quedó vacía, pero las filas de Postgres de los
designs seguían en `queued`. El job no existe, así que ningún worker los va a
tomar nunca: la UI decía "Encargado el diseño — en cola…" indefinidamente y el
409 siguiente señalaba a un design que nadie iba a procesar.

El rescate (_recover_stuck_designs) ya existía, pero sólo corría en el arranque
del worker. Estos tests fijan las dos mitades: que el rescate marca el design
como fallido, y que el loop lo vuelva a intentar con la cola vacía sin esperar
un reinicio.
"""
import asyncio
import json
import time

import pytest

from core.domain.entities import DesignStatus
from worker import gpu_worker
from worker.gpu_worker import _recover_stuck_designs

NOW = time.time()


class StubRedis:
    def __init__(self, jobs: list[dict] | None = None):
        self.data = {f"bookmerch:job:{j['id']}": json.dumps(j) for j in (jobs or [])}

    def scan(self, cursor, match: str, count: int = 200):
        prefix = match.rstrip("*")
        return 0, sorted(k for k in self.data if k.startswith(prefix))

    def get(self, key):
        return self.data.get(key)


class FakeDesignRepo:
    def __init__(self, stuck: list[str], arts: dict[str, str] | None = None):
        self.stuck = stuck
        self.arts = arts or {}
        self.status_updates: list[tuple[str, str, int | None]] = []
        self.published: list[dict] = []

    def find_stuck(self, statuses, older_than, limit=50):
        return list(self.stuck)

    def find_by_id(self, design_id):
        class D:
            id = design_id
            image_url = self.arts.get(design_id, "")
            status = DesignStatus.BUILDING
        return D()

    def update_status(self, design_id, status, progress=None):
        value = status.value if hasattr(status, "value") else status
        self.status_updates.append((design_id, value, progress))


class FakeScene:
    def __init__(self, sink):
        self.sink = sink

    def publish(self, design_id, scene, status=None, done=None, notes=None):
        self.sink.append({"design_id": design_id, "status": status, "notes": notes})


def _make_c(repo) -> object:
    class C:
        pass
    c = C()
    c.design_repo = repo
    c.live_scene = FakeScene(repo.published)
    return c


class TestRecoverStuckDesigns:
    def test_design_sin_job_se_marca_error(self):
        repo = FakeDesignRepo(["d1"])
        n = asyncio.run(_recover_stuck_designs(_make_c(repo), StubRedis()))

        assert n == 1
        assert repo.status_updates == [("d1", "error", None)]
        # Y le dice por qué, no sólo cambia el color del cartel.
        assert "interrumpió" in repo.published[0]["notes"][0]["reason"]

    def test_design_con_job_vivo_no_se_toca(self):
        repo = FakeDesignRepo(["d1"])
        r = StubRedis([{"id": "j1", "design_id": "d1"}])
        n = asyncio.run(_recover_stuck_designs(_make_c(repo), r))

        assert n == 0
        assert repo.status_updates == []

    def test_build_con_arte_a_salvo_vuelve_a_listo_para_construir(self):
        # Forjar de nuevo cuesta minutos: si la imagen y las capas ya salieron,
        # el diseño vuelve a "listo" en vez de Marcellerse como error.
        repo = FakeDesignRepo(["d1"], arts={"d1": "/outputs/d1/front.png"})
        n = asyncio.run(_recover_stuck_designs(_make_c(repo), StubRedis()))

        assert n == 1
        assert repo.status_updates == [("d1", "awaiting_approval", 100)]
        assert "volver a construir" in repo.published[0]["notes"][0]["reason"]

    def test_redis_caido_no_revienta_el_rescate(self):
        class Roto:
            def scan(self, *a, **k):
                raise ConnectionError("redis:6379 no responde")

        repo = FakeDesignRepo(["d1"])
        assert asyncio.run(_recover_stuck_designs(_make_c(repo), Roto())) == 0


class TestElRescateNoEsSoloDelArranque:
    def test_el_loop_lo_repite_con_la_cola_vacia(self):
        """El síntoma era "hay que reiniciar el worker para que se dé cuenta".

        Si el rescate sólo está en el arranque, un design que pierde su job
        después (Redis reiniciado, cola vacía) espera indefinidamente. Se
        verifica que el loop principal lo vuelva a llamar en reposo.
        """
        src = _fuente_del_loop()
        idle = src.split("if job is None:", 1)[1]
        # antes del `continue` del idle
        rama = idle.split("continue", 1)[0]
        assert "_recover_stuck_designs" in rama, "el rescate no se corre con la cola vacía"
        assert "_recover_stuck_books" in rama
        # y sólo cuando no hay job: si hay algo en vuelo, no se toca nada
        assert "idle_count % 10" in rama


def _fuente_del_loop() -> str:
    with open(gpu_worker.__file__, encoding="utf-8") as fh:
        return fh.read()


@pytest.mark.parametrize("viejo", [600.0, 3600.0])
def test_la_edad_minima_no_se_relaja(viejo):
    # Un render recién encolado no se puede marcar de error por un rescate
    # que corrió en paralelo: por eso el filtro de edad vive en SQL.
    assert gpu_worker._STUCK_MIN_AGE_S >= 600.0
    assert gpu_worker._STUCK_DESIGN_STATUSES >= {"queued", "building"}