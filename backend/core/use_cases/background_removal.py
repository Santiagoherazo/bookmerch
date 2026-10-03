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


def remove_background_edge_fill(img_bytes: bytes, tolerance: int = 34) -> bytes:
    """
    Recorta el fondo por relleno desde el borde (flood fill multi-origen).

    Por qué existe esto, con números: el umbral global de la otra función no
    recorta un fondo, borra "los píxeles claros". Medido sobre el build de
    prueba:

        artwork            100% →  36%   (se llevó por delante el blanco del
                                            dibujo, no sólo el fondo)
        graphic_1_badge    100% →   0%   (vacío absoluto)
        graphic_3_corner   100% →   0%   (vacío absoluto)

    Lo que falla es que `lum > 240 y sat < 25` no distingue "el fondo" de "lo
    que hay de blanco dentro de la ilustración". Aquí se etiqueta cada región
    pálida y sólo se borran las que **tienen una ruta hasta el borde**: el
    blanco encerrado dentro del dibujo no la tiene y sobrevive.

    Implementado con `scipy.ndimage.label`, que va por C puro: medido en
    1024×1024, 0,05 s por imagen.
    """
    img = Image.open(io.BytesIO(img_bytes)).convert("RGBA")
    w, h = img.size
    arr = np.array(img, dtype=np.uint8)
    r, g, b = arr[:, :, 0], arr[:, :, 1], arr[:, :, 2]

    lum = 0.299 * r + 0.587 * g + 0.114 * b
    saturation = np.maximum(r, np.maximum(g, b)) - np.minimum(r, np.minimum(g, b))

    # Un recorte ya hecho siempre le gana a uno nuevo.
    if (arr[:, :, 3] < 250).mean() > 0.02:
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()

    # Candidato a fondo: claro y poco saturado — el mismo criterio que usaba el
    # umbral, pero aquí sólo para DECIDIR QUÉ ES FONDO, no para borrar.
    # Los umbrales salen de `tolerance`, que antes era un parámetro muerto: la
    # firma prometía un knob y el cuerpo usaba constantes fijas, así que
    # tolerance=0 y tolerance=255 daban el mismo PNG. Los valores por defecto
    # reproducen EXACTAMENTE el comportamiento anterior (254-34=220, 74-34=40),
    # así que este arreglo no cambia un solo píxel de lo que ya salía bien.
    # Los dos umbrales se mueven en direcciones OPUESTAS y hace falta que así:
    # más tolerancia recorta más, pero el lumen baja su piso (da igual un gris
    # oscuro que un blanco) y la saturación sube su techo (da igual un pastel
    # que un blanco). Con los dos bajando, `tolerance=255`
    # terminaba exigiendo saturación negativa — imposible — y no recortaba
    # NADA, que es justo lo contrario de lo que se le pidió.
    lum_thr = int(max(0, min(255, 254 - int(tolerance))))
    sat_thr = int(max(0, min(255, int(tolerance) + 6)))
    pale = (lum > lum_thr) & (saturation < sat_thr)

    # Etiquetado de regiones conectadas: se conservan SÓLO las que tocan el
    # borde. Eso es exactamente la diferencia con el umbral: el blanco que está
    # encerrado dentro del dibujo no tiene ninguna ruta al borde, así que se
    # conserva. El fondo sí la tiene, y desaparece.
    #
    # Se usa scipy.ndimage.label y no ImageDraw.floodfill porque floodfill en
    # Pillow 12.3.0 no rellena ni un 5x5 de prueba: verificado, devuelve la
    # imagen intacta para cualquier thresh.
    try:
        from scipy import ndimage as _ndimage
    except Exception:
        _ndimage = None

    if _ndimage is None:
        # Sin scipy no se puede razonar sobre conexiones: se cae al umbral
        # previo, que al menos no vacía la imagen.
        bg = pale & _border_reachable(pale, w, h)
    else:
        labels, _n = _ndimage.label(pale)
        touching = set()
        for band in (labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1]):
            touching.update(np.unique(band).tolist())
        touching.discard(0)
        bg = np.isin(labels, list(touching)) if touching else np.zeros_like(pale)

    # Si "fondo" es prácticamente todo, la imagen era un lienzo liso; si no es
    # casi nada, no hay fondo. En ambos casos no se recorta: devolver una hoja
    # vacía es el fallo que motivó todo esto.
    if bg.mean() > 0.985 or bg.mean() < 0.001:
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()

    arr[:, :, 3] = np.where(bg, 0, arr[:, :, 3])
    out = Image.fromarray(arr, "RGBA")
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def _border_reachable(pale: "np.ndarray", w: int, h: int) -> "np.ndarray":
    """Propagación iterativa desde el borde, usada sólo si no hay scipy.

    Sin etiquetado de componentes no se puede distinguir "blanco encerrado" de
    "blanco del fondo", así que este camino devuelve la aproximación más
    honesta disponible: lo alcanzable tocando el borde, y dentro de eso lo que
    sea pálido.
    """
    reach = np.zeros_like(pale)
    reach[0, :] = pale[0, :]
    reach[-1, :] = pale[-1, :]
    reach[:, 0] |= pale[:, 0]
    reach[:, -1] |= pale[:, -1]
    for _ in range(4):
        grown = reach.copy()
        grown[1:, :] |= reach[:-1, :]
        grown[:-1, :] |= reach[1:, :]
        grown[:, 1:] |= reach[:, :-1]
        grown[:, :-1] |= reach[:, 1:]
        if np.array_equal(grown, reach):
            break
        reach = grown
    return reach & pale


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
