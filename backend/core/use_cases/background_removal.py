"""
Remoción de fondo — dos estrategias, cada una para su momento del pipeline:

  - remove_background_threshold(): rápida, por color (numpy), con anti-alias
    en el borde. Usada para previews/mockups en caliente — no necesita
    ningún modelo, corre en milisegundos.

  - remove_background_ai(): segmentación real con rembg (modelo ONNX chico,
    corre en CPU). Más lenta (~1-3s) pero mucho más precisa en bordes finos
    (plumas, degradés, dorados clarito) — se usa UNA sola vez, cuando el
    usuario aprueba el diseño, para generar el asset final de impresión
    (fondo transparente real, no blanco).

Ninguna de las dos toca GPU/VRAM compartida — no pasan por el orquestador,
corren donde se las llame (worker o backend), igual que el resto del
compositing con Pillow.
"""

from __future__ import annotations
import io
import numpy as np
from PIL import Image


def remove_background_threshold(img_bytes: bytes, threshold: int = 240) -> bytes:
    """
    Convierte píxeles blancos/claros en transparentes, con una zona de
    transición suave en el borde para evitar un recorte duro/dentado.
    Rápida, sin dependencias externas — usar para preview/mockup, no para
    el archivo final de impresión.
    """
    img = Image.open(io.BytesIO(img_bytes)).convert("RGBA")
    data = np.array(img, dtype=np.float32)

    r, g, b, a = data[:, :, 0], data[:, :, 1], data[:, :, 2], data[:, :, 3]
    lum = 0.299 * r + 0.587 * g + 0.114 * b
    saturation = (np.maximum(r, np.maximum(g, b)) - np.minimum(r, np.minimum(g, b)))
    is_white = (lum > threshold) & (saturation < 25)

    fade_zone = (lum > threshold - 20) & (lum <= threshold) & (saturation < 40)
    fade_alpha = ((threshold - lum[fade_zone]) / 20 * 255).clip(0, 255)

    new_alpha = a.copy()
    new_alpha[is_white] = 0
    new_alpha[fade_zone] = np.minimum(new_alpha[fade_zone], fade_alpha)
    data[:, :, 3] = new_alpha

    out = Image.fromarray(data.clip(0, 255).astype(np.uint8), "RGBA")
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def remove_background_ai(img_bytes: bytes) -> bytes:
    """
    Segmentación real con rembg — fondo transparente de verdad, no
    aproximado por color. Usar para el asset final de impresión (POST
    /api/designs/{id}/approve), no para previews en caliente.

    OPT-V2 (auditoría): por defecto se usa el método por umbral de color.
    rembg descarga un ONNX de ~1 GB (bria-rmbg) y lo carga en RAM junto
    con los tensores → revienta el cgroup de 1 GB del backend (OOM-kill)
    y empuja la RAM del host al límite+swap (PC colgado). Los renders de
    Flux salen con fondo blanco casi puro, así que el umbral con
    anti-alias es suficiente y pesa ~0 MB. Para exigir segmentación real
    (mejor borde en artes complejos) definir BOOKMERCH_REMBG=1 en .env.

    Si rembg no está disponible o falla, degrada automáticamente al método
    de umbral en vez de romper el flujo de aprobación — el usuario igual
    obtiene un archivo utilizable, solo que con bordes menos precisos.
    """
    import os as _os
    if _os.getenv("BOOKMERCH_REMBG") != "1":
        return remove_background_threshold(img_bytes)
    try:
        from rembg import remove
    except ImportError:
        return remove_background_threshold(img_bytes)

    try:
        input_img = Image.open(io.BytesIO(img_bytes)).convert("RGBA")
        output_img = remove(input_img)   # ya devuelve RGBA con alpha real de la segmentación
        buf = io.BytesIO()
        output_img.save(buf, format="PNG", dpi=(300, 300))
        return buf.getvalue()
    except Exception:
        return remove_background_threshold(img_bytes)
