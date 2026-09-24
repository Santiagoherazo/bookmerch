"""
front_art — arte independiente para el FRENTE de la prenda (F3 B1).

Cuando el plan de complementos (ComplementPlan.front_design.strategy == CROP)
dice que el frente debe ser un recorte/zoom del render central, esta función
convierte el render completo en el motivo del frente. El reverso sigue usando
el render completo — así las dos caras dejan de ser una copia.

El crop_hint del LLM es un texto libre ("cabeza y hombros del ángel, sin las
alas completas"); como no hay coordenadas reales, se resuelve con heurísticas
de región deterministas (centro por defecto) sobre la palabra del hint.
"""

from __future__ import annotations

import io
import re
from typing import Optional

_REGION_KEYWORDS: dict[str, tuple[str, ...]] = {
    "top":    ("arriba", "superior", "alto", "cabeza", "hombro", "rostro", "cara", "top", "head", "face", "upper"),
    "bottom": ("abajo", "inferior", "bajo", "pies", "base", "bottom", "feet", "lower"),
    "left":   ("izquierda", "lateral izquierdo", "left"),
    "right":  ("derecha", "lateral derecho", "right"),
}


def _fold(s: str) -> str:
    out = ""
    for ch in s.lower():
        if ch in "áàä": out += "a"
        elif ch in "éèë": out += "e"
        elif ch in "íìï": out += "i"
        elif ch in "óòö": out += "o"
        elif ch in "úùü": out += "u"
        else: out += ch
    return out


def parse_crop_region(crop_hint: Optional[str]) -> str:
    """Mini tokenizador del hint del LLM → región centrada. Devuelve
    'top' | 'bottom' | 'left' | 'right' | 'center' (nunca None)."""
    if not crop_hint:
        return "center"
    folded = _fold(str(crop_hint))
    words = re.findall(r"[a-z]+", folded)
    for region, kws in _REGION_KEYWORDS.items():
        if any(w in words or w in folded for w in kws):
            return region
    return "center"


def crop_front_art(
    flux_bytes: bytes,
    crop_hint: Optional[str] = None,
    out_size: int = 1024,
    zoom: float = 0.62,
) -> bytes:
    """Recorta un detalle cuadrado del render central y lo escala a
    out_size×out_size. La región se elige por heurística sobre crop_hint.
    Devuelve PNG."""
    from PIL import Image

    if not (0.1 <= zoom <= 1.0):
        zoom = 0.62

    with Image.open(io.BytesIO(flux_bytes)).convert("RGB") as img:
        w, h = img.size
        side = max(8, round(min(w, h) * zoom))
        region = parse_crop_region(crop_hint)

        cw = max(0, (w - side) // 2)
        ch = max(0, (h - side) // 2)
        if region == "top":
            ch = 0
        elif region == "bottom":
            ch = max(0, h - side)
        elif region == "left":
            cw = 0
        elif region == "right":
            cw = max(0, w - side)

        box = (cw, ch, min(w, cw + side), min(h, ch + side))
        crop = img.crop(box)
        crop = crop.resize((out_size, out_size), Image.LANCZOS)
        buf = io.BytesIO()
        crop.save(buf, format="PNG")
        return buf.getvalue()