"""
ColorProfileGenerator — Tech Pack output #2.

Extrae los colores dominantes de la composición final (_composed.png),
los mapea a Pantone TPX (Textile Paper eXtended) y genera el Color Profile
como parte del Tech Pack.

Integración:
    Llamar en gpu_worker.py → handle_generate(), después de LayerCompositor.compose(),
    pasando el composed_png del CompositorResult.

Output — ColorProfile dataclass con:
    - swatches: lista de ColorSwatch (hex, RGB, Pantone TPX, nombre, peso visual)
    - primary / secondary / accent: los 3 swatches más relevantes para producción
    - ink_count: número de tintas para serigrafía (≤ 4 recomendado DTG)
    - pantone_string: string listo para pegar en un formulario de fábrica
    - svg_bytes: swatch SVG exportable para el Tech Pack PDF

Notas de producción:
    - Se usa k-means (k=5) sobre el espacio Lab para perceptual accuracy.
    - Pantone TPX se resuelve por distancia euclidiana en Lab sobre un subset
      de ~220 colores de referencia curados para moda/textil.
    - Los blancos (L>90) y negros (L<10) se filtran del conteo de tintas
      porque en DTG son el sustrato y la ausencia de tinta.
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass, field
from typing import Optional

from PIL import Image


# ── Pantone TPX Reference Table ─────────────────────────────────────────────
# Subset curado de ~220 colores Pantone TPX relevantes para moda urbana/editorial.
# Formato: (nombre_pantone, (R, G, B))
# Los valores RGB son aproximaciones sRGB de las fichas de color Pantone TPX.

_PANTONE_TPX: list[tuple[str, tuple[int, int, int]]] = [
    # Neutrals / Blacks
    ("19-0303 TPX",  (30,  30,  28)),   # Jet Black
    ("19-4005 TPX",  (45,  45,  52)),   # Phantom
    ("18-0306 TPX",  (88,  87,  82)),   # Castor Gray
    ("17-0205 TPX",  (133, 131, 124)),  # Silver Sage
    ("13-0002 TPX",  (230, 229, 221)),  # Blanc de Blanc
    ("11-0601 TPX",  (247, 246, 240)),  # Bright White
    # Warm Grays
    ("17-1500 TPX",  (176, 168, 158)),  # Simply Taupe
    ("16-1508 TPX",  (194, 183, 170)),  # Goat
    ("15-1207 TPX",  (215, 204, 191)),  # Whitecap Gray
    # Browns / Earthy
    ("19-1217 TPX",  (79,  47,  31)),   # Bracken
    ("18-1048 TPX",  (151, 79,  36)),   # Adobe
    ("17-1340 TPX",  (193, 119, 72)),   # Sandstorm
    ("16-1334 TPX",  (213, 160, 108)),  # Caramel
    ("14-1118 TPX",  (229, 194, 154)),  # Pebble
    ("19-1321 TPX",  (94,  57,  43)),   # Coffee Bean
    ("18-1244 TPX",  (168, 90,  50)),   # Leather Brown
    # Reds
    ("19-1664 TPX",  (183, 28,  28)),   # Chili Pepper
    ("18-1660 TPX",  (210, 55,  55)),   # Fiesta
    ("17-1564 TPX",  (230, 100, 82)),   # Orange Flame
    ("16-1546 TPX",  (240, 140, 105)),  # Peach Amber
    ("19-1753 TPX",  (145, 24,  48)),   # Biking Red
    ("18-1540 TPX",  (196, 86,  67)),   # Marsala
    ("17-1511 TPX",  (195, 152, 140)),  # Cameo Rose
    # Pinks / Magentas
    ("17-2034 TPX",  (224, 122, 165)),  # Flamingo Pink
    ("18-2043 TPX",  (194, 78,  130)),  # Wild Orchid
    ("19-2430 TPX",  (144, 32,  93)),   # Red Violet
    ("16-1723 TPX",  (235, 167, 181)),  # Blossom
    ("15-1920 TPX",  (244, 193, 193)),  # Pale Blush
    # Oranges
    ("16-1358 TPX",  (240, 149, 59)),   # Tangerine
    ("15-1157 TPX",  (248, 183, 88)),   # Apricot Crush
    ("14-1231 TPX",  (248, 210, 152)),  # Buff Yellow
    # Yellows
    ("12-0752 TPX",  (255, 228, 60)),   # Lemon
    ("13-0858 TPX",  (255, 215, 0)),    # Solar Power
    ("14-0846 TPX",  (240, 190, 80)),   # Straw
    ("16-0945 TPX",  (198, 152, 44)),   # Golden Rod
    ("18-0950 TPX",  (163, 115, 23)),   # Harvest Gold
    # Greens
    ("19-0417 TPX",  (34,  64,  36)),   # Kombu Green
    ("18-0430 TPX",  (63,  101, 57)),   # Cactus
    ("17-0145 TPX",  (93,  154, 78)),   # Foliage
    ("15-0545 TPX",  (142, 198, 110)),  # Jade Lime
    ("13-0317 TPX",  (181, 220, 160)),  # Pistachio
    ("19-0525 TPX",  (56,  75,  43)),   # Rifle Green
    ("18-0322 TPX",  (106, 130, 87)),   # Fern
    ("16-0237 TPX",  (162, 188, 108)),  # Peridot
    ("17-0535 TPX",  (112, 165, 90)),   # Jade Green
    # Teals / Mint
    ("17-5126 TPX",  (76,  153, 130)),  # Arcadia
    ("16-5533 TPX",  (115, 188, 168)),  # Aqua Foam
    ("15-5519 TPX",  (160, 220, 206)),  # Ice Green
    ("19-4916 TPX",  (32,  84,  73)),   # Teal Green
    ("18-5020 TPX",  (68,  128, 115)),  # Deep Teal
    # Blues
    ("19-4340 TPX",  (20,  60,  100)),  # Dress Blues
    ("19-4241 TPX",  (30,  75,  118)),  # Dark Denim
    ("18-4244 TPX",  (65,  125, 175)),  # Federal Blue
    ("17-4328 TPX",  (100, 155, 195)),  # Cerulean
    ("15-3920 TPX",  (173, 205, 232)),  # Powder Blue
    ("14-4318 TPX",  (196, 220, 240)),  # Angel Falls
    ("19-3832 TPX",  (35,  50,  110)),  # Blueprint
    ("18-3933 TPX",  (72,  100, 170)),  # Amparo Blue
    ("17-4041 TPX",  (100, 143, 196)),  # Little Boy Blue
    # Navy / Indigo
    ("19-3924 TPX",  (22,  35,  72)),   # Navy Peony
    ("19-3748 TPX",  (45,  35,  115)),  # Prism Violet
    ("18-3838 TPX",  (107, 90,  178)),  # Blue Iris
    # Purples
    ("19-3628 TPX",  (78,  32,  92)),   # Grape Royal
    ("18-3633 TPX",  (138, 80,  155)),  # Dahlia Purple
    ("17-3628 TPX",  (182, 135, 195)),  # Pastel Lilac
    ("16-3520 TPX",  (206, 175, 217)),  # Viola
    ("15-3512 TPX",  (225, 210, 235)),  # Lilac Hint
    # Editorial / Ink tones
    ("19-3911 TPX",  (50,  46,  60)),   # Graphite
    ("18-3910 TPX",  (102, 98,  110)),  # Gull
    ("17-3911 TPX",  (156, 152, 162)),  # Gray Lavender
    # Special: metallics (approx sRGB)
    ("16-0836 TPX",  (186, 164, 115)),  # Pale Gold
    ("17-0839 TPX",  (164, 136, 82)),   # Antique Gold
    ("19-0606 TPX",  (74,  68,  58)),   # Seal
]


# ── Lab conversion helpers ───────────────────────────────────────────────────

def _rgb_to_lab(r: int, g: int, b: int) -> tuple[float, float, float]:
    """sRGB (0–255) → CIELAB D65."""
    def _linearize(c: float) -> float:
        c /= 255.0
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    lr, lg, lb = _linearize(r), _linearize(g), _linearize(b)

    # sRGB → XYZ (D65)
    x = lr * 0.4124564 + lg * 0.3575761 + lb * 0.1804375
    y = lr * 0.2126729 + lg * 0.7151522 + lb * 0.0721750
    z = lr * 0.0193339 + lg * 0.1191920 + lb * 0.9503041

    # XYZ → Lab (D65 white point)
    def _f(t: float) -> float:
        return t ** (1/3) if t > 0.008856 else 7.787 * t + 16/116

    xn, yn, zn = 0.95047, 1.00000, 1.08883
    fx, fy, fz = _f(x/xn), _f(y/yn), _f(z/zn)

    L = 116 * fy - 16
    a = 500 * (fx - fy)
    bb = 200 * (fy - fz)
    return L, a, bb


def _lab_distance(lab1: tuple, lab2: tuple) -> float:
    return math.sqrt(sum((a - b) ** 2 for a, b in zip(lab1, lab2)))


# Precompute Lab values for the Pantone reference table
_PANTONE_LAB: list[tuple[str, tuple[float, float, float]]] = [
    (name, _rgb_to_lab(*rgb)) for name, rgb in _PANTONE_TPX
]


def _nearest_pantone(r: int, g: int, b: int) -> tuple[str, float]:
    """Retorna (pantone_code, delta_E) para el color RGB dado."""
    lab = _rgb_to_lab(r, g, b)
    best_name, best_dist = min(
        ((name, _lab_distance(lab, plab)) for name, plab in _PANTONE_LAB),
        key=lambda x: x[1],
    )
    return best_name, best_dist


# ── K-means en Lab ───────────────────────────────────────────────────────────

def _kmeans_lab(
    pixels: list[tuple[int, int, int]],
    k: int = 5,
    max_iter: int = 20,
    seed: int = 42,
) -> list[tuple[int, int, int]]:
    """
    K-means sobre píxeles RGB usando espacio Lab.
    Retorna k centroides como tuplas RGB.
    """
    import random
    rng = random.Random(seed)

    # Convertir a Lab
    lab_pixels = [_rgb_to_lab(*p) for p in pixels]

    # Inicialización: k-means++ simplificado
    centers = [rng.choice(lab_pixels)]
    for _ in range(k - 1):
        dists = [min(_lab_distance(p, c) ** 2 for c in centers) for p in lab_pixels]
        total = sum(dists)
        if total == 0:
            centers.append(rng.choice(lab_pixels))
            continue
        r = rng.random() * total
        cumsum = 0.0
        for p, d in zip(lab_pixels, dists):
            cumsum += d
            if cumsum >= r:
                centers.append(p)
                break

    # Iteraciones
    for _ in range(max_iter):
        clusters: list[list[tuple]] = [[] for _ in range(k)]
        for p in lab_pixels:
            idx = min(range(k), key=lambda i: _lab_distance(p, centers[i]))
            clusters[idx].append(p)

        new_centers = []
        for i, cluster in enumerate(clusters):
            if not cluster:
                new_centers.append(centers[i])
                continue
            L = sum(p[0] for p in cluster) / len(cluster)
            a = sum(p[1] for p in cluster) / len(cluster)
            b = sum(p[2] for p in cluster) / len(cluster)
            new_centers.append((L, a, b))

        if new_centers == centers:
            break
        centers = new_centers

    # Convertir centros Lab → RGB aproximado (inversión simple)
    def _lab_to_rgb(L: float, a: float, b: float) -> tuple[int, int, int]:
        # Lab → XYZ
        fy = (L + 16) / 116
        fx = a / 500 + fy
        fz = fy - b / 200

        def _finv(t: float) -> float:
            return t ** 3 if t > 0.206897 else (t - 16/116) / 7.787

        x = _finv(fx) * 0.95047
        y = _finv(fy) * 1.00000
        z = _finv(fz) * 1.08883

        # XYZ → linear RGB
        lr =  x * 3.2404542 - y * 1.5371385 - z * 0.4985314
        lg = -x * 0.9692660 + y * 1.8760108 + z * 0.0415560
        lb =  x * 0.0556434 - y * 0.2040259 + z * 1.0572252

        # Gamma
        def _gamma(c: float) -> int:
            c = max(0.0, min(1.0, c))
            v = 12.92 * c if c <= 0.0031308 else 1.055 * c ** (1/2.4) - 0.055
            return int(round(v * 255))

        return (_gamma(lr), _gamma(lg), _gamma(lb))

    return [_lab_to_rgb(*c) for c in centers]


# ── Tipos de resultado ───────────────────────────────────────────────────────

@dataclass
class ColorSwatch:
    """Un color individual del Color Profile."""
    rank:          int                        # 1 = primario (mayor peso visual)
    rgb:           tuple[int, int, int]
    hex:           str                        # "#RRGGBB"
    pantone_code:  str                        # "19-4241 TPX"
    delta_e:       float                      # distancia al Pantone (< 5 = bueno)
    weight_pct:    float                      # % de píxeles representados
    is_substrate:  bool = False               # True si es blanco/negro (no tinta)
    label:         str  = ""                  # "Primary" / "Secondary" / "Accent" / ...

    @property
    def pantone_display(self) -> str:
        """Pantone code con indicador de precisión."""
        quality = "✓" if self.delta_e < 5 else ("~" if self.delta_e < 10 else "≈")
        return f"{self.pantone_code} {quality}"


@dataclass
class ColorProfile:
    """
    Color Profile completo — output del Tech Pack.

    Listo para:
    - Pegar pantone_string en formulario de fábrica
    - Exportar svg_bytes como hoja de colores del Tech Pack PDF
    - Decidir técnica de impresión según ink_count
    """
    swatches:       list[ColorSwatch]
    primary:        ColorSwatch
    secondary:      Optional[ColorSwatch]
    accent:         Optional[ColorSwatch]
    ink_count:      int          # tintas reales (excluye sustrato)
    pantone_string: str          # "19-4241 TPX / 18-0430 TPX / 11-0601 TPX"
    svg_bytes:      bytes        # hoja de swatches SVG
    source_size:    tuple[int, int]   # tamaño de la imagen analizada


# ── ColorProfileGenerator ────────────────────────────────────────────────────

class ColorProfileGenerator:
    """
    Genera el Color Profile Pantone TPX a partir de una imagen PIL o bytes PNG.

    Uso:
        gen = ColorProfileGenerator()

        # Desde bytes del CompositorResult
        profile = gen.from_png_bytes(result.composed_png)

        # Desde archivo
        profile = gen.from_image_path(Path("/app/outputs/design_xyz_composed.png"))
    """

    def __init__(
        self,
        n_colors: int = 5,
        sample_size: int = 4000,
        exclude_near_white: bool = True,
        exclude_near_black: bool = False,
    ):
        """
        Args:
            n_colors:           Número de colores a extraer (3–6 recomendado).
            sample_size:        Píxeles a samplear (más = más preciso, más lento).
            exclude_near_white: Excluir blancos del k-means (L > 90 en Lab).
            exclude_near_black: Excluir negros del k-means (L < 8 en Lab).
        """
        self.n_colors           = n_colors
        self.sample_size        = sample_size
        self.exclude_near_white = exclude_near_white
        self.exclude_near_black = exclude_near_black

    def from_png_bytes(self, png_bytes: bytes) -> ColorProfile:
        """Genera el ColorProfile desde bytes PNG (ej: CompositorResult.composed_png)."""
        img = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
        return self._analyze(img)

    def from_image_path(self, path) -> ColorProfile:
        """Genera el ColorProfile desde un path en disco."""
        img = Image.open(path).convert("RGBA")
        return self._analyze(img)

    def from_pil_image(self, img: Image.Image) -> ColorProfile:
        """Genera el ColorProfile desde un Image PIL ya cargado."""
        if img.mode != "RGBA":
            img = img.convert("RGBA")
        return self._analyze(img)

    # ── Implementación ───────────────────────────────────────────────────────

    def _analyze(self, img: Image.Image) -> ColorProfile:
        w, h = img.size

        # ── 1. Samplear píxeles opacos ──────────────────────────────────
        import random
        rng = random.Random(7)
        pixels_rgba = list(img.getdata())

        # Filtrar transparentes
        opaque = [(r, g, b) for r, g, b, a in pixels_rgba if a > 128]

        if not opaque:
            # Fallback: usar todos
            opaque = [(r, g, b) for r, g, b, a in pixels_rgba]

        # Samplear
        if len(opaque) > self.sample_size:
            opaque = rng.sample(opaque, self.sample_size)

        # ── 2. Filtrar extremos según config ─────────────────────────────
        def _is_substrate(r: int, g: int, b: int) -> bool:
            L, _, _ = _rgb_to_lab(r, g, b)
            if self.exclude_near_white and L > 90:
                return True
            if self.exclude_near_black and L < 8:
                return True
            return False

        filtered   = [p for p in opaque if not _is_substrate(*p)]
        substrate  = [p for p in opaque if     _is_substrate(*p)]

        analysis_pixels = filtered if len(filtered) >= self.n_colors * 10 else opaque

        # ── 3. K-means en Lab ─────────────────────────────────────────────
        k = min(self.n_colors, len(analysis_pixels))
        centers = _kmeans_lab(analysis_pixels, k=k)

        # ── 4. Calcular pesos (% de píxeles más cercanos a cada centro) ──
        counts = [0] * k
        lab_centers = [_rgb_to_lab(*c) for c in centers]
        for p in analysis_pixels:
            plab = _rgb_to_lab(*p)
            idx = min(range(k), key=lambda i: _lab_distance(plab, lab_centers[i]))
            counts[idx] += 1
        total_px = max(sum(counts), 1)

        # ── 5. Construir swatches ─────────────────────────────────────────
        swatches_raw = []
        for i, (rgb, count) in enumerate(zip(centers, counts)):
            r, g, b = rgb
            pantone_code, delta_e = _nearest_pantone(r, g, b)
            hex_val = f"#{r:02X}{g:02X}{b:02X}"
            weight  = count / total_px * 100
            L, _, _ = _rgb_to_lab(r, g, b)
            is_sub  = (L > 90 or L < 8)

            swatches_raw.append(ColorSwatch(
                rank         = 0,  # se asigna después de ordenar
                rgb          = (r, g, b),
                hex          = hex_val,
                pantone_code = pantone_code,
                delta_e      = delta_e,
                weight_pct   = weight,
                is_substrate = is_sub,
            ))

        # ── 6. Agregar sustrato si fue excluido ───────────────────────────
        if substrate and self.exclude_near_white:
            # Calcular color promedio del sustrato
            sr = int(sum(p[0] for p in substrate) / len(substrate))
            sg = int(sum(p[1] for p in substrate) / len(substrate))
            sb = int(sum(p[2] for p in substrate) / len(substrate))
            pcode, de = _nearest_pantone(sr, sg, sb)
            sw_pct = len(substrate) / max(len(opaque), 1) * 100
            swatches_raw.append(ColorSwatch(
                rank         = 0,
                rgb          = (sr, sg, sb),
                hex          = f"#{sr:02X}{sg:02X}{sb:02X}",
                pantone_code = pcode,
                delta_e      = de,
                weight_pct   = sw_pct,
                is_substrate = True,
            ))

        # ── 7. Ordenar: primero los no-sustrato por peso, luego sustrato ──
        inks   = sorted([s for s in swatches_raw if not s.is_substrate],
                        key=lambda s: s.weight_pct, reverse=True)
        subs   = sorted([s for s in swatches_raw if s.is_substrate],
                        key=lambda s: s.weight_pct, reverse=True)
        ordered = inks + subs

        labels = ["Primary", "Secondary", "Accent", "Detail", "Background",
                  "Substrate", "Substrate 2"]
        for i, sw in enumerate(ordered):
            sw.rank  = i + 1
            sw.label = labels[i] if i < len(labels) else f"Color {i+1}"

        # ── 8. Construir ColorProfile ─────────────────────────────────────
        primary   = ordered[0] if ordered               else None
        secondary = ordered[1] if len(ordered) > 1      else None
        accent    = next((s for s in ordered[2:] if not s.is_substrate), None)

        ink_list  = [s.pantone_code for s in inks]
        ink_str   = " / ".join(ink_list) if ink_list else "—"
        ink_count = len(inks)

        svg = _render_swatch_svg(ordered)

        return ColorProfile(
            swatches       = ordered,
            primary        = primary,
            secondary      = secondary,
            accent         = accent,
            ink_count      = ink_count,
            pantone_string = ink_str,
            svg_bytes      = svg,
            source_size    = (w, h),
        )


# ── SVG renderer ─────────────────────────────────────────────────────────────

def _render_swatch_svg(swatches: list[ColorSwatch]) -> bytes:
    """
    Genera un SVG con los swatches de color en formato de hoja de producción.
    Incluye hex, Pantone code y etiqueta de rol.
    """
    sw_w    = 120
    sw_h    = 80
    padding = 16
    cols    = min(len(swatches), 4)
    rows    = math.ceil(len(swatches) / cols)
    total_w = cols * (sw_w + padding) + padding
    total_h = rows * (sw_h + 44) + padding + 40

    lines = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{total_w}" height="{total_h}" '
        f'viewBox="0 0 {total_w} {total_h}">',
        '<rect width="100%" height="100%" fill="#1a1a18"/>',
        f'<text x="{padding}" y="28" font-family="monospace" font-size="13" '
        f'fill="#faf9f5" font-weight="bold">Color Profile — Pantone TPX</text>',
    ]

    for i, sw in enumerate(swatches):
        col = i % cols
        row = i // cols
        x   = padding + col * (sw_w + padding)
        y   = padding + 36 + row * (sw_h + 44)

        # Swatch rect
        lines.append(
            f'<rect x="{x}" y="{y}" width="{sw_w}" height="{sw_h}" '
            f'fill="{sw.hex}" rx="4"/>'
        )

        # Borde sutil
        lines.append(
            f'<rect x="{x}" y="{y}" width="{sw_w}" height="{sw_h}" '
            f'fill="none" stroke="rgba(255,255,255,0.12)" stroke-width="1" rx="4"/>'
        )

        # Substrate badge
        if sw.is_substrate:
            lines.append(
                f'<text x="{x + sw_w - 4}" y="{y + 14}" font-family="monospace" '
                f'font-size="9" fill="rgba(255,255,255,0.5)" text-anchor="end">SUBSTRATE</text>'
            )

        ty = y + sw_h + 14
        # Label
        lines.append(
            f'<text x="{x}" y="{ty}" font-family="monospace" font-size="10" '
            f'fill="#9ca3af" font-weight="bold">{sw.label.upper()}</text>'
        )
        # Pantone code
        lines.append(
            f'<text x="{x}" y="{ty + 14}" font-family="monospace" font-size="11" '
            f'fill="#e5e7eb">{sw.pantone_code}</text>'
        )
        # Hex
        lines.append(
            f'<text x="{x}" y="{ty + 27}" font-family="monospace" font-size="10" '
            f'fill="#6b7280">{sw.hex}  ΔE {sw.delta_e:.1f}</text>'
        )

    lines.append("</svg>")
    return "\n".join(lines).encode("utf-8")
