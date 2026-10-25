"""
Mockup MADWAYS — composición server-side real.

GET /api/designs/{design_id}/mockup?color=2C2C2C&garment=tshirt&position=back_center&size=1200

Pipeline:
  1. Cargar artwork de Flux (fondo blanco o transparente)
  2. Remover fondo blanco → canal alpha real
  3. Renderizar texto tipográfico con fuentes MADWAYS (Pillow)
  4. Cargar template PNG fotográfico de prenda (con alpha)
  5. Compositor: artwork + texto sobre template con blend MULTIPLY/SCREEN
  6. Devolver PNG listo para compartir / imprimir

MADWAYS Edition — v48

La ruta vive en `api/routers/designs.py` (B3: un solo router en /api/designs);
este módulo expone `get_mockup()` como función reutilizable.
"""
from __future__ import annotations

import io
import os
import hashlib
from pathlib import Path
from typing import Literal, Optional
from dataclasses import dataclass

from fastapi import HTTPException
from fastapi.responses import Response

from container import WebContainer as Container
from config import settings

# ── Colores MADWAYS permitidos ────────────────────────────────────────────────
_ALLOWED_COLORS = {
    # MADWAYS palette
    "080808",  # Negro
    "1A1A1A",  # Grafito
    "F2F2F2",  # Blanco Roto
    "B8B8B8",  # Plateado MADWAYS (BAJO-1 FIX: B38383 era rosado-marrón, no plateado)
    "29FF14",  # Verde Neón
    "0D47FF",  # Azul Eléctrico
    # Neutros adicionales
    "FFFFFF",
    "2C2C2C",
    "4A5568",
    "E8E8E8",
}

GarmentLiteral = Literal["tshirt", "hoodie", "longsleeve", "totebag", "cap", "poster"]

# ── F3: posiciones de estampado (DTG real) ────────────────────────────────────
# Las 6 posiciones primarias del plan F3. Se admiten además los 4 nombres
# históricos (back_center/chest_left/full_back/center) como alias vía
# `_normalize_position` — así el worker y el frontend viejo no se rompen.
PositionLiteral = Literal[
    "center_chest", "left_chest", "full_back", "back_upper", "sleeve_left", "hem_bottom",
    "back_center", "chest_left", "center",
]

F3_POSITIONS = ("center_chest", "left_chest", "full_back", "back_upper", "sleeve_left", "hem_bottom")
_LEGACY_POSITIONS = {"back_center": "center_chest", "chest_left": "left_chest", "center": "center_chest"}

# Cada posición F3 mapea a una zona real de PRINT_ZONES (única fuente de verdad
# en cm + landmark desde cuello — docs de diseño, tech pack).
F3_POSITION_ZONE = {
    "center_chest": "chest_center",
    "left_chest":   "chest_left_pocket",
    "full_back":    "full_back",
    "back_upper":   "back_upper",
    "sleeve_left":  "sleeve_left",
    "hem_bottom":   "hem_bottom",
}

# Restricciones por prenda (F3: no todas las posiciones existen en todas las
# prendas). Fuera de la lista → fallback al default del MISMO lado (frente/
# espalda), nunca error.
_ALLOWED_POSITIONS: dict[str, set[str]] = {
    "tshirt":     set(F3_POSITIONS),
    "hoodie":     set(F3_POSITIONS),
    "longsleeve": set(F3_POSITIONS),
    "totebag":    {"center_chest", "full_back", "hem_bottom"},
    "cap":        {"center_chest", "full_back"},
    "poster":     {"center_chest"},  # la posición se ignora: full-bleed
}
_SIDE_DEFAULT = {"back_center": "full_back", "front": "center_chest"}  # raíz para fallback de lado


def _normalize_position(position: str) -> str:
    """Alias históricos → nombres F3 (back_center→center_chest, ...)."""
    p = (position or "").strip().lower()
    return _LEGACY_POSITIONS.get(p, p)


def _position_allowed(position: str, garment: str) -> bool:
    """¿`position` está permitida para `garment`? Poster ignora la posición."""
    if garment == "poster":
        return position == "center_chest"
    return position in _ALLOWED_POSITIONS.get(garment, {"center_chest"})


def _resolve_position(position: str, garment: str) -> str:
    """Normaliza y aplica restricción: disuelve a la posición permitida."""
    norm = _normalize_position(position)
    if _position_allowed(norm, garment):
        return norm
    if garment in ("totebag", "cap", "poster"):
        if norm.startswith("back") or norm == "full_back":
            return "full_back" if garment in ("totebag", "cap") else "center_chest"
        if norm == "sleeve_left":  # no hay mangas
            return "center_chest"
    return _SIDE_DEFAULT["front"]


def _art_source(image_url: Optional[str], front_art_url: Optional[str], side: str, cutout_url: Optional[str] = None) -> Optional[str]:
    """F3 B1: fuente de arte para la cara pedida."""
    # Priorizar silueta limpia si existe (tanto frente como espalda, según disponibilidad)
    if cutout_url:
        return cutout_url
    if side == "front" and front_art_url:
        return front_art_url
    return image_url


async def get_mockup(
    design_id: str,
    c: Container,
    color: str = "1A1A1A",
    garment: GarmentLiteral = "tshirt",
    position: PositionLiteral = "back_center",
    size: int = 1200,
    text_line1: str = "",
    text_line2: str = "",
    text_line3: str = "MADWAYS",
    text_position: str = "back_bottom",
    mirror: bool = False,
    side: str = "back",
) -> Response:
    """
    Compone el diseño sobre una camiseta MADWAYS y devuelve PNG listo.

    F3: `position` (6 posiciones) + `mirror` (espejo/flip_x). Con el flag
    V2_POSITIONS OFF ambos se ignoran → comportamiento previo (back_center).
    F3 B1: `side=front` compone con el front_art (ComplementPlan) cuando existe
    → frente y reverso ya no comparten el mismo arte.
    """
    # F3 gate: OFF = comportamiento pre-F3 (posición fija back_center, sin espejo).
    if not settings.v2_positions:
        position = "back_center"
        mirror = False

    try:
        design = await c.get_design.execute_async(design_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

    # F3 B1: fuente de arte segun cara (front_art independiente del reverso).
    art_rel = _art_source(design.image_url, design.front_art_url, side, getattr(design, 'cutout_url', None))
    if not art_rel:
        raise HTTPException(status_code=404, detail="Imagen no disponible aún (sigue procesándose)")

    design_path = Path(settings.outputs_dir) / art_rel
    if not design_path.exists():
        raise HTTPException(status_code=404, detail="No se encontró el archivo de imagen")

    color_hex = color.upper().strip("#")
    if color_hex not in _ALLOWED_COLORS:
        color_hex = "1A1A1A"

    # F3 cache (D): renders deterministas por (diseño, params, mtime del arte) —
    # el preview on-select de la UI no re-comone el mismo PNG dos veces.
    _cache_file = None
    try:
        _cache_root = Path(settings.outputs_dir) / "mockup_cache"
        _key = hashlib.sha1(
            (
                f"{design_id}|{art_rel}|{design_path.stat().st_mtime_ns}|"
                f"{color_hex}|{garment}|{position}|{mirror}|{size}|{side}|"
                f"{text_line1}|{text_line2}|{text_line3}|{text_position}"
            ).encode()
        ).hexdigest()[:24]
        _cache_file = _cache_root / f"{_key}.png"
    except Exception:
        _cache_file = None

    if _cache_file is not None and _cache_file.exists():
        return Response(
            content=_cache_file.read_bytes(),
            media_type="image/png",
            headers={
                "Content-Disposition": f'attachment; filename="madways_mockup_{design_id}.png"',
                "Cache-Control": "max-age=3600",
                "X-Mockup-Cache": "hit",
            },
        )

    text_cfg = TextConfig(
        line1=text_line1[:60],
        line2=text_line2[:60],
        line3=text_line3[:30] or "MADWAYS",
        position=text_position,
    )

    png_bytes = compose_madways_mockup(
        design_path=design_path,
        color_hex=color_hex,
        garment=garment,
        position=position,
        canvas_size=size,
        text_cfg=text_cfg,
        mirror=mirror,
        art_rel=art_rel,
    )

    if _cache_file is not None:
        try:
            _cache_root.mkdir(parents=True, exist_ok=True)
            _cache_file.write_bytes(png_bytes)
        except Exception:
            pass

    return Response(
        content=png_bytes,
        media_type="image/png",
        headers={
            "Content-Disposition": f'attachment; filename="madways_mockup_{design_id}.png"',
            "Cache-Control": "max-age=3600",
            "X-Mockup-Cache": "miss",
        },
    )


# ── Configuración de texto ────────────────────────────────────────────────────

@dataclass
class TextConfig:
    line1: str = ""
    line2: str = ""
    line3: str = "MADWAYS"
    position: str = "back_bottom"   # back_bottom | front_bottom | back_top


# ── Compositor principal ──────────────────────────────────────────────────────

def compose_madways_mockup(
    design_path: Path,
    color_hex: str,
    garment: str,
    position: str,
    canvas_size: int,
    text_cfg: Optional[TextConfig] = None,
    mirror: bool = False,
    art_rel: Optional[str] = None,
) -> bytes:
    """
    Pipeline MADWAYS de composición real.

    1. Cargar artwork Flux
    2. Remover fondo blanco → alpha
    3. Renderizar texto tipográfico (Pillow) como capa separada
    4. Cargar o sintetizar template de prenda
    5. Componer con blend correcto
    6. Añadir viñeta MADWAYS
    """
    try:
        from PIL import Image, ImageDraw, ImageFilter, ImageChops, ImageEnhance
    except ImportError:
        raise RuntimeError("Pillow no disponible — instalar: pip install Pillow")

    cs = canvas_size

    # ── 1. Fondo oscuro MADWAYS ───────────────────────────────────────────────
    bg = _madways_background(cs, color_hex)

    # ── 2. Template de prenda ─────────────────────────────────────────────────
    garment_layer = _load_or_synthesize_garment(color_hex, cs, garment)
    canvas = Image.alpha_composite(bg, garment_layer)

    # ── 3. Cargar artwork de Flux ─────────────────────────────────────────────
    try:
        artwork = Image.open(design_path).convert("RGBA")
    except Exception as e:
        raise RuntimeError(f"Error abriendo imagen: {e}")

    # ── 4. Remover fondo blanco del artwork ───────────────────────────────────
    # artwork = _remove_white_background(artwork, threshold=240)  # corregido: ya viene limpio

    # ── 5. Escalar y posicionar artwork ──────────────────────────────────────
    artwork_placed, art_offset = _place_artwork(artwork, cs, position, garment, mirror=mirror)

    # ── 6. Blend mode según luminosidad de prenda ────────────────────────────
    r = int(color_hex[0:2], 16)
    g = int(color_hex[2:4], 16)
    b = int(color_hex[4:6], 16)
    luminance = (0.299 * r + 0.587 * g + 0.114 * b) / 255

    # Si el arte viene como silueta recortada (cutout), compor normal para
    # mantener nitidez sobre cualquier color de prenda.
    is_cutout = (art_rel and "cutout" in art_rel)

    if is_cutout:
        canvas = Image.alpha_composite(canvas, artwork_placed)
    elif luminance > 0.5:
        canvas = _blend_multiply(canvas, artwork_placed)
    else:
        canvas = _blend_screen(canvas, artwork_placed)

    # ── 7. Renderizar texto tipográfico MADWAYS ───────────────────────────────
    if text_cfg and (text_cfg.line1 or text_cfg.line2 or text_cfg.line3):
        canvas = _render_madways_text(canvas, text_cfg, cs, luminance)

    # ── 8. Logo MADWAYS discreto ──────────────────────────────────────────────
    canvas = _render_madways_brand_mark(canvas, cs, luminance)

    # ── 9. Viñeta MADWAYS ────────────────────────────────────────────────────
    canvas = _madways_vignette(canvas, cs)

    buf = io.BytesIO()
    # MED-1 FIX: quality=95 es un parámetro de JPEG, no de PNG — Pillow lo ignora silenciosamente.
    # Para PNG usar compress_level (0-9). compress_level=7 es buen balance tamaño/velocidad.
    canvas.convert("RGB").save(buf, format="PNG", optimize=True, compress_level=7)
    return buf.getvalue()


# ── Utilidades de imagen ──────────────────────────────────────────────────────

def _remove_white_background(img: "Image.Image", threshold: int = 240) -> "Image.Image":
    """
    Convierte píxeles blancos/casi blancos en transparentes.
    Mantiene el canal alpha si ya existe.
    FIX: vectorizado con numpy — el loop getdata()/putdata() anterior era O(n) Python puro,
    muy lento en imágenes grandes (varios segundos en 1024×1024).
    """
    from PIL import Image
    import numpy as np

    rgba = img.convert("RGBA")
    data = np.array(rgba)

    r, g, b, a = data[:, :, 0], data[:, :, 1], data[:, :, 2], data[:, :, 3]
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    sat = np.maximum(r, np.maximum(g, b)) - np.minimum(r, np.minimum(g, b))
    white = (lum > threshold) & (sat < 25)
    fade = (lum > threshold - 20) & (lum <= threshold) & (sat < 40)
    alpha = a.copy()
    alpha[white] = 0
    alpha[fade] = np.minimum(alpha[fade], ((threshold - lum[fade]) / 20 * 255).clip(0, 255))
    data[:, :, 3] = alpha

    return Image.fromarray(data, "RGBA")


def _madways_background(cs: int, color_hex: str) -> "Image.Image":
    """Fondo oscuro MADWAYS con gradiente sutil de estudio."""
    from PIL import Image

    r = int(color_hex[0:2], 16)
    g = int(color_hex[2:4], 16)
    b = int(color_hex[4:6], 16)
    lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255

    # Fondo del estudio: ligeramente más oscuro que la prenda
    if lum > 0.5:
        bg_v = 220
    else:
        bg_v = 18

    bg = Image.new("RGBA", (cs, cs), (bg_v, bg_v, bg_v, 255))

    # Gradiente sutil vertical tipo estudio fotográfico (sin ruido de puntos)
    # FIX v56: el ruido de 800 puntos aleatorios producía artefacto visible en mockups oscuros.
    # Reemplazado por un gradiente lineal suave de arriba a abajo (+10 en el centro).
    import numpy as np
    bg_arr = np.full((cs, cs, 4), [bg_v, bg_v, bg_v, 255], dtype=np.uint8)
    # Gradiente vertical suave: ligeramente más claro en el centro
    for row in range(cs):
        factor = 1.0 - abs(row / cs - 0.5) * 0.12  # ±6% variación
        v = int(bg_v * factor)
        v = max(0, min(255, v))
        bg_arr[row, :, 0] = v
        bg_arr[row, :, 1] = v
        bg_arr[row, :, 2] = v
    bg = Image.fromarray(bg_arr, "RGBA")

    return bg


def _load_or_synthesize_garment(color_hex: str, cs: int, garment: str) -> "Image.Image":
    """
    Intenta cargar el PNG template de prenda.
    Si no existe, sintetiza uno de alta calidad con pliegues realistas.
    """
    from PIL import Image

    # Buscar templates en varias ubicaciones
    try:
        from config import settings as _settings
        _tmpl_primary = Path(_settings.garment_templates_dir)
    except Exception:
        _tmpl_primary = Path(os.getenv("GARMENT_TEMPLATES_DIR", "/app/assets/garments"))

    template_dirs = [
        _tmpl_primary,
        Path(__file__).parent.parent.parent / "assets" / "garments",
        Path("/app/static/garments"),
    ]

    color_lower = color_hex.lower()
    template_name = f"{garment}_{color_lower}.png"

    for template_dir in template_dirs:
        template_path = template_dir / template_name
        if template_path.exists():
            try:
                tmpl = Image.open(template_path).convert("RGBA")
                tmpl = tmpl.resize((cs, cs), Image.LANCZOS)
                return tmpl
            except Exception:
                pass

        # Intentar con template genérico del garment (cualquier color)
        for f in template_dir.glob(f"{garment}_*.png"):
            try:
                tmpl = Image.open(f).convert("RGBA")
                # Recolorizar al color pedido
                tmpl = _recolor_garment_template(tmpl, color_hex)
                tmpl = tmpl.resize((cs, cs), Image.LANCZOS)
                return tmpl
            except Exception:
                pass

    # Fallback: sintetizar prenda de alta calidad
    return _synthesize_premium_garment(color_hex, cs, garment)


def _recolor_garment_template(tmpl: "Image.Image", color_hex: str) -> "Image.Image":
    """Recoloriza un template de prenda al color pedido preservando luces y sombras."""
    from PIL import Image, ImageEnhance
    import numpy as np

    target_r = int(color_hex[0:2], 16) / 255
    target_g = int(color_hex[2:4], 16) / 255
    target_b = int(color_hex[4:6], 16) / 255

    rgba = tmpl.convert("RGBA")
    data = np.array(rgba, dtype=np.float32) / 255.0

    # Extraer luminancia del original
    lum = 0.299 * data[:,:,0] + 0.587 * data[:,:,1] + 0.114 * data[:,:,2]

    # Aplicar color objetivo preservando variaciones de luminancia
    data[:,:,0] = np.clip(target_r * lum / max(0.01, np.mean(lum)), 0, 1)
    data[:,:,1] = np.clip(target_g * lum / max(0.01, np.mean(lum)), 0, 1)
    data[:,:,2] = np.clip(target_b * lum / max(0.01, np.mean(lum)), 0, 1)

    result = Image.fromarray((data * 255).astype("uint8"), "RGBA")
    return result


def _synthesize_premium_garment(color_hex: str, cs: int, garment: str) -> "Image.Image":
    """
    Sintetiza un template de prenda de alta calidad con sombras y pliegues.
    Fallback cuando no hay templates PNG reales.
    """
    from PIL import Image, ImageDraw, ImageFilter
    import math

    r = int(color_hex[0:2], 16)
    g = int(color_hex[2:4], 16)
    b = int(color_hex[4:6], 16)
    lum = (0.299 * r + 0.587 * g + 0.114 * b) / 255

    layer = Image.new("RGBA", (cs, cs), (0, 0, 0, 0))
    draw  = ImageDraw.Draw(layer)

    if garment in ("tshirt", "longsleeve"):
        # ── Cuerpo de la camiseta ──────────────────────────────────────────
        # Phantom mannequin style: vista de frente o espalda
        
        # Proporciones realistas de camiseta oversized
        shoulder_y  = int(cs * 0.14)
        armhole_y   = int(cs * 0.36)
        hem_y       = int(cs * 0.94)
        body_left   = int(cs * 0.12)
        body_right  = int(cs * 0.88)
        neck_left   = int(cs * 0.38)
        neck_right  = int(cs * 0.62)
        neck_bottom = int(cs * 0.20)
        sleeve_left = int(cs * 0.02)
        sleeve_right= int(cs * 0.98)
        sleeve_tip  = int(cs * 0.45)

        # ── Silueta completa (polígono) ────────────────────────────────────
        garment_poly = [
            # Hombro izquierdo → cuello
            (body_left, shoulder_y),
            (neck_left, shoulder_y),
            # Cuello (curva simulada con puntos)
            (int(cs * 0.42), neck_bottom - int(cs * 0.03)),
            (int(cs * 0.50), neck_bottom),
            (int(cs * 0.58), neck_bottom - int(cs * 0.03)),
            (neck_right, shoulder_y),
            # Cuello → hombro derecho
            (body_right, shoulder_y),
            # Manga derecha
            (sleeve_right, sleeve_tip),
            # Axila derecha → cuerpo
            (body_right, armhole_y),
            # Bajo derecho
            (body_right + int(cs * 0.00), hem_y),
            # Bajo izquierdo
            (body_left - int(cs * 0.00), hem_y),
            # Axila izquierda
            (body_left, armhole_y),
            # Manga izquierda
            (sleeve_left, sleeve_tip),
        ]

        # Dibujar cuerpo
        draw.polygon(garment_poly, fill=(r, g, b, 255))

        # ── Sombras y pliegues realistas ──────────────────────────────────
        shadow_intensity = 35 if lum > 0.5 else 20

        # Sombra de manga izquierda
        sleeve_shadow = (max(0, r - shadow_intensity), max(0, g - shadow_intensity), max(0, b - shadow_intensity), 80)
        draw.polygon([
            (body_left, shoulder_y),
            (sleeve_left, sleeve_tip),
            (int(cs * 0.18), armhole_y),
            (body_left, int(cs * 0.30)),
        ], fill=sleeve_shadow)

        # Sombra de manga derecha
        draw.polygon([
            (body_right, shoulder_y),
            (sleeve_right, sleeve_tip),
            (int(cs * 0.82), armhole_y),
            (body_right, int(cs * 0.30)),
        ], fill=sleeve_shadow)

        # Pliegue central vertical
        pliegue_color = (max(0, r - 12), max(0, g - 12), max(0, b - 12), 40)
        cx = cs // 2
        for i in range(3):
            x_off = i * 6 - 6
            draw.line([(cx + x_off, armhole_y), (cx + x_off // 2, hem_y)], fill=pliegue_color, width=2)

        # Pliegues laterales del cuerpo
        fold_color = (max(0, r - 18), max(0, g - 18), max(0, b - 18), 50)
        # Lado izquierdo
        draw.line([(body_left + int(cs*0.06), armhole_y), (body_left + int(cs*0.04), hem_y)], fill=fold_color, width=3)
        # Lado derecho
        draw.line([(body_right - int(cs*0.06), armhole_y), (body_right - int(cs*0.04), hem_y)], fill=fold_color, width=3)

        # Cuello — sombra interior
        neck_shadow = (max(0, r - 25), max(0, g - 25), max(0, b - 25), 100)
        draw.ellipse([
            neck_left - int(cs*0.04), shoulder_y - int(cs*0.02),
            neck_right + int(cs*0.04), neck_bottom + int(cs*0.04)
        ], fill=neck_shadow)

        # Highlight superior (luz de estudio)
        if lum < 0.5:
            highlight_color = (min(255, r + 30), min(255, g + 30), min(255, b + 30), 35)
        else:
            highlight_color = (255, 255, 255, 20)
        draw.ellipse([
            int(cs * 0.30), shoulder_y,
            int(cs * 0.70), int(cs * 0.50)
        ], fill=highlight_color)

        # Etiqueta trasera (detalle realista)
        if lum > 0.5:
            label_color = (max(0, r - 40), max(0, g - 40), max(0, b - 40), 120)
        else:
            label_color = (min(255, r + 40), min(255, g + 40), min(255, b + 40), 80)
        draw.rectangle([
            int(cs * 0.46), shoulder_y - int(cs * 0.01),
            int(cs * 0.54), shoulder_y + int(cs * 0.04)
        ], fill=label_color, outline=None)

    elif garment == "hoodie":
        pad = int(cs * 0.08)
        draw.rounded_rectangle([pad, int(cs*0.12), cs-pad, int(cs*0.94)], radius=int(cs*0.06), fill=(r, g, b, 255))
        # Capucha
        draw.ellipse([int(cs*0.30), int(cs*0.04), int(cs*0.70), int(cs*0.30)], fill=(max(0,r-15), max(0,g-15), max(0,b-15), 255))

    elif garment == "totebag":
        draw.rounded_rectangle([int(cs*0.20), int(cs*0.18), int(cs*0.80), int(cs*0.90)], radius=int(cs*0.02), fill=(r, g, b, 255))
        handle_color = (max(0, r-30), max(0, g-30), max(0, b-30), 255)
        draw.arc([int(cs*0.28), int(cs*0.06), int(cs*0.48), int(cs*0.22)], start=180, end=0, fill=handle_color, width=int(cs*0.025))
        draw.arc([int(cs*0.52), int(cs*0.06), int(cs*0.72), int(cs*0.22)], start=180, end=0, fill=handle_color, width=int(cs*0.025))

    elif garment == "cap":
        draw.ellipse([int(cs*0.15), int(cs*0.22), int(cs*0.85), int(cs*0.78)], fill=(r, g, b, 255))
        panel = (max(0,r-15), max(0,g-15), max(0,b-15), 255)
        draw.rectangle([int(cs*0.30), int(cs*0.28), int(cs*0.70), int(cs*0.62)], fill=panel)
        draw.ellipse([int(cs*0.12), int(cs*0.58), int(cs*0.88), int(cs*0.82)],
                     fill=(max(0,r-25), max(0,g-25), max(0,b-25), 255))

    elif garment == "poster":
        draw.rounded_rectangle([int(cs*0.04), int(cs*0.04), int(cs*0.96), int(cs*0.96)],
                               radius=int(cs*0.01), fill=(r, g, b, 255))
        border_c = (max(0,r-20), max(0,g-20), max(0,b-20), 180)
        draw.rounded_rectangle([int(cs*0.06), int(cs*0.06), int(cs*0.94), int(cs*0.94)],
                               radius=int(cs*0.008), outline=border_c, width=3)

    # Suavizar bordes
    layer = layer.filter(ImageFilter.GaussianBlur(radius=1.5))

    # Sombra exterior de la prenda
    shadow_layer = Image.new("RGBA", (cs, cs), (0, 0, 0, 0))
    shadow_draw  = ImageDraw.Draw(shadow_layer)
    # ALTO-3 FIX: reemplazar "garment_poly" in dir() por condición directa.
    # dir() incluye locales en CPython pero no está garantizado en otras implementaciones.
    # La condición garment in ("tshirt", "longsleeve") es suficiente — garment_poly
    # siempre está definida si llegamos aquí por esa rama del if garment.
    if garment in ("tshirt", "longsleeve"):
        offset = int(cs * 0.008)
        s_poly = [(x + offset, y + offset) for x, y in garment_poly]
        shadow_draw.polygon(s_poly, fill=(0, 0, 0, 60))
    shadow_layer = shadow_layer.filter(ImageFilter.GaussianBlur(radius=int(cs*0.015)))

    final = Image.new("RGBA", (cs, cs), (0, 0, 0, 0))
    final = Image.alpha_composite(final, shadow_layer)
    final = Image.alpha_composite(final, layer)
    return final


def _place_artwork(
    artwork: "Image.Image",
    cs: int,
    position: str,
    garment: str,
    mirror: bool = False,
) -> tuple:
    """Escala y posiciona el artwork en el área correcta de la prenda.

    F3: posiciones ampliadas (6) + espejo (flip_x). La posición se normaliza
    y se resuelve contra las restricciones por prenda; las zonas están
    calibradas para phantom mannequin view (vista espalda/frente).
    """
    from PIL import Image

    position = _resolve_position(position, garment)

    placed = Image.new("RGBA", (cs, cs), (0, 0, 0, 0))

    if mirror:
        artwork = artwork.transpose(Image.FLIP_LEFT_RIGHT)

    # FIX v58: zonas de impresión ampliadas — el artwork ocupaba solo el 50% del torso.
    # Ahora ocupa el 70-80%, haciendo el diseño visualmente dominante.
    # Las zonas están calibradas para phantom mannequin view (vista espalda/frente):
    #   - center_chest: artwork centrado en el pecho, grande y dominante
    #   - full_back:    artwork que sangra casi al borde de la prenda
    #   - left_chest:   logo pecho izquierdo, pequeño y bien proporcionado
    #   - back_upper:   banda horizontal entre hombros (secundario)
    #   - sleeve_left:  banda vertical en la manga izquierda (insider)
    #   - hem_bottom:   banda horizontal sobre el dobladillo inferior
    zones = {
        "center_chest": {
            "tshirt":    (0.15, 0.22, 0.85, 0.88),  # FIX: era (0.20,0.30,0.80,0.85) — muy pequeño
            "hoodie":    (0.13, 0.20, 0.87, 0.88),
            "longsleeve":(0.15, 0.22, 0.85, 0.88),
            "totebag":   (0.18, 0.20, 0.82, 0.85),
            "cap":       (0.20, 0.26, 0.80, 0.70),
            "poster":    (0.06, 0.08, 0.94, 0.90),
        },
        "left_chest": {
            "tshirt":    (0.15, 0.28, 0.46, 0.52),
            "hoodie":    (0.15, 0.28, 0.46, 0.52),
            "longsleeve":(0.15, 0.28, 0.46, 0.52),
            "totebag":   (0.18, 0.22, 0.82, 0.82),
            "cap":       (0.18, 0.28, 0.52, 0.65),
            "poster":    (0.06, 0.08, 0.94, 0.90),
        },
        "full_back": {
            "tshirt":    (0.10, 0.14, 0.90, 0.92),  # FIX: era (0.14,0.18,0.86,0.90) — más grande
            "hoodie":    (0.08, 0.12, 0.92, 0.92),
            "longsleeve":(0.10, 0.14, 0.90, 0.92),
            "totebag":   (0.15, 0.16, 0.85, 0.88),
            "cap":       (0.14, 0.22, 0.86, 0.74),
            "poster":    (0.03, 0.03, 0.97, 0.97),
        },
        "back_upper": {
            "tshirt":    (0.24, 0.15, 0.76, 0.29),
            "hoodie":    (0.24, 0.18, 0.76, 0.32),   # la capucha baja el ancla
            "longsleeve":(0.24, 0.15, 0.76, 0.29),
            "totebag":   (0.28, 0.20, 0.72, 0.34),
            "cap":       (0.20, 0.26, 0.80, 0.70),
            "poster":    (0.06, 0.08, 0.94, 0.90),
        },
        "sleeve_left": {
            "tshirt":    (0.03, 0.16, 0.15, 0.44),
            "hoodie":    (0.02, 0.16, 0.15, 0.42),
            "longsleeve":(0.03, 0.15, 0.17, 0.62),   # manga larga baja más
            "totebag":   (0.18, 0.20, 0.82, 0.85),
            "cap":       (0.20, 0.26, 0.80, 0.70),
            "poster":    (0.06, 0.08, 0.94, 0.90),
        },
        "hem_bottom": {
            "tshirt":    (0.18, 0.78, 0.82, 0.90),
            "hoodie":    (0.16, 0.78, 0.84, 0.92),
            "longsleeve":(0.18, 0.78, 0.82, 0.90),
            "totebag":   (0.24, 0.78, 0.76, 0.88),
            "cap":       (0.20, 0.26, 0.80, 0.70),
            "poster":    (0.06, 0.08, 0.94, 0.90),
        },
    }

    zone = zones.get(position, zones["center_chest"]).get(garment, (0.20, 0.30, 0.80, 0.85))
    left   = int(zone[0] * cs)
    top    = int(zone[1] * cs)
    right  = int(zone[2] * cs)
    bottom = int(zone[3] * cs)
    zone_w = right - left
    zone_h = bottom - top

    # Escalar artwork preservando aspecto
    aw, ah = artwork.size
    ratio = min(zone_w / aw, zone_h / ah)
    new_w = int(aw * ratio)
    new_h = int(ah * ratio)
    artwork_scaled = artwork.resize((new_w, new_h), Image.LANCZOS)

    # Centrar en la zona
    x_off = left + (zone_w - new_w) // 2
    y_off = top + (zone_h - new_h) // 2

    placed.paste(artwork_scaled, (x_off, y_off), artwork_scaled)
    return placed, (x_off, y_off)


def _blend_multiply(base: "Image.Image", overlay: "Image.Image") -> "Image.Image":
    """
    Blend MULTIPLY real: mezcla el artwork con la prenda para que respete el color base.
    Ideal para prendas claras — el artwork oscurece la tela.
    MED-4 FIX: eliminado parámetro offset — nunca se usó; el artwork ya viene
    posicionado en el canvas completo desde _place_artwork().
    """
    from PIL import Image, ImageChops
    import numpy as np

    base_rgb    = base.convert("RGB")
    overlay_rgb = overlay.convert("RGB")
    overlay_a   = overlay.split()[3]          # canal alpha del artwork

    # Multiply: resultado = (base * overlay) / 255
    base_arr    = np.array(base_rgb,    dtype=np.float32)
    overlay_arr = np.array(overlay_rgb, dtype=np.float32)
    alpha_arr   = np.array(overlay_a,   dtype=np.float32) / 255.0

    multiplied  = (base_arr * overlay_arr / 255.0).clip(0, 255).astype(np.uint8)
    mult_img    = Image.fromarray(multiplied, "RGB")

    # Blend alfa: donde alpha=1 se ve multiply puro, donde alpha=0 se ve base
    result_arr  = (
        alpha_arr[:,:,None] * np.array(mult_img, dtype=np.float32) +
        (1 - alpha_arr[:,:,None]) * base_arr
    ).clip(0, 255).astype(np.uint8)

    result = Image.fromarray(result_arr, "RGB").convert("RGBA")
    result.putalpha(base.split()[3] if base.mode == "RGBA" else Image.new("L", base.size, 255))
    return result


def _blend_screen(base: "Image.Image", overlay: "Image.Image") -> "Image.Image":
    """
    Blend SCREEN mejorado: artwork integrado con contraste real sobre prendas oscuras.
    FIX v56: el paste simple anterior ignoraba luminancia y producía resultado plano.
    Ahora aplica Screen blend real + boost de contraste para artwork nítido sobre tela oscura.
    """
    from PIL import Image, ImageEnhance
    import numpy as np

    base_arr    = np.array(base.convert("RGB"),    dtype=np.float32) / 255.0
    overlay_rgb = np.array(overlay.convert("RGB"), dtype=np.float32) / 255.0
    alpha_arr   = np.array(overlay.split()[3],     dtype=np.float32) / 255.0

    # Screen formula: 1 - (1-base)*(1-overlay)
    screened = (1.0 - (1.0 - base_arr) * (1.0 - overlay_rgb)).clip(0, 1)

    # Blend según alpha del artwork
    result_arr = (
        alpha_arr[:, :, None] * screened +
        (1 - alpha_arr[:, :, None]) * base_arr
    ).clip(0, 1)

    result = Image.fromarray((result_arr * 255).astype(np.uint8), "RGB")
    result = ImageEnhance.Contrast(result).enhance(1.15)

    result_rgba = result.convert("RGBA")
    result_rgba.putalpha(base.split()[3] if base.mode == "RGBA" else Image.new("L", base.size, 255))
    return result_rgba


def _render_madways_text(
    canvas: "Image.Image",
    text_cfg: "TextConfig",
    cs: int,
    bg_luminance: float,
) -> "Image.Image":
    """
    Renderiza el sello tipográfico MADWAYS — diseño editorial limpio.

    Sin cajas de fondo sólidas. Texto con letter-spacing amplio,
    jerarquía clara, separadores finos. Inspirado en diseños de alta
    calidad como camisetas tipográficas editoriales.
    """
    from PIL import Image, ImageDraw, ImageFont

    text_layer = Image.new("RGBA", (cs, cs), (0, 0, 0, 0))
    draw = ImageDraw.Draw(text_layer)

    # ── Paleta según luminancia de prenda ─────────────────────────────────
    if bg_luminance > 0.5:
        primary_color   = (12, 12, 12, 255)
        secondary_color = (50, 50, 50, 210)
        accent_color    = (0, 110, 15, 235)
        sep_color       = (12, 12, 12, 90)
    else:
        primary_color   = (240, 240, 235, 255)
        secondary_color = (170, 170, 165, 200)
        accent_color    = (41, 255, 20, 245)
        sep_color       = (240, 240, 235, 70)

    # ── Stack de fuentes ───────────────────────────────────────────────────
    FONT_DISPLAY = [
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSansBold.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "C:\\Windows\\Fonts\\arialbd.ttf",
    ]
    FONT_BODY = [
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSans.ttf",
        "/System/Library/Fonts/Helvetica.ttc",
        "C:\\Windows\\Fonts\\arial.ttf",
    ]
    FONT_MONO = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf",
        "/usr/share/fonts/truetype/freefont/FreeMonoBold.ttf",
        "C:\\Windows\\Fonts\\courbd.ttf",
    ]

    def load_font(paths, size):
        for p in paths:
            try:
                return ImageFont.truetype(p, size)
            except (IOError, OSError):
                continue
        return ImageFont.load_default()

    def spaced_text(text: str, size_px: int) -> str:
        """
        Simula letter-spacing amplio insertando espacios entre caracteres.
        FIX v58: gap más pronunciado (size//10 en lugar de size//16)
        para lograr el editorial feel de marcas como Supreme, Palace, Celine.
        """
        gap = " " * max(1, size_px // 10)  # FIX: era //16 — demasiado comprimido
        return gap.join(text)

    # ── Layout según posición ──────────────────────────────────────────────
    pos = text_cfg.position

    # FIX v58: tamaños y posiciones calibrados con estándares de industria.
    # Industry standard: texto 3-4" bajo cuello ≈ 72-78% del canvas (vista phantom).
    # Título: 5.5% del canvas (era 3.8% — demasiado pequeño para impacto visual).
    # Letter-spacing más pronunciado = editorial feel.
    if pos == "back_bottom":
        size_title  = max(int(cs * 0.055), 36)   # FIX: era 3.8% → 5.5%
        size_author = max(int(cs * 0.028), 18)   # FIX: era 2.2% → 2.8%
        size_brand  = max(int(cs * 0.018), 12)   # FIX: era 1.4% → 1.8%
        base_y      = int(cs * 0.80)              # ligeramente más arriba para respiración
        use_spacing = True
    elif pos == "front_bottom":
        size_title  = max(int(cs * 0.045), 28)
        size_author = max(int(cs * 0.024), 15)
        size_brand  = max(int(cs * 0.016), 11)
        base_y      = int(cs * 0.80)              # FIX: era 0.83 — muy bajo
        use_spacing = True
    else:  # back_top / collar_back
        size_title  = max(int(cs * 0.022), 14)
        size_author = max(int(cs * 0.015), 10)
        size_brand  = max(int(cs * 0.012), 9)
        base_y      = int(cs * 0.20)
        use_spacing = False

    font_title  = load_font(FONT_DISPLAY, size_title)
    font_author = load_font(FONT_BODY,    size_author)
    font_brand  = load_font(FONT_MONO,    size_brand)

    # ── Preparar líneas ────────────────────────────────────────────────────
    lines_to_render = []  # (display_text, font, color, size, is_brand)

    if text_cfg.line1:
        raw = text_cfg.line1.upper()
        txt = spaced_text(raw, size_title) if use_spacing else raw
        lines_to_render.append((txt, font_title, primary_color, size_title, False))

    if text_cfg.line2:
        lines_to_render.append((text_cfg.line2, font_author, secondary_color, size_author, False))

    if text_cfg.line3:
        raw = text_cfg.line3.upper()
        txt = spaced_text(raw, size_brand) if use_spacing else raw
        lines_to_render.append((txt, font_brand, accent_color, size_brand, True))

    if not lines_to_render:
        return canvas

    # ── Calcular altura total ──────────────────────────────────────────────
    line_gap = int(cs * 0.010)
    sep_gap  = int(cs * 0.008)

    total_h = 0
    for i, (_, _, _, sz, is_brand) in enumerate(lines_to_render):
        total_h += sz
        if i < len(lines_to_render) - 1:
            total_h += line_gap
        if is_brand and i > 0:
            total_h += sep_gap

    start_y = base_y - total_h // 2
    cx = cs // 2

    # ── Medir ancho máximo para separadores ───────────────────────────────
    max_w = 0
    for text, font, _, _, _ in lines_to_render:
        bbox = draw.textbbox((0, 0), text, font=font)
        max_w = max(max_w, bbox[2] - bbox[0])

    # ── Separador fino superior ────────────────────────────────────────────
    if pos in ("back_bottom", "front_bottom") and len(lines_to_render) >= 2:
        sep_w  = max(max_w, int(cs * 0.18))
        sep_y  = start_y - int(cs * 0.015)
        draw.line([(cx - sep_w // 2, sep_y), (cx + sep_w // 2, sep_y)],
                  fill=sep_color, width=1)

    # ── Renderizar líneas ──────────────────────────────────────────────────
    cur_y = start_y
    for i, (text, font, color, size, is_brand) in enumerate(lines_to_render):
        if is_brand and i > 0:
            cur_y += sep_gap

        bbox   = draw.textbbox((0, 0), text, font=font)
        text_w = bbox[2] - bbox[0]
        x_pos  = cx - text_w // 2

        # Sombra de 1px, sutil
        shadow = (0, 0, 0, 80) if bg_luminance < 0.5 else (255, 255, 255, 60)
        draw.text((x_pos + 1, cur_y + 1), text, font=font, fill=shadow)
        draw.text((x_pos, cur_y), text, font=font, fill=color)
        cur_y += size + line_gap

    # ── Separador fino inferior ────────────────────────────────────────────
    if pos == "back_bottom" and len(lines_to_render) >= 3:
        sep_w = max(max_w, int(cs * 0.12))
        draw.line([(cx - sep_w // 2, cur_y + int(cs * 0.006)),
                   (cx + sep_w // 2, cur_y + int(cs * 0.006))],
                  fill=sep_color, width=1)

    return Image.alpha_composite(canvas, text_layer)


def _render_madways_brand_mark(canvas: "Image.Image", cs: int, bg_luminance: float) -> "Image.Image":
    """Añade el sello de marca MADWAYS discreto (esquina inferior)."""
    from PIL import Image, ImageDraw, ImageFont

    mark_layer = Image.new("RGBA", (cs, cs), (0, 0, 0, 0))
    draw = ImageDraw.Draw(mark_layer)

    if bg_luminance > 0.5:
        mark_color = (8, 8, 8, 80)
    else:
        mark_color = (242, 242, 242, 60)

    FONT_PATHS_MONO = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
        "/usr/share/fonts/truetype/freefont/FreeMono.ttf",
    ]

    def load_font(paths, size):
        for p in paths:
            try:
                return ImageFont.truetype(p, size)
            except (IOError, OSError):
                continue
        return ImageFont.load_default()

    font_mark = load_font(FONT_PATHS_MONO, max(int(cs * 0.012), 10))
    mark_text = "MADWAYS · LIVE DIFFERENT · " + "©"
    bbox = draw.textbbox((0, 0), mark_text, font=font_mark)
    w = bbox[2] - bbox[0]
    draw.text((cs - w - int(cs * 0.025), cs - int(cs * 0.04)), mark_text, font=font_mark, fill=mark_color)

    return Image.alpha_composite(canvas, mark_layer)


def _madways_vignette(canvas: "Image.Image", cs: int) -> "Image.Image":
    """
    Viñeta oscura estilo MADWAYS — gradiente radial real.
    FIX v56: el metodo anterior dibujaba 80 rectangulos concentricos con outline,
    produciendo el artefacto visual de capas de matrix. Ahora usa numpy para
    calcular un gradiente radial suave, identico al de un estudio fotografico real.
    """
    from PIL import Image
    import numpy as np

    cx, cy = cs / 2.0, cs / 2.0
    y_idx, x_idx = np.ogrid[:cs, :cs]

    # Distancia normalizada desde el centro (0=centro, ~1.41=esquina)
    dist = np.sqrt(((x_idx - cx) / cx) ** 2 + ((y_idx - cy) / cy) ** 2)

    # Curva cubica suave: invisible hasta r=0.55, maximo en las esquinas
    vignette_strength = np.clip((dist - 0.55) / 0.55, 0, 1) ** 2
    alpha_map = (vignette_strength * 155).astype(np.uint8)  # max 155/255

    vignette_arr = np.zeros((cs, cs, 4), dtype=np.uint8)
    vignette_arr[:, :, 3] = alpha_map  # solo canal alpha; RGB=0 (negro)
    vignette = Image.fromarray(vignette_arr, "RGBA")

    return Image.alpha_composite(canvas, vignette)
