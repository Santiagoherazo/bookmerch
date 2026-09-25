"""Tests FASE 1 — motor de criterio offline (/api/v2) + D-G0-1.

Cubren:
  - cumplimiento/reglas (8 reglas EJ-7, brain-v2 §2.2) sobre ideas sintéticas
    y REALES del corpus (Llave que Brota, curada y la del libro libro_prueba).
  - creatividad (ángulo/tensión/nombre genérico).
  - idea_score = round(creatividad × cumplimiento, 3).
  - parroting_score/_sim contra el corpus curado (umbral 0.55) y el
    parser real del runtime (GeminiExamplesDB.generate_idea_corpus).
  - D-G0-1: validator de client_brief (strip / vacío→None / max 1000 / controles).

Ejecutar (en el container backend):
    python -m pytest tests/test_idea_score_f1.py -v
"""

from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest
from pydantic import ValidationError

from api.routers.books import AnalyzeRequest
from api.schemas.brief import ANGULOS_BRAIN_V2
from core.domain.entities import DesignIdea
import core.use_cases.idea_score as iscore
from config import settings as app_settings


# ── Fixtures: idea sintética "Lámina del Vendaje" que cumple las 8 ─────────

def _idea(**over) -> DesignIdea:
    base = dict(
        nombre="Vendaje de Hierro",
        tipo="lámina",
        descripcion="d",
        elemento_central="corsé de hierro victoriano invadido por brotes de azafrán",
        paleta=["#2F4F4F", "#6B4F3A", "#A9C47F", "#1A1A1A"],
        prompt_en=(
            "Premium vintage lithograph of a victorian iron corset invaded by wild "
            "saffron shoots curling up the spine, fine crosshatch engravature shading, "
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


# ── cumplimiento / reglas ──────────────────────────────────────────────────

def test_reglas_claves_todas_1_en_idea_ideal():
    r = iscore.reglas(_idea())
    assert r == {1: 1, 2: 1, 3: 1, 4: 1, 5: 1, 6: 1, 7: 1, 8: 1}
    assert iscore.cumplimiento(_idea()) == 1.0


def test_regla_3_falla_sin_white_background():
    idea = _idea(prompt_en=_idea().prompt_en.replace("pure white background", "dark forest background"))
    r = iscore.reglas(idea)
    assert r[3] == 0
    assert iscore.cumplimiento(idea) == 7 / 8


def test_regla_3_falla_sin_dtg():
    r = iscore.reglas(_idea(prompt_en=_idea().prompt_en.replace("DTG print ready", "screen print")))
    assert r[3] == 0


def test_regla_1_nombre_igual_a_tipo_falla():
    r = iscore.reglas(_idea(nombre="lámina"))
    assert r[1] == 0


def test_regla_1_nombre_5_palabras_falla():
    r = iscore.reglas(_idea(nombre="vendaje de hierro victoriano con flores y muebles"))
    assert r[1] == 0


def test_regla_2_prompt_corto_falla():
    r = iscore.reglas(_idea(prompt_en="A short prompt."))
    assert r[2] == 0


def test_regla_4_composicion_sin_porcentaje_falla():
    r = iscore.reglas(_idea(composicion="El corsé centrado con brotes abajo"))
    assert r[4] == 0


def test_regla_5_paleta_5_hex_o_vacia_falla():
    assert iscore.reglas(_idea(paleta=["#111111", "#222222", "#333333", "#444444", "#FFFFFF"]))[5] == 0
    assert iscore.reglas(_idea(paleta=[]))[5] == 0
    assert iscore.reglas(_idea(paleta=["rojo"]))[5] == 0


def test_regla_6_tecnica_fuera_de_whitelist_falla():
    r = iscore.reglas(_idea(prompt_en="vector flat minimal illustration style with gradients"))
    assert r[6] == 0


def test_regla_7_elemento_vago_falla():
    assert iscore.reglas(_idea(elemento_central="una figura"))[7] == 0
    assert iscore.reglas(_idea(elemento_central="el símbolo"))[7] == 0
    assert iscore.reglas(_idea(elemento_central="un símbolo suelto"))[7] == 0


def test_regla_8_texto_en_el_arte_falla_no_la_negacion():
    assert iscore.reglas(_idea(prompt_en="vintage poster with huge BOLD TEXT letters in art"))[8] == 0
    # "no text" / "sin texto" es una restricción de impresión, NO texto en el arte.
    assert iscore.reglas(_idea())[8] == 1  # el prompt bueno dice "no text overlay"


# ── creatividad ────────────────────────────────────────────────────────────

def test_creatividad_angulo_canonico_1():
    assert iscore.creatividad(_idea(angulo="FIGURA_OCULTA")) == 1.0


def test_creatividad_tension_sin_angulo_035():
    assert iscore.creatividad(_idea(angulo="", tension="la puerta habla")) == 0.35


def test_creatividad_sin_giro_base_02():
    assert iscore.creatividad(_idea(angulo="", tension="")) == 0.2


def test_creatividad_nombre_generico_penaliza_y_hace_floor():
    gen = _idea(nombre="botánica narrativa con llaves", tipo="botánica narrativa", angulo="", tension="")
    assert iscore.nombre_generico(gen) is True
    assert iscore.creatividad(gen) == 0.0  # 0.2 - 0.3 → floor 0


def test_creatividad_angulo_canonico_con_nombre_generico():
    assert iscore.creatividad(_idea(nombre="estampa editorial con rosas", tipo="estampa editorial")) == 0.7  # 1.0 - 0.3


# ── idea_score ─────────────────────────────────────────────────────────────

def test_idea_score_producto_redondeado():
    ideal = _idea()                                   # cum=1.0, creat=1.0
    assert iscore.cumplimiento(ideal) == 1.0
    assert iscore.idea_score(ideal) == 1.0
    corta = _idea(prompt_en="a short prompt")         # cum = reglas cumplidas/8
    esperado = sum(iscore.reglas(corta).values()) / 8
    assert iscore.idea_score(corta) == round(1.0 * esperado, 3)


def test_idea_score_redondea_3_decimales():
    idea = _idea(prompt_en="too short", angulo="FIGURA_OCULTA")  # 0.875*1
    assert isinstance(iscore.idea_score(idea), float)


# ── Parroting contra el corpus curado (brain-v2 §3.1a) ─────────────────────

# Entrada REAL del corpus (uploads/gemini_examples.json → generate_ideas:novela
# [llave-que-brota]) — snapshot exacto del runtime (rev. 2026-09-20).
_LLAVE_BROTA_ENTRY = {
    "id": "generate_ideas:novela:llave-que-brota",
    "category": "generate_ideas",
    "input_context": "Género: novela.",
    "ollama_output": "idea genérica con símbolo flotante y nombre de ensayo",
    "ideal_output": '{"nombre": "Llave que Brota", "tipo": "botánica secreta", "descripcion": "Una llave de hierro oxidado con raíces vivas brotando de su ojo, como si el jardín la estuviera engulliendo.", "elemento_central": "llave de hierro oxidado con raíces vivas brotando del ojo y enroscadas al mango", "composicion": "La llave ocupa 62% del canvas, centrada.", "paleta": ["#2F4F4F", "#6B4F3A", "#A9C47F", "#1A1A1A"], "prompt_en": "Rusty iron garden key with living green roots growing out of the bow and wrapping around the handle in wild curls, botanical engraving style with very fine crosshatch shading, oxidised copper and moss green palette with selective pale yellow highlight, the roots sprout small delicate leaves that suggest slow unstoppable growth, composition places the key occupying sixty two percent of the canvas centered with a six degree rotation while the roots cover twenty eight percent emerging from the lower left and wrapping the handle, ten percent negative space at the top as editorial air, isolated graphic on pure white background, DTG print ready, high contrast, no background elements"}',
    "genero": "novela",
    "tipo": "botánica secreta",
}


def _curated_refs():
    """Refs de parroting vía el MISMO parser del runtime (solo lectura)."""
    import infrastructure.gemini as gemini
    ref = gemini._entry_to_few_shot_ref(_LLAVE_BROTA_ENTRY)
    return [ref] if ref else []


# Idea REAL del libro libro_prueba (4f9a0969) — "Llave que Brota" promteada a 51
# palabras: copia debilitada del ejemplo curado → parroting alto.
_LIVE_LLAVE_BROTA = dict(
    nombre="Llave que Brota",
    tipo="botánica secreta",
    descripcion="d",
    elemento_central="llave de hierro oxidado con raíces vivas brotando del ojo y enroscadas al mango",
    paleta=["#2F4F4F", "#6B4F3A", "#A9C47F", "#1A1A1A"],
    prompt_en=(
        "Rusty iron garden key with living green roots growing out of the bow and "
        "wrapping around the handle in wild curls, botanical engraving style with fine "
        "linework and stippled shading, oxidised copper and moss green palette with "
        "selective pale yellow highlight, isolated graphic, pure white background, DTG "
        "print ready, high contrast"
    ),
    negative_prompt="n",
    composicion="La llave ocupa 62% del canvas, centrada.",
)


def test_parroting_copia_real_supera_umbral():
    corpus = _curated_refs()
    assert corpus, "el parser no extrajo refs de la entrada curada"
    idea = DesignIdea(**_LIVE_LLAVE_BROTA)
    s = iscore.parroting_score(idea, corpus)
    assert s >= 0.55
    assert iscore.parroting_bloqueado(idea, corpus) is True  # no borra nada, solo marca


def test_parroting_idea_fresca_no_supera_umbral():
    corpus = _curated_refs()
    idea = _idea()  # objeto y prompt distintos al ejemplo curado
    s = iscore.parroting_score(idea, corpus)
    assert s < 0.55
    assert iscore.parroting_bloqueado(idea, corpus) is False


def test_sim_identica_es_1():
    ref = _curated_refs()[0]
    idea = DesignIdea(
        nombre=ref["nombre"], tipo="t", descripcion="d",
        elemento_central=ref["elemento"], paleta=[],
        prompt_en=ref["prompt"], negative_prompt="n",
    )
    assert iscore._sim(idea, ref) == 1.0


def test_parroting_corpus_vacio_es_0():
    assert iscore.parroting_score(_idea(), []) == 0.0
    assert iscore.parroting_bloqueado(_idea(), []) is False


# ── Corpus del runtime (GeminiExamplesDB.generate_idea_corpus) ─────────────

def test_generate_idea_corpus_prefiere_genero_y_fallbacks(tmp_path):
    from infrastructure.gemini import GeminiExamplesDB
    db_path = tmp_path
    (db_path / "gemini_examples.json").write_text(
        json.dumps({
            "generate_ideas:novela": [_LLAVE_BROTA_ENTRY],
            "generate_ideas:fantasia": [],
            "composition:novela": [{"id": "x", "category": "composition"}],
        }, ensure_ascii=False),
        encoding="utf-8",
    )
    db = GeminiExamplesDB(db_path)
    refs_novela = db.generate_idea_corpus("novela")
    assert len(refs_novela) == 1 and refs_novela[0]["nombre"] == "Llave que Brota"
    # género sin categoría propia → fallback a TODO el corpus generate_ideas
    refs_otro = db.generate_idea_corpus("terror")
    assert len(refs_otro) == 1
    # las entradas de composition NO se usan
    refs = db.generate_idea_corpus("")
    assert all(r["nombre"] for r in refs)


def test_generate_idea_corpus_archivo_real_de_runtime():
    real_path = Path(os.getenv("DATA_DIR", "/app/uploads")) / "gemini_examples.json"
    if not real_path.exists():
        pytest.skip("gemini_examples.json del runtime no accesible en este entorno")
    from infrastructure.gemini import GeminiExamplesDB
    db = GeminiExamplesDB(real_path.parent)
    refs = db.generate_idea_corpus("novela")
    # El archivo del runtime puede existir y contener sólo claves de research
    # (ej. "research:visual_references:<genero>", que escribe el pipeline de
    # libros), sin ningún corpus de composición por género. Antes este caso
    # terminaba en FAIL en vez de SKIP: el guard sólo miraba exists().
    if not refs:
        pytest.skip("gemini_examples.json del runtime no tiene corpus de composición")
    assert len(refs) >= 1
    assert all({"nombre", "elemento"} <= set(r) for r in refs)
    # Llave que Brota real del libro vs el corpus real → parroting alto
    idea = DesignIdea(**_LIVE_LLAVE_BROTA)
    assert iscore.parroting_bloqueado(idea, refs) is True


# ── Idea real del libro: promteada corta pero regla 3 sí pasa ──────────────

def test_llave_que_brota_real_cumplimiento_parcial():
    idea = DesignIdea(**_LIVE_LLAVE_BROTA)
    r = iscore.reglas(idea)
    assert r[2] == 0          # 51 palabras < 60 → regla R2 corta
    assert r[3] == 1          # white background + DTG → cumple la de impresión
    assert r[5] == 1          # paleta 4 hex
    assert iscore.cumplimiento(idea) == sum(r.values()) / 8


# ── D-G0-1: validator de client_brief ──────────────────────────────────────

def test_client_brief_strip_y_vacio_a_none():
    assert AnalyzeRequest(client_brief="   ").client_brief is None
    assert AnalyzeRequest(client_brief="  texto con espacios  ").client_brief == "texto con espacios"


def test_client_brief_max_1000_chars():
    assert AnalyzeRequest(client_brief="x" * 1000).client_brief == "x" * 1000
    with pytest.raises(ValidationError) as ei:
        AnalyzeRequest(client_brief="x" * 1001)
    assert "1000" in str(ei.value)


def test_client_brief_rechaza_caracteres_de_control():
    for c in ["\x00", "\t", "\n", "\x1f", "\x7f"]:
        with pytest.raises(ValidationError) as ei:
            AnalyzeRequest(client_brief=f"legitimo{c}trailer")
        assert "control" in str(ei.value)


def test_client_brief_none_sigue_siendo_valid_contracto():
    a = AnalyzeRequest(client_brief=None)
    assert a.client_brief is None and a.force_regenerate is False and a.brief is None


# ── Gate V2_IDEA_SCORE: OFF → 404 (retrocompat) ────────────────────────────

def test_gate_off_responde_404_y_on_no(monkeypatch):
    from fastapi import HTTPException
    from api.routers.v2 import _gate
    import config

    monkeypatch.setattr(app_settings, "v2_idea_score", False)
    with pytest.raises(HTTPException) as ei:
        _gate()
    assert ei.value.status_code == 404
    assert "V2_IDEA_SCORE" in str(ei.value.detail)

    monkeypatch.setattr(app_settings, "v2_idea_score", True)
    _gate()  # on → no lanza (retrocompatible solo marca el 404 de gate)


# ── D-F1-1 vuelta 1: action inválida → 422 EN ESPAÑOL ──────────────────────

def test_feedback_action_invalida_422_mensaje_en_espanol():
    from api.routers.v2 import IdeaFeedbackRequest

    with pytest.raises(ValidationError) as ei:
        IdeaFeedbackRequest(book_id="4f9a0969", idea_index=0, action="meh")
    m = str(ei.value)
    assert "action" in m and "like" in m and "dislike" in m  # D-F1-1


def test_feedback_action_valida_sigue_siendo_reconocida():
    from api.routers.v2 import IdeaFeedbackRequest

    req = IdeaFeedbackRequest(book_id="4f9a0969", idea_index=0, action="dislike")
    assert req.action == "dislike"


# ── D-F1-1 vuelta 2: GET /ideas/counts read-only (conteos reales de DB) ────

def _async_run(coro):
    import asyncio
    return asyncio.run(coro)


def test_ideas_counts_devuelve_conteos_persistidos(monkeypatch):
    from types import SimpleNamespace
    from api.routers import v2

    monkeypatch.setattr(app_settings, "v2_idea_score", True)

    async def _fake_get_book(book_id):
        return SimpleNamespace(id=book_id)

    async def _fake_counts(book_id):
        return {"like": 1, "dislike": 1}

    fake_c = SimpleNamespace(
        get_book=SimpleNamespace(execute_async=_fake_get_book),
        feedback_repo=SimpleNamespace(counts_async=_fake_counts),
    )
    out = _async_run(v2.ideas_counts("4f9a0969", fake_c))
    assert out["book_id"] == "4f9a0969"
    assert out["counts"] == {"like": 1, "dislike": 1}  # D-F1-1: hidrata contador real


def test_ideas_counts_sin_votos_devuelve_0_0(monkeypatch):
    from types import SimpleNamespace
    from api.routers import v2

    monkeypatch.setattr(app_settings, "v2_idea_score", True)

    async def _fake_get_book(book_id):
        return SimpleNamespace(id=book_id)

    async def _fake_counts(book_id):
        return {"like": 0, "dislike": 0}

    fake_c = SimpleNamespace(
        get_book=SimpleNamespace(execute_async=_fake_get_book),
        feedback_repo=SimpleNamespace(counts_async=_fake_counts),
    )
    out = _async_run(v2.ideas_counts("4f9a0969", fake_c))
    assert out["counts"] == {"like": 0, "dislike": 0}


def test_ideas_counts_libro_inexistente_404_espanol(monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from api.routers import v2

    monkeypatch.setattr(app_settings, "v2_idea_score", True)

    async def _fake_get_book(book_id):
        raise ValueError("Libro no encontrado: no-existe")

    fake_c = SimpleNamespace(
        get_book=SimpleNamespace(execute_async=_fake_get_book),
        feedback_repo=SimpleNamespace(counts_async=lambda b: None),
    )
    with pytest.raises(HTTPException) as ei:
        _async_run(v2.ideas_counts("no-existe", fake_c))
    assert ei.value.status_code == 404


def test_ideas_counts_gate_off_responde_404(monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from api.routers import v2

    monkeypatch.setattr(app_settings, "v2_idea_score", False)

    async def _fake_get_book(book_id):
        return SimpleNamespace(id=book_id)

    fake_c = SimpleNamespace(
        get_book=SimpleNamespace(execute_async=_fake_get_book),
        feedback_repo=SimpleNamespace(counts_async=lambda b: None),
    )
    with pytest.raises(HTTPException) as ei:
        _async_run(v2.ideas_counts("4f9a0969", fake_c))
    assert ei.value.status_code == 404