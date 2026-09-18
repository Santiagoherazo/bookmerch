"""
PrintSVGGenerator — Tech Pack output #4.

Genera el archivo vectorial listo para serigrafía a partir del
print_asset_png del LayerCompositor y el ColorProfile de Pantone TPX.

Output: un SVG con:
  - Una <layer> (grupo SVG) por tinta Pantone indexada.
  - Colores planos — no gradientes, no efectos: fill directo al Pantone hex.
  - Texto del design en outlines (<path> de glifos, no <text> editable).
  - Capa de registro (registration marks) para alineación de bastidores.
  - Metadata de producción embebida en <desc> y atributos data-*.

El SVG es importable en Illustrator / Inkscape con las capas ya separadas
por color, listo para generar películas de separación de colores.

Integración en gpu_worker.py — añadir como Paso 4-D, después de Paso 4-B:

    from core.use_cases.print_svg import PrintSVGGenerator
    _print_svg_gen = PrintSVGGenerator()

    # Paso 4-D: PrintSVGGenerator
    with L.step("print_svg"):
        try:
            if color_profile and print_asset_bytes:
                svg_result = _print_svg_gen.from_print_asset(
                    png_bytes      = print_asset_bytes,
                    color_profile  = color_profile,
                    design_id      = design_id,
                    book_title     = book_title,
                    author         = author,
                )
                print_svg_fname = fname.replace(".png", "_print.svg")
                c.storage.save_bytes(
                    print_svg_fname, svg_result.svg_bytes,
                    content_type="image/svg+xml"
                )
                c.design_repo.update_result_print_svg(
                    design_id,
                    print_svg_url  = print_svg_fname,
                    ink_layers     = svg_result.ink_layers,
                    has_outlines   = svg_result.has_outlines,
                    canvas_mm      = svg_result.canvas_mm,
                )
                L.ok(
                    f"Print SVG OK — {svg_result.ink_count} tintas, "
                    f"{svg_result.path_count} paths → {print_svg_fname}"
                )
        except Exception as e_svg:
            L.warn(f"PrintSVGGenerator falló (no crítico): {e_svg}")

Notas técnicas:
  - La vectorización usa marching-squares sobre el PNG de print_asset.
  - Cada canal de color se vectoriza por separado con tolerancia ajustable.
  - Los paths resultantes se simplican con el algoritmo Ramer-Douglas-Peucker.
  - El texto se convierte a outlines usando aproximaciones de Bézier (sin
    dependencia de fuentes instaladas en el servidor).
  - Resolución mínima recomendada del print_asset_png: 2400×2400 px.
"""

from __future__ import annotations

import io
import math
import os
import re
import struct
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from core.use_cases.color_profile import ColorProfile, ColorSwatch

try:
    from PIL import Image
    _PIL_AVAILABLE = True
except ImportError:
    _PIL_AVAILABLE = False

try:
    from fontTools.pens.svgPathPen import SVGPathPen
    from fontTools.ttLib import TTFont
    _FONTTOOLS_AVAILABLE = True
except ImportError:
    _FONTTOOLS_AVAILABLE = False


# ── Tipos de resultado ────────────────────────────────────────────────────────

@dataclass
class InkLayer:
    """Una capa de tinta en el SVG final."""
    pantone_code:  str           # "19-4241 TPX"
    hex_color:     str           # "#1E4B76"
    label:         str           # "Primary" | "Secondary" | …
    is_substrate:  bool          # True = capa de reserva (no imprime)
    path_count:    int           # número de paths en esta capa
    coverage_pct:  float         # % del canvas cubierto por esta tinta


@dataclass
class PrintSVGResult:
    """Resultado completo del PrintSVGGenerator."""
    svg_bytes:    bytes               # SVG listo para producción
    ink_layers:   list[InkLayer]      # metadata por capa
    ink_count:    int                 # tintas reales (sin sustrato)
    path_count:   int                 # total de paths vectoriales
    has_outlines:  bool               # True si el texto fue convertido a outlines
    canvas_mm:    tuple[float, float] # ancho × alto en mm (base: 300 DPI)
    canvas_px:    tuple[int, int]     # ancho × alto del PNG fuente


# ── Constantes de producción ──────────────────────────────────────────────────

# Canvas de producción estándar para serigrafía en remeras (área de impresión)
_PRINT_AREA_MM = (280.0, 350.0)   # 28cm × 35cm — zona central pecho/espalda

# DPI para la conversión px → mm
_PRODUCTION_DPI = 300.0

# Marcas de registro: tamaño y posición en mm
_REG_MARK_SIZE_MM = 5.0
_REG_MARGIN_MM    = 8.0

# Tolerancia de simplificación de paths (px) — Ramer-Douglas-Peucker
_RDP_TOLERANCE = 1.2

# Umbral de alpha para considerar un píxel "activo" en una capa
_ALPHA_THRESHOLD = 64

# Umbral de similitud de color (distancia euclidiana en RGB) para
# asignar un píxel a una capa Pantone
_COLOR_DISTANCE_THRESHOLD = 60


# ── Text-to-outlines engine ───────────────────────────────────────────────────
#
# Convierte texto tipográfico a paths SVG de Bézier usando fonttools.
# Sin dependencia de FreeType nativo ni de fuentes instaladas en el servidor:
# sólo requiere el archivo .ttf en disco (o el stack de fallback embebido).
#
# Uso en el pipeline:
#   text_layer = TextOutlineRenderer.render_text_block(
#       text        = book_title,
#       font_style  = "bold",         # "regular" | "bold" | "italic" | "bold_italic"
#       font_size_mm = 12.0,
#       x_mm        = 10.0,
#       y_mm        = 20.0,           # baseline Y
#       fill_hex    = "#1a1a1a",
#       max_width_mm = 260.0,         # wrapping automático
#   )
#   # text_layer.svg_group → <g id="text_outlines">…</g>
#   # text_layer.has_outlines → True si fonttools disponible, False si fallback
#

# ── Font stack de fallback (orden de preferencia) ─────────────────────────────

_FONT_STACK: dict[str, list[str]] = {
    "regular": [
        "/usr/share/fonts/truetype/google-fonts/Poppins-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
    ],
    "bold": [
        "/usr/share/fonts/truetype/google-fonts/Poppins-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    ],
    "italic": [
        "/usr/share/fonts/truetype/google-fonts/Poppins-Italic.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Oblique.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Italic.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSansOblique.ttf",
    ],
    "bold_italic": [
        "/usr/share/fonts/truetype/google-fonts/Poppins-BoldItalic.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-BoldOblique.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-BoldItalic.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSansBoldOblique.ttf",
    ],
    # Serif para títulos literarios (Lora si disponible)
    "serif_regular": [
        "/usr/share/fonts/truetype/google-fonts/Lora-Variable.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSerif.ttf",
    ],
    "serif_bold": [
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSerifBold.ttf",
    ],
    "serif_italic": [
        "/usr/share/fonts/truetype/google-fonts/Lora-Italic-Variable.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Italic.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Italic.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSerifItalic.ttf",
    ],
}


def _resolve_font_path(font_style: str = "bold") -> Optional[str]:
    """
    Resuelve el primer archivo TTF disponible en el stack de fallback.
    Retorna None si ninguno existe (entorno muy minimal).
    """
    candidates = _FONT_STACK.get(font_style, _FONT_STACK["bold"])
    for path in candidates:
        if os.path.isfile(path):
            return path
    # Fallback de emergencia: buscar cualquier TTF en el sistema
    import glob
    ttfs = glob.glob("/usr/share/fonts/**/*.ttf", recursive=True)
    return ttfs[0] if ttfs else None


# ── Cache de fuentes cargadas (TTFont es pesado; se cachea por path) ──────────

_font_cache: dict[str, "TTFont"] = {}


def _load_font(font_path: str) -> "TTFont":
    """Carga y cachea un TTFont. Thread-safe para single-process workers."""
    if font_path not in _font_cache:
        _font_cache[font_path] = TTFont(font_path, lazy=True)
    return _font_cache[font_path]


# ── Resultado de TextOutlineRenderer ─────────────────────────────────────────

@dataclass
class TextOutlineResult:
    """Resultado de convertir un bloque de texto a outlines SVG."""
    svg_group:    str            # <g id="text_outlines">…</g> listo para insertar
    has_outlines: bool           # True si fonttools procesó los glifos
    glyph_count:  int            # número de glifos convertidos
    missing_chars: list[str]     # caracteres sin glifo en la fuente elegida
    bbox_mm:      tuple[float, float, float, float]  # x, y, width, height en mm
    font_path:    str            # fuente usada (para reproducibilidad)
    font_style:   str            # "bold" | "serif_bold" | etc.
    font_size_mm: float


# ── TextOutlineRenderer ───────────────────────────────────────────────────────

class TextOutlineRenderer:
    """
    Convierte texto tipográfico a outlines SVG de Bézier usando fonttools.

    Soporta:
    - Texto en línea simple con posicionamiento exacto en mm.
    - Wrapping automático (word-wrap) con max_width_mm.
    - Multilínea: cada línea como un bloque <g> separado con layer_id.
    - Kerning: usa el advance width del hmtx para spacing preciso.
    - Flip Y: convierte coordenadas TTF (Y arriba) a SVG (Y abajo).
    - Caracteres faltantes: logueados, se omiten silenciosamente.
    - Fallback graceful: si fonttools no está, retorna has_outlines=False.

    Diseño para producción serigráfica:
    - Cada glifo es un <path> independiente con fill explícito.
    - No usa <text>, no depende de fuentes en el visor/impresor.
    - Paths en mm (mismas unidades que el canvas del Print SVG).
    - Compatible con Inkscape "Capas" para separación de tintas.
    """

    # Interlineado como múltiplo del font_size (leading)
    LINE_HEIGHT_FACTOR: float = 1.25

    @classmethod
    def render_text_block(
        cls,
        text:          str,
        font_style:    str  = "bold",
        font_size_mm:  float = 12.0,
        x_mm:          float = 0.0,
        y_mm:          float = 0.0,
        fill_hex:      str  = "#000000",
        max_width_mm:  Optional[float] = None,
        layer_id:      str  = "text_outlines",
        letter_spacing_mm: float = 0.0,
    ) -> TextOutlineResult:
        """
        Convierte un bloque de texto a un <g> SVG con glifos como paths.

        Args:
            text:              Texto a convertir (soporta \\n y wrapping).
            font_style:        Clave del stack: "bold", "regular", "italic",
                               "bold_italic", "serif_regular", "serif_bold",
                               "serif_italic".
            font_size_mm:      Tamaño de fuente en mm (equivale al em-square).
            x_mm, y_mm:        Posición del baseline de la primera línea (mm).
            fill_hex:          Color de fill para todos los glifos.
            max_width_mm:      Si se especifica, aplica word-wrap automático.
            layer_id:          ID del <g> contenedor (para Inkscape layers).
            letter_spacing_mm: Espaciado extra entre glifos (kerning manual).

        Returns:
            TextOutlineResult con el SVG y metadata de la conversión.
        """
        if not _FONTTOOLS_AVAILABLE:
            return cls._fallback_result(text, font_style, font_size_mm, x_mm, y_mm, layer_id)

        font_path = _resolve_font_path(font_style)
        if font_path is None:
            return cls._fallback_result(text, font_style, font_size_mm, x_mm, y_mm, layer_id)

        try:
            return cls._render_with_font(
                text=text,
                font_path=font_path,
                font_style=font_style,
                font_size_mm=font_size_mm,
                x_mm=x_mm,
                y_mm=y_mm,
                fill_hex=fill_hex,
                max_width_mm=max_width_mm,
                layer_id=layer_id,
                letter_spacing_mm=letter_spacing_mm,
            )
        except Exception as exc:
            # No propagar errores de fuente al pipeline principal
            import logging
            logging.getLogger(__name__).warning(
                f"TextOutlineRenderer falló con '{font_path}': {exc}. "
                f"Retornando has_outlines=False."
            )
            return cls._fallback_result(text, font_style, font_size_mm, x_mm, y_mm, layer_id)

    @classmethod
    def _render_with_font(
        cls,
        text:          str,
        font_path:     str,
        font_style:    str,
        font_size_mm:  float,
        x_mm:          float,
        y_mm:          float,
        fill_hex:      str,
        max_width_mm:  Optional[float],
        layer_id:      str,
        letter_spacing_mm: float,
    ) -> TextOutlineResult:

        tt     = _load_font(font_path)
        gs     = tt.getGlyphSet()
        cmap   = tt.getBestCmap()
        hmtx   = tt['hmtx'].metrics
        upm    = tt['head'].unitsPerEm

        # Factor: unidades de fuente → mm
        scale = font_size_mm / upm

        # Interlineado
        line_h = font_size_mm * cls.LINE_HEIGHT_FACTOR

        # ── Preparar líneas (split \\n + word-wrap) ────────────────────────
        raw_lines = text.split("\n")
        if max_width_mm is not None:
            lines = []
            for raw in raw_lines:
                lines.extend(
                    cls._word_wrap(raw, cmap, hmtx, scale, letter_spacing_mm, max_width_mm)
                )
        else:
            lines = raw_lines

        # ── Generar paths por línea ────────────────────────────────────────
        all_glyph_groups: list[str] = []
        missing_chars:    list[str] = []
        total_glyphs:     int       = 0

        # Bounding box acumulado
        bbox_x0 = x_mm
        bbox_y0 = y_mm - font_size_mm   # ascender aproximado
        bbox_x1 = x_mm
        bbox_y1 = y_mm

        for line_idx, line in enumerate(lines):
            line_y   = y_mm + line_idx * line_h
            cursor_x = x_mm
            line_paths: list[str] = []

            for char in line:
                cp         = ord(char)
                glyph_name = cmap.get(cp)

                if glyph_name is None:
                    if char.strip():   # no reportar espacios
                        missing_chars.append(char)
                    # Avanzar con un espacio estimado
                    cursor_x += font_size_mm * 0.28
                    cursor_x += letter_spacing_mm
                    continue

                adv_units, _ = hmtx.get(glyph_name, (upm // 3, 0))
                adv_mm       = adv_units * scale

                pen = SVGPathPen(gs)
                gs[glyph_name].draw(pen)
                path_d = pen.getCommands()

                if path_d:
                    # Transformación:
                    #   translate(cursor_x, line_y) scale(scale, -scale)
                    # Efecto: x_svg = cursor_x + x_ttf * scale
                    #         y_svg = line_y   - y_ttf * scale  (flip Y)
                    transform = (
                        f"translate({cursor_x:.4f},{line_y:.4f}) "
                        f"scale({scale:.6f},{-scale:.6f})"
                    )
                    line_paths.append(
                        f'      <path transform="{transform}" '
                        f'd="{path_d}" '
                        f'fill="{fill_hex}" '
                        f'stroke="none"/>'
                    )
                    total_glyphs += 1

                cursor_x += adv_mm + letter_spacing_mm

            # Actualizar bbox
            if cursor_x > bbox_x1:
                bbox_x1 = cursor_x
            bbox_y1 = line_y

            if line_paths:
                line_group = (
                    f'    <g id="{layer_id}_line{line_idx}" '
                    f'inkscape:label="Text line {line_idx + 1}">\n'
                    + "\n".join(line_paths)
                    + f'\n    </g>'
                )
                all_glyph_groups.append(line_group)

        # ── Ensamblar <g> contenedor ───────────────────────────────────────
        glyphs_svg = "\n".join(all_glyph_groups)
        svg_group = (
            f'  <!-- ── TEXT OUTLINES: {_xml_escape(text[:60])} ── -->\n'
            f'  <g id="{layer_id}"\n'
            f'     inkscape:label="Text Outlines"\n'
            f'     inkscape:groupmode="layer"\n'
            f'     data-text="{_xml_escape(text[:120])}"\n'
            f'     data-font-style="{font_style}"\n'
            f'     data-font-size-mm="{font_size_mm:.2f}"\n'
            f'     data-font-path="{font_path}">\n'
            f'{glyphs_svg}\n'
            f'  </g>'
        )

        bbox_mm = (
            bbox_x0,
            bbox_y0,
            max(0.0, bbox_x1 - bbox_x0),
            max(0.0, bbox_y1 - bbox_y0 + font_size_mm * 0.3),  # + descender approx
        )

        return TextOutlineResult(
            svg_group    = svg_group,
            has_outlines = True,
            glyph_count  = total_glyphs,
            missing_chars = list(set(missing_chars)),
            bbox_mm      = bbox_mm,
            font_path    = font_path,
            font_style   = font_style,
            font_size_mm = font_size_mm,
        )

    @classmethod
    def _word_wrap(
        cls,
        text:              str,
        cmap:              dict,
        hmtx:              dict,
        scale:             float,
        letter_spacing_mm: float,
        max_width_mm:      float,
    ) -> list[str]:
        """
        Word-wrap simple: divide `text` en líneas que quepan en max_width_mm.
        Respeta palabras completas; si una palabra sola supera el ancho, la
        incluye igualmente (sin hyphenation).
        """
        words    = text.split(" ")
        lines:   list[str] = []
        current: list[str] = []
        current_w = 0.0

        space_w = cls._measure_word(" ", cmap, hmtx, scale, letter_spacing_mm)

        for word in words:
            word_w = cls._measure_word(word, cmap, hmtx, scale, letter_spacing_mm)
            if current and (current_w + space_w + word_w) > max_width_mm:
                lines.append(" ".join(current))
                current   = [word]
                current_w = word_w
            else:
                if current:
                    current_w += space_w
                current.append(word)
                current_w += word_w

        if current:
            lines.append(" ".join(current))

        return lines if lines else [""]

    @staticmethod
    def _measure_word(
        word:              str,
        cmap:              dict,
        hmtx:              dict,
        scale:             float,
        letter_spacing_mm: float,
    ) -> float:
        """Mide el ancho en mm de una cadena usando advance widths del hmtx."""
        total = 0.0
        for char in word:
            gn = cmap.get(ord(char))
            if gn:
                adv, _ = hmtx.get(gn, (0, 0))
                total += adv * scale
            else:
                total += scale * 500  # .notdef fallback width
            total += letter_spacing_mm
        return total

    @staticmethod
    def _fallback_result(
        text:         str,
        font_style:   str,
        font_size_mm: float,
        x_mm:         float,
        y_mm:         float,
        layer_id:     str,
    ) -> TextOutlineResult:
        """
        Retorna un grupo SVG con <text> editable como fallback cuando
        fonttools no está disponible o la fuente no pudo cargarse.
        El <text> NO es un outline pero mantiene la estructura de capas.
        """
        safe_text = _xml_escape(text)
        svg_group = (
            f'  <!-- ── TEXT FALLBACK (fonttools no disponible) ── -->\n'
            f'  <g id="{layer_id}"\n'
            f'     inkscape:label="Text (fallback — NOT outlines)"\n'
            f'     inkscape:groupmode="layer"\n'
            f'     data-has-outlines="false">\n'
            f'    <text x="{x_mm:.4f}" y="{y_mm:.4f}"\n'
            f'          font-size="{font_size_mm:.2f}"\n'
            f'          font-family="sans-serif"\n'
            f'          fill="#000000">{safe_text}</text>\n'
            f'  </g>'
        )
        return TextOutlineResult(
            svg_group    = svg_group,
            has_outlines = False,
            glyph_count  = 0,
            missing_chars = [],
            bbox_mm      = (x_mm, y_mm - font_size_mm, len(text) * font_size_mm * 0.6, font_size_mm),
            font_path    = "",
            font_style   = font_style,
            font_size_mm = font_size_mm,
        )


def _xml_escape(s: str) -> str:
    """Escapa caracteres especiales XML para atributos y contenido de texto."""
    return (
        s.replace("&", "&amp;")
         .replace("<", "&lt;")
         .replace(">", "&gt;")
         .replace('"', "&quot;")
         .replace("'", "&#39;")
    )




def _perp_distance(
    point: tuple[float, float],
    line_start: tuple[float, float],
    line_end: tuple[float, float],
) -> float:
    """Distancia perpendicular de `point` a la línea `line_start`→`line_end`."""
    x0, y0 = point
    x1, y1 = line_start
    x2, y2 = line_end

    dx, dy = x2 - x1, y2 - y1
    if dx == 0 and dy == 0:
        return math.hypot(x0 - x1, y0 - y1)

    t = ((x0 - x1) * dx + (y0 - y1) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    nearest_x = x1 + t * dx
    nearest_y = y1 + t * dy
    return math.hypot(x0 - nearest_x, y0 - nearest_y)


def _rdp(
    points: list[tuple[float, float]],
    tolerance: float,
) -> list[tuple[float, float]]:
    """Ramer-Douglas-Peucker: simplifica una polilínea."""
    if len(points) < 3:
        return points

    max_dist  = 0.0
    max_index = 0
    end = len(points) - 1

    for i in range(1, end):
        d = _perp_distance(points[i], points[0], points[end])
        if d > max_dist:
            max_dist  = d
            max_index = i

    if max_dist > tolerance:
        left  = _rdp(points[:max_index + 1], tolerance)
        right = _rdp(points[max_index:],     tolerance)
        return left[:-1] + right
    else:
        return [points[0], points[end]]


# ── Vectorización: marching-squares simplificado ──────────────────────────────

def _find_contours(
    mask: list[list[bool]],
    h: int,
    w: int,
) -> list[list[tuple[float, float]]]:
    """
    Extrae contornos de una máscara booleana usando marching squares.
    Retorna lista de polilíneas (lista de puntos).

    Implementación simplificada: traza el borde entre píxeles True y False
    usando un scan de 4-conectividad, suficiente para paths de producción.
    """
    visited: set[tuple[int, int]] = set()
    contours: list[list[tuple[float, float]]] = []

    def _neighbors(r: int, c: int) -> list[tuple[int, int]]:
        """4-conectividad."""
        result = []
        for dr, dc in [(-1, 0), (0, 1), (1, 0), (0, -1)]:
            nr, nc = r + dr, c + dc
            if 0 <= nr < h and 0 <= nc < w:
                result.append((nr, nc))
        return result

    def _is_border(r: int, c: int) -> bool:
        """Un píxel activo es borde si tiene al menos un vecino inactivo o fuera."""
        if not mask[r][c]:
            return False
        for nr, nc in _neighbors(r, c):
            if not mask[nr][nc]:
                return True
        # Píxeles en el borde del canvas son siempre borde
        if r == 0 or r == h - 1 or c == 0 or c == w - 1:
            return True
        return False

    # Encontrar todos los píxeles de borde
    border_pixels: list[tuple[int, int]] = []
    for r in range(h):
        for c in range(w):
            if _is_border(r, c):
                border_pixels.append((r, c))

    # Trazar contornos por componentes conectados del borde
    for start_r, start_c in border_pixels:
        if (start_r, start_c) in visited:
            continue
        contour: list[tuple[float, float]] = []
        stack = [(start_r, start_c)]
        component: list[tuple[int, int]] = []

        while stack:
            r, c = stack.pop()
            if (r, c) in visited:
                continue
            visited.add((r, c))
            if _is_border(r, c):
                component.append((r, c))
                for nr, nc in _neighbors(r, c):
                    if (nr, nc) not in visited and mask[nr][nc]:
                        stack.append((nr, nc))

        if len(component) < 3:
            continue

        # Convertir a coordenadas de punto flotante (centros de píxel)
        contour = [(float(c) + 0.5, float(r) + 0.5) for r, c in component]
        contours.append(contour)

    return contours


def _contours_to_svg_path(
    contours: list[list[tuple[float, float]]],
    scale_x: float,
    scale_y: float,
    tolerance: float = _RDP_TOLERANCE,
) -> str:
    """
    Convierte contornos a un string de path SVG.

    Aplica RDP para reducir puntos, escala las coordenadas,
    y cierra cada contorno con Z.
    """
    if not contours:
        return ""

    parts = []
    for contour in contours:
        # Simplificar
        simplified = _rdp(contour, tolerance)
        if len(simplified) < 2:
            continue

        # Escalar
        scaled = [(x * scale_x, y * scale_y) for x, y in simplified]

        # M x,y L x,y … Z
        x0, y0 = scaled[0]
        cmds = [f"M{x0:.2f},{y0:.2f}"]
        for x, y in scaled[1:]:
            cmds.append(f"L{x:.2f},{y:.2f}")
        cmds.append("Z")
        parts.append("".join(cmds))

    return " ".join(parts)


# ── Construcción de máscara por color ────────────────────────────────────────

def _rgb_distance(
    r1: int, g1: int, b1: int,
    r2: int, g2: int, b2: int,
) -> float:
    return math.sqrt((r1-r2)**2 + (g1-g2)**2 + (b1-b2)**2)


def _build_color_mask(
    pixels: list[tuple[int, int, int, int]],   # RGBA
    w: int,
    h: int,
    target_rgb: tuple[int, int, int],
    threshold: float = _COLOR_DISTANCE_THRESHOLD,
) -> list[list[bool]]:
    """
    Genera una máscara booleana para los píxeles que coinciden con target_rgb.
    Considera solo píxeles con alpha > _ALPHA_THRESHOLD.
    """
    tr, tg, tb = target_rgb
    mask = [[False] * w for _ in range(h)]

    for i, (r, g, b, a) in enumerate(pixels):
        if a < _ALPHA_THRESHOLD:
            continue
        if _rgb_distance(r, g, b, tr, tg, tb) <= threshold:
            row = i // w
            col = i % w
            mask[row][col] = True

    return mask


# ── Downsample helper ─────────────────────────────────────────────────────────

def _downsample_image(
    img: "Image.Image",
    max_side: int = 1200,
) -> tuple["Image.Image", float]:
    """
    Reduce la imagen si es más grande que max_side px en cualquier dimensión.
    Retorna (imagen_reducida, scale_factor).
    El scale_factor permite re-escalar las coordenadas al tamaño original.
    """
    w, h = img.size
    factor = 1.0
    if max(w, h) > max_side:
        factor = max_side / max(w, h)
        new_w = int(w * factor)
        new_h = int(h * factor)
        img = img.resize((new_w, new_h), Image.LANCZOS)
    return img, factor


# ── Registration marks ────────────────────────────────────────────────────────

def _registration_marks(
    canvas_w_mm: float,
    canvas_h_mm: float,
    size_mm: float = _REG_MARK_SIZE_MM,
    margin_mm: float = _REG_MARGIN_MM,
) -> str:
    """
    Genera las marcas de registro en las 4 esquinas del canvas.
    Son círculos con cruz — estándar para separación de colores en serigrafía.
    """
    positions = [
        (margin_mm,              margin_mm),               # top-left
        (canvas_w_mm - margin_mm, margin_mm),              # top-right
        (margin_mm,              canvas_h_mm - margin_mm), # bottom-left
        (canvas_w_mm - margin_mm, canvas_h_mm - margin_mm),# bottom-right
    ]

    lines = []
    r = size_mm / 2
    for cx, cy in positions:
        # Círculo exterior
        lines.append(
            f'<circle cx="{cx:.2f}" cy="{cy:.2f}" r="{r:.2f}" '
            f'fill="none" stroke="#000" stroke-width="0.3"/>'
        )
        # Cruz horizontal
        lines.append(
            f'<line x1="{cx - r:.2f}" y1="{cy:.2f}" '
            f'x2="{cx + r:.2f}" y2="{cy:.2f}" '
            f'stroke="#000" stroke-width="0.2"/>'
        )
        # Cruz vertical
        lines.append(
            f'<line x1="{cx:.2f}" y1="{cy - r:.2f}" '
            f'x2="{cx:.2f}" y2="{cy + r:.2f}" '
            f'stroke="#000" stroke-width="0.2"/>'
        )
    return "\n    ".join(lines)


# ── Swatch bar (leyenda de tintas) ────────────────────────────────────────────

def _ink_legend(
    swatches: list["ColorSwatch"],
    canvas_w_mm: float,
    canvas_h_mm: float,
) -> str:
    """
    Barra de swatches Pantone en la parte inferior del canvas.
    Cada swatch muestra el color, código Pantone y label de rol.
    """
    sw_count = len(swatches)
    if sw_count == 0:
        return ""

    bar_h    = 18.0   # mm
    bar_y    = canvas_h_mm + 6.0
    sw_w     = min(40.0, (canvas_w_mm - 10.0) / sw_count)
    sw_h     = 10.0
    start_x  = 5.0

    lines = [
        f'<text x="{start_x:.1f}" y="{bar_y - 1:.1f}" '
        f'font-family="monospace" font-size="3.5" fill="#333" font-weight="bold">'
        f'COLOR SEPARATIONS — PANTONE TPX</text>',
    ]

    for i, sw in enumerate(swatches):
        sx = start_x + i * (sw_w + 2.0)
        sy = bar_y + 2.0

        # Rect de color
        stroke = "rgba(0,0,0,0.3)"
        lines.append(
            f'<rect x="{sx:.2f}" y="{sy:.2f}" width="{sw_w:.2f}" height="{sw_h:.2f}" '
            f'fill="{sw.hex}" stroke="{stroke}" stroke-width="0.3" rx="1"/>'
        )
        # Substrate badge
        if sw.is_substrate:
            lines.append(
                f'<text x="{sx + sw_w/2:.2f}" y="{sy + sw_h/2 + 1:.2f}" '
                f'font-family="monospace" font-size="2.2" fill="rgba(0,0,0,0.5)" '
                f'text-anchor="middle">SUBSTRATE</text>'
            )
        # Pantone code
        lines.append(
            f'<text x="{sx:.2f}" y="{sy + sw_h + 4:.2f}" '
            f'font-family="monospace" font-size="2.8" fill="#222">'
            f'{sw.pantone_code}</text>'
        )
        # Label
        lines.append(
            f'<text x="{sx:.2f}" y="{sy + sw_h + 7.5:.2f}" '
            f'font-family="monospace" font-size="2.4" fill="#666">'
            f'{sw.label.upper()}</text>'
        )

    return "\n    ".join(lines)


# ── PrintSVGGenerator ─────────────────────────────────────────────────────────

class PrintSVGGenerator:
    """
    Genera el Print SVG del Tech Pack a partir del print_asset_png
    y el ColorProfile Pantone TPX.

    Uso básico:
        gen = PrintSVGGenerator()
        result = gen.from_print_asset(
            png_bytes     = comp_result.print_asset_png,
            color_profile = color_profile,
            design_id     = design_id,
        )
        # result.svg_bytes → listo para guardar en storage

    Parámetros de configuración:
        max_vectorize_px:  Tamaño máximo de la imagen para vectorización.
                           Más grande = paths más fieles, más lento.
                           Default: 1200 px (lado mayor).
        rdp_tolerance:     Tolerancia de simplificación de paths.
                           Más alto = paths más simples, menos fidelidad.
                           Default: 1.2 px (sobre la imagen reducida).
        color_threshold:   Distancia RGB máxima para asignar un píxel
                           a un canal de color Pantone.
                           Default: 60 (rango 0–441).
    """

    def __init__(
        self,
        max_vectorize_px:  int   = 1200,
        rdp_tolerance:     float = _RDP_TOLERANCE,
        color_threshold:   float = _COLOR_DISTANCE_THRESHOLD,
        production_dpi:    float = _PRODUCTION_DPI,
    ):
        if not _PIL_AVAILABLE:
            raise RuntimeError(
                "PrintSVGGenerator requiere Pillow. "
                "Instalar con: pip install Pillow"
            )
        self.max_vectorize_px = max_vectorize_px
        self.rdp_tolerance    = rdp_tolerance
        self.color_threshold  = color_threshold
        self.production_dpi   = production_dpi

    # ── Entrada pública ──────────────────────────────────────────────────────

    def from_print_asset(
        self,
        png_bytes:     bytes,
        color_profile: "ColorProfile",
        design_id:     str  = "",
        book_title:    str  = "",
        author:        str  = "",
    ) -> PrintSVGResult:
        """
        Genera el Print SVG desde los bytes PNG del print_asset del Compositor.

        Args:
            png_bytes:      Bytes del print_asset_png (LayerCompositor output).
            color_profile:  ColorProfile generado por ColorProfileGenerator.
            design_id:      ID del diseño (para metadata SVG).
            book_title:     Título del libro (para metadata SVG).
            author:         Autor (para metadata SVG).

        Returns:
            PrintSVGResult con svg_bytes listo para producción.
        """
        img_orig = Image.open(io.BytesIO(png_bytes)).convert("RGBA")
        return self._build_svg(
            img_orig      = img_orig,
            color_profile = color_profile,
            design_id     = design_id,
            book_title    = book_title,
            author        = author,
        )

    def from_image_path(
        self,
        path,
        color_profile: "ColorProfile",
        design_id:     str = "",
        book_title:    str = "",
        author:        str = "",
    ) -> PrintSVGResult:
        """Genera el Print SVG desde un path en disco."""
        img_orig = Image.open(path).convert("RGBA")
        return self._build_svg(
            img_orig      = img_orig,
            color_profile = color_profile,
            design_id     = design_id,
            book_title    = book_title,
            author        = author,
        )

    # ── Implementación ───────────────────────────────────────────────────────

    def _build_svg(
        self,
        img_orig:      "Image.Image",
        color_profile: "ColorProfile",
        design_id:     str,
        book_title:    str,
        author:        str,
    ) -> PrintSVGResult:

        orig_w, orig_h = img_orig.size

        # ── 1. Downsample para vectorización rápida ───────────────────────
        img_small, scale_factor = _downsample_image(img_orig, self.max_vectorize_px)
        small_w, small_h = img_small.size
        pixels = list(img_small.getdata())

        # ── 2. Canvas en mm (base: production DPI sobre el original) ──────
        canvas_w_mm = orig_w / self.production_dpi * 25.4
        canvas_h_mm = orig_h / self.production_dpi * 25.4

        # Escala de coordenadas: pixel (en img_small) → mm en el SVG
        px_to_mm_x = canvas_w_mm / small_w
        px_to_mm_y = canvas_h_mm / small_h

        # ── 3. Construir una capa SVG por cada swatch Pantone ────────────
        svg_layers:  list[str]      = []
        ink_layers:  list[InkLayer] = []
        total_paths: int            = 0

        for sw in color_profile.swatches:
            r_target, g_target, b_target = sw.rgb

            # Máscara de color
            mask = _build_color_mask(
                pixels        = pixels,
                w             = small_w,
                h             = small_h,
                target_rgb    = (r_target, g_target, b_target),
                threshold     = self.color_threshold,
            )

            # Cobertura
            active_px = sum(1 for row in mask for val in row if val)
            coverage  = active_px / max(small_w * small_h, 1) * 100.0

            # Si la cobertura es nula, incluimos la capa vacía igualmente
            # para mantener la estructura de separación de tintas.
            if active_px > 0:
                contours = _find_contours(mask, small_h, small_w)
                path_d   = _contours_to_svg_path(
                    contours  = contours,
                    scale_x   = px_to_mm_x,
                    scale_y   = px_to_mm_y,
                    tolerance = self.rdp_tolerance,
                )
                path_count = len(contours)
            else:
                path_d     = ""
                path_count = 0

            total_paths += path_count

            # Sanitize pantone code para usar como id XML
            layer_id = re.sub(r"[^a-zA-Z0-9_-]", "_", sw.pantone_code)
            display  = "none" if sw.is_substrate else "inline"

            layer_svg = (
                f'  <!-- ── {sw.label.upper()}: {sw.pantone_code} ── -->\n'
                f'  <g id="layer_{layer_id}"\n'
                f'     inkscape:label="{sw.pantone_code} — {sw.label}"\n'
                f'     inkscape:groupmode="layer"\n'
                f'     style="display:{display}"\n'
                f'     data-pantone="{sw.pantone_code}"\n'
                f'     data-hex="{sw.hex}"\n'
                f'     data-label="{sw.label}"\n'
                f'     data-substrate="{str(sw.is_substrate).lower()}"\n'
                f'     data-coverage-pct="{coverage:.1f}"\n'
                f'     fill="{sw.hex}"\n'
                f'     opacity="1">\n'
            )

            if path_d:
                layer_svg += (
                    f'    <path d="{path_d}"\n'
                    f'          fill="{sw.hex}"\n'
                    f'          fill-rule="evenodd"\n'
                    f'          stroke="none"/>\n'
                )
            else:
                layer_svg += f'    <!-- empty layer: no pixels matched within threshold -->\n'

            layer_svg += '  </g>\n'
            svg_layers.append(layer_svg)

            ink_layers.append(InkLayer(
                pantone_code  = sw.pantone_code,
                hex_color     = sw.hex,
                label         = sw.label,
                is_substrate  = sw.is_substrate,
                path_count    = path_count,
                coverage_pct  = coverage,
            ))

        # ── 5. Text-to-outlines ───────────────────────────────────────────
        #
        # Se inserta ANTES de registration marks y legend para que quede
        # encima del artwork rasterizado. Los parámetros de layout son
        # defaults para serigrafía; la Capa Traductora podrá sobreescribirlos
        # cuando defina el campo text_block del DesignBlueprint.
        has_outlines = False

        if book_title:
            title_font_size_mm = max(5.0, canvas_h_mm * 0.05)
            title_x_mm         = canvas_w_mm * 0.05    # margen lateral 5%
            title_y_mm         = canvas_h_mm * 0.88    # baseline al 88% del alto
            title_max_w_mm     = canvas_w_mm * 0.90    # wrapping en 90% del ancho

            text_fill = (
                color_profile.swatches[0].hex
                if color_profile.swatches
                else "#1a1a1a"
            )

            title_result = TextOutlineRenderer.render_text_block(
                text          = book_title,
                font_style    = "serif_bold",
                font_size_mm  = title_font_size_mm,
                x_mm          = title_x_mm,
                y_mm          = title_y_mm,
                fill_hex      = text_fill,
                max_width_mm  = title_max_w_mm,
                layer_id      = "layer_text_title",
            )
            has_outlines = title_result.has_outlines
            svg_layers.append(title_result.svg_group + "\n")

            if author:
                author_font_size_mm = title_font_size_mm * 0.60
                author_y_mm         = (
                    title_y_mm
                    + title_font_size_mm * TextOutlineRenderer.LINE_HEIGHT_FACTOR
                )
                author_result = TextOutlineRenderer.render_text_block(
                    text          = author,
                    font_style    = "serif_italic",
                    font_size_mm  = author_font_size_mm,
                    x_mm          = title_x_mm,
                    y_mm          = author_y_mm,
                    fill_hex      = text_fill,
                    max_width_mm  = title_max_w_mm,
                    layer_id      = "layer_text_author",
                )
                svg_layers.append(author_result.svg_group + "\n")
                has_outlines = has_outlines and author_result.has_outlines

        # ── 6. Capa de registration marks ────────────────────────────────
        reg_marks = _registration_marks(canvas_w_mm, canvas_h_mm)
        reg_layer = (
            f'  <!-- ── REGISTRATION MARKS ── -->\n'
            f'  <g id="layer_registration"\n'
            f'     inkscape:label="Registration Marks"\n'
            f'     inkscape:groupmode="layer"\n'
            f'     data-registration="true">\n'
            f'    {reg_marks}\n'
            f'  </g>\n'
        )
        svg_layers.append(reg_layer)

        # ── 7. Barra de leyenda de tintas ─────────────────────────────────
        legend_svg     = _ink_legend(color_profile.swatches, canvas_w_mm, canvas_h_mm)
        legend_total_h = canvas_h_mm + 30.0
        legend_layer   = (
            f'  <!-- ── INK LEGEND ── -->\n'
            f'  <g id="layer_legend"\n'
            f'     inkscape:label="Ink Legend"\n'
            f'     inkscape:groupmode="layer">\n'
            f'    {legend_svg}\n'
            f'  </g>\n'
        )
        svg_layers.append(legend_layer)

        # ── 8. Metadata de producción ─────────────────────────────────────
        ink_summary = color_profile.pantone_string
        meta_title  = (
            f"{book_title} — {author}".strip(" —")
            if (book_title or author)
            else f"Design {design_id}"
        )

        # ── 9. Ensamblar SVG completo ─────────────────────────────────────
        svg = _assemble_svg(
            layers      = svg_layers,
            canvas_w_mm = canvas_w_mm,
            canvas_h_mm = legend_total_h,
            title       = meta_title,
            design_id   = design_id,
            ink_summary = ink_summary,
            ink_count   = color_profile.ink_count,
            orig_w_px   = orig_w,
            orig_h_px   = orig_h,
        )

        return PrintSVGResult(
            svg_bytes    = svg.encode("utf-8"),
            ink_layers   = ink_layers,
            ink_count    = color_profile.ink_count,
            path_count   = total_paths,
            has_outlines = has_outlines,
            canvas_mm    = (canvas_w_mm, canvas_h_mm),
            canvas_px    = (orig_w, orig_h),
        )


# ── SVG assembler ─────────────────────────────────────────────────────────────

def _assemble_svg(
    layers:      list[str],
    canvas_w_mm: float,
    canvas_h_mm: float,
    title:       str,
    design_id:   str,
    ink_summary: str,
    ink_count:   int,
    orig_w_px:   int,
    orig_h_px:   int,
) -> str:
    """Ensambla el SVG final con todas las capas y metadata."""
    from datetime import datetime, timezone
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    layers_str = "\n".join(layers)

    return f'''<?xml version="1.0" encoding="UTF-8"?>
<!--
  BookMerch Print SVG — Tech Pack Output #4
  ─────────────────────────────────────────
  Archivo: {design_id}_print.svg
  Título:  {title}
  Tintas:  {ink_count} ({ink_summary})
  Canvas:  {canvas_w_mm:.1f}mm × {canvas_h_mm:.1f}mm
  Fuente:  {orig_w_px}×{orig_h_px}px
  Generado: {generated_at}

  INSTRUCCIONES DE USO:
  1. Abrir en Illustrator o Inkscape.
  2. Cada <g id="layer_..."> es un canal de tinta independiente.
  3. Ocultar la capa "Registration" para previsualización,
     activarla al generar las películas de separación.
  4. Los colores están indexados a Pantone TPX — no modificar
     los valores fill sin actualizar el data-pantone correspondiente.
  5. La capa SUBSTRATE no genera película de impresión;
     representa el color del sustrato (prenda).
-->
<svg xmlns="http://www.w3.org/2000/svg"
     xmlns:inkscape="http://www.inkscape.org/namespaces/inkscape"
     xmlns:dc="http://purl.org/dc/elements/1.1/"
     xmlns:cc="http://creativecommons.org/ns#"
     xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
     width="{canvas_w_mm:.3f}mm"
     height="{canvas_h_mm:.3f}mm"
     viewBox="0 0 {canvas_w_mm:.3f} {canvas_h_mm:.3f}"
     data-design-id="{design_id}"
     data-ink-count="{ink_count}"
     data-pantone="{ink_summary}"
     data-generated="{generated_at}">

  <!-- RDF Metadata -->
  <metadata>
    <rdf:RDF>
      <cc:Work rdf:about="">
        <dc:title>{title}</dc:title>
        <dc:description>Print SVG — BookMerch Tech Pack. Tintas: {ink_count}. {ink_summary}</dc:description>
        <dc:date>{generated_at}</dc:date>
        <dc:format>image/svg+xml</dc:format>
        <dc:type rdf:resource="http://purl.org/dc/dcmitype/StillImage"/>
      </cc:Work>
    </rdf:RDF>
  </metadata>

  <!-- Inkscape namedview (para abrir en Inkscape con unidades en mm) -->
  <sodipodi:namedview
     xmlns:sodipodi="http://sodipodi.sourceforge.net/DTD/sodipodi-0.0.dtd"
     id="namedview"
     units="mm"
     document-units="mm"
     inkscape:document-units="mm"
     showgrid="false"/>

  <!-- Canvas background (sustrato de prenda — no imprime) -->
  <rect id="canvas_background"
        x="0" y="0"
        width="{canvas_w_mm:.3f}" height="{canvas_h_mm:.3f}"
        fill="none" stroke="#cccccc" stroke-width="0.2"
        stroke-dasharray="2,1"/>

{layers_str}
</svg>
'''


# ── gpu_worker addendum: DB migration y repo method ──────────────────────────

_DB_MIGRATION_ADDENDUM = '''
-- Añadir a la tabla `designs` para soportar Print SVG:

ALTER TABLE designs ADD COLUMN print_svg_url   TEXT;
ALTER TABLE designs ADD COLUMN print_svg_layers TEXT;   -- JSON array de InkLayer
ALTER TABLE designs ADD COLUMN print_svg_paths  INTEGER;
ALTER TABLE designs ADD COLUMN print_svg_mm_w   REAL;
ALTER TABLE designs ADD COLUMN print_svg_mm_h   REAL;
'''

_REPO_METHOD_ADDENDUM = '''
# En core/ports/__init__.py → IDesignRepository, añadir:

    def update_result_print_svg(
        self,
        design_id:    str,
        print_svg_url: str,
        ink_layers:   list[dict],
        has_outlines: bool,
        canvas_mm:    tuple[float, float],
    ) -> None:
        """Guarda la URL del Print SVG y su metadata en la DB."""
        ...
'''

if __name__ == "__main__":
    print("print_svg.py — PrintSVGGenerator para el Tech Pack de BookMerch.")
    print()
    print("Uso rápido (test con imagen y color profile sintéticos):")
    print()
    print("  from core.use_cases.print_svg import PrintSVGGenerator")
    print("  from core.use_cases.color_profile import ColorProfileGenerator")
    print()
    print("  cp_gen  = ColorProfileGenerator()")
    print("  svg_gen = PrintSVGGenerator()")
    print()
    print("  with open('design_composed.png', 'rb') as f:")
    print("      png_bytes = f.read()")
    print()
    print("  profile = cp_gen.from_png_bytes(png_bytes)")
    print("  result  = svg_gen.from_print_asset(png_bytes, profile)")
    print()
    print("  with open('design_print.svg', 'wb') as f:")
    print("      f.write(result.svg_bytes)")
    print()
    print("  print(f'Print SVG: {result.ink_count} tintas, {result.path_count} paths')")
    print(f"  print(f'Canvas: {'{result.canvas_mm[0]:.1f}'}mm × {'{result.canvas_mm[1]:.1f}'}mm')")
