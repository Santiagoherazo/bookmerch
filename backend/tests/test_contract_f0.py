"""Tests de contrato FASE 0 — brain/diseño I/O formal.

Cubren el contrato de ENTRADA (BriefSpec en AnalyzeRequest) y de SALIDA
(DesignIdea.angulo/tension) sin levantar servicios externos.

Regresión crítica del plan (plan-trabajo-brain-diseno.md §3.1):
    "POST analyze con brief vacío ⭐ comportamiento idéntico (regresión)"

Ejecutar (en el container backend):
    python -m pytest tests/test_contract_f0.py -v
"""

from __future__ import annotations
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from pydantic import ValidationError

from api.schemas.brief import (
    ANGULOS_BRAIN_V2, BriefSpec, resolve_analyze_brief,
    N_IDEAS_MIN, N_IDEAS_MAX, PALETA_MAX, TECNICAS_MAX, VETOS_MAX, POSITIONS_MAX,
)
from core.domain.entities import DesignIdea, GpuJob, JobType
from infrastructure.redis import _idea_to_dict, _dict_to_idea, _job_to_dict, _dict_to_job
from infrastructure.postgres import _idea_to_dict as _pg_idea_to_dict
from infrastructure.postgres import _dict_to_idea as _pg_dict_to_idea
from infrastructure.ollama import _dedupe_ideas


# ── BriefSpec: contrato de ENTRADA ─────────────────────────────────────────

def test_brief_minimal_ok():
    b = BriefSpec()
    assert b.n_ideas is None and b.mood is None and b.angulos is None


def test_brief_complete_valido():
    b = BriefSpec(
        n_ideas=6,
        mood="luminoso y cálido",
        paleta=["#1A1A1A", "#F2E6C9"],
        tecnicas=["lineart", "risograph"],
        angulos=["FIGURA_OCULTA", "SUBVERSION_CLICHE"],
        vetos=["mirada", "luna llena"],
        positions=["pecho"],
    )
    assert b.n_ideas == 6
    assert len(b.angulos) == 2


@pytest.mark.parametrize("n", [N_IDEAS_MIN - 1, 0, 3, N_IDEAS_MAX + 1, 13, 99])
def test_brief_n_ideas_fuera_de_rango(n):
    with pytest.raises(ValidationError):
        BriefSpec(n_ideas=n)


@pytest.mark.parametrize("n", [N_IDEAS_MIN, 6, N_IDEAS_MAX])
def test_brief_n_ideas_limites_validos(n):
    assert BriefSpec(n_ideas=n).n_ideas == n


def test_brief_angulo_fuera_de_lista_cerrada():
    with pytest.raises(ValidationError) as ei:
        BriefSpec(angulos=["ANGULO_INEXISTENTE"])
    assert "no es una de las 8 etiquetas" in str(ei.value)


def test_brief_angulos_subset_valido():
    assert BriefSpec(angulos=ANGULOS_BRAIN_V2[:2]).angulos  # la lista cerrada es aceptada


@pytest.mark.parametrize("paleta", [
    ["#RRGGBB", "#123456", "#ABCDEF", "#FF00", "#00FF00"],   # 5 hex
    ["notahex", "#123456"],                                   # no-hex
    [],                                                        # vacía
])
def test_brief_paleta_invalida(paleta):
    with pytest.raises(ValidationError):
        BriefSpec(paleta=paleta)


def test_brief_tecnicas_demasiadas():
    with pytest.raises(ValidationError):
        BriefSpec(tecnicas=[f"t{i}" for i in range(TECNICAS_MAX + 1)])


def test_brief_vetos_demasiados():
    with pytest.raises(ValidationError):
        BriefSpec(vetos=[f"v{i}" for i in range(VETOS_MAX + 1)])


def test_brief_positions_demasiadas():
    with pytest.raises(ValidationError):
        BriefSpec(positions=[f"p{i}" for i in range(POSITIONS_MAX + 1)])


def test_brief_campo_desconocido_prohibido():
    with pytest.raises(ValidationError):
        BriefSpec(campo_fantasma="x")


def test_brief_model_dump_serializable():
    # El brief debe ser JSON-serializable para viajar por Redis (GpuJob.brief).
    import json
    b = BriefSpec(n_ideas=8, mood="oscuro", vetos=["reloj"], angulos=["ANACRONISMO"])
    d = b.model_dump()
    assert json.dumps(d)  # no explota


# ── Gate V2_BRIEF: OFF = contrato previo intacto ───────────────────────────

def test_gate_off_descarta_brief():
    assert resolve_analyze_brief({"n_ideas": 6}, False) is None


def test_gate_on_lo_acepta():
    assert resolve_analyze_brief({"n_ideas": 6}, True) == {"n_ideas": 6}


def test_gate_sin_brief_nunca_crea_brief():
    assert resolve_analyze_brief(None, True) is None


# ── AnalyzeRequest: brief es opcional (regresión de contrato) ─────────────

def test_analyze_request_sin_brief_es_identico():
    from api.routers.books import AnalyzeRequest
    a = AnalyzeRequest()                       # payload mínimo de hoy
    assert a.client_brief is None
    assert a.force_regenerate is False
    assert a.brief is None


def test_analyze_request_con_brief_valido():
    from api.routers.books import AnalyzeRequest
    a = AnalyzeRequest(brief={"n_ideas": 6, "mood": "luminoso"})
    assert a.brief is not None and a.brief.n_ideas == 6


def test_analyze_request_con_brief_invalido_422():
    from api.routers.books import AnalyzeRequest
    with pytest.raises(ValidationError):
        AnalyzeRequest(brief={"n_ideas": 99})


# ── DesignIdea: contrato de SALIDA (angulo/tension opcionales) ─────────────

def test_design_idea_defaults_nuevos_vacios():
    i = DesignIdea(
        nombre="x", tipo="y", descripcion="d", elemento_central="e",
        paleta=[], prompt_en="p", negative_prompt="n",
    )
    assert i.angulo == ""
    assert i.tension == ""


def test_idea_roundtrip_redis_preserva_angulo_tension():
    i = DesignIdea(
        nombre="Llave Icosaédrica", tipo="símbolo", descripcion="d",
        elemento_central="la llave", paleta=["#111111"],
        prompt_en="p", negative_prompt="n",
        angulo="FIGURA_OCULTA", tension="la llave que no abre",
    )
    back = _dict_to_idea(_idea_to_dict(i))
    assert back.angulo == "FIGURA_OCULTA"
    assert back.tension == "la llave que no abre"
    assert back.nombre == i.nombre


def test_idea_legacy_dict_sin_campos_se_hidrata_con_defaults():
    leg = {"nombre": "x", "tipo": "y", "descripcion": "d",
           "elemento_central": "e", "paleta": [], "prompt_en": "p",
           "negative_prompt": "n", "fuente_narrativa": "", "composicion": ""}
    back = _dict_to_idea(leg)
    assert back.angulo == ""
    assert back.tension == ""


@pytest.mark.parametrize("to_d,from_d", [
    (_idea_to_dict, _dict_to_idea),
    (_pg_idea_to_dict, _pg_dict_to_idea),
])
def test_idea_roundtrip_postgres_y_redis(to_d, from_d):
    i = DesignIdea(
        nombre="Anatomía del Engaño", tipo="lámina", descripcion="d",
        elemento_central="el médico", paleta=["#000000", "#FFFFFF"],
        prompt_en="p", negative_prompt="n", composicion="60%, centrado",
        angulo="ANACRONISMO", tension="cirugía sin ética",
    )
    back = from_d(to_d(i))
    assert back.angulo == "ANACRONISMO"
    assert back.tension == "cirugía sin ética"


# ── GpuJob.brief: viaja y sobrevive a Redis ────────────────────────────────

def test_job_brief_roundtrip_redis():
    job = GpuJob(
        id="j1", type=JobType.ANALYZE, book_id="b1",
        client_brief="texto libre",
        force_regenerate=True,
        brief={"n_ideas": 6, "mood": "oscuro", "angulos": ["FIGURA_OCULTA"]},
    )
    back = _dict_to_job(_job_to_dict(job))
    assert back.brief == job.brief
    assert back.force_regenerate is True


def test_job_legacy_sin_brief_no_explota():
    leg = {"id": "j1", "type": "analyze", "status": "queued", "book_id": "b1",
           "design_id": None, "prompt": None, "negative": None, "width": 512,
           "height": 512, "client_brief": None, "blueprint": None,
           "garment_color": None, "trend_key": None,
           "force_regenerate": False, "source_idea_index": None, "n_variations": 3}
    back = _dict_to_job(leg)
    assert back.brief is None


# ── n_ideas cap: dedup respeta el objetivo del brief ──────────────────────
# El cap real lo hace el batching (lote1=min(8,n), lote2=resto); el dedup post-
# parse nunca entrega menos de la cota mínima (n*0.6). Verificar ese piso y que
# los dups se dropean — con el objetivo pequeño del brief (n=6) no se infla.

def test_dedupe_dropea_dups_y_no_baja_del_piso():
    items = [
        {"nombre": f"Idea {i}", "elemento_central": "anatomía del engaño venus"}
        for i in range(20)
    ]
    out = _dedupe_ideas(items, 6)
    assert len(out) >= 5          # piso n*0.6
    assert len(out) < len(items)  # los dups de centro se cayeron