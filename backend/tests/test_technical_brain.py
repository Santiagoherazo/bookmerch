"""
Tests de infrastructure/technical_brain/__init__.py

v73.5 — Estos tests existen porque el chunking, el dedupe y el merge se
reescribieron sin una sola aserción: el resultado era que "212 passed" no
cubría nada del código nuevo y los bugs (campos de diseño ausentes del prompt,
índice invisible en la UI) sólo aparecieron por inspección manual.

No tocan Ollama ni la red: todo lo testeado es lógica pura.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from infrastructure.technical_brain import (  # noqa: E402
    MAX_ANALYZE_CHARS,
    TECH_DOC_CATEGORIES,
    _ANALYSIS_SCHEMA,
    _as_rule_lines,
    _doc_fingerprint,
    _merge_results,
    _norm_for_dedupe,
    _split_chunks,
    build_technical_section,
)


# ── chunking ─────────────────────────────────────────────────────────────────

def test_split_chunks_cubre_todo_el_texto_sin_perder_caracteres():
    """El bug original: _sample_text se comía el 91% del medio del libro."""
    texto = "\n\n".join(f"Párrafo {i} " + "palabra " * 40 for i in range(200))
    chunks = _split_chunks(texto)

    assert len(chunks) > 1, "un texto largo debe partirse"
    assert all(len(c) <= MAX_ANALYZE_CHARS for c in chunks), "ningún chunk excede el límite"
    # lo esencial: no se pierde ninguna palabra del original
    import re as _re
    norm = lambda s: _re.sub(r"\s+", "", s)
    assert norm("".join(chunks)) == norm(texto)
    for i in range(200):
        assert f"Párrafo{i}" in norm("".join(chunks)), f"se perdió el párrafo {i}"


def test_split_chunks_no_pierde_texto_al_limite_de_palabra():
    """Con un párrafo gigante el corte tiene que caer en palabras, no al azar."""
    texto = "palabra " * 20000
    chunks = _split_chunks(texto)
    assert len(chunks) >= 2
    assert all(c.strip() for c in chunks), "sin chunks vacíos"


def test_split_chunks_texto_corto_devuelve_un_solo_chunk():
    assert _split_chunks("texto corto") == ["texto corto"]


# ── normalización ────────────────────────────────────────────────────────────

def test_as_rule_lines_convierte_dicts_en_strings():
    """El modelo devuelve dicts aunque el schema pida strings."""
    out = _as_rule_lines([{"motivo": "algo"}, "texto plano", 42, None, ""])
    assert all(isinstance(x, str) for x in out)
    assert "texto plano" in out
    assert "" not in out and "42" not in out


def test_as_rule_lines_tolera_none():
    assert _as_rule_lines(None) == []


def test_norm_for_dedupe_ignora_mayusculas_y_acentos():
    assert _norm_for_dedupe("Diseño Geométrico") == _norm_for_dedupe("diseño geometrico")


# ── dedupe / merge ───────────────────────────────────────────────────────────

def test_merge_deduplica_reformulaciones_exactas():
    """Con umbral 0.85 el fuzzy no puede separar reformulaciones (las clases se
    solapan), pero la misma frase repetida entre chunks sí se colapsa."""
    parts = [{"rules": [
        {"rule": "Usar inks de base acuosa al 100%"},
        {"rule": "usar inks de base acuosa al 100%"},
    ]}]
    m = _merge_results(parts)
    assert len(m["rules"]) == 1


def test_dedupe_no_descarta_reglas_que_son_distintas():
    """Regresión: con umbral 0.45 "no utilizar logos de terceros" se perdía.
    Ninguna de estas tres reglas puede colapsarse entre sí."""
    parts = [{"rules": [
        {"rule": "utilizar un mínimo de 1 mm de texto"},
        {"rule": "no utilizar logos de terceros"},
        {"rule": "usar serigrafía para patrones geométricos"},
    ]}]
    m = _merge_results(parts)
    assert len(m["rules"]) == 3, f"se perdieron reglas: {m['rules']}"


def test_regla_muy_corta_no_se_descarta():
    """Bug: si _norm_for_dedupe quedaba vacío, la regla se eliminaba entera."""
    m = _merge_results([{"rules": [{"rule": "ok"}, {"rule": "no"}]}])
    assert len(m["rules"]) == 2, "las reglas cortas no deben desaparecer"


def test_merge_respeta_tope_de_reglas():
    parts = [{"rules": [{"rule": f"regla número {i} completamente distinta"} for i in range(60)]}]
    m = _merge_results(parts)
    assert len(m["rules"]) <= 25, f"se pasó el tope: {len(m['rules'])}"


def test_merge_elige_categoria_mas_frecuente():
    parts = [{"categoria": "printing"}, {"categoria": "printing"}, {"categoria": "color"}]
    assert _merge_results(parts)["categoria"] == "printing"


def test_merge_categoria_invalida_cae_en_general():
    assert _merge_results([{"categoria": "inventada"}])["categoria"] == "general"


def test_merge_sobrevive_a_partes_basura():
    m = _merge_results([None, "texto", {}, {"rules": [None, {}, {"rule": "ok"}]}])
    assert m["rules"] and m["rules"][0]["rule"] == "ok"
    assert m["categoria"] in TECH_DOC_CATEGORIES


# ── campos de diseño: el bug de que nunca llegaban al prompt ─────────────────

def test_schema_declara_los_campos_de_diseno():
    for campo in ("estetica", "paleta_dominante", "motivos",
                  "materiales", "tecnicas_artisticas"):
        assert campo in _ANALYSIS_SCHEMA, f"falta {campo} en el schema"


def test_merge_conserva_campos_de_diseno():
    parts = [{"motivos": ["triángulos"], "materiales": ["algodón"],
              "paleta_dominante": ["rojo"], "tecnicas_artisticas": ["bordado"],
              "estetica": "estética geométrica"}]
    m = _merge_results(parts)
    assert m["motivos"] == ["triángulos"]
    assert m["materiales"] == ["algodón"]
    assert m["estetica"] == "estética geométrica"


def test_fingerprint_incluye_los_campos_de_diseno():
    """Si el fingerprint los ignora, el doc matchea por otra cosa y el
    contenido visual nunca pesa al matchear."""
    doc = {"category": "design", "knowledge": {
        "summary": "", "rules": [],
        "motivos": ["geometría"], "materiales": ["terciopelo"],
    }}
    fp = _doc_fingerprint(doc)
    assert "geometría" in fp
    assert "terciopelo" in fp


def test_section_expone_los_campos_de_diseno_al_prompt():
    """El bug: build_technical_section sólo leía rules/prohibitions/etc., así
    que los campos de diseño afectaban el matching pero no llegaban al LLM."""
    entry = {
        "doc": {"id": "d1", "title": "Print & Pattern", "category": "design",
                "summary": "libro de diseño"},
        "knowledge": {
            "summary": "libro de diseño", "categoria": "design",
            "rules": [], "prohibitions": [], "production_notes": [],
            "palette_rules": [], "typography_rules": [],
            "estetica": "geometríaAttrs", "paleta_dominante": ["rojo", "azul"],
            "motivos": ["triángulos", "círculos"],
            "materiales": ["algodón"],
            "tecnicas_artisticas": ["serigrafía"],
        },
        "matched_topics": ["pattern design"],
    }
    entry["knowledge"]["estetica"] = "geometría moderna"
    sec = build_technical_section([entry])

    assert "triángulos" in sec, "los motivos deben aparecer en el prompt"
    assert "algodón" in sec
    assert "serigrafía" in sec
    assert "rojo" in sec


def test_section_no_inventa_restricciones_si_no_hay_rules():
    """Con un libro de diseño sin reglas de producción no hay que fabricar
    una sección de restricciones que le diga al modelo cosas que no escribió."""
    entry = {
        "doc": {"id": "d1", "title": "Print & Pattern", "category": "design",
                "summary": "libro"},
        "knowledge": {
            "summary": "libro", "categoria": "design", "rules": [],
            "prohibitions": [], "production_notes": [],
            "palette_rules": [], "typography_rules": [],
            "estetica": "moderna", "paleta_dominante": ["rojo"],
            "motivos": ["triángulos"], "materiales": [], "tecnicas_artisticas": [],
        },
        "matched_topics": [],
    }
    sec = build_technical_section([entry])
    assert "triángulos" in sec
    # no debe afirmar restricciones de producción que el doc no dice
    assert "1 mm" not in sec and "cobertura de tinta" not in sec


def test_section_vacia_sin_documentos():
    assert build_technical_section([]).strip() == ""


# ── regresión: el bug de _sample_text ────────────────────────────────────────

def test_no_se_puede_reintroducir_el_muestreo():
    """Si alguien vuelve a pasar el texto por _sample_text, este test falla.
    Se mira el código de extract_doc_text, que es donde el bug vivía."""
    import inspect

    import infrastructure.technical_brain as tb
    # se ignoran los comentarios: la función documenta el bug histórico y
    # mencionarlo no es volver a usar la función
    codigo = "\n".join(
        linea for linea in inspect.getsource(tb.extract_doc_text).splitlines()
        if not linea.strip().startswith("#")
    )
    assert "_sample_text" not in codigo, (
        "extract_doc_text volvió a muestrear el texto y el modelo deja de ver "
        "el medio del documento (era el bug del 91% del contenido)"
    )
