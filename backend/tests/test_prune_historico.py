"""Tests v74 — _prune_analyze_ideas con dedup contra el histórico del libro.

El modelo (qwen2.5:7b) con 8+ ideas por llamada colapsaba prompt_en a ~31
palabras de mediana y el prune descartaba 117 de 124 ideas (94%) por la
barra de 60 palabras. Además, en more-ideas NO había dedup contra las ideas
ya persistidas del libro: entre lotes se guardaban dos ideas con el mismo
elemento_central y nombre distinto (ej. "Puerta Secreto" / "Pared de Libros").

v74 — dos cambios acá:
  1. La barra de more-ideas baja a 40 palabras (la semilla pasa por
     refine_prompt antes de Flux, que la expande a 80+).
  2. Dedup contra la lista de ideas YA existentes del libro (nombres y
     elemento_central), además del dedup interno del lote.

v75 — la barra de more-ideas vuelve a bajar (40 → 25): en producción el
  qwen2.5:7b colapsa el prompt_en a ~26 palabras de mediana y la barra de
  40 descartaba el 60% de los cortos (25-39 palabras, semillas completas
  que refine_prompt expande igual a 80+). Bajar la barra rescata esas ideas
  sin coste de tiempo por lote ni relajar el dedup histórico.

Ejecutar (en el container backend):
    python -m pytest tests/test_prune_historico.py -v
"""

from __future__ import annotations

import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.domain.entities import DesignIdea

from worker.gpu_worker import _prune_analyze_ideas, _choca_historico


def _idea(**over) -> DesignIdea:
    base = dict(
        nombre="Rueda de Pala",
        tipo="símbolo entrañable",
        descripcion="d",
        elemento_central="rueda de pala de molino con un jazmín enredado en los radios",
        paleta=["#2F4F4F", "#6B4F3A", "#A9C47F", "#1A1A1A"],
        prompt_en=(
            "Engraved mill waterwheel where a single jasmine vine spirals the spokes, "
            "crosshatch shading, warm sepia palette, the wheel occupies seventy percent "
            "of the canvas centered, the vine covers the lower third, isolated on pure "
            "white background, DTG print ready, high contrast, subtle grain texture, "
            "no text no frame no extra elements" * 2
        ),
        negative_prompt="people, text, frame",
        composicion="Rueda 70% centrada; jazmín 30% inferior.",
        fuente_narrativa="molino del pueblo",
        angulo="MICRO_EXTRAÑO",
        tension="la máquina que florece",
    )
    base.update(over)
    return DesignIdea(**base)


# ── 1. Barra de more-ideas (40 palabras) vs analyze (60) ────────────────────

def test_more_ideas_acepta_prompt_de_45_palabras():
    """Con min_prompt_words=40 (more-ideas) un prompt de 45 palabras pasa."""
    idea = _idea(prompt_en=" ".join(["arte"] * 45) + " sinthol. isolated graphic on pure white background, DTG print ready, high contrast")
    out = _prune_analyze_ideas([idea], min_prompt_words=40)
    assert len(out) == 1


def test_analyze_sigue_rechazando_prompt_de_45_palabras():
    """Con barra 60 (ANALYZE) un lote de prompts de 45 palabras NO entra por
    la vía válida: a lo sumo cae a la red de rescate (≤4). Con barra 40
    (more-ideas) entran todos completos."""
    OBJ = ["rueda de molino con jazmín", "llave de bronce con hojas de roble",
           "mapa envejecido con rosa del viento", "collar de azabache con luna",
           "pluma de cuervo con tinta roja", "candado oxidado con musgo verde"]
    lote = [
        _idea(nombre=f"Idea {i}",
              elemento_central=OBJ[i],
              prompt_en=" ".join(["arte"] * 45) + " sinthol. isolated, white bg, DTG ready, contrast")
        for i in range(6)
    ]
    estricto = _prune_analyze_ideas(list(lote), min_prompt_words=60)
    relajado = _prune_analyze_ideas(list(lote), min_prompt_words=40)
    v75      = _prune_analyze_ideas(list(lote), min_prompt_words=25)
    assert len(v75) == 6             # barra 25: entran todos (v75)
    assert len(relajado) == 6        # more-ideas: entran todos
    assert len(estricto) <= 4        # analyze: solo el rescate de ≤4
    assert len(estricto) < len(relajado)


def test_more_ideas_v75_lote_de_30_palabras_entra_completo():
    """v75: la barra baja de 40 a 25 — un lote entero de prompts de ~30
    palabras (ya expandibles por refine_prompt a 80+) entra COMPLETO como
    válido, mientras que con barra 40 caía al rescate de ≤2."""
    OBJ = ["linterna de bronce oxidada con palmeras",
           "mapa del puerto con tinta sepia", "llave de azabache con cordel",
           "collar de conchas con herrumbre", "diario de madera con bisagras",
           "brújula antigua con musgo verde"]
    lote = [
        _idea(nombre=f"Idea {i}",
              elemento_central=OBJ[i],
              prompt_en=" ".join(["arte"] * 30) + " sinthol. white bg, DTG")
        for i in range(6)
    ]
    v40 = len(_prune_analyze_ideas(list(lote), min_prompt_words=40))
    v75 = len(_prune_analyze_ideas(list(lote), min_prompt_words=25))
    assert v75 == 6          # barra 25: los 6 entran como válidos
    assert v40 < 6           # barra 40: ninguno pasa la barra → rescate de ≤2
    assert v75 > v40


def test_more_ideas_v75_sigue_rechazando_prompt_de_18_palabras():
    """v75: con barra 25 un prompt de 18 palabras solo cae a la red de
    rescate si NO colisiona con el histórico; si choca, se descarta igual
    (la barra menor no relaja el dedup histórico)."""
    corto = _idea(nombre="Ramo de Papel", prompt_en=" ".join(["arte"] * 18),
                  elemento_central="ramo de papel plegado con sello antiguo")
    colisiona = _idea(nombre="Ramo de Papel",
                      elemento_central="otro objeto distinto y único del libro")
    assert len(_prune_analyze_ideas([corto], min_prompt_words=25,
                                    existing_ideas=[colisiona])) == 0


# ── 2. Dedup contra el histórico del libro ─────────────────────────────────

def test_more_ideas_descarta_duplicado_de_nombre_ya_existente():
    """Un nombre que YA está en el libro no se vuelve a guardar."""
    previa = _idea(nombre="Rueda de Pala")
    nueva  = _idea(nombre="rueda de pala", elemento_central="otro objeto distinto y único del libro")
    out = _prune_analyze_ideas([nueva], min_prompt_words=40, existing_ideas=[previa])
    assert len(out) == 0


def test_more_ideas_descarta_elemento_central_solapado_con_historico():
    """Mismo elemento_central que una idea previa (nombre distinto) se descarta."""
    previa = _idea()  # elemento_central = rueda de pala
    nueva  = _idea(nombre="Flor de Molino", elemento_central="rueda de pala de molino cubierta de jazmín")
    out = _prune_analyze_ideas([nueva], min_prompt_words=40, existing_ideas=[previa])
    assert len(out) == 0


def test_more_ideas_concepto_nuevo_pasa():
    """Una idea sin colisión con el histórico entra normal."""
    previa = _idea()
    nueva  = _idea(nombre="Llave de Bronce", elemento_central="llave de bronce antigua con hojas de roble")
    out = _prune_analyze_ideas([nueva], min_prompt_words=40, existing_ideas=[previa])
    assert len(out) == 1


# ── 3. Sin histórico: mismo comportamiento que antes (sin regressiones) ─────

def test_sin_historico_conceptos_distintos_pasan():
    a = _idea(nombre="Rueda de Pala")
    b = _idea(nombre="Llave de Bronce", elemento_central="llave de bronce antigua")
    out = _prune_analyze_ideas([a, b], min_prompt_words=40)
    assert len(out) == 2


def test_ninguna_pasa_sin_historico_preserva_la_red_de_4():
    """Sin ideas previas, el fallback sigue rescatando hasta 4 (UI no vacía)."""
    cortas = [
        _idea(nombre=f"Idea {i}", prompt_en="prompt brevísimo",
              elemento_central=f"objeto numero {i} unico del libro")
        for i in range(6)
    ]
    out = _prune_analyze_ideas(cortas, min_prompt_words=60)
    assert 0 < len(out) <= 4


def test_ninguna_pasa_con_historico_no_rescata_duplicados():
    """Con libró ya poblado, el fallback no guarda basura que choque el histórico."""
    previa = _idea()
    perro2 = _idea(nombre="Clon de la previa", elemento_central=previa.elemento_central,
                   prompt_en="breve")
    out = _prune_analyze_ideas([perro2], min_prompt_words=60, existing_ideas=[previa])
    assert len(out) == 0


def test_choca_historico_detecta_nombre_y_centro():
    previa = _idea()
    assert _choca_historico(_idea(nombre="rueda de pala"), {"rueda de pala"}, []) is True
    colision = _idea(nombre="Rueda Verde", elemento_central=previa.elemento_central)
    assert _choca_historico(colision, set(), [previa.elemento_central]) is True
    libre = _idea(nombre="Mapa del Lago", elemento_central="mapa del lago con pinceladas rojas")
    assert _choca_historico(libre, {"rueda de pala"}, [previa.elemento_central]) is False