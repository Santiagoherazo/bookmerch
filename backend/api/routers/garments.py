"""
Router de templates de prendas MADWAYS.

POST /api/garments/templates/upload
  Sube una foto de camiseta, remueve el fondo automáticamente con Pillow
  y la guarda en /app/assets/garments/{garment}_{color}.png lista para el compositor.

GET /api/garments/templates
  Lista los templates disponibles con sus colores.

DELETE /api/garments/templates/{garment}/{color}
  Elimina un template específico.

MADWAYS Edition — v48
"""
from __future__ import annotations

import os
import io
from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile, File, Form
from fastapi.responses import JSONResponse

router = APIRouter(prefix="/api/garments", tags=["garments"])

# ── Directorio de templates ───────────────────────────────────────────────────
try:
    from config import settings as _cfg
    _TEMPLATES_DIR = Path(_cfg.garment_templates_dir)
except Exception:
    _TEMPLATES_DIR = Path(os.getenv("GARMENT_TEMPLATES_DIR", "/app/assets/garments"))

# ── Colores MADWAYS válidos ───────────────────────────────────────────────────
_MADWAYS_COLORS = {
    "080808":  "Negro MADWAYS",
    "1A1A1A":  "Grafito MADWAYS",
    "F2F2F2":  "Blanco Roto MADWAYS",
    "B8B8B8":  "Plateado MADWAYS",  # BAJO-1 FIX: B38383 era rosado-marrón (179,131,131); B8B8B8 es gris plateado correcto
    "29FF14":  "Verde Neón MADWAYS",
    "0D47FF":  "Azul Eléctrico MADWAYS",
    "FFFFFF":  "Blanco",
    "2C2C2C":  "Carbón",
    "E8E8E8":  "Gris claro",
}

_GARMENTS_VALID = {"tshirt", "hoodie", "longsleeve", "totebag", "cap", "poster"}


@router.post("/templates/upload")
async def upload_garment_template(
    image: UploadFile     = File(..., description="Foto de la prenda (JPG/PNG)"),
    garment: str          = Form(default="tshirt",   description="tshirt | hoodie | longsleeve | totebag"),
    color_hex: str        = Form(default="1A1A1A",   description="Hex color de la prenda sin # (ej: 1A1A1A)"),
    remove_bg: bool       = Form(default=True,        description="Remover fondo automáticamente con Pillow"),
    bg_threshold: int     = Form(default=240,         description="Umbral de remoción de fondo (200-255)"),
):
    """
    Sube una foto de prenda y la convierte en template PNG con alpha transparente.

    No necesitas herramientas externas — el sistema remueve el fondo automáticamente.
    Para mejor resultado: foto sobre fondo blanco liso con buena iluminación.
    """
    # Validaciones
    garment = garment.lower().strip()
    if garment not in _GARMENTS_VALID:
        raise HTTPException(
            status_code=422,
            detail=f"Prenda inválida: '{garment}'. Válidas: {sorted(_GARMENTS_VALID)}",
        )

    color = color_hex.upper().strip().strip("#")
    if len(color) not in (3, 6):
        raise HTTPException(status_code=422, detail="color_hex debe ser 3 o 6 caracteres hex")
    if len(color) == 3:
        color = "".join(c * 2 for c in color)

    if bg_threshold < 180 or bg_threshold > 255:
        raise HTTPException(status_code=422, detail="bg_threshold debe estar entre 180 y 255")

    # Leer imagen
    img_bytes = await image.read()
    if len(img_bytes) < 1000:
        raise HTTPException(status_code=422, detail="La imagen parece estar vacía o corrupta")
    if len(img_bytes) > 30 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Imagen demasiado grande (máx 30 MB)")

    content_type = image.content_type or ""
    if not any(ct in content_type for ct in ("image/", "jpeg", "png", "webp")):
        suffix = Path(image.filename or "").suffix.lower()
        if suffix not in (".jpg", ".jpeg", ".png", ".webp"):
            raise HTTPException(status_code=422, detail="Solo se aceptan imágenes JPG, PNG o WEBP")

    # Procesar imagen
    try:
        from PIL import Image, ImageFilter
        img = Image.open(io.BytesIO(img_bytes)).convert("RGBA")

        # Redimensionar a tamaño estándar de template (2000×2000)
        TARGET_SIZE = 2000
        img = img.resize((TARGET_SIZE, TARGET_SIZE), Image.LANCZOS)

        if remove_bg:
            img = _remove_background(img, threshold=bg_threshold)
            img = _refine_edges(img)

    except ImportError:
        raise HTTPException(status_code=500, detail="Pillow no disponible en el servidor")
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error procesando imagen: {e}")

    # Guardar template
    template_name = f"{garment}_{color.lower()}.png"
    template_path = _TEMPLATES_DIR / template_name

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    template_bytes = buf.getvalue()

    try:
        _TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)
        template_path.write_bytes(template_bytes)
    except OSError as e:
        raise HTTPException(status_code=500, detail=f"Error guardando template en disco: {e}")

    color_label = _MADWAYS_COLORS.get(color, f"#{color}")

    return JSONResponse({
        "status": "ok",
        "template": template_name,
        "garment": garment,
        "color_hex": color,
        "color_name": color_label,
        "size_px": TARGET_SIZE,
        "size_kb": len(template_bytes) // 1024,
        "background_removed": remove_bg,
        # MED-7 FIX: exponer solo el nombre del template, no la ruta absoluta del servidor.
        # La ruta absoluta (/app/assets/garments/...) revelaba la estructura interna.
        "template_name": template_name,
        "message": (
            f"Template '{template_name}' guardado. "
            f"El compositor lo usará automáticamente para prendas {garment} color {color_label}."
        ),
    })


@router.get("/templates")
def list_garment_templates():
    """Lista todos los templates de prendas disponibles."""
    _TEMPLATES_DIR.mkdir(parents=True, exist_ok=True)

    templates = []
    for f in sorted(_TEMPLATES_DIR.glob("*.png")):
        parts = f.stem.split("_", 1)
        if len(parts) == 2:
            garment, color = parts
            color_upper = color.upper()
            templates.append({
                "filename": f.name,
                "garment": garment,
                "color_hex": color_upper,
                "color_name": _MADWAYS_COLORS.get(color_upper, f"#{color_upper}"),
                "size_kb": f.stat().st_size // 1024,
            })

    return {
        "templates": templates,
        "total": len(templates),
        # FIX: no exponer ruta absoluta del servidor — solo información pública necesaria
        "madways_colors": _MADWAYS_COLORS,
    }


@router.delete("/templates/{garment}/{color}")
def delete_garment_template(garment: str, color: str):
    """Elimina un template de prenda."""
    garment = garment.lower().strip()
    color   = color.upper().strip().strip("#").lower()

    # Validar garment contra lista permitida — prevenir path traversal
    if garment not in _GARMENTS_VALID:
        raise HTTPException(
            status_code=422,
            detail=f"Prenda inválida: '{garment}'. Válidas: {sorted(_GARMENTS_VALID)}"
        )
    # Validar color — solo hex chars
    if not all(c in "0123456789abcdefABCDEF" for c in color):
        raise HTTPException(status_code=422, detail="color debe ser hexadecimal válido")

    template_path = _TEMPLATES_DIR / f"{garment}_{color}.png"
    # Verificar que el path resuelto esté dentro del directorio permitido
    try:
        template_path.resolve().relative_to(_TEMPLATES_DIR.resolve())
    except ValueError:
        raise HTTPException(status_code=403, detail="Ruta no permitida")

    if not template_path.exists():
        raise HTTPException(status_code=404, detail=f"Template no encontrado: {template_path.name}")

    template_path.unlink()
    return {"status": "deleted", "template": template_path.name}


# ── Utilidades internas ───────────────────────────────────────────────────────

def _remove_background(img: "Image.Image", threshold: int = 240) -> "Image.Image":
    """
    Remueve el fondo de una foto de prenda.
    
    Estrategia: detecta el color de fondo desde las esquinas de la imagen
    (que suelen ser el fondo del estudio/mesa), luego elimina por similitud de color.
    Más robusto que threshold fijo para fondos grises o cremosos.
    """
    from PIL import Image
    import numpy as np

    rgba = img.convert("RGBA")
    data = np.array(rgba, dtype=np.float32)

    # Detectar color de fondo desde las 4 esquinas (16x16 píxeles)
    # sz: tamaño del muestreo de esquinas (mínimo 4px para imágenes muy pequeñas)
    # BAJO-2 FIX: eliminadas variables duplicadas h_arr/w_arr — eran idénticas a h/w
    # que se redefinían dos líneas después.
    h, w = data.shape[:2]
    sz = max(4, min(16, h // 4, w // 4))
    corners = [
        data[:sz,   :sz,   :3],  # superior izquierda
        data[:sz,   -sz:,  :3],  # superior derecha
        data[-sz:,  :sz,   :3],  # inferior izquierda
        data[-sz:,  -sz:,  :3],  # inferior derecha
    ]
    bg_color = np.mean([c.mean(axis=(0, 1)) for c in corners], axis=0)

    # Calcular distancia euclidiana al color de fondo
    diff = np.sqrt(np.sum((data[:, :, :3] - bg_color) ** 2, axis=2))

    # Umbral dinámico: 15% de la distancia máxima posible
    dynamic_threshold = min(threshold / 255 * np.sqrt(3) * 255, 55)

    # Máscara: True = fondo (eliminar), False = prenda (mantener)
    bg_mask = diff < dynamic_threshold

    # También eliminar píxeles muy claros globalmente (fondo blanco puro)
    rgb_sum = data[:, :, :3].sum(axis=2)
    white_mask = rgb_sum > (threshold * 3)
    final_mask = bg_mask | white_mask

    # Aplicar máscara
    result = rgba.copy()
    result_data = np.array(result)
    result_data[final_mask, 3] = 0
    return Image.fromarray(result_data.astype(np.uint8), "RGBA")


def _refine_edges(img: "Image.Image") -> "Image.Image":
    """
    Suaviza los bordes de la silueta de la prenda.
    Elimina píxeles ruidosos y suaviza el contorno.
    """
    from PIL import ImageFilter
    import numpy as np

    # Suavizar levemente el canal alpha para bordes más limpios
    data = np.array(img)
    alpha = data[:, :, 3].astype(np.float32)

    # Erosión leve: eliminar píxeles aislados de fondo
    from PIL import Image as PILImage
    alpha_img = PILImage.fromarray(alpha.astype(np.uint8), "L")
    alpha_smoothed = alpha_img.filter(ImageFilter.GaussianBlur(radius=1.2))
    alpha_arr = np.array(alpha_smoothed)

    # Binarizar: píxeles por encima de 128 son prenda, el resto es fondo
    alpha_arr = np.where(alpha_arr > 128, 255, 0).astype(np.uint8)

    # Suavizar levemente los bordes
    alpha_final = PILImage.fromarray(alpha_arr).filter(ImageFilter.GaussianBlur(radius=0.8))
    data[:, :, 3] = np.array(alpha_final)

    return PILImage.fromarray(data.astype(np.uint8), "RGBA")
