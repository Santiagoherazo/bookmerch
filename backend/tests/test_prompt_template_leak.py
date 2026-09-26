"""
Tests de strip_template_labels (infrastructure/ollama).

Origen del bug (producción, 2026-09-26): la card "Prompt para Flux" del Studio
mostraba idea.prompt_en (el borrador) mientras la imagen se generaba con
design.prompt_used (el prompt refinado). Al auditar, el prompt_used real empezó
con:

  [prosa narrativa descriptiva mínimo 80 palabras: QUÉ se ve exactamente, CÓMO
   está ilustrado con técnica específica, ...]

O sea, el LLM copió literal el placeholder del ejemplo JSON de la plantilla.
Esas etiquetas son instrucciones de redacción, no contenido visual: si llegan a
Flux, el modelo las dibuja como texto dentro de la pieza.

No tocan Ollama ni la red: sólo lógica pura.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from infrastructure.ollama import (  # noqa: E402
    _TEMPLATE_LABEL_RE,
    strip_template_labels,
)


# Prompt real que salió de la DB en producción.
REAL_LEAK = (
    "[prosa narrativa descriptiva mínimo 80 palabras: QUÉ se ve exactamente, "
    "CÓMO está ilustrado con técnica específica, DÓNDE están los elementos en el "
    "canvas con proporciones, QUÉ tensión visual tiene el detalle que no cuadra] "
    "isolated graphic composition, pure white background, DTG print ready, "
    "high contrast, no text no letters no words no numbers"
)


def test_strips_full_bracketed_placeholder_block():
    """El bloque completo entre corchetes debe desaparecer, no sólo la cabecera.

    Si se quita sólo 'prosa narrativa...:' queda la cola de basura
    ('CÓMO está ilustrado con técnica específica, DÓNDE están los elementos...')
    que igual se dibuja en la imagen.
    """
    out = strip_template_labels(REAL_LEAK)
    assert not _TEMPLATE_LABEL_RE.search(out), out
    for leak in ("CÓMO está ilustrado", "DÓNDE están los elementos", "prosa narrativa"):
        assert leak not in out, out
    # la cola de specs de impresión sí se conserva
    assert "DTG print ready" in out
    assert "isolated graphic composition" in out


def test_strips_bare_label_without_brackets():
    out = strip_template_labels(
        "mínimo 80 palabras: sujeto central dominante, grabado de madera, "
        "isolated graphic composition"
    )
    assert not _TEMPLATE_LABEL_RE.search(out), out
    assert "sujeto central dominante" in out
    assert "grabado de madera" in out


def test_strips_parenthesized_label():
    out = strip_template_labels("(prosa narrativa) dark etching, pure white background")
    assert not _TEMPLATE_LABEL_RE.search(out), out
    assert not out.startswith(")"), out
    assert "dark etching" in out


def test_leaves_legitimate_prompt_untouched():
    """Un prompt refinado normal no debe perder ni una palabra."""
    legit = (
        "dramatic dark etching, single dominant subject centered, woodblock print "
        "aesthetic, chiaroscuro lighting isolated graphic composition, pure white "
        "background, DTG print ready, high contrast, no text no letters no words"
    )
    assert strip_template_labels(legit) == legit


@pytest.mark.parametrize(
    "text",
    ["", "   ", "DTG print ready, high contrast", "grabado de madera, aguafuerte"],
)
def test_edge_cases_return_usable_value(text):
    assert isinstance(strip_template_labels(text), str)


def test_never_returns_empty_when_input_had_content():
    """Si al limpiar no queda nada, se devuelve el original: peor un prompt con
    basura que un prompt sin prompt."""
    only_labels = "[prosa narrativa descriptiva mínimo 80 palabras: QUÉ se ve]"
    out = strip_template_labels(only_labels)
    assert out  # no puede quedar vacío


# prompt_used REAL de la generación E2E del 2026-09-26 (ya sin placeholder).
# Regresión del falso positivo: "tensión visual" e "ilustrada con copper etching"
# son prosa legítima y el saneador NO debe mutilarlas.
REAL_PROMPT_LIMPIO = (
    "dramatic dark etching, single dominant subject centered, woodblock print "
    "aesthetic, chiaroscuro lighting Una mujer de mediana edad con rizos negros y "
    "una sonrisa enigmática, ilustrada con copper etching, detalles de textura en "
    "la piel y vestimenta, ocupa el 60% del canvas. Su rostro está a 3 metros, "
    "cautivando por su expresión. A 30 cm, se puede observar el patrón del metal "
    "en su vestido de terciopelo, que contrasta con el fino trazado del etch. "
    "La tensión visual proviene de una cadena de colgantes en forma de estrellas "
    "que cae desde su cabello, desviándose de la simetría general. isolated "
    "graphic composition, pure white background, DTG print ready"
)


def test_legitimate_spanish_prose_with_tension_visual_is_untouched():
    """"La tensión visual proviene de..." es descripción real, NO una etiqueta.

    El saneador usa un detector amplio (_PLACEHOLDER_HINT_RE, que incluye
    'tensión visual') sólo para decidir si un bloque entre corchetes es un
    placeholder, y un set estrecho (_TEMPLATE_LABEL_RE) para lo que se borra.
    Si se mezclan, este prompt real pierde contenido.
    """
    assert strip_template_labels(REAL_PROMPT_LIMPIO) == REAL_PROMPT_LIMPIO
    assert "La tensión visual proviene de una cadena" in strip_template_labels(
        REAL_PROMPT_LIMPIO
    )
    assert "ilustrada con copper etching" in strip_template_labels(REAL_PROMPT_LIMPIO)


def test_bracket_placeholder_removed_but_adjacent_prose_kept():
    """El bloque placeholder cae entero; la prosa de al lado sobrevive."""
    out = strip_template_labels(
        "grabado de madera [prosa narrativa descriptiva mínimo 80 palabras: "
        "QUÉ se ve, CÓMO está ilustrado] luz dura, DTG print ready"
    )
    assert "grabado de madera" in out
    assert "luz dura" in out
    assert "DTG print ready" in out
    assert not _TEMPLATE_LABEL_RE.search(out)
    assert "CÓMO está ilustrado" not in out
