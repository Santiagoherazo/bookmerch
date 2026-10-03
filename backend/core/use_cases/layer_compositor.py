"""
LayerCompositor — Capa 3 del Textile AI Engine.

v51: Sistema de composición por modos (CompositionMode).
     Flux genera el objeto limpio. El compositor construye la arquitectura
     visual completa según el modo asignado por el GenreRouter.

Modos de composición:
  CENTERED_ICON    — gráfico centrado con fondos y filtros del bloque
  TEXT_OVER_ART    — tipografía enorme como capa dominante, arte integrado detrás
  ART_BLEEDS_TEXT  — el arte rompe y sangra sobre el texto (dripping, crack)
  FULL_BLEED       — la ilustración ocupa todo el canvas, sin márgenes neutros
  SPLIT_DIPTYCH    — dos zonas en tensión visual deliberada
  EDITORIAL_STAMP  — tipografía editorial dominante, arte secundario y discreto

Pipeline por modo:
  1. Flux genera SOLO el objeto/figura con fondo blanco/transparente
  2. El compositor extrae el sujeto (remove background si disponible)
  3. Renderiza la capa tipográfica grande por separado (Pillow)
  4. Fusiona ambas con blend modes, masking y efectos de distress
  5. Aplica filtros de producción del blueprint (chiaroscuro, halftone, etc.)
  6. Renderiza el DataBlock editorial encima

Outputs:
  - PNG print asset (fondo transparente, 300 DPI)
  - PNG composición completa (para mockup)
"""

from __future__ import annotations

import io
import math
import re
import random
import hashlib
from pathlib import Path
from typing import Optional
from dataclasses import dataclass

from core.domain.scene import (
    SceneGraph, Layer, LayerKind, TextAlign, Transform,
)
from core.domain.complements import MIN_COMPOSITION_ELEMENTS

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageEnhance, ImageFont, ImageChops


# ── Resolución ─────────────────────────────────────────────────────────────

_DEFAULT_DPI      = 300
_PRINT_WIDTH_CM   = 35.0
_PRINT_PX_AT_300DPI = int(_PRINT_WIDTH_CM / 2.54 * _DEFAULT_DPI)  # ≈ 4134


# ── Resultado ──────────────────────────────────────────────────────────────

@dataclass
class CompositorResult:
    print_asset_png:  bytes
    composed_png:     bytes
    data_block_png:   Optional[bytes] = None
    layers_applied:   list[str] = None
    filters_applied:  list[str] = None
    # F0: el grafo del diseño. Es lo que el creador va a mostrar y sobre lo que
    # la IA va a trabajar en vivo. El PNG de arriba pasa a ser un export.
    scene:            "SceneGraph | None" = None
    scene_json:       Optional[dict] = None

    def __post_init__(self):
        if self.layers_applied  is None: self.layers_applied  = []
        if self.filters_applied is None: self.filters_applied = []


# ── Fuentes ────────────────────────────────────────────────────────────────

_FONT_DISPLAY = [
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "C:\\Windows\\Fonts\\arialbd.ttf",
]
_FONT_DISPLAY_LIGHT = [
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "C:\\Windows\\Fonts\\arial.ttf",
]
_FONT_DISPLAY_CONDENSED = [
    "/usr/share/fonts/truetype/liberation/LiberationSansNarrow-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansCondensed-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "C:\\Windows\\Fonts\\arialbd.ttf",
]
_FONT_BODY = [
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
    "C:\\Windows\\Fonts\\arial.ttf",
]
_FONT_MONO = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf",
    "/usr/share/fonts/truetype/freefont/FreeMonoBold.ttf",
    "C:\\Windows\\Fonts\\courbd.ttf",
]

def _hero_scale(style_params: Optional[dict], default: float) -> float:
    """Tamaño del hero según la referencia, o el del modo si no la hay.

    El estilo de referencia analiza la proporción del gráfico ("70% de espacio
    ocupado por la imagen central", "70% gráfico, 30% texto") y la deja en
    `style_params["hero_scale"]`. Ese número se calculaba y se descartaba: los
    seis modos tenían el hero fijo al 55/75/82% y la composición no respetaba
    una palabra que el propio sistema había analizado de la imagen.

    `default` es la proporción que el modo quiere cuando no hay referencia, así
    que el comportamiento sin estilo aprendido queda exactamente igual.
    """
    if not style_params:
        return default
    v = style_params.get("hero_scale")
    try:
        v = float(v)
    except (TypeError, ValueError):
        return default
    # Un 3% o un 130% no es una proporción de diseño: es ruido del análisis.
    if not (0.15 <= v <= 1.0):
        return default
    return v


def _text_y(style_params: Optional[dict], default: float) -> float:
    """Posición vertical del titular según la directiva del layout."""
    if not style_params:
        return default
    pos = style_params.get("text_position")
    if pos == "top":
        return default
    if pos == "bottom":
        return 0.62
    return default


def _load_font(paths: list[str], size: int) -> ImageFont.ImageFont:
    for p in paths:
        try:
            return ImageFont.truetype(p, size)
        except (IOError, OSError):
            continue
    return ImageFont.load_default()


# ── LayerCompositor ────────────────────────────────────────────────────────

class LayerCompositor:

    def compose(
        self,
        flux_image_path: Path,
        blueprint,
        target_size: int = 1024,
        generate_print_asset: bool = True,
        learned_style: dict | None = None,
        complement_plan: dict | None = None,
        graphic_assets: list[dict] | None = None,
        side: str = "back",
    ) -> CompositorResult:

        layers_applied  = []
        filters_applied = []

        # ── Cargar imagen de Flux ──────────────────────────────────────────
        hero_img = Image.open(flux_image_path).convert("RGBA")
        hero_img = hero_img.resize((target_size, target_size), Image.LANCZOS)
        layers_applied.append("flux_base")

        filters = blueprint.filters if blueprint else None

        # ── Determinar modo de composición ────────────────────────────────
        from core.domain.design_blueprint import CompositionMode
        mode = CompositionMode.CENTERED_ICON
        if blueprint:
            try:
                mode = blueprint.composition_mode
            except AttributeError:
                pass

        # ── Si hay estilo de referencia, puede sobrescribir el modo ───────
        # El learned_style tiene composition_layout analizado por visión desde
        # las imágenes que subió el usuario — tiene prioridad sobre el blueprint.
        style_params = {}
        if learned_style:
            inferred_mode, style_params = self._parse_learned_style(learned_style)
            if inferred_mode is not None:
                mode = inferred_mode
                layers_applied.append(f"style_override:{inferred_mode.value}")

        # ── Despachar al pipeline del modo ────────────────────────────────
        if mode == CompositionMode.TEXT_OVER_ART:
            canvas = self._compose_text_over_art(hero_img, blueprint, target_size, layers_applied, filters_applied, style_params)
        elif mode == CompositionMode.ART_BLEEDS_TEXT:
            canvas = self._compose_art_bleeds_text(hero_img, blueprint, target_size, layers_applied, filters_applied, style_params)
        elif mode == CompositionMode.FULL_BLEED:
            canvas = self._compose_full_bleed(hero_img, blueprint, target_size, layers_applied, filters_applied, style_params)
        elif mode == CompositionMode.SPLIT_DIPTYCH:
            canvas = self._compose_split_diptych(hero_img, blueprint, target_size, layers_applied, filters_applied, style_params)
        elif mode == CompositionMode.EDITORIAL_STAMP:
            canvas = self._compose_editorial_stamp(hero_img, blueprint, target_size, layers_applied, filters_applied, style_params)
        else:  # CENTERED_ICON — default
            canvas = self._compose_centered_icon(hero_img, blueprint, target_size, layers_applied, filters_applied, style_params)

        # ── Aplicar paleta de colores del estilo de referencia ────────────
        # Si el usuario subió imágenes de referencia con colores específicos,
        # ajustamos el tono del canvas hacia esa paleta.
        if style_params.get("key_colors"):
            canvas = self._apply_style_color_grade(canvas, style_params["key_colors"])
            filters_applied.append("style_color_grade")

        # ── Filtros de producción globales post-composición ────────────────
        if filters and filters.distressed_cloth:
            canvas = self._apply_distressed(canvas)
            filters_applied.append("distressed_cloth")

        # ── Print asset: copia del hero procesado, fondo transparente ──────
        print_asset = self._apply_production_filters_to_hero(hero_img, blueprint, filters_applied)

        # ── DataBlock editorial ────────────────────────────────────────────
        data_block_img = None
        if blueprint and blueprint.include_data_block:
            data_block_img, canvas = self._render_data_block(canvas, blueprint, target_size)
            if data_block_img:
                layers_applied.append("data_block")

        # ── Complementos del ComplementPlan (Fase 2A) ─────────────────────
        # wordmark / seal / body_copy los decide el LLM en plan_complements()
        # DESPUÉS de ver el render; hasta ahora se planificaban y se
        # descartaban. Se renderizan aquí con fuentes reales (Pillow) — nunca
        # se le pide a Flux que "imagine" texto porque sale ilegible.
        if complement_plan:
            comp_layer, canvas = self._render_complements(
                canvas, complement_plan, blueprint, target_size, side=side,
            )
            if comp_layer is not None:
                layers_applied.append("complements")

        # ── Fase 2B: elementos gráficos extra generados aparte ──────────────
        # Cada uno es un PNG con alfa ya generado por Flux; el compositor solo
        # decide dónde va según su role.
        if graphic_assets:
            _els_for_side = [
                _ga for _ga in graphic_assets
                if str(_ga.get("side", "back")) in (side, "both")
            ]
            if _els_for_side:
                _ga_applied, canvas = self._place_graphic_elements(
                    canvas, _els_for_side, target_size, blueprint=blueprint,
                )
                layers_applied.extend(_ga_applied)

        # ── Exportar ───────────────────────────────────────────────────────
        # F0: construir el grafo ANTES de exportar. La URL del hero se deriva
        # del mismo archivo que se acaba de leer, así que grafo y PNG
        # describen exactamente la misma escena.
        scene = self.build_scene(
            target_size      = target_size,
            complement_plan  = complement_plan,
            graphic_assets   = graphic_assets,
            hero_url         = Path(flux_image_path).name,
            side             = side,
        )

        return CompositorResult(
            print_asset_png  = self._to_png_bytes(print_asset),
            composed_png     = self._to_png_bytes(canvas),
            data_block_png   = self._to_png_bytes(data_block_img) if data_block_img else None,
            layers_applied   = layers_applied,
            filters_applied  = filters_applied,
            scene            = scene,
            scene_json       = scene.to_dict(),
        )

    # ══════════════════════════════════════════════════════════════════════
    # ESTILO DE REFERENCIA — inferencia y aplicación
    # ══════════════════════════════════════════════════════════════════════

    def _parse_learned_style(
        self, learned_style: dict
    ) -> tuple["CompositionMode | None", dict]:
        """
        Lee el dict de learned_style (generado por analyze_reference_images)
        e infiere:
          1. El CompositionMode más adecuado según composition_layout,
             text_treatment, spatial_proportions y visual_hierarchy.
          2. Parámetros visuales útiles: key_colors, hero_scale, etc.

        La inferencia usa keywords del texto analizado por llava —
        no requiere clasificador separado.

        Returns:
            (CompositionMode | None, style_params dict)
            None = no se pudo inferir, mantener el modo del blueprint.
        """
        from core.domain.design_blueprint import CompositionMode

        layout      = (learned_style.get("composition_layout") or "").lower()
        text_treat  = (learned_style.get("text_treatment")     or "").lower()
        hierarchy   = (learned_style.get("visual_hierarchy")   or "").lower()
        proportions = (learned_style.get("spatial_proportions") or "").lower()
        combined    = f"{layout} {text_treat} {hierarchy} {proportions}"

        inferred_mode = None

        # ── Señales de FULL_BLEED ──────────────────────────────────────────
        # "full bleed", "covers entire", "edge to edge", "all over print"
        # "100% graphic", "fills entire canvas"
        if any(kw in combined for kw in [
            "full bleed", "full-bleed", "covers entire", "edge to edge",
            "all over", "all-over", "fills entire", "100%", "whole garment",
            "occupies entire", "full canvas",
        ]):
            inferred_mode = CompositionMode.FULL_BLEED

        # ── Señales de TEXT_OVER_ART ───────────────────────────────────────
        # "large text", "big typography", "text dominant", "text top 40%+"
        # "oversized font", "text background", "text takes"
        elif any(kw in combined for kw in [
            "large text", "large typography", "oversized text", "oversized font",
            "text dominant", "text takes top", "text takes 5", "text takes 6",
            "text takes 7", "big letters", "huge text", "giant typography",
            "text background", "text fills", "text top 4", "text top 5",
            "text top 6", "text top 7",
        ]):
            inferred_mode = CompositionMode.TEXT_OVER_ART

        # ── Señales de ART_BLEEDS_TEXT ────────────────────────────────────
        # "dripping", "bleeding", "overlapping text and art", "breaks out of",
        # "extends beyond", "figure over text", "art breaks"
        elif any(kw in combined for kw in [
            "dripping", "drip", "bleeding", "bleeds", "overlapping text",
            "breaks out", "extends beyond", "figure over text", "art over text",
            "art breaks", "emerging from text", "breaks through", "cracks",
            "rupture",
        ]):
            inferred_mode = CompositionMode.ART_BLEEDS_TEXT

        # ── Señales de SPLIT_DIPTYCH ──────────────────────────────────────
        # "split", "divided", "two halves", "diptych", "upper half", "lower half"
        # "top section", "bottom section", "divided by line"
        elif any(kw in combined for kw in [
            "split", "divided", "two halves", "diptych", "upper half",
            "lower half", "top half", "bottom half", "divided by",
            "dividing line", "two sections", "two elements opposing",
        ]):
            inferred_mode = CompositionMode.SPLIT_DIPTYCH

        # ── Señales de EDITORIAL_STAMP ────────────────────────────────────
        # "letter spacing", "spaced text", "minimal", "editorial", "clean layout"
        # "small graphic", "text with spacing", "negative space"
        elif any(kw in combined for kw in [
            "letter spacing", "letter-spacing", "spaced text", "tracked",
            "editorial", "minimal layout", "clean layout", "negative space dominant",
            "small graphic", "text centered", "text with wide", "sparse",
        ]):
            inferred_mode = CompositionMode.EDITORIAL_STAMP

        # ── Extraer parámetros del estilo ──────────────────────────────────
        style_params: dict = {}

        # Colores clave
        key_colors = learned_style.get("key_colors") or []
        if key_colors:
            # Filtrar hexadecimales válidos
            valid = [c for c in key_colors if isinstance(c, str) and c.startswith("#") and len(c) in (4, 7)]
            if valid:
                style_params["key_colors"] = valid[:5]

        # ── Proporción del gráfico ─────────────────────────────────────────
        # Esto SÍ es una directiva y hay que leerla bien. Los análisis reales
        # dicen cosas como:
        #   Japan   "70% de espacio ocupado por la imagen central, 30% vacío"
        #   balance "80% ilustración, 20% espacio vacío"
        #   angel   "Diseño principal 60%, texto 30%, espacio vacío 10%"
        #   cuadros "Text: 20-25%, playing cards: 70-80%, empty space: 5-10%"
        #
        # Promediar esos números da 50 para Japan, 45 para angel y 80 para
        # balance — la mitad de lo que dice la referencia, que es exactamente
        # el bug que se estaba报告中. La lectura correcta es: el gráfico es
        # la cuota dominante, así que se toma el MAYOR porcentaje que no
        # pertenezca al texto. Da 70, 80, 60 y 80 respectivamente.
        import re
        def _pcts(blob: str) -> list[int]:
            return [int(m) for m in re.findall(r"(\d{2,3})\s*%", blob or "")
                    if 5 <= int(m) <= 100]

        # El texto se mide aparte: "20% para el texto" NO es la cuota del arte.
        texto_pcts = _pcts(text_treat)
        candidatos = _pcts(proportions) or _pcts(layout)
        arte = [x for x in candidatos if x not in texto_pcts]
        if not arte:
            # Sólo hay cuotas de texto: el gráfico se queda con el resto.
            arte = [max(0, 100 - x) for x in texto_pcts]
        if arte:
            style_params["hero_scale"] = max(arte) / 100.0

        # ── Tratamiento de la tipografía ───────────────────────────────────
        # Esto es lo que el análisis llama "directrices para crear textos".
        # Antes se reducía a tres valores y dos de ellos nunca llegaban a
        # ningún lado.
        if "drip" in text_treat:
            style_params["typo_style"] = "dripping"
        elif "distress" in text_treat or "grieta" in text_treat or "weathered" in text_treat:
            style_params["typo_style"] = "distressed"
        else:
            style_params["typo_style"] = "clean"

        if any(k in text_treat for k in ("bold", "grueso", "thick", "heavy", "black")):
            style_params["typo_weight"] = "bold"
        if "condens" in text_treat or "estrech" in text_treat or "compressed" in text_treat:
            style_params["typo_width"] = "condensed"
        if "capitaliz" in text_treat or "mayuscul" in text_treat or "uppercase" in text_treat:
            style_params["typo_case"] = "upper"
        elif "minusc" in text_treat or "lowercase" in text_treat:
            style_params["typo_case"] = "lower"

        # "pequeño", "small", "chico" → el texto no debecomes devorando el arte.
        if any(k in text_treat for k in ("pequeñ", "pequen", "small", "discret", "chico", "sutil")):
            style_params["typo_scale"] = 0.09
        elif any(k in text_treat for k in ("enorme", "gigante", "huge", "grande", "dominante")):
            style_params["typo_scale"] = 0.22

        # ── Dónde va el texto según el layout ──────────────────────────────
        if any(k in combined for k in ("text top", "texto arriba", "arriba",
                                       "superior", "top section", "top of")):
            style_params["text_position"] = "top"
        elif any(k in combined for k in ("text bottom", "texto abajo", "inferior",
                                         "bottom", "lower")):
            style_params["text_position"] = "bottom"

        return inferred_mode, style_params

    def _apply_style_color_grade(
        self, canvas: Image.Image, key_colors: list[str]
    ) -> Image.Image:
        """
        Aplica un color grading sutil hacia la paleta de la referencia.
        No recolorea el canvas — solo empuja el tono global hacia esos colores.
        Operación: mezcla muy suave (10-15%) del color promedio de la paleta
        con el canvas en modo overlay.
        """
        if not key_colors:
            return canvas

        # Parsear hex a RGB
        def hex_to_rgb(h: str) -> tuple[int, int, int]:
            h = h.lstrip("#")
            if len(h) == 3:
                h = "".join(c*2 for c in h)
            try:
                return tuple(int(h[i:i+2], 16) for i in (0, 2, 4))
            except Exception:
                return (128, 128, 128)

        rgbs = [hex_to_rgb(c) for c in key_colors[:4]]
        avg_r = int(sum(r for r, g, b in rgbs) / len(rgbs))
        avg_g = int(sum(g for r, g, b in rgbs) / len(rgbs))
        avg_b = int(sum(b for r, g, b in rgbs) / len(rgbs))

        # Crear capa de color plano con muy baja opacidad (12%)
        size = canvas.size
        color_layer = Image.new("RGBA", size, (avg_r, avg_g, avg_b, 30))

        # Overlay sutil — solo sobre la zona con contenido (alfa > 0)
        canvas_arr = np.array(canvas, dtype=np.float32)
        color_arr  = np.array(color_layer, dtype=np.float32)

        # Solo aplicar donde el canvas tiene contenido
        mask = canvas_arr[:, :, 3:4] / 255.0
        blended_rgb = (
            canvas_arr[:, :, :3] * (1 - mask * 0.12) +
            color_arr[:, :, :3]  * (mask * 0.12)
        )
        result = canvas_arr.copy()
        result[:, :, :3] = blended_rgb
        return Image.fromarray(result.clip(0, 255).astype(np.uint8), "RGBA")

    # ══════════════════════════════════════════════════════════════════════
    # MODOS DE COMPOSICIÓN
    # ══════════════════════════════════════════════════════════════════════

    def _compose_centered_icon(
        self, hero: Image.Image, blueprint, size: int,
        layers: list, filters_applied: list,
        style_params: Optional[dict] = None,
    ) -> Image.Image:
        """
        CENTERED_ICON — gráfico único centrado, fondo limpio con textura del bloque.
        Clásico y limpio. El sujeto domina sin competencia.
        """
        canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))

        # Fondo del bloque
        bg = self._build_background_layer(size, blueprint)
        if bg:
            canvas = Image.alpha_composite(canvas, bg)
            layers.append("background_asset")

        # Hero procesado con filtros
        processed = self._apply_production_filters_to_hero(hero, blueprint, filters_applied)

        canvas = Image.alpha_composite(canvas, processed)
        layers.append("hero_centered")
        return canvas

    # ──────────────────────────────────────────────────────────────────────

    def _compose_text_over_art(
        self, hero: Image.Image, blueprint, size: int,
        layers: list, filters_applied: list,
        style_params: Optional[dict] = None,
    ) -> Image.Image:
        """
        TEXT_OVER_ART — tipografía ENORME como capa dominante (60-70% del canvas).
        El arte se integra detrás de las letras. Letras y arte se fusionan.
        Inspiración: DRIFTING (tipografía distressed gigante + casco emergiendo).
        """
        canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))

        # ── 1. Fondo de bloque ─────────────────────────────────────────────
        bg = self._build_background_layer(size, blueprint)
        if bg:
            canvas = Image.alpha_composite(canvas, bg)
            layers.append("background_asset")

        # ── 2. Hero procesado — ocupa zona inferior/central ────────────────
        processed = self._apply_production_filters_to_hero(hero, blueprint, filters_applied)

        # Escalar el hero según la referencia (el modo usa 75% si no hay)
        hero_size = int(size * _hero_scale(style_params, 0.75))
        processed = processed.resize((hero_size, hero_size), Image.LANCZOS)
        hero_x = (size - hero_size) // 2
        hero_y = int(size * 0.28)   # empieza en el 28% — queda detrás del texto

        hero_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        hero_layer.paste(processed, (hero_x, hero_y), processed)
        canvas = Image.alpha_composite(canvas, hero_layer)
        layers.append("hero_behind_text")

        # ── 3. Tipografía enorme — capa dominante ─────────────────────────
        title = getattr(blueprint.data_block, "line1", "") or "MADWAYS"
        typo_layer = self._render_giant_typography(
            text       = title.upper(),
            size       = size,
            style      = (style_params or {}).get("typo_style", "distressed"),
            blueprint  = blueprint,
            y_position = _text_y(style_params, 0.08),
            font_scale = (style_params or {}).get("typo_scale", 0.18),
            style_params = style_params,
        )
        # Fusión multiply: el arte se ve a través de las letras
        canvas = self._blend_multiply_alpha(canvas, typo_layer, opacity=0.82)
        layers.append("giant_typography")

        # ── 4. Pequeña marca en la esquina inferior ────────────────────────
        canvas = self._render_brand_stamp(canvas, blueprint, size, position="bottom_center")
        layers.append("brand_stamp")

        return canvas

    # ──────────────────────────────────────────────────────────────────────

    def _compose_art_bleeds_text(
        self, hero: Image.Image, blueprint, size: int,
        layers: list, filters_applied: list,
        style_params: Optional[dict] = None,
    ) -> Image.Image:
        """
        ART_BLEEDS_TEXT — el arte ROMPE los bordes del texto, sangra sobre él.
        Las letras tienen efecto dripping. El objeto es más grande que el espacio.
        Inspiración: Angel (figura de mármol que emerge de letras con dripping).
        """
        canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))

        # ── 1. Fondo del bloque ────────────────────────────────────────────
        bg = self._build_background_layer(size, blueprint)
        if bg:
            canvas = Image.alpha_composite(canvas, bg)
            layers.append("background_asset")

        # ── 2. Tipografía con dripping — capa intermedia ──────────────────
        title = getattr(blueprint.data_block, "line1", "") or "MADWAYS"
        typo_layer = self._render_giant_typography(
            text       = title.upper(),
            size       = size,
            style      = (style_params or {}).get("typo_style", "dripping"),
            blueprint  = blueprint,
            y_position = _text_y(style_params, 0.05),
            font_scale = (style_params or {}).get("typo_scale", 0.20),
            style_params = style_params,
        )
        canvas = Image.alpha_composite(canvas, typo_layer)
        layers.append("dripping_typography")

        # ── 3. Hero procesado ENCIMA del texto — rompe sus bordes ─────────
        processed = self._apply_production_filters_to_hero(hero, blueprint, filters_applied)

        # Hero más grande que el área del texto para que lo rompa
        hero_size = int(size * _hero_scale(style_params, 0.82))
        processed = processed.resize((hero_size, hero_size), Image.LANCZOS)
        hero_x = (size - hero_size) // 2
        hero_y = int(size * 0.18)   # superpuesto sobre el texto

        # Eliminar fondo blanco del hero para que se integre limpiamente
        processed = self._remove_white_background(processed, threshold=240)

        hero_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        hero_layer.paste(processed, (hero_x, hero_y), processed)
        canvas = Image.alpha_composite(canvas, hero_layer)
        layers.append("hero_over_text")

        # ── 4. Texto pequeño editorial debajo ─────────────────────────────
        canvas = self._render_brand_stamp(canvas, blueprint, size, position="bottom_center")
        layers.append("brand_stamp")

        return canvas

    # ──────────────────────────────────────────────────────────────────────

    def _compose_full_bleed(
        self, hero: Image.Image, blueprint, size: int,
        layers: list, filters_applied: list,
        style_params: Optional[dict] = None,
    ) -> Image.Image:
        """
        FULL_BLEED — la ilustración ocupa TODO el canvas.
        Textura de fondo integrada. Sin márgenes neutros.
        Inspiración: vikingo con runas que cubre toda la prenda.
        """
        canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))

        # ── 1. Hero procesado a tamaño completo ───────────────────────────
        # Para full bleed: el hero ocupa todo el canvas
        # Aplicar textura de fondo del bloque SOBRE el hero (no detrás)
        processed = self._apply_production_filters_to_hero(hero, blueprint, filters_applied)

        canvas = Image.alpha_composite(canvas, processed)
        layers.append("hero_full_bleed")

        # ── 2. Textura de bloque sobre el hero (integrada, muy sutil) ─────
        bg = self._build_background_layer(size, blueprint)
        if bg:
            # Bajar opacidad del bg para que sea textura, no reemplazo
            bg_arr = np.array(bg, dtype=np.float32)
            bg_arr[:, :, 3] *= 0.35   # 35% de opacidad
            bg_faded = Image.fromarray(bg_arr.clip(0, 255).astype(np.uint8), "RGBA")
            canvas = Image.alpha_composite(canvas, bg_faded)
            layers.append("texture_overlay")

        # ── 3. Viñeta de bordes para dar profundidad ───────────────────────
        vignette = self._make_vignette(size, intensity=0.55)
        canvas = Image.alpha_composite(canvas, vignette)
        layers.append("vignette")

        # ── 4. Marca MADWAYS discreta en zona inferior ─────────────────────
        canvas = self._render_brand_stamp(canvas, blueprint, size, position="bottom_center")
        layers.append("brand_stamp")

        return canvas

    # ──────────────────────────────────────────────────────────────────────

    def _compose_split_diptych(
        self, hero: Image.Image, blueprint, size: int,
        layers: list, filters_applied: list,
        style_params: Optional[dict] = None,
    ) -> Image.Image:
        """
        SPLIT_DIPTYCH — dos elementos en tensión visual, divididos por una línea.
        El hero ocupa la mitad superior. La mitad inferior es su opuesto visual.
        Inspiración: BALANCE (cerebro arriba / corazón abajo con línea de cota).
        """
        canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))

        # ── 1. Fondo del bloque ────────────────────────────────────────────
        bg = self._build_background_layer(size, blueprint)
        if bg:
            canvas = Image.alpha_composite(canvas, bg)
            layers.append("background_asset")

        # ── 2. Hero en mitad superior (60%) ───────────────────────────────
        processed = self._apply_production_filters_to_hero(hero, blueprint, filters_applied)

        top_h    = int(size * _hero_scale(style_params, 0.60))
        top_hero = processed.resize((size, top_h), Image.LANCZOS)
        top_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        top_layer.paste(top_hero, (0, 0), top_hero)
        canvas = Image.alpha_composite(canvas, top_layer)
        layers.append("hero_top_half")

        # ── 3. Línea divisoria central + cotas ────────────────────────────
        div_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(div_layer)

        # Determinar color según luminancia del blueprint
        from core.domain.design_blueprint import VisualTone
        dark_tones = {VisualTone.DARK_HEAVY, VisualTone.CHAOTIC, VisualTone.EPIC}
        line_color = (220, 220, 210, 160) if blueprint.visual_tone in dark_tones else (20, 20, 20, 140)

        div_y = int(size * 0.61)
        margin = int(size * 0.08)
        draw.line([(margin, div_y), (size - margin, div_y)], fill=line_color, width=1)

        # Líneas de cota (ticks en extremos)
        tick_h = int(size * 0.015)
        draw.line([(margin, div_y - tick_h), (margin, div_y + tick_h)], fill=line_color, width=1)
        draw.line([(size - margin, div_y - tick_h), (size - margin, div_y + tick_h)], fill=line_color, width=1)

        # Rectángulo punteado — enmarca la composición
        rect_margin = int(size * 0.07)
        for i in range(0, size - rect_margin*2, 12):
            # Top
            draw.point((rect_margin + i, rect_margin), fill=(*line_color[:3], 60))
            # Bottom
            draw.point((rect_margin + i, size - rect_margin), fill=(*line_color[:3], 60))
        for i in range(0, size - rect_margin*2, 12):
            draw.point((rect_margin, rect_margin + i), fill=(*line_color[:3], 60))
            draw.point((size - rect_margin, rect_margin + i), fill=(*line_color[:3], 60))

        canvas = Image.alpha_composite(canvas, div_layer)
        layers.append("division_line")

        # ── 4. Título centrado entre las dos mitades ───────────────────────
        title = getattr(blueprint.data_block, "line1", "") or ""
        if title:
            title_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            tdraw = ImageDraw.Draw(title_layer)
            font_size = max(int(size * 0.042), 28)
            font = _load_font(_FONT_DISPLAY, font_size)
            # Letter-spacing simulado
            spaced = "  ".join(title.upper())
            bb = tdraw.textbbox((0, 0), spaced, font=font)
            tx = (size - (bb[2] - bb[0])) // 2
            ty = div_y - (bb[3] - bb[1]) // 2
            # Sombra
            tdraw.text((tx+1, ty+1), spaced, font=font, fill=(*line_color[:3], 80))
            tdraw.text((tx, ty), spaced, font=font, fill=line_color)
            canvas = Image.alpha_composite(canvas, title_layer)
            layers.append("diptych_title")

        # ── 5. Marca ───────────────────────────────────────────────────────
        canvas = self._render_brand_stamp(canvas, blueprint, size, position="bottom_center")
        layers.append("brand_stamp")

        return canvas

    # ──────────────────────────────────────────────────────────────────────

    def _compose_editorial_stamp(
        self, hero: Image.Image, blueprint, size: int,
        layers: list, filters_applied: list,
        style_params: Optional[dict] = None,
    ) -> Image.Image:
        """
        EDITORIAL_STAMP — tipografía editorial con letter-spacing amplio.
        Arte como elemento secundario discreto. Limpio, sofisticado.
        Inspiración: BALANCE (texto espaciado pecho / figura médica espalda).
        """
        canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))

        # ── 1. Fondo del bloque ────────────────────────────────────────────
        bg = self._build_background_layer(size, blueprint)
        if bg:
            canvas = Image.alpha_composite(canvas, bg)
            layers.append("background_asset")

        # ── 2. Hero reducido y discreto — zona superior ────────────────────
        processed = self._apply_production_filters_to_hero(hero, blueprint, filters_applied)

        # Arte al 55% del canvas, centrado en la mitad superior
        hero_size = int(size * _hero_scale(style_params, 0.55))
        processed = processed.resize((hero_size, hero_size), Image.LANCZOS)
        processed = self._remove_white_background(processed, threshold=235)

        hero_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        hx = (size - hero_size) // 2
        hy = int(size * 0.08)
        hero_layer.paste(processed, (hx, hy), processed)
        canvas = Image.alpha_composite(canvas, hero_layer)
        layers.append("hero_editorial_secondary")

        # ── 3. Título con letter-spacing editorial ─────────────────────────
        title = getattr(blueprint.data_block, "line1", "") or "MADWAYS"
        title_layer = self._render_editorial_title(
            text      = title.upper(),
            size      = size,
            blueprint = blueprint,
            y_frac    = 0.70,   # posición vertical: 70% del canvas
        )
        canvas = Image.alpha_composite(canvas, title_layer)
        layers.append("editorial_title")

        # ── 4. Separadores y subtítulo ─────────────────────────────────────
        canvas = self._render_brand_stamp(canvas, blueprint, size, position="bottom_center")
        layers.append("brand_stamp")

        return canvas

    # ══════════════════════════════════════════════════════════════════════
    # HELPERS DE TIPOGRAFÍA
    # ══════════════════════════════════════════════════════════════════════

    def _render_giant_typography(
        self,
        text: str,
        size: int,
        style: str,        # "clean" | "distressed" | "dripping"
        blueprint,
        y_position: float = 0.05,
        font_scale: float = 0.18,
        style_params: Optional[dict] = None,
    ) -> Image.Image:
        """
        Renderiza tipografía enorme que ocupa la mayoría del canvas.
        Estilos: clean, distressed (grietas), dripping (goteo).

        `style_params` son las directrices del estilo de referencia (peso,
        condensada, treatment). Sin ellas el render es idéntico al de antes.
        """
        from core.domain.design_blueprint import VisualTone
        dark_tones = {VisualTone.DARK_HEAVY, VisualTone.CHAOTIC, VisualTone.EPIC}

        layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw  = ImageDraw.Draw(layer)

        # Color según tono
        if blueprint and blueprint.visual_tone in dark_tones:
            text_color  = (230, 228, 220, 210)
            shadow_color = (0, 0, 0, 120)
        else:
            text_color  = (18, 16, 12, 210)
            shadow_color = (255, 255, 255, 80)

        # La familia sale de la directiva del estilo de referencia: "bold"
        # pide la grotesca pesada, "condensada" la estrecha, y si no dice nada
        # se usa la del modo. Antes el peso era _FONT_DISPLAY fijo y la
        # palabra "bold" de la referencia no cambiaba nada en la pantalla.
        weight    = (style_params or {}).get("typo_weight", "bold")
        cond      = (style_params or {}).get("typo_width", "normal")
        if cond == "condensed":
            fam = _FONT_DISPLAY_CONDENSED
        elif weight == "regular":
            fam = _FONT_DISPLAY_LIGHT
        else:
            fam = _FONT_DISPLAY

        # Calcular tamaño de fuente para que el texto llene el ancho
        font_size_init = int(size * font_scale)
        font = _load_font(fam, font_size_init)

        # Ajustar tamaño para que llene ~88% del ancho
        target_w = int(size * 0.88)
        for _ in range(12):
            bb = draw.textbbox((0, 0), text, font=font)
            tw = bb[2] - bb[0]
            if abs(tw - target_w) < size * 0.03:
                break
            font_size_init = int(font_size_init * target_w / max(tw, 1))
            font = _load_font(fam, font_size_init)

        bb   = draw.textbbox((0, 0), text, font=font)
        tw   = bb[2] - bb[0]
        th   = bb[3] - bb[1]
        tx   = (size - tw) // 2
        ty   = int(size * y_position)

        # Sombra offset
        draw.text((tx + 3, ty + 3), text, font=font, fill=shadow_color)
        # Texto principal
        draw.text((tx, ty), text, font=font, fill=text_color)

        # ── Efecto distressed ──────────────────────────────────────────────
        if style == "distressed":
            layer = self._apply_text_distressed(layer, text_bbox=(tx, ty, tx+tw, ty+th))

        # ── Efecto dripping ────────────────────────────────────────────────
        elif style == "dripping":
            layer = self._apply_text_dripping(layer, text_bbox=(tx, ty, tx+tw, ty+th),
                                               text_color=text_color)

        return layer

    def _apply_text_distressed(
        self, layer: Image.Image, text_bbox: tuple
    ) -> Image.Image:
        """
        Aplica grietas y desgaste al texto — look streetwear envejecido.
        """
        rng = random.Random(42)
        crack_layer = Image.new("RGBA", layer.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(crack_layer)

        tx0, ty0, tx1, ty1 = text_bbox
        w = tx1 - tx0
        h = ty1 - ty0

        # Grietas horizontales que cruzan las letras
        for _ in range(int(w / 18)):
            x_start = rng.randint(tx0, tx1)
            y_pos   = rng.randint(ty0, ty1)
            crack_w = rng.randint(int(w * 0.05), int(w * 0.25))
            alpha_c = rng.randint(120, 200)
            draw.line(
                [(x_start, y_pos), (x_start + crack_w, y_pos + rng.randint(-3, 3))],
                fill=(0, 0, 0, alpha_c), width=rng.randint(1, 3)
            )

        # Ruido de puntos sobre el texto
        size = layer.size[0]
        for _ in range(int(size * 0.8)):
            px = rng.randint(tx0, tx1)
            py = rng.randint(ty0, ty1)
            alpha_p = rng.randint(60, 150)
            draw.point((px, py), fill=(0, 0, 0, alpha_p))

        return Image.alpha_composite(layer, crack_layer)

    def _apply_text_dripping(
        self, layer: Image.Image, text_bbox: tuple, text_color: tuple
    ) -> Image.Image:
        """
        Simula goteo desde la base de las letras — efecto dripping.
        """
        rng = random.Random(7)
        drip_layer = Image.new("RGBA", layer.size, (0, 0, 0, 0))
        draw = ImageDraw.Draw(drip_layer)

        tx0, ty0, tx1, ty1 = text_bbox
        w = tx1 - tx0
        n_drips = int(w / 22)

        for _ in range(n_drips):
            x = rng.randint(tx0 + int(w * 0.05), tx1 - int(w * 0.05))
            drip_len  = rng.randint(int(layer.size[1] * 0.04), int(layer.size[1] * 0.18))
            drip_w    = rng.randint(3, 9)
            alpha_drip = rng.randint(160, 220)
            color_drip = (*text_color[:3], alpha_drip)

            # Gota principal (rectángulo que se afina hacia abajo)
            for seg in range(drip_len):
                progress = seg / drip_len
                w_seg    = max(1, int(drip_w * (1 - progress * 0.7)))
                alpha_seg = int(alpha_drip * (1 - progress * 0.5))
                y_seg    = ty1 + seg
                if y_seg < layer.size[1]:
                    x_off = rng.randint(-1, 1)
                    draw.ellipse(
                        [x + x_off - w_seg//2, y_seg, x + x_off + w_seg//2, y_seg + 2],
                        fill=(*text_color[:3], alpha_seg)
                    )

            # Cabeza de la gota (círculo al final)
            drop_r = rng.randint(drip_w // 2, drip_w)
            drop_y = ty1 + drip_len
            if drop_y + drop_r < layer.size[1]:
                draw.ellipse(
                    [x - drop_r, drop_y, x + drop_r, drop_y + drop_r * 2],
                    fill=color_drip
                )

        return Image.alpha_composite(layer, drip_layer)

    def _render_editorial_title(
        self,
        text: str,
        size: int,
        blueprint,
        y_frac: float = 0.70,
    ) -> Image.Image:
        """
        Título editorial con letter-spacing amplio y separadores finos.
        Estilo BALANCE — limpio, espaciado, sofisticado.
        """
        from core.domain.design_blueprint import VisualTone
        dark_tones = {VisualTone.DARK_HEAVY, VisualTone.CHAOTIC, VisualTone.EPIC}

        layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw  = ImageDraw.Draw(layer)

        if blueprint and blueprint.visual_tone in dark_tones:
            text_color = (230, 228, 220, 240)
            sep_color  = (230, 228, 220, 80)
        else:
            text_color = (15, 15, 15, 240)
            sep_color  = (15, 15, 15, 80)

        # Simular letter-spacing amplio
        spaced = "  ".join(text)
        font_size = max(int(size * 0.048), 32)
        font = _load_font(_FONT_DISPLAY, font_size)

        bb = draw.textbbox((0, 0), spaced, font=font)
        tw = bb[2] - bb[0]
        th = bb[3] - bb[1]
        tx = (size - tw) // 2
        ty = int(size * y_frac)

        # Separador superior
        sep_w = max(tw + int(size * 0.06), int(size * 0.35))
        draw.line([(size//2 - sep_w//2, ty - int(size*0.018)),
                   (size//2 + sep_w//2, ty - int(size*0.018))],
                  fill=sep_color, width=1)

        # Texto
        draw.text((tx+1, ty+1), spaced, font=font, fill=(*text_color[:3], 80))
        draw.text((tx, ty), spaced, font=font, fill=text_color)

        # Separador inferior
        draw.line([(size//2 - sep_w//2, ty + th + int(size*0.012)),
                   (size//2 + sep_w//2, ty + th + int(size*0.012))],
                  fill=sep_color, width=1)

        return layer

    def _render_brand_stamp(
        self, canvas: Image.Image, blueprint, size: int,
        position: str = "bottom_center",
    ) -> Image.Image:
        """
        Renderiza el sello MADWAYS + autor/subtítulo en posición discreta.
        """
        from core.domain.design_blueprint import VisualTone
        dark_tones = {VisualTone.DARK_HEAVY, VisualTone.CHAOTIC, VisualTone.EPIC}

        stamp_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw = ImageDraw.Draw(stamp_layer)

        if blueprint and blueprint.visual_tone in dark_tones:
            author_color = (180, 178, 168, 180)
            brand_color  = (41, 220, 20, 220)   # verde neón
            sep_color    = (220, 218, 208, 60)
        else:
            author_color = (55, 55, 55, 180)
            brand_color  = (0, 110, 15, 220)
            sep_color    = (20, 20, 20, 60)

        # Líneas de texto
        line2 = getattr(blueprint.data_block, "line2", "") if blueprint else ""
        line3 = getattr(blueprint.data_block, "line3", "MADWAYS") if blueprint else "MADWAYS"
        if not line3:
            line3 = "MADWAYS"

        font_author = _load_font(_FONT_BODY,  max(int(size * 0.018), 12))
        font_brand  = _load_font(_FONT_MONO,  max(int(size * 0.014), 10))

        # Calcular posición
        if position == "bottom_center":
            base_y = int(size * 0.88)
        else:
            base_y = int(size * 0.88)

        cx = size // 2

        # Separador fino
        sep_w = int(size * 0.20)
        draw.line([(cx - sep_w//2, base_y - int(size*0.012)),
                   (cx + sep_w//2, base_y - int(size*0.012))],
                  fill=sep_color, width=1)

        cur_y = base_y
        # Autor (line2)
        if line2:
            bb = draw.textbbox((0, 0), line2, font=font_author)
            ax = cx - (bb[2] - bb[0]) // 2
            draw.text((ax, cur_y), line2, font=font_author, fill=author_color)
            cur_y += (bb[3] - bb[1]) + int(size * 0.006)

        # Marca (line3 = MADWAYS)
        brand_spaced = " ".join(line3.upper())
        bb3 = draw.textbbox((0, 0), brand_spaced, font=font_brand)
        bx  = cx - (bb3[2] - bb3[0]) // 2
        draw.text((bx+1, cur_y+1), brand_spaced, font=font_brand, fill=(0,0,0,60))
        draw.text((bx, cur_y), brand_spaced, font=font_brand, fill=brand_color)

        return Image.alpha_composite(canvas, stamp_layer)

    # ══════════════════════════════════════════════════════════════════════
    # UTILIDADES DE IMAGEN
    # ══════════════════════════════════════════════════════════════════════

    def _remove_white_background(
        self, img: Image.Image, threshold: int = 240
    ) -> Image.Image:
        """
        Convierte los píxeles blancos/claros en transparentes.
        Útil para integrar el hero de Flux sobre otras capas.
        """
        img = img.convert("RGBA")
        data = np.array(img, dtype=np.float32)

        r, g, b, a = data[:,:,0], data[:,:,1], data[:,:,2], data[:,:,3]

        # Luminancia del píxel
        lum = 0.299*r + 0.587*g + 0.114*b

        # Máscara de píxeles a eliminar: claros y poco saturados
        saturation = (np.maximum(r, np.maximum(g, b)) - np.minimum(r, np.minimum(g, b)))
        is_white   = (lum > threshold) & (saturation < 25)

        # Transición suave en el borde (anti-alias)
        fade_zone  = (lum > threshold - 20) & (lum <= threshold) & (saturation < 40)
        fade_alpha = ((threshold - lum[fade_zone]) / 20 * 255).clip(0, 255)

        new_alpha      = a.copy()
        new_alpha[is_white]  = 0
        new_alpha[fade_zone] = np.minimum(new_alpha[fade_zone], fade_alpha)

        data[:,:,3] = new_alpha
        return Image.fromarray(data.clip(0,255).astype(np.uint8), "RGBA")

    def _blend_multiply_alpha(
        self, base: Image.Image, overlay: Image.Image, opacity: float = 0.85
    ) -> Image.Image:
        """
        Fusiona overlay sobre base con blend mode multiply.
        Las zonas oscuras del overlay "queman" la base. Las claras son transparentes.
        Útil para TEXT_OVER_ART: el arte se ve a través de las letras.
        """
        base_arr    = np.array(base,    dtype=np.float32) / 255.0
        overlay_arr = np.array(overlay, dtype=np.float32) / 255.0

        # Multiply en canales RGB
        mult_rgb = base_arr[:,:,:3] * overlay_arr[:,:,:3]

        # Alpha del overlay controla cuánto afecta
        ov_alpha = overlay_arr[:,:,3:4] * opacity
        result_rgb = base_arr[:,:,:3] * (1 - ov_alpha) + mult_rgb * ov_alpha

        # Alpha resultante: máximo de ambos
        result_alpha = np.maximum(base_arr[:,:,3:4], overlay_arr[:,:,3:4] * opacity)

        result = np.concatenate([result_rgb, result_alpha], axis=2)
        return Image.fromarray((result * 255).clip(0,255).astype(np.uint8), "RGBA")

    def _make_vignette(self, size: int, intensity: float = 0.5) -> Image.Image:
        """Viñeta oscura radial para dar profundidad a full bleed."""
        layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw  = ImageDraw.Draw(layer)
        cx, cy = size // 2, size // 2
        max_r  = int(size * 0.72)
        steps  = 80
        for i in range(steps):
            r     = int(max_r * (1 - i / steps))
            alpha = int(intensity * 255 * (i / steps) ** 1.5)
            draw.ellipse([cx-r, cy-r, cx+r, cy+r], outline=(0,0,0,alpha), width=max(1, size//120))
        return layer

    # ══════════════════════════════════════════════════════════════════════
    # FONDOS POR BLOQUE (sin cambios respecto a v50)
    # ══════════════════════════════════════════════════════════════════════

    def _build_background_layer(self, size: int, blueprint) -> Optional[Image.Image]:
        if not blueprint:
            return None
        from core.domain.design_blueprint import LiteraryBlock
        block = blueprint.block
        if block == LiteraryBlock.A_SCIENCES:
            return self._bg_blueprint_grid(size)
        elif block == LiteraryBlock.B_PHILOSOPHY:
            return self._bg_propaganda_noise(size)
        elif block == LiteraryBlock.C_FICTION:
            return self._bg_dark_smoke(size)
        elif block == LiteraryBlock.D_ROMANCE:
            return self._bg_noise_gradient_romantic(size)
        elif block == LiteraryBlock.E_SPECIAL:
            return self._bg_aged_paper_texture(size)
        return None

    def _bg_blueprint_grid(self, size: int) -> Image.Image:
        layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw  = ImageDraw.Draw(layer)
        step  = size // 20
        color = (74, 144, 164, 18)
        for x in range(0, size, step):
            draw.line([(x, 0), (x, size)], fill=color, width=1)
        for y in range(0, size, step):
            draw.line([(0, y), (size, y)], fill=color, width=1)
        for i in range(0, size, step * 4):
            draw.line([(i, 0), (0, i)], fill=(74, 144, 164, 8), width=1)
        return layer

    def _bg_propaganda_noise(self, size: int) -> Image.Image:
        layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw  = ImageDraw.Draw(layer)
        rng   = random.Random(42)
        for y in range(0, size, rng.randint(3, 8)):
            alpha = rng.randint(5, 20)
            x_off = rng.randint(0, size // 4)
            draw.line([(x_off, y), (size, y)], fill=(255, 255, 255, alpha), width=1)
        draw.rectangle([0, int(size * 0.85), int(size * 0.6), size], fill=(0, 0, 0, 30))
        return layer

    def _bg_dark_smoke(self, size: int) -> Image.Image:
        layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw  = ImageDraw.Draw(layer)
        for i in range(60):
            alpha = int(i * 1.8)
            m     = i * (size // 120)
            if m < size // 2:
                draw.rectangle([m, m, size - m, size - m], outline=(0, 0, 0, alpha))
        for corner in [(0, 0), (size, 0), (0, size), (size, size)]:
            for r in range(0, size // 3, 8):
                alpha = max(0, int(40 - r * 0.15))
                x0 = corner[0] - r
                y0 = corner[1] - r
                draw.ellipse([x0, y0, x0 + r * 2, y0 + r * 2], fill=(0, 0, 0, alpha))
        return layer

    def _bg_noise_gradient_romantic(self, size: int) -> Image.Image:
        rng  = np.random.default_rng(7)
        grad = (np.arange(size, dtype=np.float32) / size * 25)
        noise = rng.integers(0, 11, size=size).astype(np.float32)
        row_alpha = np.clip(grad + noise - 15, 0, 255).astype(np.uint8)
        data = np.zeros((size, size, 4), dtype=np.uint8)
        data[:, :, 0] = 180
        data[:, :, 1] = 150
        data[:, :, 2] = 160
        data[:, :, 3] = row_alpha[:, None]
        layer = Image.fromarray(data, "RGBA")
        return layer.filter(ImageFilter.GaussianBlur(radius=3))

    def _bg_aged_paper_texture(self, size: int) -> Image.Image:
        layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw  = ImageDraw.Draw(layer)
        rng   = random.Random(13)
        for _ in range(8):
            x = rng.randint(0, size)
            y = rng.randint(0, size)
            r = rng.randint(size // 12, size // 5)
            alpha = rng.randint(8, 22)
            draw.ellipse([x-r, y-r, x+r, y+r], fill=(120, 80, 40, alpha))
        for i in range(20):
            alpha = int(i * 1.2)
            m     = i * (size // 80)
            if m < size // 2:
                draw.rectangle([m, m, size-m, size-m], outline=(80, 60, 30, alpha))
        return layer

    # ══════════════════════════════════════════════════════════════════════
    # FILTROS DE PRODUCCIÓN
    # ══════════════════════════════════════════════════════════════════════

    def _apply_production_filters_to_hero(
        self, hero: Image.Image, blueprint, filters_applied: list,
    ) -> Image.Image:
        """Aplica los filtros de producción que actúan sobre el hero.
        B6: halftone/noise_gradient solo llegaban a CENTERED_ICON; el resto de
        modos y el print asset los ignoraban silenciosamente."""
        filters = getattr(blueprint, "filters", None) if blueprint else None
        processed = hero.copy()
        if filters and filters.chiaroscuro and "chiaroscuro" not in filters_applied:
            processed = self._apply_chiaroscuro(processed)
            filters_applied.append("chiaroscuro")
        if filters and filters.halftone_overlay and "halftone" not in filters_applied:
            processed = self._apply_halftone(processed, dot_size=4)
            filters_applied.append("halftone")
        if filters and filters.noise_gradient and "noise_gradient" not in filters_applied:
            processed = self._apply_noise_gradient(processed)
            filters_applied.append("noise_gradient")
        return processed

    def _apply_chiaroscuro(self, img: Image.Image) -> Image.Image:
        alpha = img.split()[3] if img.mode == "RGBA" else None
        gray  = img.convert("L").convert("RGB")
        enhanced = ImageEnhance.Contrast(gray).enhance(1.4)
        edges    = enhanced.filter(ImageFilter.FIND_EDGES)
        edge_enh = ImageEnhance.Brightness(edges).enhance(2.5)
        enh_arr  = np.array(enhanced,  dtype=np.float32)
        edge_arr = np.array(edge_enh,  dtype=np.float32)
        glowed   = Image.fromarray(np.clip(enh_arr + edge_arr / 2.5, 0, 255).astype(np.uint8), "RGB")
        grain    = self._make_grain(img.size, intensity=8)
        gr_arr   = np.array(grain.convert("RGB"), dtype=np.float32)
        gl_arr   = np.array(glowed, dtype=np.float32)
        glowed   = Image.fromarray(np.clip(gl_arr + gr_arr / 1.2, 0, 255).astype(np.uint8), "RGB")
        result   = glowed.convert("RGBA")
        if alpha:
            result.putalpha(alpha)
        return result

    def _apply_halftone(self, img: Image.Image, dot_size: int = 4) -> Image.Image:
        alpha  = img.split()[3] if img.mode == "RGBA" else None
        rgb    = img.convert("RGB")
        w, h   = rgb.size
        result = Image.new("RGB", (w, h), (255, 255, 255))
        draw   = ImageDraw.Draw(result)
        for y in range(0, h, dot_size * 2):
            for x in range(0, w, dot_size * 2):
                region = rgb.crop((x, y, min(x+dot_size*2, w), min(y+dot_size*2, h)))
                avg    = sum(region.convert("L").getdata()) / max(region.size[0]*region.size[1], 1)
                radius = int((1 - avg / 255) * dot_size * 0.95)
                if radius > 0:
                    cx2, cy2 = x + dot_size, y + dot_size
                    r2 = avg / 255
                    region_px = region.getpixel((min(dot_size//2, region.size[0]-1), min(dot_size//2, region.size[1]-1)))
                    col = tuple(int(c * (1 - r2 * 0.6)) for c in region_px[:3])
                    draw.ellipse([cx2-radius, cy2-radius, cx2+radius, cy2+radius], fill=col)
        result_rgba = result.convert("RGBA")
        if alpha:
            result_rgba.putalpha(alpha)
        return result_rgba

    def _apply_noise_gradient(self, img: Image.Image) -> Image.Image:
        w, h  = img.size
        rng   = random.Random(99)
        fade  = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw  = ImageDraw.Draw(fade)
        fade_start = int(h * 0.55)
        for y in range(fade_start, h):
            progress = (y - fade_start) / (h - fade_start)
            noise    = rng.randint(-15, 15)
            a        = int(min(255, progress * 200 + noise))
            if a > 0:
                draw.line([(0, y), (w, y)], fill=(0, 0, 0, a))
        return Image.alpha_composite(img, fade)

    def _apply_distressed(self, img: Image.Image) -> Image.Image:
        w, h  = img.size
        rng   = random.Random(17)
        crack = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        draw  = ImageDraw.Draw(crack)
        for _ in range(rng.randint(40, 60)):
            x0     = rng.randint(0, w)
            y0     = rng.randint(0, h)
            length = rng.randint(w//40, w//12)
            angle  = rng.uniform(0, math.pi * 2)
            n_segs = rng.randint(3, 7)
            alpha_c = rng.randint(20, 60)
            width_c = rng.randint(1, 2)
            points  = [(x0, y0)]
            cx2, cy2 = x0, y0
            for _ in range(n_segs):
                seg_len = length / n_segs
                angle  += rng.uniform(-0.4, 0.4)
                nx = cx2 + int(math.cos(angle) * seg_len)
                ny = cy2 + int(math.sin(angle) * seg_len)
                points.append((nx, ny))
                cx2, cy2 = nx, ny
            if len(points) >= 2:
                draw.line(points, fill=(0, 0, 0, alpha_c), width=width_c)
        return Image.alpha_composite(img, crack)

    def _make_grain(self, size: tuple[int, int], intensity: int = 10) -> Image.Image:
        rng  = np.random.default_rng(3)
        data = rng.integers(128 - intensity, 128 + intensity + 1,
                            size=(size[1], size[0]), dtype=np.uint8)
        return Image.fromarray(data, "L")

    # ══════════════════════════════════════════════════════════════════════
    # DATA BLOCK EDITORIAL
    # ══════════════════════════════════════════════════════════════════════

    def _render_data_block(
        self, canvas: Image.Image, blueprint, size: int,
    ) -> tuple[Optional[Image.Image], Image.Image]:
        """
        DataBlock editorial — solo en modos que no usan tipografía grande propia.
        En TEXT_OVER_ART / ART_BLEEDS_TEXT el título ya se renderizó; aquí
        solo se agrega el sello autor/marca si no está puesto.
        """
        from core.domain.design_blueprint import CompositionMode
        # En modos que ya tienen brand_stamp, no duplicar
        skip_modes = {
            CompositionMode.TEXT_OVER_ART,
            CompositionMode.ART_BLEEDS_TEXT,
            CompositionMode.FULL_BLEED,
            CompositionMode.SPLIT_DIPTYCH,
            CompositionMode.EDITORIAL_STAMP,
        }
        try:
            if blueprint.composition_mode in skip_modes:
                return None, canvas
        except AttributeError:
            pass

        # CENTERED_ICON — renderizar DataBlock editorial completo
        data_block = blueprint.data_block
        position   = getattr(data_block, "position", "back_bottom")
        filters    = blueprint.filters

        px_per_mm    = size / 350.0
        min_font_px  = max(int(filters.min_text_size_mm * px_per_mm), 12)
        font_size    = max(min_font_px, int(size * 0.020))

        font_title = _load_font(_FONT_DISPLAY, font_size)
        font_body  = _load_font(_FONT_BODY,    max(int(font_size * 0.75), min_font_px))
        font_brand = _load_font(_FONT_MONO,    max(int(font_size * 0.60), min_font_px))

        lines_raw = data_block.render_text().split("\n")

        from core.domain.design_blueprint import VisualTone
        dark_tones = {VisualTone.DARK_HEAVY, VisualTone.CHAOTIC, VisualTone.EPIC}
        if blueprint.visual_tone in dark_tones:
            color_title = (230, 230, 215, 220)
            color_body  = (180, 180, 168, 180)
            color_brand = (41, 220, 20, 210)
            sep_color   = (230, 230, 215, 70)
        else:
            color_title = (18, 18, 18, 220)
            color_body  = (55, 55, 55, 185)
            color_brand = (0, 105, 15, 210)
            sep_color   = (18, 18, 18, 70)

        n_lines      = len(lines_raw)
        line_h_title = font_size + 4
        line_h_body  = max(int(font_size * 0.75), min_font_px) + 3
        line_h_brand = max(int(font_size * 0.60), min_font_px) + 2
        sep_gap      = int(size * 0.008)
        line_gap     = int(size * 0.004)

        heights = []
        for i in range(n_lines):
            if i == 0:             heights.append(line_h_title)
            elif i == n_lines - 1: heights.append(line_h_brand)
            else:                  heights.append(line_h_body)
        total_h = sum(heights) + line_gap * (n_lines - 1) + (sep_gap if n_lines >= 2 else 0)

        positions_map = {
            "back_bottom":  (int(size * 0.05), size - total_h - int(size * 0.045)),
            "front_bottom": (int(size * 0.05), size - total_h - int(size * 0.045)),
            "collar_back":  (int(size * 0.05), int(size * 0.045)),
        }
        x_start, y_start = positions_map.get(position, positions_map["back_bottom"])

        db_layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw     = ImageDraw.Draw(db_layer)

        if n_lines >= 2:
            max_w = 0
            for ln in lines_raw:
                try:
                    bb = draw.textbbox((0, 0), ln, font=font_title)
                    max_w = max(max_w, bb[2] - bb[0])
                except Exception:
                    pass
            sep_w = max(max_w + 20, int(size * 0.15))
            draw.line([(x_start, y_start - int(size*0.012)),
                       (x_start + sep_w, y_start - int(size*0.012))],
                      fill=sep_color, width=1)

        cur_y = y_start
        for i, line in enumerate(lines_raw):
            if i == 0:
                font, color, h = font_title, color_title, line_h_title
            elif i == n_lines - 1 and n_lines > 1:
                font, color, h = font_brand, color_brand, line_h_brand
                cur_y += sep_gap
            else:
                font, color, h = font_body, color_body, line_h_body
            draw.text((x_start, cur_y), line, font=font, fill=color)
            cur_y += h + line_gap

        result_canvas = Image.alpha_composite(canvas, db_layer)
        crop_box = (
            max(0, x_start - 4),
            max(0, y_start - int(size * 0.015)),
            min(size, x_start + int(size * 0.50)),
            min(size, cur_y + 4),
        )
        return db_layer.crop(crop_box), result_canvas

    # ══════════════════════════════════════════════════════════════════════
    #  COMPLEMENTOS (Fase 2A) — wordmark / seal / body_copy
    # ══════════════════════════════════════════════════════════════════════

    def _render_complements(
        self, canvas: Image.Image, plan: dict, blueprint, size: int,
        side: str = "back",
    ) -> tuple[Optional[Image.Image], Image.Image]:
        """
        Renderiza los complementos que el LLM decidió en plan_complements().

        - wordmark   : titular corto del diseño (text + subtext), con
                       tratamiento 'clean' | 'graffiti_drip' | 'embroidery' | 'brush'
        - seal       : firma de la pieza, 'stamp' (recuadro) | 'label' (texto)
        - body_copy  : 2-3 frases editoriales (opcional)

        Distribución: un bloque tipográfico centrado arriba — wordmark, debajo
        el copy y el sello cerrando el bloque. El pie del canvas lo deja el
        DataBlock editorial (título/autor), así los complementos no compiten
        con él. Se respeta `side`: en el frente el wordmark se miniaturiza
        (include_on_front_mini) porque ahí manda el motivo principal, y el
        copy editorial solo se imprime en el reverso.

        Devuelve (capa RGBA recortada, canvas compuesto) — (None, canvas) si
        el plan no traía nada renderizable.
        """
        if not plan:
            return None, canvas

        wordmark = plan.get("wordmark") or None
        seal     = plan.get("seal") or None
        body     = plan.get("body_copy") or None

        if not (wordmark or seal or body):
            return None, canvas

        is_front  = side == "front"
        wm_side   = str((wordmark or {}).get("side", "back")).lower()
        seal_side = str((seal or {}).get("side", "both")).lower()
        wm_here   = wm_side in ("back", "both") if is_front else wm_side in ("back", "both")
        seal_here = seal_side in ("both", "front" if is_front else "back")
        copy_here = not is_front  # el copy editorial vive en el reverso

        # Si el elemento no toca este lado, se omite.
        if is_front and not wm_side in ("front", "both"):
            wm_here = False
        if not is_front and not wm_side in ("back", "both"):
            wm_here = False

        if not (wm_here or seal_here or copy_here):
            return None, canvas

        # ── Paleta: hereda el tono del blueprint para no pelear con el arte ──
        from core.domain.design_blueprint import VisualTone
        dark_tones = {VisualTone.DARK_HEAVY, VisualTone.CHAOTIC, VisualTone.EPIC}
        try:
            is_dark = blueprint is not None and blueprint.visual_tone in dark_tones
        except AttributeError:
            is_dark = True
        ink      = (238, 236, 222, 235) if is_dark else (20, 20, 20, 235)
        ink_soft = (198, 196, 186, 210) if is_dark else (70, 70, 70, 205)
        accent   = (232, 92, 47, 230) if is_dark else (176, 42, 20, 230)

        layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw  = ImageDraw.Draw(layer)
        cx    = size // 2

        # Escalas: el frente va más chico porque el motivo manda ahí.
        base = 0.088 if not is_front else 0.052
        font_wm     = _load_font(_FONT_DISPLAY, max(int(size * base), 16))
        font_wm_sub = _load_font(_FONT_BODY,    max(int(size * base * 0.34), 12))
        font_seal   = _load_font(_FONT_MONO,    max(int(size * (0.030 if not is_front else 0.022)), 11))
        font_copy   = _load_font(_FONT_BODY,    max(int(size * 0.022), 11))

        treatment = str((wordmark or {}).get("style_treatment", "clean")).lower()
        y = int(size * (0.10 if not is_front else 0.09))

        # ── WORDMARK ───────────────────────────────────────────────────────
        if wm_here and wordmark:
            text = str(wordmark.get("text", "")).strip()
            if text:
                bb = draw.textbbox((0, 0), text, font=font_wm)
                tw, th = bb[2] - bb[0], bb[3] - bb[1]
                tx = cx - tw // 2 - bb[0]
                ty = y - bb[1]

                if treatment == "graffiti_drip":
                    self._draw_graffiti_wordmark(draw, text, font_wm, (tx, ty), accent, size)
                elif treatment == "brush":
                    self._draw_brush_wordmark(draw, text, font_wm, (tx, ty), ink, size)
                else:
                    draw.text((tx, ty), text, font=font_wm, fill=ink)
                    if treatment == "embroidery":
                        self._draw_embroidery_stitches(draw, text, font_wm, (tx, ty), ink_soft, size)

                y += th + int(size * 0.012)

                sub = str(wordmark.get("subtext", "")).strip()
                if sub:
                    sbb = draw.textbbox((0, 0), sub, font=font_wm_sub)
                    draw.text(
                        (cx - (sbb[2] - sbb[0]) // 2 - sbb[0], y - sbb[1]),
                        sub, font=font_wm_sub, fill=ink_soft,
                    )
                    y += (sbb[3] - sbb[1]) + int(size * 0.016)
                else:
                    y += int(size * 0.010)

        # ── BODY COPY ──────────────────────────────────────────────────────
        if copy_here and body:
            copy_text = str(body).strip()
            if copy_text:
                for raw_line in copy_text.split("\n")[:3]:
                    line = raw_line.strip()
                    if not line:
                        y += int(size * 0.008)
                        continue
                    lbb = draw.textbbox((0, 0), line, font=font_copy)
                    draw.text(
                        (cx - (lbb[2] - lbb[0]) // 2 - lbb[0], y - lbb[1]),
                        line, font=font_copy, fill=ink_soft,
                    )
                    y += (lbb[3] - lbb[1]) + int(size * 0.010)
                y += int(size * 0.012)

        # ── SEAL ───────────────────────────────────────────────────────────
        if seal_here and seal:
            seal_text = str(seal.get("text", "")).strip()
            if seal_text:
                sbb = draw.textbbox((0, 0), seal_text, font=font_seal)
                sw, sh = sbb[2] - sbb[0], sbb[3] - sbb[1]
                pad_x = max(int(size * 0.016), 8)
                pad_y = max(int(size * 0.009), 5)
                box_w = sw + pad_x * 2
                box_h = sh + pad_y * 2
                sx = cx - box_w // 2
                # El sello cierra el bloque tipográfico (wordmark → copy → sello).
                # El pie del canvas lo ocupa el DataBlock editorial (título y
                # autor), así que el sello no compite por esa zona.
                sy = y

                seal_style = str(seal.get("style", "stamp")).lower()
                if seal_style == "label":
                    draw.text(
                        (sx + pad_x, sy + pad_y - sbb[1]),
                        seal_text, font=font_seal, fill=ink_soft,
                    )
                else:  # stamp: recuadro con borde
                    draw.rectangle(
                        [sx, sy, sx + box_w, sy + box_h],
                        outline=accent, width=max(2, int(size * 0.0035)),
                    )
                    draw.text(
                        (sx + pad_x, sy + pad_y - sbb[1]),
                        seal_text, font=font_seal, fill=accent,
                    )

        result_canvas = Image.alpha_composite(canvas, layer)
        crop_box = layer.getbbox()
        if not crop_box:
            return None, result_canvas
        return layer.crop(crop_box), result_canvas

    # ── Tratamientos tipográficos del wordmark ─────────────────────────────

    def _draw_graffiti_wordmark(
        self, draw, text: str, font, pos: tuple[int, int], color, size: int,
    ) -> None:
        """Wordmark con chorreones bajo las letras."""
        x, y = pos
        draw.text(pos, text, font=font, fill=color)
        rng = random.Random(hash(text) & 0xFFFFFFFF)
        for i in range(max(2, len(text) // 2)):
            dx = x + int(size * 0.02) + rng.randint(0, max(int(size * 0.30), 10))
            dy = y + int(size * 0.055) + rng.randint(0, int(size * 0.010))
            length = int(size * (0.012 + rng.random() * 0.030))
            width = max(2, int(size * 0.004))
            draw.line([(dx, dy), (dx, dy + length)], fill=color, width=width)

    def _draw_brush_wordmark(
        self, draw, text: str, font, pos: tuple[int, int], color, size: int,
    ) -> None:
        """Wordmark 'brush': doble pasada desplazada como eco de pincel."""
        x, y = pos
        off = max(2, int(size * 0.006))
        draw.text((x + off, y + off), text, font=font,
                  fill=(color[0], color[1], color[2], max(color[3] - 110, 0)))
        draw.text(pos, text, font=font, fill=color)

    def _draw_embroidery_stitches(
        self, draw, text: str, font, pos: tuple[int, int], color, size: int,
    ) -> None:
        """Wordmark 'embroidery': puntadas punteadas por debajo del texto."""
        x, y = pos
        bb = draw.textbbox(pos, text, font=font)
        line_y = bb[3] + max(3, int(size * 0.008))
        dash = max(4, int(size * 0.012))
        gap = max(3, int(size * 0.007))
        px = bb[0]
        while px < bb[2]:
            draw.line([(px, line_y), (min(px + dash, bb[2]), line_y)],
                      fill=color, width=max(1, int(size * 0.002)))
            px += dash + gap

    # ══════════════════════════════════════════════════════════════════════
    #  ELEMENTOS GRÁFICOS (Fase 2B) — imágenes extra generadas con Flux
    # ══════════════════════════════════════════════════════════════════════

    # Anclas del print zone, en orden de lectura y normalizadas (ax, ay, mult).
    # (ax, ay) es la esquina superior izquierda de la caja del elemento dentro
    # de la zona imprimible; mult escala el tamaño pedido por el plan.
    #
    # Antes sólo había tres esquinas (motif arriba-izq, badge abajo-izq, corner
    # abajo-der). Con eso el tercer extra caía encima del segundo y el cuarto
    # no tenía dónde ir: el techo real de la composición era tres elementos,
    # por mucho que el plan pidiera más. Estas catorce plazas se reparten por
    # índice, así que quince elementos tienen sitio y ninguno pisa a otro.
    _SLOT_ANCHORS = (
        (0.00, 0.00, 1.00),   #  0  arriba izquierda
        (1.00, 0.00, 0.88),   #  1  arriba derecha
        (0.00, 0.30, 0.88),   #  2  izquierda alta
        (1.00, 0.30, 0.88),   #  3  derecha alta
        (0.50, 0.00, 0.72),   #  4  centro arriba
        (0.00, 0.62, 0.82),   #  5  abajo izquierda
        (1.00, 0.62, 0.82),   #  6  abajo derecha
        (0.50, 1.00, 0.72),   #  7  centro abajo
        (0.15, 1.00, 0.64),   #  8  abajo izquierda interior
        (0.85, 1.00, 0.64),   #  9  abajo derecha interior
        (0.50, 0.50, 0.56),   # 10  centro
        (0.00, 0.46, 0.58),   # 11  izquierda centro
        (1.00, 0.46, 0.58),   # 12  derecha centro
        (0.28, 0.00, 0.52),   # 13  arriba 30%
        (0.00, 0.90, 0.46),   # 14  abajo izquierda, contra el borde
        (1.00, 0.90, 0.46),   # 15  abajo derecha, contra el borde
    )
    #: Plaza preferida por rol para su primera aparición: mantiene el aire de
    #: composición que ya se veía bien (motivo arriba, insignia abajo) y a partir
    #: de ahí reparte por orden de lectura.
    _ROLE_FIRST_SLOT = {"motif": 0, "badge": 5, "corner": 6, "applique": 1,
                        "hardware": 11, "label": 9, "number": 7,
                        "ribbon": 4, "splatter": 10, "border": 12}

    @classmethod
    def slot_anchors(cls, count: int) -> list[tuple[float, float, float]]:
        """Las `count` primeras plazas, respetando el rol de cada elemento.

        `count` es el número total de elementos de la composición, así que el
        mismo índice da la misma caja en el pintado y en el SceneGraph.
        """
        n = max(1, int(count))
        return [cls._SLOT_ANCHORS[i % len(cls._SLOT_ANCHORS)] for i in range(n)]

    @classmethod
    def graphic_geometry(cls, role: str, scale: float, size: int,
                         index: Optional[int] = None,
                         total: Optional[int] = None,
                         ) -> tuple[int, int, int, int]:
        """Posición y tamaño de un elemento gráfico extra, en píxeles.

        Devuelve (margin, x, y, el_size).

        Esta es la ÚNICA fuente de verdad de la geometría de los extras: la
        usan tanto el pintado (_place_graphic_elements) como la construcción
        del SceneGraph (build_scene). Si viviera en dos sitios, el grafo y el
        PNG podrían discrepar y habría dos verdades — que es exactamente el
        problema que el grafo viene a eliminar.

        `index` reparte los elementos entre las plazas de _SLOT_ANCHORS para
        que no se superpongan. Sin `index` se conserva el comportamiento
        histórico por rol (tres esquinas), que es lo que usan los tests viejos
        y el caller que compone un único elemento suelto.
        """
        margin  = int(size * 0.06)
        zone_w  = size - margin * 2
        zone_h  = size - margin * 2
        s       = float(scale or 0.22)
        el_size = max(24, int(zone_w * min(max(s, 0.05), 0.60)))

        role = (role or "badge").lower()

        if index is None:
            if role == "motif":                       # superior izquierda
                x, y = margin, margin
            elif role == "corner":                    # inferior derecha
                x, y = size - margin - el_size, size - margin - el_size
            else:                                     # badge — inferior izquierda
                x, y = margin, size - margin - el_size
            return margin, x, y, el_size

        n_slots = len(cls._SLOT_ANCHORS)
        # La plaza se saca del índice GLOBAL, no de la plaza de honor del rol
        # más el índice: esa suma parecía fina ("un motivo y una insignia no se
        # pisan") pero no lo es. Con los roles mezclados del inventario real,
        # 14 extras daban 4 colisiones, dos con caja idéntica al píxel — el
        # índice global es inyectivo sobre los 16 huecos, así que ningún par de
        # adornos cae en la misma plaza.
        slot = index % n_slots
        ax, ay, mult = cls._SLOT_ANCHORS[slot]

        el_size = max(20, min(int(el_size * mult), int(min(zone_w, zone_h) * 0.42)))
        x = margin + int(round(ax * (zone_w - el_size)))
        y = margin + int(round(ay * (zone_h - el_size)))
        x = max(0, min(x, size - el_size))
        y = max(0, min(y, size - el_size))
        return margin, x, y, el_size

    def build_scene(self, target_size: int, complement_plan: Optional[dict] = None,
                    graphic_assets: Optional[list[dict]] = None,
                    front_art_path: Optional[str] = None,
                    hero_url: Optional[str] = None,
                    front_url: Optional[str] = None,
                    side: str = "back") -> "SceneGraph":
        """Construye el SceneGraph del diseño ya compuesto.

        Es la fase F0: el grafo pasa a ser la fuente de verdad y el PNG a ser
        un export. Este método NO pinta nada — solo describe lo que el
        compositor ya dibuja, para que el creador pueda mostrarlo, moverlo y
        dejar que la IA lo modifique en vivo.

        La geometría de los extras sale de graphic_geometry(), la MISMA que usa
        el pintado, así que grafo y PNG no pueden divergir.
        """
        g = SceneGraph(canvas=target_size)
        z = 0

        if hero_url:
            g.layers.append(Layer(
                id="hero", kind=LayerKind.IMAGE, name="arte central",
                asset_url=hero_url, natural_size=(target_size, target_size),
                transform=Transform(0.5, 0.5, 1.0), z=z, side=side,
            ))
            z += 1

        # Texto: el LLM lo decidió y el compositor lo pintó con fuentes reales.
        # Aquí queda declarado con su geometría nominal para que la IA pueda
        # moverlo y el usuario arrastrarlo sin pasar por un re-render.
        #
        # El subtítulo va como capa propia, no como parte del titular: en la
        # referencia medida el wordmark y su subtítulo son dos líneas de caja
        # distinta y se cuentan como dos elementos de la composición.
        if complement_plan:
            ink = self._text_ink_for(blueprint=None)
            wm_raw = complement_plan.get("wordmark")
            tiers: list[tuple[str, str, str, float]] = []
            for key, kind_name, lname in (
                ("wordmark",   "wordmark", "titular"),
                ("seal",       "seal",     "sello"),
                ("body_copy",  "body",     "copy"),
            ):
                spec = complement_plan.get(key)
                if not spec:
                    continue
                # `body_copy` es un string plano en el plan, no un dict como
                # wordmark y seal. Buscándole ".get('text')" se quedaba None y
                # la capa nunca se declaraba — pero `_draw_text_block` la pinta
                # igual. Eso es exactamente la divergencia grafo↔PNG que el
                # SceneGraph vino a eliminar: el copy se veía en la camiseta y
                # no existía en el grafo, así que no se podía mover ni contar.
                if isinstance(spec, dict):
                    txt = spec.get("text")
                elif isinstance(spec, str):
                    txt = spec
                else:
                    txt = None
                if not txt:
                    continue
                tiers.append((key, lname, str(txt), 0.045 if key == "body_copy" else 0.09))
                if key == "wordmark" and isinstance(wm_raw, dict):
                    sub = str(wm_raw.get("subtext", "") or "").strip()
                    if sub:
                        tiers.append(("subtext", "subtítulo", sub, 0.034))

            for key, lname, txt, fs in tiers:
                spec = complement_plan.get(key)
                st = (spec.get("side") or "back") if isinstance(spec, dict) else "back"
                g.layers.append(Layer(
                    id=key, kind=LayerKind.TEXT, name=lname, text=txt,
                    font_path=spec.get("font_path") if isinstance(spec, dict) else None,
                    font_size=fs,
                    align=TextAlign.CENTER, fill=ink, z=z, side=st,
                    transform=self._nominal_transform_for_text(key, target_size),
                    meta={"realizado_por_compositor": True},
                ))
                z += 1

        # Extras: posición y tamaño idénticos a los que se pintaron.
        for i, ga in enumerate(graphic_assets or [], start=1):
            path = ga.get("path") or ga.get("filename")
            role = str(ga.get("role", "badge")).lower()
            scale = float(ga.get("scale", 0.22) or 0.22)
            st = str(ga.get("side", "back"))
            url = ga.get("filename") or (Path(path).name if path else None)
            # Mismo índice que el pintado: la plaza i es la misma en el grafo
            # y en el PNG, que es lo que impide que se separen.
            _, px, py, el_size = self.graphic_geometry(
                role, scale, target_size, index=i - 1,
                total=len(graphic_assets or []),
            )
            g.layers.append(Layer(
                id=f"graphic_{i}_{role}", kind=LayerKind.IMAGE,
                name=f"{role} extra", asset_url=url,
                natural_size=(el_size, el_size),
                transform=Transform(
                    x=(px + el_size / 2) / target_size,
                    y=(py + el_size / 2) / target_size,
                    scale=1.0,
                ),
                z=z, side=st,
                # "ink" es la cobertura real del adorno. Sin esto el creador no
                # puede distinguir un componente dibujado de uno que salió en
                # blanco sin que nadie mire el PNG: es el número que hizo falta
                # para cazar el fallo de Flux (5 de 6 a 0.0% de tinta).
                meta={
                    "caption": ga.get("caption", ""),
                    **({"ink": ga["ink"]} if isinstance(ga.get("ink"), (int, float)) else {}),
                    **({"description": ga["description"]} if ga.get("description") else {}),
                    **({"text": ga["text"]} if ga.get("text") else {}),
                },
            ))
            z += 1

        if front_art_path and side == "back" and front_url:
            g.layers.append(Layer(
                id="front_art", kind=LayerKind.IMAGE, name="frente",
                asset_url=front_url, natural_size=(target_size, target_size),
                transform=Transform(0.5, 0.5, 1.0), z=z, side="front",
            ))

        g._renumber()
        # El recuento queda en el grafo porque es la única forma de auditar la
        # promesa "quince elementos" sin abrir el PNG: si un adorno se cae al
        # guardar, el número baja aquí y se ve.
        #
        # Se reportan los dos números porque no son lo mismo. `element_count` es
        # la prenda entera —front + back—, que es lo que el usuario ve cuando
        # mira la camiseta. `element_count_side` es la cara que se está
        # componiendo. Reportar sólo el segundo hacía que una composición de 18
        # capas pareciera de 14 sólo porque cuatro adornos eran del frente.
        g.meta["element_count"] = len(g.visible())
        g.meta["element_count_side"] = len(g.visible(side))
        g.meta["minimum_elements"] = MIN_COMPOSITION_ELEMENTS
        return g

    @staticmethod
    def _nominal_transform_for_text(key: str, size: int) -> Transform:
        """Posición nominal del texto. El compositor la refina con su propia
        lógica de tratamientos (clean/graffiti/brush/...); aquí se declara la
        base para que exista una capa movible desde el primer frame."""
        if key == "wordmark":
            return Transform(0.5, 0.80, 1.0)
        if key == "seal":
            return Transform(0.24, 0.24, 1.0)
        return Transform(0.5, 0.90, 1.0)

    @staticmethod
    def _text_ink_for(blueprint) -> tuple[int, int, int, int]:
        """Tinta por defecto para el texto. El compositor usa un criterio más
        fino (derivado del visual_tone del blueprint); sin blueprint disponible
        en esta fase se usa la tinta clara, que es la más segura sobre arte
        oscuro."""
        return (238, 236, 222, 255)

    def _place_graphic_elements(
        self, canvas: Image.Image, elements: list, size: int, blueprint = None,
    ) -> tuple[list[str], Image.Image]:
        """
        Compone los elementos gráficos adicionales que se generaron aparte
        (emblema, motivo, filete, ornamento) sobre el canvas del arte.

        `elements` es una lista de dicts con:
            role   : 'badge' | 'motif' | 'border' | 'corner'
            scale  : fracción del ancho del print zone
            path   : Path al PNG generado (con alfa)

        Cada rol tiene una posición fija y una escala; el LLM decide QUÉ
        generar, no dónde. Los elementos llegan ya sin fondo (RGBA).

        Devuelve (roles_aplicados, canvas).
        """
        if not elements:
            return [], canvas

        # Tinta del filete: se deriva del blueprint igual que el texto, para
        # que el marco tenga contraste real sobre el arte en vez de una tinta
        # crema que desaparece sobre fondos claros.
        from core.domain.design_blueprint import VisualTone
        dark_tones = {VisualTone.DARK_HEAVY, VisualTone.CHAOTIC, VisualTone.EPIC}
        try:
            is_dark = blueprint is not None and blueprint.visual_tone in dark_tones
        except AttributeError:
            is_dark = True
        frame_ink = (238, 236, 222, 235) if is_dark else (20, 20, 20, 235)

        # Print zone: deja aire para que los elementos no toquen el borde.
        margin = int(size * 0.06)
        zone_w = size - margin * 2
        applied: list[str] = []
        result = canvas

        for idx, el in enumerate(elements):
            path = el.get("path")
            if not path:
                continue
            p = Path(path)
            if not p.exists():
                continue

            role    = str(el.get("role", "badge")).lower()
            scale   = float(el.get("scale", 0.22) or 0.22)
            # Geometría compartida con el SceneGraph (ver graphic_geometry).
            # El índice reparte las plazas para que quince elementos quepan
            # sin superponerse; antes todos caían en una de tres esquinas.
            _gm, x, y, el_size = self.graphic_geometry(
                role, scale, size, index=idx, total=len(elements),
            )

            if role == "border":
                # Filete: marco fino alrededor del print zone, con hueco para
                # el arte central (no se superpone al motivo).
                applied.append("graphic:border")
                result = self._draw_border_frame(
                    result, margin, max(2, int(size * 0.008)), size, frame_ink,
                )
                continue

            try:
                art = Image.open(p).convert("RGBA")
            except Exception:
                continue

            art = art.resize((el_size, el_size), Image.LANCZOS)

            layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            layer.paste(art, (x, y), art)
            result = Image.alpha_composite(result, layer)
            applied.append(f"graphic:{role}")

        return applied, result

    def _draw_border_frame(
        self, canvas: Image.Image, margin: int, thickness: int, size: int,
        ink = (20, 20, 20, 235),
    ) -> Image.Image:
        """Dibuja un filete rectangular alrededor del print zone."""
        layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        draw  = ImageDraw.Draw(layer)
        x0, y0 = margin, margin
        x1, y1 = size - margin, size - margin
        draw.rectangle([x0, y0, x1, y1], outline=tuple(ink), width=thickness)
        return Image.alpha_composite(canvas, layer)

    def _load_font(self, size: int) -> ImageFont.ImageFont:
        return _load_font(_FONT_MONO, size)

    def _to_png_bytes(self, img: Optional[Image.Image]) -> bytes:
        if img is None:
            return b""
        buf = io.BytesIO()
        img.save(buf, format="PNG", optimize=True)
        return buf.getvalue()

    # ══════════════════════════════════════════════════════════════════════
    # F3 — desglose de la composición (hoja de contactos)
    #
    # "Creando composición" es la fase donde más cosas pueden salir mal y donde
    # menos se ve. Antes el forjado publicaba el grafo y el resultado final, y
    # un compositor roto se veía como "se ve horrible" sin poder señalar qué
    # parte era. Acá se desarma la composición en las MISMAS piezas que la
    # arman — se llaman los renderizadores reales, no una copia — y se las
    # muestra una por una: la original arriba, debajo un cuadro por elemento.
    #
    # Un panel vacío es información: dice que ese elemento no se pintó.
    # ══════════════════════════════════════════════════════════════════════
    def build_composition_breakdown(
        self,
        hero: Image.Image,
        blueprint,
        learned_style: Optional[dict] = None,
        plan: Optional[dict] = None,
        graphic_assets: Optional[list] = None,
        size: int = 1024,
    ) -> Image.Image:
        """Hoja de contactos cuadrada: original arriba, un cuadro por elemento."""
        from core.domain.design_blueprint import CompositionMode

        # Misma precedencia que compose(): el blueprint marca el modo y el
        # estilo de referencia lo pisa si logra inferir uno.
        mode = CompositionMode.CENTERED_ICON
        if blueprint:
            try:
                mode = blueprint.composition_mode or mode
            except AttributeError:
                pass
        style_params: dict = {}
        if learned_style:
            try:
                inferido, style_params = self._parse_learned_style(learned_style)
                if inferido is not None:
                    mode = inferido
            except Exception:
                pass

        # ── Juntar los elementos, cada uno por separado ───────────────────
        panels: list[tuple[str, Optional[Image.Image]]] = []

        def _safe(fn):
            try:
                return fn()
            except Exception:
                return None

        bg = _safe(lambda: self._build_background_layer(size, blueprint))
        panels.append(("FONDO", bg))

        title = ""
        try:
            title = getattr(blueprint.data_block, "line1", "") or ""
        except AttributeError:
            title = ""
        if not title:
            try:
                title = (plan or {}).get("wordmark", {}).get("text", "") or "TITULAR"
            except Exception:
                title = "TITULAR"
        typo_style = style_params.get("typo_style", "clean")
        typo = _safe(lambda: self._render_giant_typography(
            text=title.upper(), size=size, style=typo_style,
            blueprint=blueprint, y_position=0.05))
        panels.append((f"TIPOGRAFIA ({typo_style})", typo))

        hero_proc = _safe(lambda: self._apply_production_filters_to_hero(
            hero, blueprint, []))
        if hero_proc is not None:
            hero_proc = self._remove_white_background(hero_proc, threshold=240)
        panels.append(("HERO PROCESADO", hero_proc))

        comp = None
        if plan:
            comp = _safe(lambda: self._render_complements(
                Image.new("RGBA", (size, size), (0, 0, 0, 0)),
                plan, blueprint, size)[0])
        panels.append(("COMPLEMENTOS", comp))

        # Cada extra por separado: si uno falla, el panel lo delata.
        for g in (graphic_assets or []):
            role = str(g.get("role") or "extra").upper()
            una = _safe(lambda g=g: self._place_graphic_elements(
                Image.new("RGBA", (size, size), (0, 0, 0, 0)), [g], size,
                blueprint)[1])
            panels.append((f"EXTRA: {role}", una))

        # ── Maquetar: original arriba, paneles en grilla abajo ─────────────
        sheet = Image.new("RGBA", (size, size), (18, 18, 20, 255))
        draw = ImageDraw.Draw(sheet)
        f_head = _load_font(_FONT_BODY, max(14, size // 46))
        f_cap  = _load_font(_FONT_BODY, max(11, size // 64))

        top_h = int(size * 0.42)
        pad = max(6, size // 90)

        # ── Arriba: la imagen ORIGINAL tal cual salió de Flux ─────────────
        orig = hero.convert("RGBA").resize(
            (max(1, top_h - 2 * pad), max(1, top_h - 2 * pad)), Image.LANCZOS)
        ox = (size - orig.width) // 2
        sheet.alpha_composite(orig, (ox, pad))
        draw.rectangle([ox, pad, ox + orig.width, pad + orig.height],
                       outline=(255, 255, 255, 60), width=1)
        draw.text((pad, top_h - pad - f_head.size), "ORIGINAL (Flux)",
                  font=f_head, fill=(255, 255, 255, 200))

        # ── Abajo: un cuadro por elemento ────────────────────────────────
        area_y0 = top_h
        area_h  = size - top_h
        # Cuantas más columnas, más baja la celda. Con muchos elementos una
        # grilla de 2 deja cuadros de 124px que no se leen — y un desglose que
        # no se lee no cumple su propósito. Se prioriza el ancho del cuadro.
        n = len(panels)
        cols = 1 if n <= 1 else 2 if n <= 4 else 3
        rows = (n + cols - 1) // cols
        cell_w = (size - pad * (cols + 1)) // cols
        cell_h = (area_h - pad * (rows + 1)) // max(rows, 1)

        for i, (label, img) in enumerate(panels):
            r, c = divmod(i, cols)
            x0 = pad + c * (cell_w + pad)
            y0 = area_y0 + pad + r * (cell_h + pad)
            # Fondo del cuadro con alfa visible: si el elemento no se pintó,
            # se ve el checks, no un lienzo en blanco que disimula el fallo.
            for yy in range(y0, y0 + cell_h, max(4, cell_h // 10)):
                for xx in range(x0, x0 + cell_w, max(4, cell_w // 10)):
                    on = ((xx // max(4, cell_w // 10)) + (yy // max(4, cell_h // 10))) % 2
                    draw.rectangle(
                        [xx, yy, min(xx + max(4, cell_w // 10), x0 + cell_w),
                         min(yy + max(4, cell_h // 10), y0 + cell_h)],
                        fill=(48, 48, 54, 255) if on else (34, 34, 38, 255))

            cap_h = f_cap.size + 6
            if img is not None and img.width and img.height:
                box = max(1, cell_w - 8), max(1, cell_h - cap_h - 8)
                sc = min(box[0] / img.width, box[1] / img.height)
                thumb = img.resize(
                    (max(1, int(img.width * sc)), max(1, int(img.height * sc))),
                    Image.LANCZOS)
                sheet.alpha_composite(
                    thumb,
                    (x0 + (cell_w - thumb.width) // 2,
                     y0 + (cell_h - cap_h - thumb.height) // 2))
            else:
                draw.text((x0 + cell_w // 2 - f_cap.size * 1.5,
                           y0 + cell_h // 2), "VACIO",
                          font=f_cap, fill=(255, 90, 90, 230))

            draw.rectangle([x0, y0, x0 + cell_w, y0 + cell_h],
                           outline=(255, 255, 255, 45), width=1)
            draw.text((x0 + 4, y0 + cell_h - cap_h), label[:26],
                      font=f_cap, fill=(255, 255, 255, 215))

        return sheet




# ─────────────────────────────────────────────────────────────────────────────
# F3 — render del SceneGraph a PNG transparente (el archivo que se imprime)
#
# El grafo que ve el creador en el canvas y el render del compositor eran dos
# cosas distintas: el grafo tenía 4-5 capas (hero, titular, sello, extras) y
# MADWAYS recibía el hero CRUDO de Flux. El resultado: en la camiseta salía la
# misma imagen adelante y atrás, y las capas existían sólo en el editor.
#
# Este renderizador cierra el circuito: dibuja el MISMO grafo que muestra el
# canvas, sobre fondo transparente, para que eso sea lo que se imprima.
# ─────────────────────────────────────────────────────────────────────────────
# Los assets se nombran con design_id[:12] ("efb37074-cd8": 8 hex + guion + 3).
# El patrón del short es deliberadamente laxo para no romperse si cambia el
# largo del prefijo; sólo tiene que distinguir el nombre del asset del short.
_ASSET_RE = re.compile(
    r"^(?P<name>.+?)_(?P<short>[0-9a-f][0-9a-f-]{7,15})\.png$", re.I
)


def _asset_sin_fondo(base: Path, filename: str):
    """Resuelve el asset YA sin fondo de una capa del grafo.

    En el forjado TODO se guarda sin fondo: el compositor deja el `_raw_` que
    sale de Flux y su versión transparente (`_nobg_`). Una capa puede apuntar al
    crudo, así que se busca el hermano sin fondo en vez de volver a recortar con
    umbrales: un recorte ya hecho siempre le gana a un threshold, y repetir el
    threshold sobre un asset limpio sólo lo degrada (mismo hero, 36% de tinta con
    threshold contra 33% con el asset real).

    Devuelve (ruta, modo_original) para que el llamador sepa si hay que limpiar
    algo. Sólo se recorta si de verdad no hay alpha.
    """
    cand = base / filename
    if not cand.exists():
        return None, None

    from PIL import Image
    try:
        modo = Image.open(cand).mode
    except Exception:
        modo = None
    if modo == "RGBA":
        return cand, modo  # ya viene sin fondo: se respeta tal cual

    m = _ASSET_RE.match(cand.name)
    if m:
        name, short = m.group("name"), m.group("short")
        for cand_nombre in (
            f"{name}_nobg_{short}.png",
            f"{name.replace('_raw', '')}_nobg_{short}.png",
            f"nobg_{name}_{short}.png",
        ):
            alt = base / cand_nombre
            if alt.exists():
                return alt, Image.open(alt).mode
    return cand, modo


def render_scene_print(scene: Optional[dict], base_dir, size: int = 1024) -> Optional[bytes]:
    """Convierte un SceneGraph en un PNG RGBA para imprimir.

    Devuelve None si el grafo no sirve (vacío, sin capas visibles, o sin hero):
    quien llame cae al hero crudo, que es el comportamiento de siempre — este
    render es una mejora, nunca un riesgo.
    """
    if not scene:
        return None
    layers = [l for l in (scene.get("layers") or [])
              if isinstance(l, dict) and l.get("visible", True)]
    if not layers:
        return None

    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None

    base = Path(base_dir)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    dibujado = False

    for layer in sorted(layers, key=lambda l: l.get("z", 0)):
        kind = layer.get("kind")
        tr = layer.get("transform") or {}
        cx = float(tr.get("x", 0.5)) * size
        cy = float(tr.get("y", 0.5)) * size
        scale = float(tr.get("scale", 1.0) or 1.0)
        opacity = float(tr.get("opacity", 1.0) if tr.get("opacity") is not None else 1.0)

        try:
            if kind == "image":
                url = layer.get("asset_url")
                if not url:
                    continue
                # asset_url es un nombre suelto dentro del directorio del
                # diseño; si viniera como ruta de API se usa el nombre.
                cand, modo = _asset_sin_fondo(base, Path(str(url)).name)
                if cand is None:
                    continue
                im = Image.open(cand).convert("RGBA")
                # Última red de seguridad, y sólo si el asset NO trae alpha:
                # todo el forjado se guarda sin fondo, así que esto sólo aplica
                # a un grafo viejo que apunte a un asset sin procesar.
                if modo != "RGBA":
                    try:
                        from core.use_cases.background_removal import (
                            remove_background_ai)
                        buf0 = io.BytesIO()
                        im.save(buf0, format="PNG")
                        im = Image.open(
                            io.BytesIO(remove_background_ai(buf0.getvalue()))
                        ).convert("RGBA")
                    except Exception:
                        pass
                w = max(1, int(size * scale))
                h = max(1, int(im.height * w / max(im.width, 1)))
                im = im.resize((w, h), Image.LANCZOS)
                if opacity < 1.0:
                    alpha = im.getchannel("A").point(lambda a: int(a * opacity))
                    im.putalpha(alpha)
                canvas.alpha_composite(im, (int(cx - w / 2), int(cy - h / 2)))
                dibujado = True

            elif kind == "text":
                text = (layer.get("text") or "").strip()
                if not text:
                    continue
                fill = layer.get("fill") or [238, 236, 222, 255]
                color = (int(fill[0]), int(fill[1]), int(fill[2]),
                         int(fill[3] if len(fill) > 3 else 255))
                if opacity < 1.0:
                    color = color[:3] + (int(color[3] * opacity),)
                fs = max(10, int(float(layer.get("font_size") or 0.08) * size))
                font = _load_font(_FONT_DISPLAY, fs)
                draw = ImageDraw.Draw(canvas)
                bbox = draw.textbbox((0, 0), text, font=font)
                tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
                draw.text((cx - tw / 2 - bbox[0], cy - th / 2 - bbox[1]),
                          text, font=font, fill=color)
                dibujado = True
        except Exception:
            # Una capa que no se puede dibujar no puede voltear el render
            # entero; el resto de las capas siguen saliendo.
            continue

    # Un render que no trae ni una capa dibujada es peor que no tener render:
    # el forjado imprimiria una camiseta vacia. Se devuelve None para que quien
    # llama caiga al hero crudo, que es lo que se imprimia antes de este cambio.
    if not dibujado:
        return None

    buf = io.BytesIO()
    canvas.save(buf, format="PNG")
    return buf.getvalue()