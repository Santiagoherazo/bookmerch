"""
Ornamentos deterministas — los componentes gráficos del forjado.

Por qué existe esto
------------------
Los componentes (motivo, borde, esquina, insignia) se pedían a Flux, uno por
componente, y el resultado medido fue: 5 de 6 lienszos en blanco (94–100% de
píxeles blancos, ~0% de tinta), cada costing 134 s, más el OOM de ComfyUI que
mataba el proceso a mitad de la generación y que el worker registraba como un
WARN para después reportar `OK ✓ ComplementPlan`.

Un ornamento geométrico no necesita un modelo de difusión para existir. Se
dibuja, es instantáneo, no puede salir vacío y da el mismo resultado en cada
corrida. Flux se queda con el hero, que es lo único que de verdad lo necesita.

La descripción en texto libre del ComplementPlan (`"Bordado floral en
relieve"`) elige la familia del ornamento, así que pedir "más de otra cosa"
sigue funcionando: cambia el dibujo de verdad, no sólo una palabra.

Todo se dibuja en un lienzo sobreescalado y se reduce con LANCZOS, que es lo
que da el borde liso sin depender de antialias del backend de Pillow. No
toca GPU ni VRAM.
"""

from __future__ import annotations

import hashlib
import math
import re
from typing import List, Optional, Sequence, Tuple

from PIL import Image, ImageDraw, ImageFilter, ImageFont

RGB = Tuple[int, int, int]

SS = 4                      # sobreescalado del lienzo
OUT_SIZE = 1024             # lado del PNG final
MIN_INK_COVERAGE = 0.012    # 1.2% — por debajo de esto el adorno no sirve
VARIANT_MAX_DEG = 11.0      # inclinación máxima que puede agregar la descripción
VARIANT_INSET = 0.90        # margen para que la inclinación no recorte el adorno

#: Fuentes para los roles que llevan texto dentro (numeral, cinta, etiqueta).
#: El usuario pidió letras y textos, no sólo formas: sin esto, una cinta con
#: lema es un rectángulo vacío y el "15 elementos" sería de adornos mudos.
_FONT_FILES = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "C:\\Windows\\Fonts\\arialbd.ttf",
)
_font_cache: dict[int, object] = {}


def _font(px: int):
    """Fuente bold del sistema, cacheada por tamaño. Nunca lanza: si no hay
    ninguna, cae a la de Pillow y el texto sale más chico pero presente."""
    px = max(8, int(px))
    hit = _font_cache.get(px)
    if hit is not None:
        return hit
    font = None
    for path in _FONT_FILES:
        try:
            font = ImageFont.truetype(path, px)
            break
        except (IOError, OSError):
            continue
    if font is None:
        font = ImageFont.load_default()
    _font_cache[px] = font
    return font


def _fit_font(d: ImageDraw.ImageDraw, text: str, max_w: float,
              max_px: int):
    """Elige el mayor tamaño con el que `text` entra en `max_w`."""
    text = (text or "").strip()
    if not text:
        return None, 0
    px = max_px
    while px > 10:
        font = _font(px)
        bb = d.textbbox((0, 0), text, font=font)
        if (bb[2] - bb[0]) <= max_w:
            return font, (bb[2] - bb[0])
        px = int(px * 0.92)
    return _font(10), 0


def _draw_text_centered(d: ImageDraw.ImageDraw, text: str, cx: float, cy: float,
                        max_w: float, max_px: int, ink) -> float:
    """Texto centrado en (cx, cy) que cabe en max_w. Devuelve su ancho."""
    font, wpx = _fit_font(d, text, max_w, max_px)
    if font is None:
        return 0.0
    bb = d.textbbox((0, 0), text, font=font)
    d.text((cx - wpx / 2 - bb[0], cy - (bb[3] - bb[1]) / 2 - bb[1]),
           text, font=font, fill=ink)
    return float(wpx)


# ── color ──────────────────────────────────────────────────────────────────

def parse_hex(value: str) -> Optional[RGB]:
    s = (value or "").strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) != 6:
        return None
    try:
        return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))
    except ValueError:
        return None


def derive_ink_color(
    palette: Sequence[str],
    hero_mean: Optional[RGB] = None,
) -> RGB:
    """Elige un color de tinta real para los ornamentos.

    El ComplementPlan puede traer una paleta inútil: el diseño de prueba traía
    `["#FFFFFF", "#0000"]`, blanco y totalmente transparente. Dibujar con eso
    es dibujar nada, que es exactamente lo que pasaba. Se descartan los colores
    que no pueden leerse sobre una camiseta y, si no queda ninguno, se usa tinta
    oscura con el matiz del arte para que no desentone.
    """
    ink: Optional[RGB] = None
    for raw in palette or ():
        rgb = parse_hex(str(raw))
        if rgb is None:
            continue
        r, g, b = rgb
        lum = 0.299 * r + 0.587 * g + 0.114 * b
        # casi blanco o casi negro absoluto: no sirve de tinta sobre la prenda
        if lum > 228 or lum < 18:
            continue
        ink = rgb
        break

    if ink is not None:
        return ink

    # Sin paleta usable: tinta profunda con el matiz que ya tiene el hero.
    if hero_mean:
        r, g, b = hero_mean
        lum = 0.299 * r + 0.587 * g + 0.114 * b
        k = 42.0 / max(lum, 1.0)
        return (
            max(0, min(255, int(r * k))),
            max(0, min(255, int(g * k))),
            max(0, min(255, int(b * k))),
        )
    return (28, 26, 24)


# ── la descripción elige la familia del adorno ─────────────────────────────

_FLAVORS = (
    ("radiante", ("radiante", "rayo", "rayas", "radio", "sun", "sol", "star",
                  "estrella", "fuerza", "brillo", "aureola")),
    ("floral",   ("floral", "flor", "botan", "plant", "leaf", "hoja", "vine",
                  "vid", "rosa", "ramo", "garden", "jardin", "enredader",
                  "trepad", "ornament", "ornamento", "florido", "relief",
                  "relieve", "bordado")),
    ("geometric",("geometr", "triang", "hexagon", "hexágon", "diamond", "rombo",
                  "crystal", "cristal", "angular", "facet", "mosaic", "malla",
                  "cuadric", "lineal")),
    ("laurel",   ("laurel", "olivo", "oliva", "spray", "corona", "coroona",
                  "laurel wreath", "victoria", "trofeo")),
)

_DEFAULT_FLAVOR = "scroll"


def pick_flavor(description: str) -> str:
    """El texto libre del plan elige la familia del adorno.

    Así "más floral" o "más geométrico" cambia el dibujo de verdad, que es lo
    que hace falta para poder pedir una variante sin rehacer el build entero.
    """
    text = (description or "").lower()
    for name, keys in _FLAVORS:
        if any(k in text for k in keys):
            return name
    return _DEFAULT_FLAVOR


def seed_for(design_id: str, role: str, description: str) -> int:
    """Semilla estable: el mismo componente se dibuja igual en cada corrida."""
    raw = f"{design_id}|{role}|{description}".encode("utf-8")
    return int.from_bytes(hashlib.sha256(raw).digest()[:4], "big")


class _Rng:
    """PRNG propio y mínimo: no depende del estado global de `random`."""

    def __init__(self, seed: int):
        self.s = (seed ^ 0x9E3779B9) & 0xFFFFFFFF or 1

    def next(self) -> int:
        x = self.s
        x ^= (x << 13) & 0xFFFFFFFF
        x ^= x >> 17
        x ^= (x << 5) & 0xFFFFFFFF
        self.s = x & 0xFFFFFFFF
        return self.s

    def uniform(self, a: float, b: float) -> float:
        return a + (b - a) * (self.next() / 0xFFFFFFFF)

    def choice(self, seq):
        return seq[self.next() % len(seq)]


# ── primitivas de dibujo ───────────────────────────────────────────────────

def _spiral(
    cx: float, cy: float, r0: float, r1: float,
    a0: float, a1: float, steps: int = 90,
) -> List[Tuple[float, float]]:
    pts = []
    for i in range(steps + 1):
        t = i / steps
        a = a0 + (a1 - a0) * t
        r = r0 + (r1 - r0) * t
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    return pts


def _arc_pts(
    cx: float, cy: float, rx: float, ry: float,
    a0: float, a1: float, steps: int = 80,
) -> List[Tuple[float, float]]:
    return [
        (cx + rx * math.cos(a0 + (a1 - a0) * i / steps),
         cy + ry * math.sin(a0 + (a1 - a0) * i / steps))
        for i in range(steps + 1)
    ]


def _leaf(draw: ImageDraw.ImageDraw, cx: float, cy: float, ang: float,
          length: float, width: float, ink, w: int) -> None:
    """Hoja lanceolada: dos arcos que se cierran en la punta."""
    tip = (cx + length * math.cos(ang), cy + length * math.sin(ang))
    nx, ny = -math.sin(ang), math.cos(ang)
    a = (cx + nx * width, cy + ny * width)
    b = (cx - nx * width, cy - ny * width)
    draw.line([a, tip, b], fill=ink, width=w, joint="curve")
    draw.line([(cx, cy), tip], fill=ink, width=max(1, w - 1))


def _stroke(draw: ImageDraw.ImageDraw, pts, ink, w: int) -> None:
    if len(pts) >= 2:
        draw.line(pts, fill=ink, width=w, joint="curve")


def _ell(draw: ImageDraw.ImageDraw, cx: float, cy: float, rx: float, ry: float,
         **kw) -> None:
    """Elipse por centro y radios, con la caja normalizada.

    Existe porque dibujar por centro es cómodo pero el signo del lado invierte
    la caja: `d.ellipse` lanza ValueError si x1 < x0. Como `render_ornament`
    cae a un badge cuando un dibujador falla, ese error quedaba invisible —
    la mariposa salía como un emblema y el test de "todos útiles" pasaba igual.
    """
    draw.ellipse([min(cx - rx, cx + rx), min(cy - ry, cy + ry),
                  max(cx - rx, cx + rx), max(cy - ry, cy + ry)], **kw)


# ── familias ───────────────────────────────────────────────────────────────

def _floral(draw, S, rng, ink, w, cx, cy, scale):
    """Tallo curvo con hojas y una flor terminals."""
    for branch in (-1, 1):
        stem = _spiral(cx, cy + scale * 0.45 * branch, scale * 0.05,
                       scale * 0.55, math.pi / 2 * (1 - branch * 0.35),
                       math.pi / 2 * (1 + branch * 0.15), 70)
        _stroke(draw, stem, ink, w)
        for i in range(4, len(stem) - 2, 7):
            px, py = stem[i]
            side = 1 if (i // 7) % 2 == 0 else -1
            _leaf(draw, px, py, rng.uniform(-0.9, 0.9) + side * 0.5,
                  scale * 0.20, scale * 0.055, ink, w)
    # flor central: pétalos alrededor de un disco
    petals = int(rng.choice((6, 8)))
    for k in range(petals):
        a = 2 * math.pi * k / petals + rng.uniform(-0.08, 0.08)
        _leaf(draw, cx, cy, a, scale * 0.34, scale * 0.085, ink, w)
    draw.ellipse([cx - scale * 0.13, cy - scale * 0.13,
                  cx + scale * 0.13, cy + scale * 0.13], outline=ink, width=w)
    draw.ellipse([cx - scale * 0.05, cy - scale * 0.05,
                  cx + scale * 0.05, cy + scale * 0.05], fill=ink)


def _radiant(draw, S, rng, ink, w, cx, cy, scale):
    """Rayo solar: hazes radiales + corona, el motivo de fuerza del diseño."""
    rays = int(rng.choice((12, 16, 20)))
    r_in, r_out = scale * 0.40, scale * 0.92
    long_rays = set(range(0, rays, 3))
    for k in range(rays):
        a = 2 * math.pi * k / rays
        r = r_out if k in long_rays else r_out * 0.66
        _stroke(draw, [(cx + r_in * math.cos(a), cy + r_in * math.sin(a)),
                       (cx + r * math.cos(a), cy + r * math.sin(a))], ink, w)
    draw.ellipse([cx - r_in, cy - r_in, cx + r_in, cy + r_in], outline=ink, width=w)
    draw.ellipse([cx - r_in * 0.62, cy - r_in * 0.62,
                  cx + r_in * 0.62, cy + r_in * 0.62], outline=ink, width=w)
    for k in range(rays):
        a = 2 * math.pi * k / rays
        r0, r1 = r_in * 0.62, r_in * 0.92
        _stroke(draw, [(cx + r0 * math.cos(a), cy + r0 * math.sin(a)),
                       (cx + r1 * math.cos(a), cy + r1 * math.sin(a))],
                ink, max(1, w - 1))


def _geometric(draw, S, rng, ink, w, cx, cy, scale):
    """Rombo facetado con celdas radiales: la lectura geométrica."""
    sides = int(rng.choice((4, 5, 6)))
    outer, inner = scale * 0.92, scale * 0.44
    pts = []
    for k in range(sides * 2):
        a = math.pi * k / sides - math.pi / 2
        r = outer if k % 2 == 0 else inner
        pts.append((cx + r * math.cos(a), cy + r * math.sin(a)))
    draw.polygon(pts, outline=ink)
    _stroke(draw, pts + [pts[0]], ink, w)
    for k in range(sides * 2):
        _stroke(draw, [(cx, cy), pts[k]], ink, max(1, w - 1))
    draw.ellipse([cx - inner * 0.30, cy - inner * 0.30,
                  cx + inner * 0.30, cy + inner * 0.30], outline=ink, width=w)


def _laurel(draw, S, rng, ink, w, cx, cy, scale):
    """Guirnalda: dos ramas curvas con hojas y una cinta."""
    for side in (-1, 1):
        branch = _arc_pts(cx + side * scale * 0.52, cy + scale * 0.30,
                          scale * 0.52, scale * 0.80,
                          math.pi * (0.75 if side < 0 else 0.25),
                          math.pi * (1.35 if side < 0 else -0.35), 70)
        _stroke(draw, branch, ink, w)
        for i in range(6, len(branch) - 3, 5):
            px, py = branch[i]
            _leaf(draw, px, py, math.atan2(py - cy, px - cx) + side * 1.1,
                  scale * 0.22, scale * 0.06, ink, w)
    _stroke(draw, _arc_pts(cx, cy + scale * 0.10, scale * 0.78, scale * 0.50,
                           math.pi * 0.15, math.pi * 0.85, 60), ink, w)


def _scroll(draw, S, rng, ink, w, cx, cy, scale):
    """Voluta clásica: la familia por defecto."""
    for side in (-1, 1):
        for depth in range(3):
            r0 = scale * (0.24 + depth * 0.19)
            a0 = 0.0 if side > 0 else math.pi
            pts = _spiral(cx + side * r0 * 0.55, cy, r0 * 0.16, r0,
                          a0, a0 + side * math.pi * 1.45, 70)
            _stroke(draw, pts, ink, w)
    _stroke(draw, [(cx, cy - scale * 0.92), (cx, cy + scale * 0.92)], ink, w)
    for k in (-1, 1):
        _leaf(draw, cx, cy + k * scale * 0.55,
              -math.pi / 2 if k < 0 else math.pi / 2,
              scale * 0.30, scale * 0.08, ink, w)


_FAMILY = {
    "floral": _floral,
    "radiant": _radiant,
    "geometric": _geometric,
    "laurel": _laurel,
    "scroll": _scroll,
}


# ── roles ──────────────────────────────────────────────────────────────────

def _draw_badge(d: ImageDraw.ImageDraw, S: int, rng, ink, w, flavor, text=""):
    """Insignia compacta: wreath + disco, para esquina o sello."""
    cx = cy = S / 2
    scale = S * 0.40
    draw_ring = [
        _arc_pts(cx, cy, scale * 1.16, scale * 1.16, 0, 2 * math.pi, 110),
    ]
    _stroke(d, draw_ring[0], ink, w)
    _stroke(d, _arc_pts(cx, cy, scale * 1.02, scale * 1.02, 0, 2 * math.pi, 110), ink, w)
    _FAMILY[flavor](d, S, rng, ink, w, cx, cy, scale * 0.72)


def _draw_motif(d: ImageDraw.ImageDraw, S: int, rng, ink, w, flavor, text=""):
    """Motivo secundario, arriba: el adorno va descentrado a propósito."""
    cx, cy = S * 0.50, S * 0.52
    scale = S * 0.34
    _FAMILY[flavor](d, S, rng, ink, w, cx, cy, scale)
    for side in (-1, 1):
        _stroke(d, _arc_pts(cx + side * S * 0.30, cy, S * 0.20, S * 0.20,
                            0, 2 * math.pi, 90), ink, max(1, w - 1))


def _draw_corner(d: ImageDraw.ImageDraw, S: int, rng, ink, w, flavor, text=""):
    """Escuadra en L: filete doble con voluta en el vértice."""
    m = S * 0.14
    arm = S * 0.80
    _stroke(d, [(m, m), (m + arm, m), (m, m + arm)], ink, w + 2)
    _stroke(d, [(m, m + S * 0.05), (m + S * 0.05, m + S * 0.05),
                (m + S * 0.05, m), (m + arm * 0.94, m)], ink, max(1, w - 1))
    _FAMILY[flavor](d, S, rng, ink, w, m + arm * 0.34, m + arm * 0.34, S * 0.20)
    for i in range(1, 5):
        t = m + (arm - m) * i / 5
        _stroke(d, [(t, m), (t, m + S * 0.035)], ink, max(1, w - 1))
        _stroke(d, [(m, t), (m + S * 0.035, t)], ink, max(1, w - 1))


def _draw_border(d: ImageDraw.ImageDraw, S: int, rng, ink, w, flavor, text=""):
    """Filete repeats: banda horizontal con unidades repetidas."""
    mid = S * 0.50
    _stroke(d, [(0, mid - S * 0.11), (S, mid - S * 0.11)], ink, w + 1)
    _stroke(d, [(0, mid + S * 0.11), (S, mid + S * 0.11)], ink, w + 1)
    _stroke(d, [(0, mid - S * 0.075), (S, mid - S * 0.075)], ink, max(1, w - 1))
    _stroke(d, [(0, mid + S * 0.075), (S, mid + S * 0.075)], ink, max(1, w - 1))

    units = 6
    step = S / units
    for k in range(units + 1):
        cx = step * k
        if k % 2 == 0:
            _FAMILY[flavor](d, S, rng, ink, w, cx, mid, step * 0.30)
        else:
            d.ellipse([cx - step * 0.10, mid - step * 0.10,
                       cx + step * 0.10, mid + step * 0.10], outline=ink, width=w)
            d.ellipse([cx - step * 0.045, mid - step * 0.045,
                       cx + step * 0.045, mid + step * 0.045], fill=ink)


# ── roles con materia y letra: los que hacen que la camiseta tenga contenido ──

def _draw_applique(d: ImageDraw.ImageDraw, S: int, rng, ink, w, flavor, text=""):
    """Parche bordado. Mariposa por defecto: es el motivo que nombra la
    referencia medida, y dos alas + cuerpo leen de lejos mejor que un rombo."""
    cx, cy = S * 0.50, S * 0.52
    span = S * 0.42
    for side in (-1, 1):
        # ala superior
        _ell(d, cx + side * span * 0.50, cy - span * 0.34,
             span * 0.50, span * 0.38, outline=ink, width=w + 2)
        # ala inferior, más chica
        _ell(d, cx + side * span * 0.37, cy + span * 0.34,
             span * 0.37, span * 0.44, outline=ink, width=w)
        # nervadura
        _stroke(d, [(cx, cy - span * 0.02),
                    (cx + side * span * 0.80, cy - span * 0.42)], ink, max(1, w - 1))
        _stroke(d, [(cx, cy + span * 0.06),
                    (cx + side * span * 0.56, cy + span * 0.58)], ink, max(1, w - 1))
    # cuerpo y antenas
    d.line([(cx, cy - span * 0.60), (cx, cy + span * 0.70)], fill=ink, width=w + 3)
    for side in (-1, 1):
        _stroke(d, _spiral(cx, cy - span * 0.60, 0, span * 0.30,
                           math.pi * (0.5 if side > 0 else 0.5),
                           math.pi * (1.15 if side > 0 else -0.15), 40),
                ink, max(1, w - 1))
    if text:
        _draw_text_centered(d, text, cx, cy + span * 0.95, S * 0.70, int(S * 0.10), ink)


def _draw_hardware(d: ImageDraw.ImageDraw, S: int, rng, ink, w, flavor, text=""):
    """La cadena en la manga: eslabones reales encadenados, no una rayita."""
    n = int(rng.choice((5, 6, 7)))
    r_out = S * 0.15
    r_in = r_out * 0.62
    pts = _arc_pts(S * 0.50, S * 0.50, S * 0.34, S * 0.20, -0.35, 0.35, 60)
    step = max(1, len(pts) // n)
    for k in range(n):
        cx, cy = pts[min(len(pts) - 1, k * step)]
        _ell(d, cx, cy, r_out, r_in, outline=ink, width=w + 2)
        if k % 2 == 0:
            _ell(d, cx, cy, r_out * 0.42, r_in * 0.42, outline=ink, width=w)
    if text:
        _draw_text_centered(d, text, S * 0.50, S * 0.90, S * 0.80, int(S * 0.09), ink)


def _draw_label(d: ImageDraw.ImageDraw, S: int, rng, ink, w, flavor, text=""):
    """Etiqueta tejida: rectángulo con doble filete, ojuelo y la marca."""
    m = S * 0.10
    x0, y0 = m, S * 0.26
    x1, y1 = S - m, S * 0.74
    d.rounded_rectangle([x0, y0, x1, y1], radius=int(S * 0.03),
                        outline=ink, width=w + 3)
    d.rounded_rectangle([x0 + S * 0.035, y0 + S * 0.035,
                         x1 - S * 0.035, y1 - S * 0.035],
                        radius=int(S * 0.02), outline=ink, width=w)
    # ojuelo de la etiqueta
    ey = (y0 + y1) / 2
    d.ellipse([x0 - S * 0.055, ey - S * 0.035, x0 + S * 0.020, ey + S * 0.035],
              outline=ink, width=w + 1)
    label = (text or "").strip() or "LABEL"
    _draw_text_centered(d, label, (x0 + x1) / 2, ey,
                        (x1 - x0) * 0.74, int(S * 0.15), ink)


def _draw_number(d: ImageDraw.ImageDraw, S: int, rng, ink, w, flavor, text=""):
    """Numeral de season, grande y con contorno: el ancla de la fecha."""
    label = (text or "").strip()
    if not label:
        label = f"{20 + int(rng.uniform(0, 5))}{int(rng.uniform(0, 9))}"
    _draw_text_centered(d, label, S * 0.50, S * 0.50, S * 0.88, int(S * 0.62), ink)
    # filete arriba y abajo: le da caja al número y lo separa del hero
    for cy in (0.12, 0.88):
        _stroke(d, [(S * 0.14, S * cy), (S * 0.86, S * cy)], ink, max(1, w))


def _draw_ribbon(d: ImageDraw.ImageDraw, S: int, rng, ink, w, flavor, text=""):
    """Cinta diagonal con el lema: las dos bandas y el texto entre ellas."""
    tilt = S * 0.055
    pts_top = [(S * 0.02, S * 0.40 + tilt), (S * 0.98, S * 0.30 + tilt),
               (S * 0.98, S * 0.46 + tilt), (S * 0.02, S * 0.56 + tilt)]
    d.polygon(pts_top, fill=ink)
    pts_bot = [(S * 0.02, S * 0.60 + tilt), (S * 0.98, S * 0.50 + tilt),
               (S * 0.98, S * 0.58 + tilt), (S * 0.02, S * 0.68 + tilt)]
    d.polygon(pts_bot, fill=ink)
    # muescas de cola
    for cx in (S * 0.02, S * 0.98):
        _stroke(d, [(cx, S * 0.40 + tilt), (cx, S * 0.68 + tilt)], ink, w + 1)
    label = (text or "").strip() or "BOLDER MOVES"
    # El lema va en el cuerpo de la cinta, del mismo color: al ser la cinta
    # rellena, la única forma de que se lea es superponerlo tal cual, que es
    # lo que hace una serigrafía de una sola tinta.
    _draw_text_centered(d, label, S * 0.50, S * 0.45 + tilt,
                        S * 0.82, int(S * 0.17), ink)


def _draw_splatter(d: ImageDraw.ImageDraw, S: int, rng, ink, w, flavor, text=""):
    """Salpicadura de tinta: la textura que une los huecos del conjunto."""
    n = int(rng.choice((16, 22, 28)))
    for _ in range(n):
        a = rng.uniform(0, 2 * math.pi)
        rad = S * 0.46 * (rng.uniform(0.15, 1.0) ** 0.6)
        cx = S * 0.50 + math.cos(a) * rad
        cy = S * 0.50 + math.sin(a) * rad
        rr = S * rng.uniform(0.010, 0.055)
        if rng.uniform(0, 1) < 0.35:
            d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], fill=ink)
        else:
            d.ellipse([cx - rr, cy - rr, cx + rr, cy + rr], outline=ink, width=w)
        if rng.uniform(0, 1) < 0.18:
            _stroke(d, [(cx, cy), (cx + rng.uniform(-S * 0.10, S * 0.10),
                                   cy + rng.uniform(-S * 0.10, S * 0.10))],
                    ink, max(1, w - 1))
    # anillo central, para que no sea sólo ruido
    d.ellipse([S * 0.30, S * 0.30, S * 0.70, S * 0.70], outline=ink, width=w)


_ROLE_DRAW = {
    "badge": _draw_badge,
    "motif": _draw_motif,
    "corner": _draw_corner,
    "border": _draw_border,
    "applique": _draw_applique,
    "hardware": _draw_hardware,
    "label": _draw_label,
    "number": _draw_number,
    "ribbon": _draw_ribbon,
    "splatter": _draw_splatter,
}

#: Roles que necesitan una cadena de texto para no salir mudos.
TEXT_ROLES = ("number", "ribbon", "label")


# ── API ────────────────────────────────────────────────────────────────────

def aplicar_variante(img: Image.Image, design_id: str, role: str,
                     description: str) -> Image.Image:
    """Inclina el adorno según su descripción.

    Los dibujadores de badge|motif|border|corner son geometría fija: no
    consumen el azar y sólo reaccionan a `pick_flavor`, que es una palabra
    clave entre diez. Con eso "Redibujar este" devolvía el mismo PNG byte a
    byte para 6 de los 14 componentes de un build real, y para los cuatro
    textos de prueba, el de un applique daba siempre el mismo dibujo.

    La variación sale de la misma semilla estable que ya usaba el resto, así
    que la misma descripción sigue dando siempre el mismo adorno: cambia lo
    que el usuario pidió, no el azar entre corridas.
    """
    rng = _Rng(seed_for(design_id, role, description) ^ 0x5EED)
    angulo = rng.uniform(-VARIANT_MAX_DEG, VARIANT_MAX_DEG)
    if abs(angulo) < 0.4:
        return img
    lado = img.width
    marco = Image.new("RGBA", (lado, lado), (0, 0, 0, 0))
    pequeno = img.resize((int(lado * VARIANT_INSET), int(lado * VARIANT_INSET)),
                         Image.LANCZOS)
    marco.paste(pequeno, ((lado - pequeno.width) // 2, (lado - pequeno.height) // 2))
    return marco.rotate(angulo, resample=Image.BICUBIC, expand=False,
                        fillcolor=(0, 0, 0, 0))


def render_ornament(
    role: str,
    description: str = "",
    ink: RGB = (28, 26, 24),
    design_id: str = "",
    size: int = OUT_SIZE,
    text: str = "",
) -> Image.Image:
    """Dibuja un componente en RGBA con fondo transparente.

    `role` es uno de badge|motif|border|corner|applique|hardware|label|number|
    ribbon|splatter. `description` elige la familia del adorno y `text` es lo
    que se estampa dentro de los roles que llevan letra.

    Devuelve siempre una imagen con contenido: si por lo que sea saliera
    vacía, se cae a la familia más simple en vez de devolver un lienzo en
    blanco, que es el fallo que hizo inútil todo esto.
    """
    role = (role or "badge").lower().strip()
    if role not in _ROLE_DRAW:
        # Un rol desconocido es el badge, no "casi el badge": normalizarlo acá
        # y no en el dispatch mantiene Seeds, variante y dibujador de acuerdo,
        # así el fallback produce exactamente el mismo PNG que pedir badge.
        role = "badge"
    draw_fn = _ROLE_DRAW[role]
    flavor = pick_flavor(description)
    text = str(text or "").strip()

    S = size * SS
    canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(canvas)
    rng = _Rng(seed_for(design_id, role, description))

    w = max(2, int(S * 0.0075))
    try:
        draw_fn(d, S, rng, ink + (255,), w, flavor, text)
    except Exception:
        # Un adorno que no se dibuja no puede dejar un cuadro vacío: se
        # reintenta con la familia más simple, que no puede fallar.
        d = ImageDraw.Draw(canvas)
        _draw_badge(d, S, _Rng(1), ink + (255,), w, "scroll")

    img = canvas.resize((size, size), Image.LANCZOS)
    img = img.filter(ImageFilter.SMOOTH)

    if ink_coverage(img) < MIN_INK_COVERAGE:
        big = img.resize((size * SS, size * SS), Image.LANCZOS)
        db = ImageDraw.Draw(big)
        _draw_badge(db, size * SS, _Rng(7), ink + (255,),
                    max(2, int(size * SS * 0.0075)), "radiant")
        img = big.resize((size, size), Image.LANCZOS)

    return aplicar_variante(img, design_id, role, description)


def ink_coverage(img: Image.Image) -> float:
    """Fracción de píxeles con tinta. Sirve para no publicar adornos vacíos."""
    alpha = img.convert("RGBA").getchannel("A")
    hist = alpha.histogram()
    total = sum(hist) or 1
    return sum(hist[24:]) / total


def is_usable(img: Optional[Image.Image]) -> bool:
    """Un componente entra en la composición sólo si tiene tinta de verdad."""
    return img is not None and ink_coverage(img) >= MIN_INK_COVERAGE
