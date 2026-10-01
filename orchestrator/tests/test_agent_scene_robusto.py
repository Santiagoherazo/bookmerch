"""Regresión: el agente no se cae cuando el grafo que mira está corrupto.

`refine_composition` arma el prompt a partir de `compositor_meta->scene`, o sea
de un jsonb que puede haber quedado mal por una migración a medias, un restore
viejo o un despliegue interrumpido. Antes de este fix:

    f"| pos={t.get('x', 0.5):.2f}"   → ValueError si x venía como "mucho"
                                      → TypeError  si x venía como None
    nat[1]                            → IndexError si natural_size traía 1 elemento
    l.get(...) sobre "hero"           → AttributeError si layers era una lista de str

Cada uno de esos devolvía un error crudo por RPC y el paso del agente se
degradaba a "no refinement", sin que nadie supiera por qué. Ahora se descarta
lo inservible y el agente sigue trabajando sobre lo válido.
"""
from __future__ import annotations

import pytest

from infrastructure.ollama import _num, _sanitize_deltas, _scene_view_lines


# ── _num: coacción para formatear ───────────────────────────────────────

@pytest.mark.parametrize("v,esperado", [
    (0.5, 0.5), (0, 0.0), (-1, -1.0),
    ("0.75", 0.75), ("  0.25 ", 0.25), ("-1", -1.0),
])
def test_num_deja_pasar_lo_que_ya_es_numero(v, esperado):
    assert _num(v, 0.5) == pytest.approx(esperado)


@pytest.mark.parametrize("v", [
    "mucho", "", None, {}, [], {"x": 1}, (1, 2),
    float("nan"), float("inf"), float("-inf"), True, False,
])
def test_num_degrada_al_default_ante_basura(v):
    """Nada de esto puede reventar el f"{v:.2f}". Un NaN o un inf tampoco:
    imprimirían 'nan'/'inf' en el prompt, que el LLM interpretaría como
    coordenada real y podría aplicar."""
    r = _num(v, 0.5)
    assert r == 0.5


def test_num_no_pasa_nan_al_prompt():
    assert _num(float("nan"), 0.5) == 0.5
    assert _num(float("inf"), 1.0) == 1.0


def test_num_acepta_string_numerico_con_signo():
    assert _num("-2.5", 0.0) == pytest.approx(-2.5)
    assert _num("+3", 0.0) == pytest.approx(3.0)


# ── refine_composition: la vista del grafo ───────────────────────────────

def _vistas_de(scene) -> list[str]:
    """La vista del grafo tal como la arma el agente, sin pegarle al LLM."""
    return _scene_view_lines(scene)


def test_grafo_valido_se_describe_como_antes():
    capas = _vistas_de({"canvas": 1024, "layers": [
        {"id": "hero", "kind": "image", "name": "arte central",
         "transform": {"x": 0.5, "y": 0.4, "scale": 1.0, "rotation": 10.0},
         "natural_size": [1024, 1024]},
    ]})
    assert len(capas) == 1
    assert "id=hero" in capas[0]
    assert "0.50,0.40" in capas[0]
    assert "1024x1024" in capas[0]


@pytest.mark.parametrize("scene", [
    [1, 2, 3],
    "no soy un grafo",
    None,
    42,
    {"canvas": 1024, "layers": ["hero", "seal"]},
    {"canvas": 1024, "layers": {"hero": {"transform": {"x": 0.5}}}},
    {"canvas": 1024, "layers": [None, 42, "hero"]},
    {"canvas": 1024, "layers": [{"kind": "image", "transform": {"x": 0.5, "y": 0.5}}]},
])
def test_scene_corrupta_no_revierte(scene):
    """El caso real: el RPC respondía `ok: False` con un error de Python crudo."""
    _vistas_de(scene)          # no debe levantar


def test_transform_con_valores_basura_usa_el_default():
    capas = _vistas_de({"canvas": 1024, "layers": [
        {"id": "hero", "kind": "image", "transform": {"x": "mucho", "y": None}},
    ]})
    assert len(capas) == 1
    assert "0.50,0.50" in capas[0], "un transform basura se muestra, pero acotado"


def test_transform_ausente_no_rompe():
    capas = _vistas_de({"canvas": 1024, "layers": [{"id": "hero", "kind": "image"}]})
    assert "pos=0.50,0.50" in capas[0]


def test_natural_size_con_un_solo_elemento_no_rompe():
    capas = _vistas_de({"canvas": 1024, "layers": [
        {"id": "hero", "kind": "image", "transform": {"x": 0.5, "y": 0.5},
         "natural_size": [1024]},
    ]})
    assert len(capas) == 1
    assert "tamaño_px" not in capas[0], "un tamaño incompleto no se imprime como si fuera válido"


def test_nombre_con_comillas_y_saltos_no_rompe_el_prompt():
    capas = _vistas_de({"canvas": 1024, "layers": [
        {"id": "hero", "kind": "image", "name": "a'\"\\\n b",
         "transform": {"x": 0.5, "y": 0.5}},
    ]})
    assert len(capas) == 1


def test_capa_invisible_se_sigue_omitiendo():
    capas = _vistas_de({"canvas": 1024, "layers": [
        {"id": "hero", "kind": "image", "visible": False, "transform": {"x": 0.5, "y": 0.5}},
        {"id": "seal", "kind": "text", "transform": {"x": 0.2, "y": 0.2}},
    ]})
    assert len(capas) == 1 and "id=seal" in capas[0]


def test_5000_capas_se_describen_sin_reventar():
    capas = _vistas_de({"canvas": 1024, "layers": [
        {"id": f"L{i}", "kind": "image", "transform": {"x": 0.5, "y": 0.5}}
        for i in range(5000)
    ]})
    assert len(capas) == 5000


# ── _sanitize_deltas: la frontera que el agente no puede cruzar ──────────

IDS = {"hero", "seal"}


def test_deltas_del_llm_se_acotan():
    """El prompt pide 0.12..0.88; la frontera real, más ancha, es 0.05..0.95.
    Lo que importa es que ningún valor del LLM llegue crudo a la persistencia."""
    out = _sanitize_deltas(
        [{"op": "update_layer", "payload": {"id": "hero", "set": {"transform": {"x": 9.9, "y": -3}}},
          "reason": "se va"}], IDS)
    assert len(out) == 1
    t = out[0]["payload"]["set"]["transform"]
    assert 0.05 <= t["x"] <= 0.95 and 0.05 <= t["y"] <= 0.95
    assert t["x"] == 0.95 and t["y"] == 0.05


def test_ids_inventados_se_descartan():
    out = _sanitize_deltas(
        [{"op": "update_layer", "payload": {"id": "capa_que_no_existe", "set": {}}, "reason": "x"}], IDS)
    assert out == []


def test_maximo_tres_deltas():
    deltas = [{"op": "update_layer", "payload": {"id": "hero", "set": {"transform": {"x": 0.3}}},
               "reason": f"r{i}"} for i in range(10)]
    assert len(_sanitize_deltas(deltas, IDS)) <= 3
