"""
Remoción de fondo — dos estrategias, cada una para su momento del pipeline:

  - remove_background_threshold(): rápida, por color (numpy), con anti-alias
    en el borde. Usada para previews/mockups en caliente — no necesita
    ningún modelo, corre en milisegundos.

  - remove_background_edge_fill(): flood-fill desde el borde, sólo para
    fondos CLAROS (lum alta, sat baja). No recorta un fondo oscuro.

  - remove_background_auto(): como el anterior, pero el color de fondo se
    estima del borde de la imagen, así que funciona también con fondos
    oscuros o de color. Es la estrategia detrás del botón "Quitar fondo"
    del Studio.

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


def _png_bytes(img: "Image.Image") -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _content_bbox(arr: "np.ndarray", margin: int = 8):
    """BBox del contenido opaco (alpha > 0), con margen. None si está vacío."""
    rows = np.any(arr[:, :, 3] > 0, axis=1)
    cols = np.any(arr[:, :, 3] > 0, axis=0)
    if not rows.any() or not cols.any():
        return None
    h, w = arr.shape[:2]
    y0, y1 = int(np.argmax(rows)), h - int(np.argmax(rows[::-1]))
    x0, x1 = int(np.argmax(cols)), w - int(np.argmax(cols[::-1]))
    return (max(0, x0 - margin), max(0, y0 - margin), min(w, x1 + margin), min(h, y1 + margin))


def remove_background_auto(img_bytes: bytes, tolerance: int = 40, crop: bool = True, margin: int = 8) -> bytes:
    """
    Remoción de fondo genérica: sirve para cualquier color de fondo (claro u
    oscuro), a diferencia de remove_background_threshold/edge_fill, que sólo
    entienden fondos claros y dejan intacto un fondo negro/gris.

    El color de fondo se estima como la mediana del borde de la imagen; se
    marcan los píxeles a distancia euclídea <= tolerance de ese color y se
    conservan únicamente las regiones marcadas que tocan el borde. Así un
    fondo negro, gris o de color cae igual que uno blanco, y el sujeto que
    comparte color con el fondo pero NO toca el borde sobrevive.

    Al final recorta al contenido (con `margin` px) para que el asset no salga
    con un marco enorme.

    Es el algoritmo detrás del botón "Quitar fondo" del Studio. Si la imagen ya
    trae transparencia se respeta y sólo se recorta el marco.
    """
    img = Image.open(io.BytesIO(img_bytes)).convert("RGBA")
    arr = np.array(img, dtype=np.uint8)

    if (arr[:, :, 3] < 250).mean() > 0.02:
        if crop:
            bbox = _content_bbox(arr, margin)
            if bbox:
                img = img.crop(bbox)
        return _png_bytes(img)

    border = np.concatenate([
        arr[:2, :, :3].reshape(-1, 3), arr[-2:, :, :3].reshape(-1, 3),
        arr[:, :2, :3].reshape(-1, 3), arr[:, -2:, :3].reshape(-1, 3),
    ], axis=0)
    bg_color = np.median(border, axis=0)
    dist = np.sqrt(((arr[:, :, :3].astype(np.int32) - bg_color.astype(np.int32)) ** 2).sum(axis=2))
    close = dist <= int(tolerance)

    w, h = img.size
    try:
        from scipy import ndimage as _ndimage
    except Exception:
        _ndimage = None

    if _ndimage is None:
        bg = close & _border_reachable(close, w, h)
    else:
        labels, _n = _ndimage.label(close)
        touching = set()
        for band in (labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1]):
            touching.update(np.unique(band).tolist())
        touching.discard(0)
        bg = np.isin(labels, list(touching)) if touching else np.zeros_like(close)

    # Fondo ~completo (lienzo liso) o ~inexistente: no hay recorte razonable,
    # devolver la imagen vacía es justo el fallo que hay que evitar.
    if bg.mean() > 0.985 or bg.mean() < 0.001:
        return _png_bytes(img)

    arr[:, :, 3] = np.where(bg, 0, arr[:, :, 3])
    out = Image.fromarray(arr, "RGBA")
    if crop:
        bbox = _content_bbox(arr, margin)
        if bbox:
            out = out.crop(bbox)
    return _png_bytes(out)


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
    # Propagación hasta convergencia, restringida al candidato: sin esto el
    # relleno avanzaba por píxeles no-fondo y luego, al intersecar, marcaba
    # como fondo regiones interiores inalcanzables. Itera como máximo el ancho
    # de la imagen, que es lo que tarda una onda 4-conectada en cruzarla.
    for _ in range(max(w, h) + 2):
        grown = reach.copy()
        grown[1:, :] |= reach[:-1, :]
        grown[:-1, :] |= reach[1:, :]
        grown[:, 1:] |= reach[:, :-1]
        grown[:, :-1] |= reach[:, 1:]
        grown &= pale
        if np.array_equal(grown, reach):
            break
        reach = grown
    return reach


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
