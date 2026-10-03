"""Lo que el usuario puede equivocar se responde con 422, no con 500 ni con 202.

Dos bugs que la caja negra dejó pasar porque el lock global devolvía 409 antes
de llegar al use case:

1. `style` era un `str` libre. `DesignStyle(style)` en design_use_cases lanza
   ValueError con un valor desconocido y nadie lo envolvía: pedir style="mural"
   producía un 500 con traceback, no un error de validación.

2. `garment_color` exigía `#RRGGBB` con un patrón que el propio default del
   modelo (`"1A1A1A"`) y el del frontend (`opts.garment_color || '1A1A1A'`)
   violaban. Como Pydantic no valida defaults, el campo omitido pasaba y el
   explícito era rechazado: la UI mandaba siempre la forma equivocada y
   recibía 422 en cada generate. La forma interna del hex NO lleva '#'
   (render_garment hace lstrip("#"), garments.py arma f"#{color}"), así que
   el patrón era al revés de lo que el sistema entero usa.
"""
import pytest
from pydantic import ValidationError

from api.routers.designs import GenerateRequest


def _ok(**kw):
    base = {"book_id": "0494dfbc-97e9-4d47-9c64-0b042f207c5c", "idea_index": 0}
    base.update(kw)
    return GenerateRequest(**base)


@pytest.mark.parametrize("style", [
    "lineart", "vintage", "minimal", "gothic", "psychedelic", "botanical", "brutalist",
])
def test_estilos_validos_pasan(style):
    assert _ok(style=style).style == style


@pytest.mark.parametrize("style", ["mural", "LINEART ", "", "pixel-art", "lineart\n"])
def test_estilos_invalidos_son_422(style):
    with pytest.raises(ValidationError):
        _ok(style=style)


@pytest.mark.parametrize("hexa,esperado", [
    ("1A1A1A", "1A1A1A"),      # forma interna: sin '#', como lo manda la UI
    ("#1A1A1A", "1A1A1A"),     # con '#' se acepta y se normaliza
    ("#1a1a1a", "1A1A1A"),
    ("FFFFFF", "FFFFFF"),
])
def test_color_acepta_ambas_formas_y_normaliza(hexa, esperado):
    assert _ok(garment_color=hexa).garment_color == esperado


def test_color_por_defecto_es_usable_por_el_renderer():
    # El default tiene que pasar la propia validación: si no, el primer
    # generate sin garment_color devolvía 422 por un default inválido.
    req = _ok()
    assert req.garment_color == "1A1A1A"
    assert not req.garment_color.startswith("#")


@pytest.mark.parametrize("malo", ["1A1A1", "#1A1A1A1", "ZZZZZZ", "#GGG", "rojo", ""])
def test_colores_invalidos_son_422(malo):
    with pytest.raises(ValidationError):
        _ok(garment_color=malo)


def test_idea_index_negativo_es_422():
    with pytest.raises(ValidationError):
        _ok(idea_index=-1)


def test_garment_desconocido_es_422():
    with pytest.raises(ValidationError):
        _ok(garment="poncho")


def test_custom_prompt_acotado():
    assert _ok(custom_prompt="x" * 4000).custom_prompt == "x" * 4000
    with pytest.raises(ValidationError):
        _ok(custom_prompt="x" * 4001)


def test_campos_omitidos_usan_defaults_del_contrato():
    req = _ok()
    assert req.garment == "tshirt"
    assert req.style == "lineart"
    assert req.trend_key == ""
    assert req.custom_prompt == ""
    assert req.learned_style_id == ""