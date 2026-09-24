"""Tests FASE 3 — mockup MADWAYS (posiciones DTG + espejo + puerta de verdad).

Cobertura:
  - Normalización legado → nombres F3 (back_center→center_chest, ...).
  - Restricciones por prenda y resolución de posiciones no elegibles.
  - `_place_artwork` con mirror= flip_x (equivalencia con flip previo).
  - Las 6 posiciones × prendas válidas renderizan sin error y dentro del canvas.
  - Tech pack: cada posición F3 mapea a una zona de PRINT_ZONES con landmark.

Run: python -m pytest tests/test_mockup.py -v
"""

import io

import pytest
from PIL import Image

from api.routers.mockup import (
    F3_POSITIONS,
    F3_POSITION_ZONE,
    _ALLOWED_POSITIONS,
    _art_source,
    _normalize_position,
    _place_artwork,
    _position_allowed,
    _resolve_position,
    compose_madways_mockup,
)
from core.domain.design_blueprint import PRINT_ZONES


# ── helpers ─────────────────────────────────────────────────────────────────

def _asimetrica(size: int = 64) -> "Image.Image":
    """Artwork con un bloque rojo SOLO en la mitad izquierda (no simétrico)."""
    img = Image.new("RGBA", (size, size), (255, 255, 255, 255))
    dr = img.load()
    for y in range(size // 3, 2 * size // 3):
        for x in range(size // 10, size // 3):
            dr[x, y] = (200, 0, 0, 255)
    return img


def _tiene_rojo_izquierda(img: "Image.Image") -> bool:
    """¿Hay rojo en el cuarto izquierdo del canvas colocado?"""
    w, _h = img.size
    from collections import Counter
    c = Counter()
    px = img.load()
    for y in range(_h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a > 100 and r > 120 and g < 60 and b < 60:
                c["left" if x < w // 2 else "right"] += 1
    return c["left"] > c["right"] * 5


# ── normalización de posiciones ─────────────────────────────────────────────

def test_normaliza_legado_a_f3():
    assert _normalize_position("back_center") == "center_chest"
    assert _normalize_position("chest_left") == "left_chest"
    assert _normalize_position("center") == "center_chest"
    assert _normalize_position("full_back") == "full_back"


def test_side_front_usa_front_art_cuando_existe():
    # F3 B1: frente independiente con front_art; sin él cae al arte completo.
    assert _art_source("a.png", "front.png", "front") == "front.png"
    assert _art_source("a.png", None, "front") == "a.png"
    assert _art_source("a.png", "front.png", "back") == "a.png"
    assert _art_source(None, None, "front") is None


def test_posiciones_f3_completas_y_mapeo_zona():
    assert set(F3_POSITIONS) == {
        "center_chest", "left_chest", "full_back", "back_upper", "sleeve_left", "hem_bottom",
    }
    for pos in F3_POSITIONS:
        assert F3_POSITION_ZONE[pos] in PRINT_ZONES, f"{pos} sin zona"


def test_restricciones_por_prenda():
    assert _position_allowed("sleeve_left", "tshirt")
    assert _position_allowed("full_back", "totebag")
    assert not _position_allowed("sleeve_left", "totebag")
    assert not _position_allowed("hem_bottom", "cap")


def test_resolucion_no_elegible_cae_al_default_de_lado():
    # totebag no tiene manga → cae a pecho central
    assert _resolve_position("sleeve_left", "totebag") == "center_chest"
    # cap no tiene bajo → cae al default de frente
    assert _resolve_position("hem_bottom", "cap") == "center_chest"


# ── _place_artwork: espejo ──────────────────────────────────────────────────

def test_mirror_equivale_a_flip_previo():
    art = _asimetrica()
    a = _place_artwork(art, 200, "center_chest", "tshirt", mirror=True)[0]
    b = _place_artwork(art.transpose(Image.FLIP_LEFT_RIGHT), 200, "center_chest", "tshirt", mirror=False)[0]
    assert a.tobytes() == b.tobytes()


def test_mirror_voltea_el_contenido():
    placed_normal = _place_artwork(_asimetrica(), 240, "center_chest", "tshirt", mirror=False)[0]
    placed_mirror = _place_artwork(_asimetrica(), 240, "center_chest", "tshirt", mirror=True)[0]
    assert _tiene_rojo_izquierda(placed_normal)
    assert _tiene_rojo_izquierda(placed_mirror) is False


# ── render 6 posiciones × prendas válidas ───────────────────────────────────

@pytest.mark.parametrize("garment", ["tshirt", "hoodie", "longsleeve", "totebag", "cap", "poster"])
def test_posiciones_renderizan_en_canvas(garment):
    art = _asimetrica(80)
    for pos in F3_POSITIONS:
        if not _position_allowed(pos, garment):
            continue
        placed, (x_off, y_off) = _place_artwork(art, 300, pos, garment)
        assert placed.size == (300, 300)
        assert 0 <= x_off < 300 and 0 <= y_off < 300


def test_compose_madways_mockup_con_mirror_devuelve_png():
    buf = io.BytesIO()
    _asimetrica(80).save(buf, format="PNG")
    buf.seek(0)
    png = compose_madways_mockup(
        design_path=io.BytesIO(buf.getvalue()),
        color_hex="1A1A1A",
        garment="tshirt",
        position="sleeve_left",
        canvas_size=300,
        mirror=True,
    )
    assert png[:8] == b"\x89PNG\r\n\x1a\n"


def test_hem_bottom_techpack_landmark_desde_cuello():
    zone = PRINT_ZONES["hem_bottom"]
    assert zone.ref_from_neck_cm == 42.0
    assert zone.width_cm == 32.0
    assert zone.height_cm == 10.0