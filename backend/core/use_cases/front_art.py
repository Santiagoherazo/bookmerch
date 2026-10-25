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


def _strip_white(img: "Image.Image", threshold: int = 240) -> "Image.Image":
    """Pone transparentes los píxeles blancos/casi blancos. Misma regla que
    mockup._remove_white_background, replicada acá para no importar el router
    de mockup (el worker no debe depender de api.routers)."""
    from PIL import Image
    import numpy as np

    data = np.array(img.convert("RGBA"))
    r, g, b, a = data[:, :, 0], data[:, :, 1], data[:, :, 2], data[:, :, 3]
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    sat = np.maximum(r, np.maximum(g, b)) - np.minimum(r, np.minimum(g, b))
    white = (lum > threshold) & (sat < 25)
    fade = (lum > threshold - 20) & (lum <= threshold) & (sat < 40)
    alpha = a.copy()
    alpha[white] = 0
    alpha[fade] = np.minimum(alpha[fade], ((threshold - lum[fade]) / 20 * 255).clip(0, 255))
    data[:, :, 3] = alpha
    return Image.fromarray(data.clip(0, 255).astype(np.uint8), "RGBA")


def _content_bbox(img: "Image.Image", pad_ratio: float = 0.02):
    """Caja envolvente del contenido opaco. Si todo es transparente devuelve
    None (el llamador cae al crop centrado)."""
    from PIL import Image
    import numpy as np

    alpha = np.array(img.convert("RGBA"))[:, :, 3]
    mask = alpha > 24
    if not mask.any():
        return None
    rows = np.where(mask.any(axis=1))[0]
    cols = np.where(mask.any(axis=0))[0]
    y0, y1 = int(rows[0]), int(rows[-1])
    x0, x1 = int(cols[0]), int(cols[-1])
    pad = int(round((y1 - y0) * pad_ratio))
    y0 = max(0, y0 - pad)
    y1 = min(img.size[1] - 1, y1 + pad)
    x0 = max(0, x0 - pad)
    x1 = min(img.size[0] - 1, x1 + pad)
    return (x0, y0, x1 + 1, y1 + 1)


def crop_front_art(
    flux_bytes: bytes,
    crop_hint: Optional[str] = None,
    out_size: int = 1024,
    zoom: float = 0.62,
) -> bytes:
    """Recorta un detalle cuadrado del render central y lo escala a
    out_size×out_size. La región se elige por heurística sobre crop_hint.

    FIX frente-opaco: el fondo se remueve ANTES de recortar. Antes se
    recortaba el render en RGB opaco y el compositor tenía que borrar el
    blanco de un cuadrado ya recortado (poco blanco puro, bordes sucios):
    el frente quedaba como un parche gris opaco sobre la prenda. Ahora se
    quita el fondo, se reencuadra sobre la caja del contenido y se guarda
    RGBA — el mismo tratamiento que el reverso.

    Devuelve PNG.
    """
    from PIL import Image

    if not (0.1 <= zoom <= 1.0):
        zoom = 0.62

    with Image.open(io.BytesIO(flux_bytes)).convert("RGB") as raw:
        img = _strip_white(raw)

    bbox = _content_bbox(img)
    if bbox is not None:
        img = img.crop(bbox)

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
    crop = img.crop(box).resize((out_size, out_size), Image.LANCZOS)

    # Recorte al contenido opaco para que el motivo ocupe la hoja entera en
    # vez de arrastrar bordes transparentes que el compositor reduce.
    inner = _content_bbox(crop)
    if inner is not None:
        ib = inner
        iw, ih = ib[2] - ib[0], ib[3] - ib[1]
        if iw >= 16 and ih >= 16 and (iw < out_size * 0.97 or ih < out_size * 0.97):
            square = min(iw, ih)
            x0 = ib[0] + (iw - square) // 2
            y0 = ib[1] + (ih - square) // 2
            crop = crop.crop((x0, y0, x0 + square, y0 + square))
            crop = crop.resize((out_size, out_size), Image.LANCZOS)

    buf = io.BytesIO()
    crop.save(buf, format="PNG")
    return buf.getvalue()