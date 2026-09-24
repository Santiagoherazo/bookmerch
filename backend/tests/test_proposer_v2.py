"""Tests FASE 2 — proposer v2 (brain-v2 §3.2 + §3.1c).

Cubren el motor PURO de la espiga E3/E4:
  - parse_candidate con/sin angulo_detail (y coerción de prompt_en lista).
  - canonical_angulo: normalización de las 8 etiquetas (flecha, espacios, caso).
  - rotacion_angulos: ciclo canónico y subset del brief.
  - diversidad/best_of_k_score: ángulos ya usados penalizados ×0.85 (E4).
  - refine_slot: selección best-of-K (diversidad > score crudo), FALLBACK
    SIN_ANGULO (nunca falla), allowed_angulos del brief.
  - es_parrot contra el corpus.
  - estadisticas_angulos (%SIN_ANGULO para /api/v2/ideas/criterio).

Ejecutar (en el container backend):
    python -m pytest tests/test_proposer_v2.py -v
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from api.schemas.brief import ANGULOS_BRAIN_V2
from core.domain.entities import DesignIdea
from core.use_cases.proposer_v2 import (
    PENALIZACION_DIVERSIDAD,
    SIN_ANGULO,
    canonical_angulo,
    diversidad,
    es_parrot,
    estadisticas_angulos,
    parroting_score,
    parse_candidate,
    refine_slot,
    rotacion_angulos,
)


# ── Idea sintética que cumple las 8 reglas (igual que el fixture F1) ─────────

def _idea(**over) -> DesignIdea:
    base = dict(
        nombre="Vendaje de Hierro",
        tipo="lámina",
        descripcion="d",
        elemento_central="corsé de hierro victoriano invadido por brotes de azafrán",
        paleta=["#2F4F4F", "#6B4F3A", "#A9C47F", "#1A1A1A"],
        prompt_en=(
            "Premium vintage lithograph of a victorian iron corset invaded by wild "
            "saffron shoots curling up the spine, fine crosshatch engraving shading, "
            "antique paper texture, centered composition where the corset occupies "
            "seventy percent while the shoots cover the lower twenty five percent of "
            "the canvas, isolated on pure white background, DTG print ready, bold "
            "silhouette, no extra elements, no decorative frame" * 3
        ),
        negative_prompt="people, hands, text overlay, frame",
        composicion="El corsé ocupa 70% del canvas, centrado; los brotes cubren 25% inferior.",
        fuente_narrativa="f",
        angulo="ANACRONISMO",
        tension="medicina que florece",
    )
    base.update(over)
    return DesignIdea(**base)


# ── parse_candidate: con/sin angulo_detail ─────────────────────────────────

def test_parse_candidato_con_angulo_detail():
    raw = {
        "nombre": "Brotes de Acero",
        "tipo": "lámina botánica",
        "descripcion": "d",
        "elemento_central": "corsé de hierro floreciendo",
        "paleta": ["#111111", "#222222"],
        "prompt_en": "lithograph corset saffron isolated pure white background DTG print ready high contrast",
        "negative_prompt": ["text", "letters"],
        "fuente_narrativa": "capítulo 3",
        "composicion": "El corsé ocupa 70%.",
        "angulo": "ANACRONISMO",
        "tension": "una medicina que florece",
        "angulo_detail": "el vendaje herrumbrado tratado como lámina botánica victoriana",
    }
    idea = parse_candidate(raw)
    assert idea.nombre == "Brotes de Acero"
    assert idea.angulo == "ANACRONISMO"
    assert idea.tension == "una medicina que florece"
    assert idea.angulo_detail == "el vendaje herrumbrado tratado como lámina botánica victoriana"
    assert idea.negative_prompt == "text letters"  # lista → str


def test_parse_candidato_sin_angulo_detail_y_gliros():
    raw = {
        "nombre": "Llave",
        "tipo": "objeto",
        "elemento_central": "la llave del sótano",
        "paleta": ["#111111", "#222222"],
        "prompt_en": ["la llave", "en lámina", "white background dtg"],
    }
    idea = parse_candidate(raw)
    assert idea.angulo == ""
    assert idea.tension == ""
    assert idea.angulo_detail == ""  # ausente → "" (el re-muestreo lo exige después)
    assert idea.prompt_en == "la llave en lámina white background dtg"  # lista → str


def test_parse_candidato_fuera_de_angulos_canonicos_no_explota():
    idea = parse_candidate({"nombre": "X", "elemento_central": "y", "angulo": "otra_cosa", "prompt_en": "p"})
    assert idea.angulo == "otra_cosa"
    assert canonical_angulo(idea.angulo) == ""


# ── canonical_angulo: normalización de las 8 etiquetas ──────────────────────

def test_canonical_acepta_etiqueta_exacta():
    assert canonical_angulo("OBJETO_COTIDIANO→EMBLEMA") == "OBJETO_COTIDIANO→EMBLEMA"
    assert canonical_angulo("MICRO_EXTRAÑO") == "MICRO_EXTRAÑO"


def test_canonical_normaliza_espacios_guiones_y_minusculas():
    assert canonical_angulo("Objeto Cotidiano → Emblema") == "OBJETO_COTIDIANO→EMBLEMA"
    assert canonical_angulo("objeto-cotidiano→emblema") == "OBJETO_COTIDIANO→EMBLEMA"
    assert canonical_angulo("BIFURCACION_TEMPORAL") == "BIFURCACION_TEMPORAL"


def test_canonical_acepta_prefijo_sin_flecha():
    # "OBJETO_COTIDIANO" debe mapear a la etiqueta completa con flecha.
    assert canonical_angulo("OBJETO_COTIDIANO") == "OBJETO_COTIDIANO→EMBLEMA"


def test_canonical_invalido_devuelve_vacio():
    assert canonical_angulo("") == ""
    assert canonical_angulo("SIN_ANGULO") == ""
    assert canonical_angulo("ESTILO_COSMICO") == ""


def test_canonical_no_acepta_etiquetas_parciales_deprecadas():
    # Solo el prefijo de la UNICA etiqueta con flecha está permitido:
    assert canonical_angulo("ANACRON") == ""


def test_canonical_difuso_mapea_lenguaje_natural_de_qwen():
    # F2.1: qwen expresa el giro a mano libre — la normalización difusa
    # garantiza la etiqueta canónica sin exigir el código literal.
    assert canonical_angulo("objetos cargados de significado narrativo") == "OBJETO_COTIDIANO→EMBLEMA"
    assert canonical_angulo("RETARDO") == "BIFURCACION_TEMPORAL"
    assert canonical_angulo("TENSIÓN") == "MICRO_EXTRAÑO"
    assert canonical_angulo("perspectiva alterada") == "MICRO_EXTRAÑO"
    assert canonical_angulo("un reloj victoriano en el pecho") == "ANACRONISMO"
    assert canonical_angulo("micro imperfección en la costura") == "MICRO_EXTRAÑO"


def test_canonical_difuso_no_mapea_basura():
    assert canonical_angulo("no tiene ángulo claro") == ""
    assert canonical_angulo("composición técnica, diagrama, lámina") == ""


# ── rotacion_angulos ───────────────────────────────────────────────────────

def test_rotacion_cicla_las_8_etiquetas():
    r = rotacion_angulos(9)
    assert r[0] == ANGULOS_BRAIN_V2[0]
    assert r[8] == ANGULOS_BRAIN_V2[0]  # vuelve a ciclar
    assert len(set(r)) == len(ANGULOS_BRAIN_V2)


def test_rotacion_con_subset_del_brief():
    allowed = ["ANACRONISMO", "FIGURA_OCULTA"]
    r = rotacion_angulos(5, allowed)
    assert set(r) <= set(allowed)
    assert r[0] == "ANACRONISMO" and r[1] == "FIGURA_OCULTA"
    # rotación determinista: r[2] vuelve a ANACRONISMO
    assert r[2] == "ANACRONISMO"


def test_rotacion_sin_subset_usa_las_8():
    assert rotacion_angulos(3, None) == ANGULOS_BRAIN_V2[:3]
    # lista vacía == sin restricción (misma semántica que None)
    assert rotacion_angulos(3, []) == ANGULOS_BRAIN_V2[:3]


# ── diversidad / best_of_k_score (E4) ───────────────────────────────────────

def test_diversidad_penaliza_angulo_repetido():
    assert diversidad("ANACRONISMO", ["ANACRONISMO"]) == PENALIZACION_DIVERSIDAD
    assert diversidad("FIGURA_OCULTA", ["ANACRONISMO"]) == 1.0
    assert diversidad("", ["ANACRONISMO"]) == 1.0
    assert diversidad("ANACRONISMO", []) == 1.0


def test_best_of_k_penaliza_angulos_ya_usados():
    from core.use_cases.proposer_v2 import best_of_k_score
    a = _idea()                                  # perfecto (score 1.0) pero repite ángulo
    b = _idea(angulo="FIGURA_OCULTA")            # igual de perfecto, ángulo fresco
    sa = best_of_k_score(a, [], ["ANACRONISMO"])
    sb = best_of_k_score(b, [], ["ANACRONISMO"])
    assert sa == pytest.approx(1.0 * PENALIZACION_DIVERSIDAD)
    assert sb == pytest.approx(1.0)
    assert sb > sa  # el ángulo fresco gana aunque el score crudo era igual


# ── refine_slot: best-of-K con diversidad ───────────────────────────────────

def test_refine_elige_angulo_nuevo_aunque_score_crudo_menor():
    # repetido: perfecto (idea_score 1.0) pero ANACRONISMO ya usado → ×0.85
    repetido = _idea()
    # fresco: pierde UNA regla (DTG→screen print → cumplimiento 7/8) pero ángulo nuevo
    fresco = _idea(angulo="FIGURA_OCULTA",
                   prompt_en=_idea().prompt_en.replace("DTG print ready", "screen print"))
    from core.use_cases.idea_score import idea_score as _is
    assert _is(repetido) == 1.0
    assert 1.0 * PENALIZACION_DIVERSIDAD < _is(fresco) < 1.0  # 0.85 < 0.875 < 1.0
    elegido = refine_slot([repetido, fresco], [], batch_angulos=["ANACRONISMO"])
    assert elegido is not None
    assert elegido.angulo == "FIGURA_OCULTA"


def test_refine_fallback_sin_angulo_cuando_todo_es_parrot():
    corpus = [{
        "nombre": "Vendaje de Hierro",
        "elemento": "corsé de hierro victoriano invadido por brotes de azafrán",
        "prompt": _idea().prompt_en,
    }]
    a = _idea(angulo="ANACRONISMO")
    b = _idea(angulo="FIGURA_OCULTA")
    elegido = refine_slot([a, b], corpus, batch_angulos=[])
    assert elegido is not None
    assert elegido.angulo == SIN_ANGULO  # no se corta el job: fallback SIN_ANGULO
    assert parroting_score(a, corpus) == 1.0  # ambos son parrots del corpus


def test_refine_respeta_subset_del_brief():
    incl = _idea(angulo="ANACRONISMO")
    excl = _idea(angulo="SUBVERSION_CLICHE")
    elegido = refine_slot([incl, excl], [], batch_angulos=[], allowed_angulos=["ANACRONISMO"])
    assert elegido is not None
    assert elegido.angulo == "ANACRONISMO"


def test_refine_sin_candidatos_devuelve_none():
    assert refine_slot([], corpus=[], batch_angulos=[]) is None


def test_es_parrot_sobre_corpus_vacio_falso():
    assert not es_parrot(_idea(), corpus=[])


# ── estadisticas_angulos (%SIN_ANGULO) ──────────────────────────────────────

def test_estadisticas_mezcladas():
    ideas = [
        _idea(angulo="ANACRONISMO"),
        _idea(angulo=""),
        _idea(angulo="FIGURA_OCULTA"),
        _idea(angulo=SIN_ANGULO),
    ]
    est = estadisticas_angulos(ideas)
    assert est["total"] == 4
    assert est["sin_angulo"] == 2
    assert est["pct_sin_angulo"] == 50.0
    assert est["angulos_por_idea"] == {
        "0": "ANACRONISMO", "1": "SIN_ANGULO", "2": "FIGURA_OCULTA", "3": "SIN_ANGULO",
    }


def test_estadisticas_vacio():
    assert estadisticas_angulos([])["pct_sin_angulo"] == 0.0