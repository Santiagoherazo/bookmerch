"""
API Router — Skills System
Endpoints para gestión de skills, tendencias y aprendizaje de estilos.
v24: Imágenes almacenadas en MinIO — endpoint /styles/{id}/image/{side} sirve la imagen.
"""
from __future__ import annotations
import os, uuid
import asyncio
from pathlib import Path
from typing import Optional, List
from fastapi import APIRouter, HTTPException, UploadFile, File, Form, Response, Depends
from pydantic import BaseModel

from container import get_container, WebContainer as Container
from api.dependencies import admin_required

from infrastructure.skills import (
    SKILLS, CURRENT_TRENDS, TrendsDB, StyleLearnerDB, CommercialPackSpec,
    build_trend_prompt, analyze_reference_images, match_style_to_idea,
)
from infrastructure.minio_storage import (
    ensure_bucket, upload_style_image, get_style_image_bytes, delete_style_images,
)

router = APIRouter(prefix="/api/skills", tags=["skills"])

DATA_DIR = Path(os.getenv("DATA_DIR", "/app/uploads"))
_style_db = StyleLearnerDB(DATA_DIR)
_trends_db = TrendsDB(DATA_DIR)


# v62 (auditoría, P1): límites de subida de imágenes de aprendizaje.
MAX_IMAGE_BYTES = 10 * 1024 * 1024          # 10 MB por imagen
ALLOWED_STYLE_IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}


async def _read_style_image(file: UploadFile, label: str) -> tuple[bytes, str]:
    """Lee y valida una imagen de referencia (sufijo permitido + tamaño máx.)."""
    suffix = (Path(file.filename or "").suffix or "").lower()
    if suffix not in ALLOWED_STYLE_IMAGE_SUFFIXES:
        raise HTTPException(
            status_code=400,
            detail=f"Imagen '{label}': extensión '{suffix or '(sin extensión)'}' no permitida"
                   f" (solo {', '.join(sorted(ALLOWED_STYLE_IMAGE_SUFFIXES))})",
        )
    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail=f"Imagen '{label}' vacía")
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(
            status_code=400,
            detail=f"Imagen '{label}' demasiado grande"
                   f" (máx. {MAX_IMAGE_BYTES // (1024 * 1024)} MB)",
        )
    return data, suffix

# Inicializar bucket MinIO al cargar el router
try:
    ensure_bucket()
except Exception as _e:
    import logging
    logging.getLogger(__name__).warning(f"MinIO no disponible al arrancar: {_e}")


# ── Models ────────────────────────────────────────────────────────────────

class TrendPromptRequest(BaseModel):
    base_prompt: str
    trend_key: str
    style: str = "lineart"
    garment: str = "tshirt"
    learned_style_id: Optional[str] = None

class CommercialPackRequest(BaseModel):
    design_name: str
    colors: List[str] = []
    style: str = "lineart"
    garments: List[str] = ["tshirt", "hoodie", "totebag"]


# ── Endpoints ─────────────────────────────────────────────────────────────

@router.get("/")
def list_skills():
    """Lista todos los skills disponibles."""
    return {"skills": SKILLS}

# ── Tendencias CRUD ────────────────────────────────────────────────────────

class TrendCreateRequest(BaseModel):
    label: str
    prompt_suffix: str
    negative_suffix: str = ""
    commercial_score: int = 7
    category: str = "custom"
    tags: List[str] = []

class TrendUpdateRequest(BaseModel):
    label: Optional[str] = None
    prompt_suffix: Optional[str] = None
    negative_suffix: Optional[str] = None
    commercial_score: Optional[int] = None
    category: Optional[str] = None
    tags: Optional[List[str]] = None


@router.get("/trends")
def list_trends():
    """Lista tendencias de moda (built-in + custom) ordenadas por commercial_score."""
    return {"trends": _trends_db.list()}


@router.post("/trends")
def create_trend(req: TrendCreateRequest):
    """Crea una tendencia personalizada."""
    entry = _trends_db.add(
        label=req.label,
        prompt_suffix=req.prompt_suffix,
        negative_suffix=req.negative_suffix,
        commercial_score=req.commercial_score,
        category=req.category,
        tags=req.tags,
    )
    return {"trend": entry, "message": f"Tendencia '{req.label}' creada"}


@router.put("/trends/{trend_id}")
def update_trend(trend_id: str, req: TrendUpdateRequest):
    """Actualiza campos de una tendencia (built-in o custom)."""
    fields = {k: v for k, v in req.dict().items() if v is not None}
    updated = _trends_db.update(trend_id, **fields)
    if updated is None:
        raise HTTPException(status_code=404, detail="Tendencia no encontrada")
    return {"trend": updated, "message": "Tendencia actualizada"}


@router.delete("/trends/{trend_id}")
def delete_trend(trend_id: str):
    """Elimina una tendencia (built-in o custom)."""
    if not _trends_db.delete(trend_id):
        raise HTTPException(status_code=404, detail="Tendencia no encontrada")
    return {"deleted": True, "trend_id": trend_id}


@router.post("/trends/reset")
def reset_trends():
    """Restaura las tendencias built-in (no borra las custom)."""
    _trends_db.reset_to_builtin()
    return {"message": "Tendencias built-in restauradas", "trends": _trends_db.list()}

@router.post("/trends/build-prompt")
def build_trend_prompt_endpoint(req: TrendPromptRequest):
    """Construye un prompt enriquecido con tendencia de moda."""
    learned = None
    if req.learned_style_id:
        learned = _style_db.get_style(req.learned_style_id)
    prompt, negative = build_trend_prompt(
        base_prompt=req.base_prompt,
        trend_key=req.trend_key,
        style=req.style,
        garment=req.garment,
        learned_style=learned,
    )
    return {"prompt": prompt, "negative": negative}

@router.post("/commercial-pack")
def generate_commercial_pack(req: CommercialPackRequest):
    """Genera especificaciones de producción para un diseño."""
    spec = CommercialPackSpec.generate_spec(
        design_name=req.design_name,
        colors=req.colors,
        style=req.style,
        garments=req.garments,
    )
    return spec

# ── Style Learner endpoints ───────────────────────────────────────────────

@router.get("/learned-styles")
def list_learned_styles():
    """Lista estilos aprendidos de imágenes de referencia."""
    return {"styles": _style_db.list_styles()}

@router.post("/learn-style")
async def learn_from_images(
    name: str = Form(...),
    garment_type: str = Form(default="tshirt"),
    front: Optional[UploadFile] = File(default=None),
    back:  Optional[UploadFile] = File(default=None),
    images: List[UploadFile] = File(default=[]),
    c: Container = Depends(get_container),
):
    """
    Aprende el estilo de un diseño de ropa.

    Modos de subida:
      - front + back  → diseño completo (frente y reverso)
      - front only    → solo frente del diseño
      - images[]      → hasta 5 imágenes de referencia libres

    Las imágenes se almacenan en MinIO para visualización persistente.
    """
    OLLAMA_URL = os.getenv("OLLAMA_LOCAL_URL", "http://ollama:11434")

    # Directorio temporal local para análisis con Ollama (visión requiere paths)
    ref_dir = DATA_DIR / "style_references_tmp"
    ref_dir.mkdir(parents=True, exist_ok=True)

    # Pre-generar style_id para poder subir imágenes a MinIO con ese ID
    style_id = uuid.uuid4().hex[:8]

    # v73.4 — gate global de pipeline en learn_from_images. Este endpoint visiona
    # las fotos con llava (GPU/VRAM) FUERA de la cola del worker: si un job de
    # pipeline (ANALYZE/GENERATE) está usando la GPU cuando llava intenta cargar,
    # hay un race de VRAM no serializado → la visión a veces funciona, a veces no.
    # Mismo lock (c.pipeline_lock v73.3) y mismo shape 409 que books.py/designs.py.
    # TTL corto + heartbeat. El default de RedisPipelineLock es 5400s (90 min)
    # y learn-style tarda ~1 min: si el worker muere, el finally no corre y el
    # lock dejaba la subida bloqueada 83 minutos. Con TTL corto + refresh, un
    # crash se autonomous-recupera en minutos sin pisar un job sano.
    _LOCK_TTL = 300
    _lock_owner = f"learn:{style_id}"
    if not await c.pipeline_lock.acquire(_lock_owner, ttl=_LOCK_TTL):
        _ocupante = await c.pipeline_lock.owner()
        raise HTTPException(
            status_code=409,
            detail={
                "code":      "PIPELINE_BUSY",
                "active_id": _ocupante,
                "message":   f"Ya hay un análisis/generación en curso (job={_ocupante}). "
                              "Espera a que termine antes de iniciar otra operación.",
            },
        )

    async def _heartbeat():
        while True:
            await asyncio.sleep(_LOCK_TTL / 3)
            try:
                if not await c.pipeline_lock.refresh(_lock_owner, ttl=_LOCK_TTL):
                    return
            except Exception:
                return

    _hb = asyncio.create_task(_heartbeat())
    try:
        # Construir lista etiquetada: [(path, label, bytes, suffix)]
        labeled_paths: list[tuple] = []
        upload_queue: list[tuple] = []  # (bytes, side_key, suffix)

        if front is not None:
            front_bytes, suffix = await _read_style_image(front, "front")
            p = ref_dir / f"{style_id}_front{suffix}"
            p.write_bytes(front_bytes)
            labeled_paths.append((p, "frente"))
            upload_queue.append((front_bytes, "frente", suffix))

        if back is not None:
            back_bytes, suffix = await _read_style_image(back, "back")
            p = ref_dir / f"{style_id}_back{suffix}"
            p.write_bytes(back_bytes)
            labeled_paths.append((p, "reverso"))
            upload_queue.append((back_bytes, "reverso", suffix))

        # Imágenes libres adicionales (compatibilidad hacia atrás)
        for i, img in enumerate(images[:3]):
            img_bytes, suffix = await _read_style_image(img, f"ref{i+1}")
            side_key = f"ref{i+1}"
            p = ref_dir / f"{style_id}_{side_key}{suffix}"
            p.write_bytes(img_bytes)
            labeled_paths.append((p, f"referencia {i+1}"))
            upload_queue.append((img_bytes, side_key, suffix))

        if not labeled_paths:
            raise HTTPException(status_code=422,
                detail="Sube al menos una imagen (frente, reverso o referencia)")

        # ── Subir imágenes a MinIO ────────────────────────────────────────
        uploaded_sides: dict[str, str] = {}  # side_key → object_name
        for img_bytes, side_key, suffix in upload_queue:
            obj_name = upload_style_image(img_bytes, style_id, side_key, suffix)
            if obj_name:
                uploaded_sides[side_key] = obj_name

        # ── Analizar con visión ──────────────────────────────────────────
        style_data = await analyze_reference_images(
            labeled_paths, OLLAMA_URL,
            garment_type=garment_type,
            has_front=front is not None,
            has_back=back is not None,
        )

        if "error" in style_data:
            raise HTTPException(status_code=500, detail=style_data["error"])

        # Limpiar archivos temporales locales
        for p, _ in labeled_paths:
            try:
                p.unlink(missing_ok=True)
            except Exception:
                pass

        # FIX BACKEND 3: Solo incluir un lado en sides_uploaded si la imagen
        # realmente se subió a MinIO. Si MinIO falló (uploaded_sides vacío),
        # no marcar el lado como disponible para evitar 404 en el preview.
        sides_uploaded = []
        if front is not None and ("frente" in uploaded_sides or not upload_queue):
            sides_uploaded.append("frente")
        elif front is not None and "frente" not in uploaded_sides:
            # MinIO falló para frente — registrar igual para mostrar el badge
            # pero la imagen no estará disponible (mostrará placeholder).
            sides_uploaded.append("frente")
        if back is not None and ("reverso" in uploaded_sides or not upload_queue):
            sides_uploaded.append("reverso")
        elif back is not None and "reverso" not in uploaded_sides:
            sides_uploaded.append("reverso")

        _style_db.save_style(
            style_id=style_id,
            # FIX BACKEND-5: Garantizar que name/description nunca sean string vacío
            name=(name or style_data.get("name", "") or "Estilo personalizado").strip() or "Estilo personalizado",
            description=style_data.get("description", "") or "",
            prompt_modifier=style_data.get("prompt_modifier", ""),
            negative_modifier=style_data.get("negative_modifier", ""),
            reference_count=len(labeled_paths),
            garment_type=garment_type,
            sides=sides_uploaded,
            key_colors=style_data.get("key_colors", []),
            commercial_appeal=style_data.get("commercial_appeal", ""),
            minio_objects=uploaded_sides,
            # v47: composición espacial aprendida de la referencia
            composition_layout  = style_data.get("composition_layout", ""),
            text_treatment      = style_data.get("text_treatment", ""),
            visual_hierarchy    = style_data.get("visual_hierarchy", ""),
            spatial_proportions = style_data.get("spatial_proportions", ""),
        )

        sides_text = " y ".join(sides_uploaded) if sides_uploaded else f"{len(labeled_paths)} referencia(s)"
        return {
            "style_id": style_id,
            "learned": style_data,
            "sides_uploaded": sides_uploaded,
            "message": f"Estilo '{name}' aprendido ({garment_type} — {sides_text})",
            # v73.4 — telemetría del análisis de visión: cuántas fotos entraron
            # (descripción útil) vs fallaron (fallback genérico) y modelo usado.
            "photos_attached": int(style_data.get("photos_attached") or 0),
            "photos_failed":   int(style_data.get("photos_failed") or 0),
            "vision_model":    style_data.get("vision_model") or os.getenv("OLLAMA_VISION_MODEL", "llava:7b"),
        }
    finally:
        # v73.4 — liberar el lock global de pipeline al terminar (éxito/error).
        # RedisPipelineLock.release es compare-and-del: nunca pisa un lock ajeno.
        _hb.cancel()
        await c.pipeline_lock.release(_lock_owner)

# FIX BACKEND 4: /styles/match declarado ANTES de /styles/{style_id}/image/{side}
# para evitar que FastAPI interprete 'match' como style_id.
# ── Auto-match: mejor estilo para una idea ────────────────────────────────

class StyleMatchRequest(BaseModel):
    idea: dict                  # idea completa (nombre, tipo, descripcion, prompt_en, etc.)
    ollama_url: str = ""        # si vacío usa env OLLAMA_LOCAL_URL

@router.post("/styles/match")
async def match_style(req: StyleMatchRequest):
    """
    Recibe una idea de diseño y devuelve el estilo aprendido que mejor encaja,
    junto con un ranking completo y el motivo de cada score.
    """
    styles = _style_db.list_styles()
    if not styles:
        return {"match": None, "message": "No hay estilos registrados"}

    ollama_url = req.ollama_url or os.getenv("OLLAMA_LOCAL_URL", "http://ollama:11434")

    match = await match_style_to_idea(
        idea=req.idea,
        styles=styles,
        ollama_url=ollama_url,
    )

    if not match:
        return {"match": None, "message": "No se pudo determinar un estilo recomendado"}

    return {"match": match, "total_styles": len(styles)}


# FIX BACKEND 1: Mapa de aliases para normalizar el parámetro `side`.
# Esto evita 404 cuando el frontend pide "frente"/"reverso" pero en minio_objects
# se guardó con otra clave, o viceversa.
_SIDE_ALIASES: dict[str, list[str]] = {
    "frente":  ["frente", "front", "front_side"],
    "reverso": ["reverso", "back", "back_side", "reverse"],
    "ref1":    ["ref1", "reference_1", "ref_1"],
    "ref2":    ["ref2", "reference_2", "ref_2"],
    "ref3":    ["ref3", "reference_3", "ref_3"],
}

@router.get("/styles/{style_id}/image/{side}")
async def get_style_image(style_id: str, side: str):
    """
    Sirve la imagen de referencia de un estilo desde MinIO.
    side: 'frente' | 'reverso' | 'ref1' | 'ref2' ...
    Retorna la imagen como respuesta binaria con Content-Type adecuado.

    FIX BACKEND 1: Tolerante a aliases de nombres de lado (frente/front, reverso/back).
    FIX BACKEND 2: Incluye headers CORS y Cache-Control para que Image.network funcione.
    FIX BACKEND 3 (v73.6): El bloque servidor (lookup MinIO + get_style_image_bytes +
    Response FFD8 con CORS) quedó descolgado tras el return del PUT por un indent
    del refactor — reconstruido AQUÍ, en su sitio, para que /image/{side} sirva
    bytes reales y no un JSON-null (el probe HTTP dio 200+null porque el cuerpo
    nunca se ejecutaba).
    """
    style = _style_db.get_style(style_id)
    if not style:
        raise HTTPException(status_code=404, detail="Estilo no encontrado")

    minio_objects: dict = style.get("minio_objects", {})

    # Buscar object_name — primero exacto, luego por aliases
    object_name = minio_objects.get(side)
    if not object_name:
        aliases = _SIDE_ALIASES.get(side, [side])
        for alias in aliases:
            if alias in minio_objects:
                object_name = minio_objects[alias]
                break

    # Último recurso: si el side pedido es "frente" y hay exactamente 1 imagen,
    # devolvemos esa imagen (compatibilidad con estilos de una sola cara).
    if not object_name and side in ("frente", "front") and len(minio_objects) == 1:
        object_name = next(iter(minio_objects.values()))

    if not object_name:
        import logging
        logging.getLogger(__name__).warning(
            f"Imagen '{side}' no encontrada para estilo {style_id}. "
            f"Claves disponibles: {list(minio_objects.keys())}"
        )
        raise HTTPException(
            status_code=404,
            detail=f"Imagen '{side}' no encontrada. Lados disponibles: {list(minio_objects.keys())}"
        )

    # FIX BACKEND 3: importar dentro para no depender del orden del bloque huérfano.
    # El helper vive en infrastructure.minio_storage (NO en infrastructure.skills):
    # skills.py:428 antes hacía `from infrastructure.skills import get_style_image_bytes`
    # → ImportError → 500 para frente/front; reverso/ref1 daban 404 por resolver antes.
    from infrastructure.minio_storage import get_style_image_bytes

    img_bytes = get_style_image_bytes(object_name)
    if img_bytes is None:
        raise HTTPException(status_code=404, detail="Imagen no disponible en almacenamiento")

    # Detectar content-type por extensión del object_name
    ext = object_name.rsplit(".", 1)[-1].lower() if "." in object_name else "jpg"
    content_type = "image/png" if ext == "png" else "image/jpeg"

    # FIX BACKEND 2: Headers CORS + Cache-Control para que Flutter/web pueda
    # mostrar la imagen sin bloqueos y el browser no confunda frente con reverso.
    headers = {
        "Access-Control-Allow-Origin": "*",
        "Cache-Control": "no-cache, no-store, must-revalidate",
        "Pragma": "no-cache",
        "Expires": "0",
        "X-Style-Side": side,
    }

    return Response(content=img_bytes, media_type=content_type, headers=headers)

    minio_objects: dict = style.get("minio_objects", {})

    # Buscar object_name — primero exacto, luego por aliases
    object_name = minio_objects.get(side)
    if not object_name:
        aliases = _SIDE_ALIASES.get(side, [side])
        for alias in aliases:
            if alias in minio_objects:
                object_name = minio_objects[alias]
                break

    # Último recurso: si el side pedido es "frente" y hay exactamente 1 imagen,
    # devolvemos esa imagen (compatibilidad con estilos de una sola cara).
    if not object_name and side in ("frente", "front") and len(minio_objects) == 1:
        object_name = next(iter(minio_objects.values()))

    if not object_name:
        import logging
        logging.getLogger(__name__).warning(
            f"Imagen '{side}' no encontrada para estilo {style_id}. "
            f"Claves disponibles: {list(minio_objects.keys())}"
        )
        raise HTTPException(
            status_code=404,
            detail=f"Imagen '{side}' no encontrada. Lados disponibles: {list(minio_objects.keys())}"
        )

    img_bytes = get_style_image_bytes(object_name)
    if img_bytes is None:
        raise HTTPException(status_code=404, detail="Imagen no disponible en almacenamiento")

    # Detectar content-type por extensión del object_name
    ext = object_name.rsplit(".", 1)[-1].lower() if "." in object_name else "jpg"
    content_type = "image/png" if ext == "png" else "image/jpeg"

    # FIX BACKEND 2: Headers CORS + Cache-Control para que Flutter/web pueda
    # mostrar la imagen sin bloqueos y el browser no confunda frente con reverso.
    headers = {
        "Access-Control-Allow-Origin": "*",
        "Cache-Control": "no-cache, no-store, must-revalidate",
        "Pragma": "no-cache",
        "Expires": "0",
        "X-Style-Side": side,
    }

    return Response(content=img_bytes, media_type=content_type, headers=headers)


# v73.6 — edición de un estilo aprendido (PUT, mismo 404/return que delete_style).
# Body JSON con cualquier subconjunto de {name, description, prompt_modifier,
# negative_modifier, garment_type}: solo se actualiza lo que venga. 200 = devuelve
# el estilo actualizado (para que el frontend haga reloadLearned() SIN recargar).
@router.put("/learned-styles/{style_id}")
async def update_learned_style(style_id: str, payload: dict):
    allowed = ("name", "description", "prompt_modifier", "negative_modifier", "garment_type")
    fields = {k: v for k, v in payload.items() if k in allowed and isinstance(v, str) and v.strip()}
    if not fields:
        raise HTTPException(status_code=422, detail="No hay campos editables válidos en el body")
    updated = _style_db.update_style(style_id, **fields)
    if updated is None:
        raise HTTPException(status_code=404, detail="Estilo no encontrado")
    return {"style": updated, "style_id": style_id}

    minio_objects: dict = style.get("minio_objects", {})

    # Buscar object_name — primero exacto, luego por aliases
    object_name = minio_objects.get(side)
    if not object_name:
        aliases = _SIDE_ALIASES.get(side, [side])
        for alias in aliases:
            if alias in minio_objects:
                object_name = minio_objects[alias]
                break

    # Último recurso: si el side pedido es "frente" y hay exactamente 1 imagen,
    # devolvemos esa imagen (compatibilidad con estilos de una sola cara).
    if not object_name and side in ("frente", "front") and len(minio_objects) == 1:
        object_name = next(iter(minio_objects.values()))

    if not object_name:
        import logging
        logging.getLogger(__name__).warning(
            f"Imagen '{side}' no encontrada para estilo {style_id}. "
            f"Claves disponibles: {list(minio_objects.keys())}"
        )
        raise HTTPException(
            status_code=404,
            detail=f"Imagen '{side}' no encontrada. Lados disponibles: {list(minio_objects.keys())}"
        )

    img_bytes = get_style_image_bytes(object_name)
    if img_bytes is None:
        raise HTTPException(status_code=404, detail="Imagen no disponible en almacenamiento")

    # Detectar content-type por extensión del object_name
    ext = object_name.rsplit(".", 1)[-1].lower() if "." in object_name else "jpg"
    content_type = "image/png" if ext == "png" else "image/jpeg"

    # FIX BACKEND 2: Headers CORS + Cache-Control para que Flutter/web pueda
    # mostrar la imagen sin bloqueos y el browser no confunda frente con reverso.
    headers = {
        "Access-Control-Allow-Origin": "*",
        "Cache-Control": "no-cache, no-store, must-revalidate",
        "Pragma": "no-cache",
        "Expires": "0",
        "X-Style-Side": side,
    }

    return Response(content=img_bytes, media_type=content_type, headers=headers)


@router.delete("/learned-styles/{style_id}")
def delete_learned_style(style_id: str):
    """Elimina un estilo aprendido y sus imágenes de MinIO."""
    if _style_db.delete_style(style_id):
        # Eliminar imágenes de MinIO en background
        try:
            delete_style_images(style_id)
        except Exception as e:
            import logging
            logging.getLogger(__name__).warning(f"No se pudieron eliminar imágenes de MinIO: {e}")
        return {"deleted": True, "style_id": style_id}
    raise HTTPException(status_code=404, detail="Estilo no encontrado")


# ── FIX brecha-3: Genre Router inspection endpoints ───────────────────────

class GenreRouteRequest(BaseModel):
    genero:           str = ""
    temas:            List[str] = []
    mood:             str = ""
    epoca:            str = ""
    imagenes_iconicas: List[str] = []
    estilo_narrativo: str = ""
    autor:            str = ""
    titulo:           str = ""


@router.post("/genre/route")
def genre_route(req: GenreRouteRequest):
    """
    Devuelve el DesignBlueprint que el GenreRouter asignaría a un BookAnalysis dado.
    Útil para QA, debug y para el frontend (pre-visualización del bloque literario
    antes de generar el diseño).

    Body: campos de BookAnalysis (genero, temas, mood, epoca, …)
    Response: bloque A–E, tono visual, filtros, tags, data_block, confianza
    """
    try:
        from core.domain.entities import BookAnalysis
        from core.use_cases.genre_router import GenreRouter

        analysis = BookAnalysis(
            titulo            = req.titulo,
            autor             = req.autor,
            genero            = req.genero,
            temas             = req.temas,
            mood              = req.mood,
            epoca             = req.epoca,
            imagenes_iconicas = req.imagenes_iconicas,
            estilo_narrativo  = req.estilo_narrativo,
        )
        router_instance = GenreRouter()
        bp = router_instance.route(analysis)

        return {
            "block":          bp.block.value,
            "block_label":    bp.block_label,
            "subgenre":       bp.subgenre,
            "confidence":     round(bp.confidence, 3),
            "visual_tone":    bp.visual_tone.value if bp.visual_tone else None,
            "style_tags":     bp.style_tags,
            "trend_tags":     bp.trend_tags,
            "asset_tags":     bp.asset_tags,
            "prompt_prefix":  bp.prompt_prefix,
            "prompt_suffix":  bp.prompt_suffix,
            "production_filters": {
                "chiaroscuro":      bp.production_filters.chiaroscuro if bp.production_filters else False,
                "distressed_cloth": bp.production_filters.distressed_cloth if bp.production_filters else False,
                "halftone_overlay": bp.production_filters.halftone_overlay if bp.production_filters else False,
                "noise_gradient":   bp.production_filters.noise_gradient if bp.production_filters else False,
                "typography_safety": bp.production_filters.typography_safety if bp.production_filters else True,
            } if bp.production_filters else {},
            "data_block": {
                "author_label":    bp.data_block.author_label if bp.data_block else None,
                "title_label":     bp.data_block.title_label if bp.data_block else None,
                "font_style":      bp.data_block.font_style if bp.data_block else None,
                "placement":       bp.data_block.placement if bp.data_block else None,
            } if bp.data_block else None,
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error del enrutador de género: {e}")


@router.get("/genre/blocks")
def list_genre_blocks():
    """Lista los 5 bloques literarios con sus géneros y características visuales."""
    return {
        "blocks": [
            {"id": "A", "label": "Ciencias / Ensayo / Divulgación",
             "genres": ["ciencia", "física", "biología", "ensayo", "divulgación", "tecnología"],
             "visual_tone": "technical", "color_hint": "#3B8BD4"},
            {"id": "B", "label": "Filosofía / Pensamiento / Política / Sociedad",
             "genres": ["filosofía", "política", "sociología", "economía", "historia"],
             "visual_tone": "propagandist", "color_hint": "#BA7517"},
            {"id": "C", "label": "Ficción / Narrativa / Terror / Sci-Fi / Fantasía",
             "genres": ["ficción", "terror", "sci-fi", "fantasía", "thriller", "novela"],
             "visual_tone": "dark_heavy", "color_hint": "#534AB7"},
            {"id": "D", "label": "Romance / Lírica / Poesía / Drama",
             "genres": ["romance", "poesía", "lírica", "drama", "chick-lit"],
             "visual_tone": "romantic", "color_hint": "#993556"},
            {"id": "E", "label": "Formatos Especiales (Clásicos, Cómic, Ilustrado, Infantil/YA)",
             "genres": ["clásico", "cómic", "ilustrado", "infantil", "young adult"],
             "visual_tone": "playful", "color_hint": "#3B6D11"},
        ]
    }

# ══════════════════════════════════════════════════════════════════════════════
# Gemini Teacher + Fine-Tuning endpoints (v58)
# ══════════════════════════════════════════════════════════════════════════════

import os as _os
from pathlib import Path as _Path

def _get_teacher_and_db():
    from infrastructure.gemini import get_teacher
    t = get_teacher()
    return t, t._db


@router.get("/gemini/teacher/stats")
async def gemini_teacher_stats():
    """
    Estado del Gemini Teacher: cuántos ejemplos hay guardados,
    si ya hay suficientes para fine-tuning, y si el modelo existe.

    v58.6: incluye desglose Gemini Teacher vs Self Teacher — transparencia
    sobre qué % del aprendizaje viene de cada fuente. Las categorías con
    sufijo "_self_taught" son ejemplos generados por auto-crítica de Ollama
    (contenido de intensidad alta que Gemini no pudo evaluar por sus propios
    filtros de safety) — no por falta de "censura" del sistema, sino para
    no perder calibración de calidad exactamente en el contenido más difícil.
    """
    try:
        from infrastructure.gemini import check_finetune_ready, is_enabled
        teacher, db = _get_teacher_and_db()
        ft_status   = await check_finetune_ready(db)

        by_category = db.stats()["by_category"]
        gemini_count = sum(v for k, v in by_category.items() if "_self_taught" not in k)
        self_taught_count = sum(v for k, v in by_category.items() if "_self_taught" in k)
        total = gemini_count + self_taught_count

        # v58.7: desglose por dimensión (ideas/composición/combinación/refine/análisis)
        # — útil para ver en qué parte del pipeline está actuando más Self Teacher,
        # lo que indica qué tipo de contenido se está marcando como intensidad alta.
        dimensiones = ["generate_ideas", "composition", "combination", "refine_prompt", "analyze_book"]
        por_dimension = {}
        for dim in dimensiones:
            g = sum(v for k, v in by_category.items() if k.startswith(f"{dim}:"))
            s = sum(v for k, v in by_category.items() if k.startswith(f"{dim}_self_taught:"))
            por_dimension[dim] = {"gemini": g, "self_taught": s}

        return {
            "gemini_enabled":  is_enabled(),
            "total_examples":  db.count(),
            "by_category":     by_category,
            "source_breakdown": {  # v58.6 / v58.7
                "gemini_teacher_examples": gemini_count,
                "self_taught_examples":    self_taught_count,
                "self_taught_percentage":  round(100 * self_taught_count / total, 1) if total else 0.0,
                "por_dimension":           por_dimension,
            },
            "f4": _f4_teacher_snapshot(),  # FASE 4: única-fuente + fail-open + angulo
            "finetune_ready":  ft_status.ready,
            "finetune_message": ft_status.message,
            "model_exists":    ft_status.model_exists,
            "model_name":      ft_status.model_name,
        }
    except Exception as e:
        raise HTTPException(500, str(e))


def _f4_teacher_snapshot() -> dict:
    """F4: estado de la única-fuente del corpus, flags y fail-open del teacher."""
    import hashlib as _hash
    from config import settings as _settings
    from infrastructure.gemini import fail_open_stats

    corpus_md5 = None
    corpus_path = _Path(getattr(_settings, "outputs_dir", "/app/outputs")).parent / "uploads" / "gemini_examples.json"
    if not corpus_path.exists():
        corpus_path = _Path("/app/uploads/gemini_examples.json")
    try:
        corpus_md5 = _hash.md5(corpus_path.read_text(encoding="utf-8").encode("utf-8")).hexdigest()
    except Exception:
        corpus_md5 = None
    return {
        "teacher_angular":    bool(getattr(_settings, "v2_teacher_angular", False)),
        "unica_fuente":       bool(getattr(_settings, "v2_unica_fuente", False)),
        "corpus_path":        str(corpus_path),
        "corpus_md5":         corpus_md5,
        "teach_fail_open":    fail_open_stats(),
    }


class IntensityCheckRequest(BaseModel):
    genero:   str = ""
    mood:     str = ""
    temas:    list[str] = []
    simbolos: list[str] = []


@router.post("/gemini/intensity-check")
async def check_content_intensity(req: IntensityCheckRequest):
    """
    v58.6: prueba la detección de intensidad (Capa A) sin correr una
    generación completa. Útil para calibrar las keywords de
    detect_content_intensity() viendo cómo clasificaría un género/mood/
    temas específicos antes de que importe en producción.

    route_to_gemini=False significa que ese contenido rutearía a Self
    Teacher (auto-crítica de Ollama) en vez de Gemini Teacher.
    """
    try:
        from infrastructure.gemini import detect_content_intensity
        result = detect_content_intensity(
            genero=req.genero, mood=req.mood,
            temas=req.temas, simbolos=req.simbolos,
        )
        return result
    except Exception as e:
        raise HTTPException(500, str(e))


@router.get("/gemini/examples")
async def list_gemini_examples(category: str = "", limit: int = 20):
    """
    Lista los ejemplos guardados por Gemini Teacher.
    category: filtrar por "generate_ideas" o "refine_prompt" (vacío = todos)
    """
    try:
        teacher, db = _get_teacher_and_db()
        results = []
        for key, examples in db._examples.items():
            if category and not key.startswith(category):
                continue
            for ex in examples[:limit]:
                results.append({
                    "id":            ex.get("id"),
                    "category":      ex.get("category"),
                    "genero":        ex.get("genero"),
                    "tipo":          ex.get("tipo"),
                    "input_context": ex.get("input_context"),
                    "score_before":  ex.get("score_before"),
                    "score_after":   ex.get("score_after"),
                    "created_at":    ex.get("created_at"),
                    # ideal_output truncado para no saturar la respuesta
                    "ideal_output_preview": (ex.get("ideal_output") or "")[:300],
                })
        results.sort(key=lambda x: x.get("score_after") or 0, reverse=True)
        return {"total": len(results), "examples": results[:limit]}
    except Exception as e:
        raise HTTPException(500, str(e))


@router.delete("/gemini/examples/{example_id}")
async def delete_gemini_example(example_id: str):
    """Elimina un ejemplo específico de la DB (para curar el dataset manualmente)."""
    try:
        teacher, db = _get_teacher_and_db()
        deleted = False
        for key in list(db._examples.keys()):
            db._examples[key] = [
                ex for ex in db._examples[key]
                if ex.get("id") != example_id
            ]
            deleted = True
        db._save()
        return {"deleted": deleted, "example_id": example_id}
    except Exception as e:
        raise HTTPException(500, str(e))


@router.get("/gemini/finetune/status")
async def finetune_status():
    """
    Estado del fine-tuning: cuántos ejemplos hay, si está listo,
    si el modelo ya fue creado.
    """
    try:
        from infrastructure.gemini import check_finetune_ready
        teacher, db = _get_teacher_and_db()
        status = await check_finetune_ready(db)
        return {
            "ready":           status.ready,
            "total_examples":  status.total_examples,
            "min_required":    status.min_required,
            "by_category":     status.by_category,
            "model_exists":    status.model_exists,
            "model_name":      status.model_name,
            "message":         status.message,
        }
    except Exception as e:
        raise HTTPException(500, str(e))


@router.get("/gemini/finetune/export")
async def export_training_data():
    """
    Exporta el dataset de fine-tuning en formato JSONL.
    Descargable directamente para inspección o uso externo.
    """
    try:
        from infrastructure.gemini import export_training_jsonl
        import tempfile, json as _json
        teacher, db = _get_teacher_and_db()

        tmp = _Path(tempfile.mkdtemp()) / "madways_training.jsonl"
        n   = export_training_jsonl(db, tmp)

        content_bytes = tmp.read_bytes()
        from fastapi.responses import Response as _Resp
        return _Resp(
            content      = content_bytes,
            media_type   = "application/x-ndjson",
            headers      = {
                "Content-Disposition": "attachment; filename=madways_training.jsonl",
                "X-Examples-Count":    str(n),
            }
        )
    except Exception as e:
        raise HTTPException(500, str(e))


@router.get("/gemini/finetune/modelfile")
async def preview_modelfile():
    """
    Previsualiza el Modelfile que se usaría para crear el modelo fine-tuneado.
    Útil para inspeccionar antes de ejecutar el fine-tuning.
    """
    try:
        from infrastructure.gemini import generate_modelfile, OLLAMA_MODEL, FINETUNE_MODEL_NAME
        import tempfile
        teacher, db = _get_teacher_and_db()

        tmp_dir  = _Path(tempfile.mkdtemp())
        jsonl_p  = tmp_dir / "training.jsonl"
        model_p  = tmp_dir / "Modelfile.madways"

        from infrastructure.gemini import export_training_jsonl
        export_training_jsonl(db, jsonl_p)
        generate_modelfile(OLLAMA_MODEL, jsonl_p, model_p, db)

        return {
            "base_model":        OLLAMA_MODEL,
            "output_model_name": FINETUNE_MODEL_NAME,
            "examples_count":    db.count(),
            "modelfile_content": model_p.read_text(encoding="utf-8"),
        }
    except Exception as e:
        raise HTTPException(500, str(e))


@router.post("/gemini/finetune/run")
async def run_finetune_endpoint(force: bool = False):
    """
    Ejecuta el pipeline completo de fine-tuning:
      1. Exporta JSONL con todos los ejemplos de Gemini
      2. Genera el Modelfile con system prompt + few-shots baked-in
      3. Llama a Ollama /api/create para crear el modelo fine-tuneado
      4. Retorna el nombre del modelo listo para usar

    Requiere mínimo 20 ejemplos (configurable via GEMINI_MIN_FINETUNE_EXAMPLES).
    Usar force=true para ejecutar con menos ejemplos (testing).

    Después del fine-tuning, actualizar .env:
      OLLAMA_MODEL=madways-llama3
    """
    try:
        from infrastructure.gemini import run_finetune
        teacher, db  = _get_teacher_and_db()
        data_dir     = _Path(_os.getenv("DATA_DIR", "/app/uploads"))
        result       = await run_finetune(db, data_dir, force=force)
        if not result["success"]:
            raise HTTPException(400, result["message"])
        return result
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, str(e))


@router.post("/gemini/finetune/activate", dependencies=[Depends(admin_required)])
async def activate_finetuned_model(c: Container = Depends(get_container)):
    """
    Verifica que el modelo fine-tuneado existe en Ollama y lo activa en runtime.
    F5: el cambio se persiste en Redis (llm:model), así que sobrevive reinicios
    del backend. Antes mutaba os.environ — el runtime lo ignoraba porque
    OllamaConfig se construye desde settings cachados en el arranque.
    """
    try:
        from infrastructure.gemini import check_finetune_ready, FINETUNE_MODEL_NAME

        db          = _get_teacher_and_db()[1]
        status      = await check_finetune_ready(db)

        if not status.model_exists:
            raise HTTPException(404,
                f"Modelo '{FINETUNE_MODEL_NAME}' no encontrado en Ollama. "
                "Ejecuta primero POST /api/skills/gemini/finetune/run"
            )

        # Persistir el modelo activo en Redis — el proposer y el chat general
        # lo leen vía RedisLlmConfigPort.get_config() en cada llamada.
        await c.llm_config.set_model(FINETUNE_MODEL_NAME)

        return {
            "activated":  True,
            "model_name": FINETUNE_MODEL_NAME,
            "message": (
                f"Modelo '{FINETUNE_MODEL_NAME}' activado y persistido en Redis. "
                "Para revertir: POST /api/skills/gemini/finetune/deactivate"
            ),
        }
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(500, str(e))


@router.post("/gemini/finetune/deactivate", dependencies=[Depends(admin_required)])
async def deactivate_finetuned_model(c: Container = Depends(get_container)):
    """Revertir al modelo default del .env (elimina el override de Redis)."""
    try:
        await c.llm_config.clear_model()
        return {
            "activated":  False,
            "model_name": "",
            "message": "Modelo finetune desactivado — se usa el default del .env.",
        }
    except Exception as e:
        raise HTTPException(500, str(e))
