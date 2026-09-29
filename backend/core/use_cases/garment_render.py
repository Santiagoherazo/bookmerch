"""
Render de prendas para los mockups MADWAYS.

Por qué existe este módulo: la prenda se armaba con ImageDraw — un polígono de
14 puntos y líneas de 2 px para los pliegues. Eso no es una prenda, es un
clipart, y por eso se veía horrible. Acá la silueta se construye con curvas
cúbicas y el volumen se resuelve con campos continuos:

  - luz principal    : gradiente direccional
  - volumen/oclusión : distance transform del alpha (borde y costuras)
  - pliegues         : campo de baja frecuencia anisotrópico (vertical)
  - textura de tela  : ruido de alta frecuencia a muy baja amplitud
  - ribete/mostras   : anillos con costuras

Determinista: la semilla sale de (prenda, color), así el mismo mockup sale
siempre igual.
"""
from __future__ import annotations

import hashlib
import math
from typing import Iterable, List, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw
from scipy import ndimage

SS_DEFAULT = 3

Point = Tuple[float, float]


# ── geometría ────────────────────────────────────────────────────────────────

def _bezier(p0: Point, p1: Point, p2: Point, p3: Point, steps: int = 18) -> List[Point]:
    t = np.linspace(0.0, 1.0, steps)[:, None]
    mt = 1.0 - t
    pts = (mt ** 3) * np.array(p0) + 3 * (mt ** 2) * t * np.array(p1) \
        + 3 * mt * (t ** 2) * np.array(p2) + (t ** 3) * np.array(p3)
    return [(float(x), float(y)) for x, y in pts]


def _chain(segments: Sequence[Sequence[Point]], steps: int = 18) -> List[Point]:
    out: List[Point] = []
    for seg in segments:
        curve = _bezier(seg[0], seg[1], seg[2], seg[3], steps)
        out.extend(curve if not out else curve[1:])
    return out


def _tshirt_outline() -> List[Point]:
    """Camiseta ghost-mannequin, vista de frente, manga corta."""
    n_l, n_r = (0.418, 0.112), (0.582, 0.112)
    sh_l, sh_r = (0.283, 0.158), (0.717, 0.158)
    sl_l, sl_r = (0.048, 0.322), (0.952, 0.322)
    cf_l, cf_r = (0.082, 0.462), (0.918, 0.462)
    arm_l, arm_r = (0.328, 0.402), (0.672, 0.402)
    side_l, side_r = (0.306, 0.640), (0.694, 0.640)
    hem_l, hem_r = (0.294, 0.888), (0.706, 0.888)
    return _chain([
        # cuello
        [n_l, (0.432, 0.163), (0.468, 0.176), (0.50, 0.176)],
        [(0.50, 0.176), (0.532, 0.176), (0.568, 0.163), n_r],
        # hombros
        [n_r, (0.628, 0.132), (0.682, 0.140), sh_r],
        # copa de manga derecha
        [sh_r, (0.812, 0.178), (0.916, 0.246), sl_r],
        # puño derecho
        [sl_r, (0.938, 0.372), (0.932, 0.420), cf_r],
        #(axila) -> costado
        [cf_r, (0.812, 0.442), (0.742, 0.410), arm_r],
        [arm_r, (0.700, 0.500), (0.696, 0.570), side_r],
        [side_r, (0.694, 0.740), (0.702, 0.830), hem_r],
        # dobladillo
        [hem_r, (0.640, 0.916), (0.360, 0.916), hem_l],
        [hem_l, (0.298, 0.830), (0.306, 0.740), side_l],
        [side_l, (0.304, 0.570), (0.300, 0.500), arm_l],
        [arm_l, (0.258, 0.410), (0.188, 0.442), cf_l],
        [cf_l, (0.068, 0.420), (0.062, 0.372), sl_l],
        [sl_l, (0.084, 0.246), (0.188, 0.178), sh_l],
        [sh_l, (0.318, 0.140), (0.372, 0.132), n_l],
    ])


def _longsleeve_outline() -> List[Point]:
    n_l, n_r = (0.418, 0.112), (0.582, 0.112)
    sh_l, sh_r = (0.290, 0.158), (0.710, 0.158)
    sl_l, sl_r = (0.072, 0.286), (0.928, 0.286)
    cf_l, cf_r = (0.096, 0.712), (0.904, 0.712)
    arm_l, arm_r = (0.330, 0.398), (0.670, 0.398)
    side_l, side_r = (0.308, 0.640), (0.692, 0.640)
    hem_l, hem_r = (0.298, 0.892), (0.702, 0.892)
    return _chain([
        [n_l, (0.432, 0.163), (0.468, 0.176), (0.50, 0.176)],
        [(0.50, 0.176), (0.532, 0.176), (0.568, 0.163), n_r],
        [n_r, (0.626, 0.132), (0.680, 0.140), sh_r],
        [sh_r, (0.800, 0.176), (0.890, 0.226), sl_r],
        [sl_r, (0.918, 0.400), (0.914, 0.600), cf_r],
        [cf_r, (0.860, 0.700), (0.766, 0.694), (0.700, 0.660)],
        [(0.700, 0.660), (0.690, 0.560), (0.690, 0.480), arm_r],
        [arm_r, (0.688, 0.560), (0.692, 0.740), side_r],
        [side_r, (0.694, 0.820), (0.700, 0.862), hem_r],
        [hem_r, (0.640, 0.918), (0.360, 0.918), hem_l],
        [hem_l, (0.300, 0.862), (0.306, 0.820), side_l],
        [side_l, (0.308, 0.740), (0.312, 0.560), arm_l],
        [arm_l, (0.310, 0.480), (0.310, 0.560), (0.300, 0.660)],
        [(0.300, 0.660), (0.234, 0.694), (0.140, 0.700), cf_l],
        [cf_l, (0.086, 0.600), (0.082, 0.400), sl_l],
        [sl_l, (0.110, 0.226), (0.200, 0.176), sh_l],
        [sh_l, (0.320, 0.140), (0.374, 0.132), n_l],
    ])


def _hoodie_outline() -> List[Point]:
    n_l, n_r = (0.400, 0.140), (0.600, 0.140)
    sh_l, sh_r = (0.272, 0.192), (0.728, 0.192)
    sl_l, sl_r = (0.046, 0.330), (0.954, 0.330)
    cf_l, cf_r = (0.086, 0.744), (0.914, 0.744)
    arm_l, arm_r = (0.318, 0.418), (0.682, 0.418)
    side_l, side_r = (0.296, 0.650), (0.704, 0.650)
    hem_l, hem_r = (0.288, 0.884), (0.712, 0.884)
    return _chain([
        [n_l, (0.418, 0.196), (0.462, 0.212), (0.50, 0.212)],
        [(0.50, 0.212), (0.538, 0.212), (0.582, 0.196), n_r],
        [n_r, (0.646, 0.160), (0.700, 0.170), sh_r],
        [sh_r, (0.816, 0.198), (0.920, 0.262), sl_r],
        [sl_r, (0.936, 0.420), (0.930, 0.640), cf_r],
        [cf_r, (0.856, 0.734), (0.748, 0.726), (0.700, 0.692)],
        [(0.700, 0.692), (0.690, 0.590), (0.690, 0.500), arm_r],
        [arm_r, (0.688, 0.590), (0.692, 0.760), side_r],
        [side_r, (0.694, 0.840), (0.700, 0.876), hem_r],
        [hem_r, (0.640, 0.918), (0.360, 0.918), hem_l],
        [hem_l, (0.300, 0.876), (0.306, 0.840), side_l],
        [side_l, (0.308, 0.760), (0.312, 0.590), arm_l],
        [arm_l, (0.310, 0.500), (0.310, 0.590), (0.300, 0.692)],
        [(0.300, 0.692), (0.252, 0.726), (0.144, 0.734), cf_l],
        [cf_l, (0.070, 0.640), (0.064, 0.420), sl_l],
        [sl_l, (0.080, 0.262), (0.184, 0.198), sh_l],
        [sh_l, (0.300, 0.170), (0.354, 0.160), n_l],
    ])


def _tote_outline() -> List[Point]:
    return _chain([
        [(0.212, 0.208), (0.300, 0.196), (0.400, 0.196), (0.436, 0.212)],
        [(0.436, 0.212), (0.470, 0.226), (0.530, 0.226), (0.564, 0.212)],
        [(0.564, 0.212), (0.600, 0.196), (0.700, 0.196), (0.788, 0.208)],
        [(0.788, 0.208), (0.796, 0.480), (0.798, 0.760), (0.790, 0.900)],
        [(0.790, 0.900), (0.640, 0.918), (0.360, 0.918), (0.210, 0.900)],
        [(0.210, 0.900), (0.202, 0.760), (0.204, 0.480), (0.212, 0.208)],
    ])


def _cap_outline() -> List[Point]:
    return _chain([
        [(0.172, 0.560), (0.150, 0.400), (0.290, 0.250), (0.500, 0.230)],
        [(0.500, 0.230), (0.710, 0.250), (0.850, 0.400), (0.828, 0.560)],
        [(0.828, 0.560), (0.900, 0.606), (0.930, 0.686), (0.880, 0.726)],
        [(0.880, 0.726), (0.700, 0.796), (0.400, 0.800), (0.238, 0.740)],
        [(0.238, 0.740), (0.170, 0.700), (0.120, 0.640), (0.172, 0.560)],
    ])


def _poster_outline() -> List[Point]:
    return _chain([
        [(0.060, 0.060), (0.940, 0.060), (0.940, 0.940), (0.060, 0.940)],
    ])


_OUTLINES = {
    "tshirt": _tshirt_outline,
    "longsleeve": _longsleeve_outline,
    "hoodie": _hoodie_outline,
    "totebag": _tote_outline,
    "cap": _cap_outline,
    "poster": _poster_outline,
}

_NECK = {
    "tshirt": (0.500, 0.196, 0.108, 0.070),
    "longsleeve": (0.500, 0.196, 0.108, 0.070),
    "hoodie": (0.500, 0.222, 0.118, 0.076),
}


# ── máscara ──────────────────────────────────────────────────────────────────

def _seed_for(garment: str, color_hex: str) -> int:
    h = hashlib.sha256(f"{garment}:{color_hex}".encode()).hexdigest()
    return int(h[:8], 16)


def _rasterize(outline: Iterable[Point], size: int, ss: int) -> np.ndarray:
    big = Image.new("L", (size * ss, size * ss), 0)
    ImageDraw.Draw(big).polygon(
        [(x * size * ss, y * size * ss) for x, y in outline], fill=255
    )
    small = big.resize((size, size), Image.LANCZOS)
    return np.asarray(small, dtype=np.float32) / 255.0


def _ellipse_mask(size: int, box: Tuple[float, float, float, float], ss: int) -> np.ndarray:
    big = Image.new("L", (size * ss, size * ss), 0)
    x0, y0, x1, y1 = box
    ImageDraw.Draw(big).ellipse(
        [x0 * size * ss, y0 * size * ss, x1 * size * ss, y1 * size * ss], fill=255
    )
    small = big.resize((size, size), Image.LANCZOS)
    return np.asarray(small, dtype=np.float32) / 255.0


def _band_mask(size: int, y0: float, y1: float, ss: int) -> np.ndarray:
    big = Image.new("L", (size * ss, size * ss), 0)
    ImageDraw.Draw(big).rectangle(
        [0, y0 * size * ss, size * ss, y1 * size * ss], fill=255
    )
    small = big.resize((size, size), Image.LANCZOS)
    return np.asarray(small, dtype=np.float32) / 255.0


def _smooth_noise(shape: Tuple[int, int], sigma: Tuple[float, float], rng: np.random.Generator) -> np.ndarray:
    n = rng.standard_normal(shape).astype(np.float32)
    n = ndimage.gaussian_filter(n, sigma=sigma, mode="reflect")
    s = float(n.std())
    return n / s if s > 1e-6 else n


# ── sombreado ────────────────────────────────────────────────────────────────

def _shade(
    mask: np.ndarray,
    base: np.ndarray,
    size: int,
    rng: np.random.Generator,
    ao_sources: Sequence[np.ndarray] = (),
    ribbed: bool = True,
) -> np.ndarray:
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    nx, ny = xx / size, yy / size

    dist = ndimage.distance_transform_edt(mask > 0.5).astype(np.float32)
    edge_sigma = max(2.0, size * 0.030)

    shade = np.ones((size, size), dtype=np.float32)

    # luz principal, arriba-izquierda
    key = 1.0 + 0.16 * (0.55 - nx) - 0.10 * (ny - 0.30)

    # volumen: el cuerpo se aclara hacia el eje y se apaga contra el borde
    body = 1.0 - 0.30 * np.exp(-dist / edge_sigma)
    side = 1.0 - 0.16 * np.clip(np.abs(nx - 0.50) / 0.50, 0, 1) ** 2.2

    # oclusión local (cuello, axilas, costuras)
    ao = np.ones((size, size), dtype=np.float32)
    for src in ao_sources:
        bleed = ndimage.gaussian_filter(src.astype(np.float32), size * 0.014)
        bleed = np.clip(bleed * 3.2, 0, 1)
        ao *= 1.0 - 0.34 * bleed

    # pliegues: dos octavas anisotrópicas (verticales) + desvanecido en el cuello
    fade = np.clip(dist / (size * 0.06), 0, 1)
    folds = 0.65 * _smooth_noise((size, size), (size * 0.013, size * 0.075), rng) \
        + 0.35 * _smooth_noise((size, size), (size * 0.006, size * 0.028), rng)
    folds = np.clip(folds, -2.2, 2.2) * 0.055 * fade

    # textura de tela
    weave = _smooth_noise((size, size), (0.7, 0.7), rng) * 0.011

    # ribete del cuello: anillos alternos muy finos
    if ribbed and _NECK:
        pass

    shade = key * body * side * ao * (1.0 + folds + weave)
    rgb = np.clip(base[None, None, :] * shade[:, :, None], 0, 255)
    return rgb


def _neck_ao(size: int, garment: str, ss: int) -> np.ndarray:
    spec = _NECK.get(garment)
    if not spec:
        return np.zeros((size, size), dtype=np.float32)
    cx, cy, rx, ry = spec
    return _ellipse_mask(size, (cx - rx, cy - ry, cx + rx, cy + ry), ss)


def _detail_masks(size: int, garment: str, ss: int):
    """Devuelve (ao_sources, rib_sources, punches)."""
    ao: List[np.ndarray] = []
    ribs: List[np.ndarray] = []
    punches: List[np.ndarray] = []

    if garment in ("tshirt", "longsleeve", "hoodie"):
        punches.append(_neck_ao(size, garment, ss))
        ao.append(_neck_ao(size, garment, ss))
        for cx in (0.328, 0.672):
            ao.append(_ellipse_mask(size, (cx - 0.075, 0.372, cx + 0.075, 0.452), ss))
        ao.append(_band_mask(size, 0.868, 0.888, ss))
        if garment in ("longsleeve", "hoodie"):
            for cx in (0.090, 0.910):
                ao.append(_band_mask(size, 0, 0, ss) * 0)
                ribs.append(_ellipse_mask(size, (cx - 0.11, 0.690, cx + 0.11, 0.760), ss))
        if garment == "hoodie":
            ao.append(_ellipse_mask(size, (0.30, 0.052, 0.70, 0.30), ss))
            ao.append(_band_mask(size, 0.60, 0.755, ss))
    elif garment == "totebag":
        for cx in (0.34, 0.66):
            ribs.append(_ellipse_mask(size, (cx - 0.115, 0.055, cx + 0.115, 0.245), ss))
    return ao, ribs, punches


def _rib_pattern(size: int, src: np.ndarray) -> np.ndarray:
    """Anillos finos dentro de la máscara src → costuras/ribetes."""
    inside = src > 0.02
    if not inside.any():
        return np.zeros((size, size), dtype=np.float32)
    band = ndimage.gaussian_filter(src, 1.0) - ndimage.gaussian_filter(src, 3.0)
    return np.clip(band * 6.0, -1, 1) * inside


# ── API ──────────────────────────────────────────────────────────────────────

def render_garment(garment: str, color_hex: str, size: int, ss: int = SS_DEFAULT) -> Image.Image:
    """Renderiza la prenda en RGBA con volumen, pliegues y textura."""
    from PIL import ImageFilter

    hexs = color_hex.lstrip("#")
    base = np.array(
        [int(hexs[0:2], 16), int(hexs[2:4], 16), int(hexs[4:6], 16)], dtype=np.float32
    )
    builder = _OUTLINES.get(garment, _tshirt_outline)
    outline = builder()

    mask = _rasterize(outline, size, ss)
    ao_src, rib_src, punches = _detail_masks(size, garment, ss)

    for p in punches:
        mask = np.clip(mask - p, 0.0, 1.0)

    rng = np.random.default_rng(_seed_for(garment, color_hex))
    rgb = _shade(mask, base, size, rng, ao_sources=ao_src)

    rib = np.zeros((size, size), dtype=np.float32)
    for src in rib_src:
        rib += _rib_pattern(size, src)
    if np.abs(rib).max() > 1e-6:
        rgb = np.clip(rgb * (1.0 + 0.05 * np.clip(rib, -1, 1))[:, :, None], 0, 255)

    alpha = np.clip(mask, 0, 1)
    layer = Image.fromarray(
        np.dstack([rgb, alpha * 255.0]).astype(np.uint8), mode="RGBA"
    )

    shadow = _drop_shadow(alpha, size)
    out = Image.alpha_composite(shadow, layer)
    return out


def _drop_shadow(alpha: np.ndarray, size: int) -> Image.Image:
    from PIL import ImageFilter

    a = Image.fromarray((np.clip(alpha, 0, 1) * 255).astype(np.uint8), mode="L")
    off = max(1, int(size * 0.010))
    wide = a.filter(ImageFilter.GaussianBlur(size * 0.022))
    tight = a.filter(ImageFilter.GaussianBlur(size * 0.006))
    canvas = Image.new("L", (size, size), 0)
    canvas.paste(wide, (off, off + max(1, int(size * 0.006))), wide)
    canvas.paste(tight, (off, off), tight)
    arr = np.asarray(canvas, dtype=np.float32) / 255.0
    arr = np.clip(arr * 0.62, 0, 1)
    rgba = np.zeros((size, size, 4), dtype=np.uint8)
    rgba[..., 3] = (arr * 255).astype(np.uint8)
    return Image.fromarray(rgba, mode="RGBA")
