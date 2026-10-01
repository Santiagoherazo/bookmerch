"""Regresiones de las tres fallas que encontró la batería de tolerancia al fallo.

Cada test de acá corresponde a un crash real observado en vivo, no a un caso
teórico. El patrón común: un `compositor_meta` corrupto en la base (una
migración a medias, un restore viejo, un despliegue interrumpido)convertía una
lectura en un 500 que dejaba el diseño entero inaccesible — sin poder ni
arrastrar para arreglarlo, porque tampoco se podía abrir.

Por eso la regla en todos: dato feo o hostil se descarta o se acota, y se
responde con un código de error del cliente. Nunca 5xx por contenido.
"""
from __future__ import annotations

import asyncio
import json

import pytest

from api.routers.designs import MUTATE_MAX_DELTAS, MutateSceneRequest, _scene_for_api


DID = "11111111-1111-1111-1111-111111111111"


def meta(scene) -> dict:
    return {"scene": scene}


def capa(id_: str, **kw) -> dict:
    base = {
        "id": id_, "kind": "image", "z": 0, "visible": True,
        "transform": {"x": 0.5, "y": 0.5, "scale": 1.0,
                      "opacity": 1.0, "rotation": 0.0},
    }
    base.update(kw)
    return base


ESCENA_OK = {"canvas": 1024, "layers": [capa("hero"), capa("seal")]}


# ── _scene_for_api: el 500 por una capa que no es un dict ────────────────

def test_scene_valida_se_devuelve_tal_cual():
    out = _scene_for_api(meta(ESCENA_OK), DID)
    assert out is not None
    assert [l["id"] for l in out["layers"]] == ["hero", "seal"]
    assert out["canvas"] == 1024


def test_layers_como_dict_no_revienta():
    """Éste era EL 500: `layers` como objeto en vez de lista hacía
    `layer.get(...)` sobre una str y AttributeError dentro del GET."""
    out = _scene_for_api(meta({"canvas": 1024, "layers": {"hero": {"transform": {"x": 0.5}}}}), DID)
    assert out is None


def test_layers_como_string_no_revienta():
    assert _scene_for_api(meta({"canvas": 1024, "layers": "hero,seal"}), DID) is None


@pytest.mark.parametrize("basura", [
    "hero",            # una str suelta en la lista
    42,                # un número
    None,              # un null
    ["hero"],          # una lista anidada
    {"id": "hero"},    # un dict sin transform (no debe romper)
])
def test_capas_basura_se_descartan_o_se_conservan(basura):
    """Lo que no es una capa se descarta; el grafo sigue siendo válido y
    servible. Antes esto era un 500 que Cunningham mataba el diseño entero."""
    out = _scene_for_api(meta({"canvas": 1024, "layers": [basura, capa("hero")]}), DID)
    assert out is not None, "un elemento basura no puede dejar al diseño ilegible"
    assert isinstance(out["layers"], list)
    assert "hero" in [l.get("id") for l in out["layers"]]


def test_scene_es_lista_devuelve_none():
    assert _scene_for_api(meta([1, 2, 3]), DID) is None


def test_scene_es_string_devuelve_none():
    assert _scene_for_api(meta("no soy un grafo"), DID) is None


def test_scene_ausente_devuelve_none():
    assert _scene_for_api({"otro": 1}, DID) is None
    assert _scene_for_api(None, DID) is None


def test_scene_anidado_a_500_niveles_no_tumba_la_peticion():
    """500 niveles de anidamiento reventaban con RecursionError → 503. El
    contenido es hostil; la respuesta tiene que ser de cliente."""
    Anidado = {"a": {"a": {"a": 1}}}
    for _ in range(400):
        Anidado = {"a": Anidado}
    escena = {"canvas": 1024,
              "layers": [capa("hero", basura=Anidado)]}
    out = _scene_for_api(meta(escena), DID)
    # o devuelve el grafo, o devuelve None: lo que no puede hacer es reventar.
    assert out is None or isinstance(out.get("layers"), list)


def test_asset_url_se_resuelve_solo_si_es_string():
    out = _scene_for_api(meta({"canvas": 1024,
                               "layers": [capa("hero", asset_url="arte.png"),
                                          capa("sello", asset_url=None),
                                          capa("mal", asset_url={"raro": 1}),
                                          capa("abs", asset_url="/ya/es/url.png")]}), DID)
    urls = {l["id"]: l.get("asset_url") for l in out["layers"]}
    assert urls["hero"] == f"/api/designs/file/{DID}/arte.png"
    assert urls["sello"] is None
    assert urls["mal"] == {"raro": 1}, "un asset_url que no es str no se debe tocar"
    assert urls["abs"] == "/ya/es/url.png"


def test_no_muta_el_dict_persistido():
    original = json.loads(json.dumps(ESCENA_OK))
    _scene_for_api(meta(original), DID)
    assert original == ESCENA_OK, "_scene_for_api no puede mutar lo que está en la base"


# ── Tope de deltas ───────────────────────────────────────────────────────

def test_mas_de_200_deltas_es_422():
    """10.000 deltas en un POST se aplicaban todos sin quejarse. Cada delta es
    un parse del grafo entero, así que no es un cliente honesto."""
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        MutateSceneRequest(deltas=[{"op": "update_layer"}] * (MUTATE_MAX_DELTAS + 1))


def test_el_tope_permite_lo_que_el_agente_de_verdad_manda():
    """El agente está limitado a 3 deltas y un arrastre son 1-2: 200 es holgado
    y no toca el camino feliz."""
    r = MutateSceneRequest(deltas=[{"op": "update_layer"}] * 3)
    assert len(r.deltas) == 3


def test_deltas_ausentes_sigue_siendo_error_de_validacion():
    from pydantic import ValidationError
    with pytest.raises(ValidationError):
        MutateSceneRequest()


# ── El handler de RecursionError ─────────────────────────────────────────

def _handler_para(exc_cls):
    from main import app
    return app.exception_handlers.get(exc_cls)


def test_recursionerror_tiene_handler_propio():
    """RecursionError es subclase de RuntimeError, así que sin handler propio
    caía en el de RuntimeError y devolvía 503: el frontend lo leía como "el
    servicio está caído" y reintentaba solo, en bucle."""
    assert _handler_para(RecursionError) is not None


def test_recursionerror_devuelve_422_no_503():
    import asyncio
    handler = _handler_para(RecursionError)
    resp = asyncio.new_event_loop().run_until_complete(
        handler(None, RecursionError("boom")))
    assert resp.status_code == 422
    assert "payload" in json.loads(resp.body)["detail"]


def test_runtimeerror_sigue_siendo_503():
    """El handler de 503 no se toca: es el que avisa de que la dependencia de
    abajo no está, y el frontend lo maneja como reintentable."""
    import asyncio
    handler = _handler_para(RuntimeError)
    resp = asyncio.new_event_loop().run_until_complete(
        handler(None, RuntimeError("postgres caido")))
    assert resp.status_code == 503


# ── Grafo corrupto: se puede abrir, no se puede pisar ────────────────────────

# El backend no usa pytest-asyncio: los tests corren el async a mano, como el
# resto de la suite. NO con asyncio.run(), porque cierra el loop del hilo
# principal al terminar y los tests que corren después llaman a
# asyncio.get_event_loop() esperando uno:_revienta_ con "There is no current
# event loop in thread 'MainThread'" (5 tests de f4_teacher caían por esto).
def _correr(coro):
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        return loop.run_until_complete(coro)
    finally:
        loop.close()
        asyncio.set_event_loop(asyncio.new_event_loop())  # deja uno vivo y vacío

@pytest.mark.parametrize("basura,layers_esperadas", [
    ([1, 2, 3], 0),                                   # scene es una lista
    ({"layers": {"hero": {"transform": {"x": 0.5}}}}, 0),   # layers es un dict
    ({"layers": ["hero", 42, None]}, 0),              # capas que no son dicts
    ({"canvas": "lado", "layers": [{"id": "hero"}]}, 1),  # canvas no numérico
])
def test_from_dict_tolera_escena_corrupta(basura, layers_esperadas):
    """`SceneGraph.from_dict` venía directo de la base. Con `scene` como lista
    reventaba con AttributeError y /mutate devolvía 500 — o sea, con la escena
    rota no se podía ni arrastrar para arreglarlo. Ahora normaliza."""
    from core.domain.scene import SceneGraph
    g = SceneGraph.from_dict(basura)
    assert g.canvas == 1024
    assert len(g.layers) == layers_esperadas


def test_from_dict_descarta_una_capa_basura_y_conserva_buenas():
    from core.domain.scene import SceneGraph
    g = SceneGraph.from_dict({
        "canvas": 2048,
        "layers": [{"id": "hero"}, "basura", None, 7, {"id": "seal"}],
    })
    assert g.canvas == 2048
    assert [l.id for l in g.layers] == ["hero", "seal"]


def test_from_dict_none_es_grafo_vacio():
    from core.domain.scene import SceneGraph
    g = SceneGraph.from_dict(None)
    assert (g.canvas, g.layers) == (1024, [])


def _uc_con_escena(compositor_meta):
    """Use case mínimo sobre un diseño con la escena que se le pase.

    El repo expone las dos vías porque `_repo_call` exige que exista el
    wrapper sync aunque el repo declare `requires_sync_calls = False`; el
    update_scene falla el test si llega a llamarse.
    """
    from core.use_cases.scene_mutation import MutateSceneUseCase
    from core.domain.entities import (
        Design, DesignStatus, DesignStyle, GarmentType,
    )

    design = Design(
        id="d1", book_id="b1", idea_index=0, status=DesignStatus.AWAITING_APPROVAL,
        garment=GarmentType.TSHIRT, style=DesignStyle.LINEART,
        compositor_meta=compositor_meta,
    )

    class _Repo:
        requires_sync_calls = False
        def __init__(self):
            self.escrituras = []
        async def find_by_id_async(self, did):
            return design if did == "d1" else None
        def find_by_id(self, did):  # pragma: no cover - no debe usarse por esta vía
            return design if did == "d1" else None
        async def update_scene_async(self, did, scene):
            self.escrituras.append((did, scene))
        def update_scene(self, did, scene):  # pragma: no cover
            self.escrituras.append((did, scene))

    class _SinCanalEnVivo:
        async def read_async(self, did):
            return None
        async def acquire_mutation_async(self, did, owner):
            return True
        async def release_mutation_async(self, did, owner):
            return None

    uc = MutateSceneUseCase(_Repo(), _SinCanalEnVivo())
    uc.escrituras = uc._designs.escrituras
    return uc


def _un_delta_valido():
    return [{"op": "update_layer", "payload": {"id": "hero", "set": {"z": 1}}}]


def test_mutate_con_escena_corrupta_no_pisa_nada():
    """El riesgo real del from_dict tolerante: que el grafo vacío se persista
    y todos los deltas terminen en `ignored` con un 200 de cara. Tiene que
    levantar SceneCorruptError y dejar la base como estaba."""
    from core.use_cases.scene_mutation import SceneCorruptError
    uc = _uc_con_escena({"scene": {"canvas": 1024, "layers": [1, 2, "basura"]}})

    async def _va():
        await uc.execute_async("d1", _un_delta_valido())

    with pytest.raises(SceneCorruptError) as e:
        _correr(_va())
    assert "corrupta" in str(e.value)
    assert uc.escrituras == [], "una escena rota no se pisa con un grafo vacío"


def test_mutate_con_scene_que_no_es_dict_no_pisa_nada():
    from core.use_cases.scene_mutation import SceneCorruptError
    uc = _uc_con_escena({"scene": [1, 2, 3]})

    async def _va():
        await uc.execute_async("d1", _un_delta_valido())

    with pytest.raises(SceneCorruptError):
        _correr(_va())
    assert uc.escrituras == [], "una escena rota no se pisa con un grafo vacío"


def test_mutate_de_una_escena_buena_sigue_andando():
    """El guard de corrupción no puede comerse el caso normal."""
    from core.use_cases.scene_mutation import SceneCorruptError
    uc = _uc_con_escena({"scene": {
        "canvas": 1024,
        "layers": [{"id": "hero", "kind": "image", "transform": {"x": 0.4, "y": 0.5}},
                   {"id": "seal", "kind": "image", "transform": {"x": 0.24, "y": 0.24}}],
    }})

    async def _va():
        return await uc.execute_async("d1", [
            {"op": "update_layer", "payload": {"id": "seal", "set": {"transform": {"x": 0.3}}}}])

    try:
        r = _correr(_va())
    except SceneCorruptError as e:  # pragma: no cover
        pytest.fail(f"una escena válida no puede considerarse corrupta: {e}")
    assert r["scene"]["layers"][1]["transform"]["x"] == pytest.approx(0.3)
    assert len(r["applied"]) == 1 and not r["ignored"]
    assert len(uc.escrituras) == 1
