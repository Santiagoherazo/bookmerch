"""Router de diseños."""

import os
import json
import re
import uuid
import logging
import redis.asyncio as _redis_async
from fastapi import APIRouter, HTTPException, Depends, Query
from fastapi.responses import Response
from typing import Literal, Optional
from pydantic import BaseModel, Field, field_validator
from container import get_container, WebContainer as Container
from api.routers.mockup import (
    F3_POSITIONS,
    F3_POSITION_ZONE,
    _ALLOWED_POSITIONS,
    get_mockup,
)
from core.domain.design_blueprint import PRINT_ZONES
from core.use_cases.book_use_cases import PipelineBusyError
from core.use_cases.scene_mutation import ConflictError, SceneCorruptError

# ── Clave Redis para sesión de generación activa ───────────────────────────
# FIX-SESSION: previene que un nuevo job inicie mientras uno anterior sigue
# activo en la GPU (timeout del frontend no cancela el proceso del worker).
# FIX-MULTIUSER: la clave es POR USUARIO — antes era una única clave global
# que bloqueaba a TODOS los usuarios mientras cualquiera generaba un diseño.
# El worker sigue siendo uno solo (una sola GPU), así que los jobs se siguen
# procesando en orden vía la cola de Redis — esto solo evita que un mismo
# usuario dispare dos generaciones propias en simultáneo.
#
# v59.4: cliente async, creado UNA sola vez a nivel de módulo (antes se
# abría una conexión TCP nueva en cada llamada, sin reutilizar nada, y
# encima con operaciones síncronas que bloqueaban el event loop entero).
_REDIS_URL          = os.getenv("REDIS_URL", "redis://redis:6379")
_GEN_SESSION_PREFIX = "bookmerch:generation:active_design_id"
_GEN_SESSION_TTL    = 1500   # 25 min — mayor que el deadline de ComfyUI (20 min)

_redis_client = _redis_async.from_url(
    _REDIS_URL, decode_responses=True,
    socket_connect_timeout=3, socket_timeout=5,
)


# Acceso libre — sin cuentas: la sesión de generación activa es UNA sola
# clave global (hay una única GPU compartida, así que solo puede haber una
# generación en curso a la vez de todos modos).
_GEN_KEY = _GEN_SESSION_PREFIX


async def _get_active_generation() -> str | None:
    """Devuelve el design_id activo, o None si no hay sesión activa."""
    try:
        return await _redis_client.get(_GEN_KEY)
    except Exception:
        return None   # Si Redis falla, no bloqueamos


async def _set_active_generation(design_id: str) -> bool:
    """Adquiere el lock de generación de forma ATÓMICA (SET NX EX) — v62.

    Antes esto hacía un setex() a ciegas (sobreescribía el lock anterior),
    mientras el chequeo de "hay sesión activa" se hacía por separado en
    generate_design() — una ventana de carrera permitía que dos requests
    simultáneos pasaran ambos el chequeo y dispararan dos generaciones
    (la segunda sobreescribía la sesión de la primera).

    Ahora el design_id se pre-genera y el lock se toma con SET NX: solo el
    primer caller gana; los demás reciben False y se rechazan con 409 sin
    crear diseños ni jobs duplicados.
    """
    try:
        return bool(await _redis_client.set(
            _GEN_KEY, design_id, nx=True, ex=_GEN_SESSION_TTL,
        ))
    except Exception as exc:
        # Antes: `except Exception: return False`, y el llamador leía False
        # como "el lock lo tiene otro". Con Redis caído eso contestaba 409
        # GENERATION_IN_PROGRESS para siempre, apuntando a una generación
        # inexistente: la app quedaba trabada sin decir por qué. Fallar el
        # lock no es lo mismo que no poder preguntar por el lock.
        _log.warning("no se pudo tomar el lock de generación: %s", exc)
        raise HTTPException(
            status_code=503,
            detail={
                "code":    "LOCK_UNAVAILABLE",
                "message": "No se puede verificar si hay una generación en curso "
                           "porque el servicio de bloqueo no responde. Reintentá "
                           "en un momento.",
            },
        ) from exc


async def _clear_active_generation(design_id: str) -> None:
    """Solo borra la sesión si corresponde a este design_id (evita race condition)."""
    try:
        current = await _redis_client.get(_GEN_KEY)
        if current == design_id:
            await _redis_client.delete(_GEN_KEY)
    except Exception:
        pass

router = APIRouter(prefix="/api/designs", tags=["designs"])
_log = logging.getLogger("bookmerch.designs")


class GenerateRequest(BaseModel):
    """Validar acá y no adentro del use case.

    execute_build envolvía GarmentType(garment) y DesignStyle(style) en un
    try/except que caía a TSHIRT y LINEART: pedir una sudadera devolvía una
    camiseta con un 202 y un "render listo", sin que nadie supiera que el
    pedido se perdió. Un enum que el usuario puede equivocar es un 422, no
    un reemplazo silencioso.
    """
    book_id:          str
    idea_index:       int = Field(ge=0, description="índice de la idea; fuera de rango lo valida el use case con 404")
    garment:          Literal["tshirt", "hoodie", "longsleeve", "totebag", "cap", "poster"] = "tshirt"
    # FIX: style era un str libre. DesignStyle(style) en design_use_cases lanza
    # ValueError con un valor desconocido y esa excepción no la envolvía nadie:
    # pedir style="mural" devolvía 500. El enum es un 422, no un crash.
    style:            Literal["lineart", "vintage", "minimal", "gothic",
                              "psychedelic", "botanical", "brutalist"] = "lineart"
    custom_prompt:    str = Field(default="", max_length=4000)
    learned_style_id: str = ""
    # El hex interno NO lleva '#' (render_garment hace lstrip("#"), garments.py
    # arma f"#{color}" y los defaults de worker/use_cases son "1A1A1A"), así que
    # el patrón con # obligatorio rechazaba el propio default del frontend con
    # 422. Se acepta con o sin # y se normaliza a la forma interna sin #.
    garment_color:    str = Field(default="1A1A1A", pattern=r"^#?[0-9A-Fa-f]{6}$",
                                   description="hex de 6 dígitos, con o sin #")
    trend_key:        str = ""          # FIX: tendencia seleccionada (y2k_revival, dark_academia, etc.)

    @field_validator("garment_color")
    @classmethod
    def _norm_color(cls, v: str) -> str:
        return v.lstrip("#").upper()


def _scene_for_api(compositor_meta, design_id: str = "") -> Optional[dict]:
    """SceneGraph listo para el creador: resuelve cada asset_url del grafo a un
    endpoint servible (/api/designs/file/<design_id>/<archivo>). Los assets del
    grafo se guardan como nombre pelado porque viven en outputs/<design_id>/,
    así que hay que recomponer ese prefijo. Si no hay grafo, devuelve None."""
    if not isinstance(compositor_meta, dict):
        return None
    scene = compositor_meta.get("scene")
    if not isinstance(scene, dict):
        return None
    # json.loads sobre un jsonb con miles de niveles de anidamiento revienta con
    # RecursionError → 503 y se lleva por delante la petición. Es contenido
    # hostil o corrupto, no un error del servidor.
    try:
        out = json.loads(json.dumps(scene))  # copia para no mutar lo persistido
    except (RecursionError, ValueError, TypeError):
        return None
    # Un jsonb corrupto puede tener layers como otra cosa (un dict, una lista
    # de strings). Antes esto reventaba con AttributeError y devolvía 500:
    # un dato feo en la base dejaba el diseño entero inaccesible, sin poder ni
    # arrastrar para arreglarlo. Se descarta lo que no es una capa.
    layers = out.get("layers")
    if not isinstance(layers, list):
        return None
    limpias = []
    for layer in layers:
        if not isinstance(layer, dict):
            continue
        au = layer.get("asset_url")
        if isinstance(au, str) and au and not au.startswith(("http://", "https://", "/")):
            layer["asset_url"] = f"/api/designs/file/{design_id}/{au}" if design_id else f"/api/designs/file/{au}"
        limpias.append(layer)
    out["layers"] = limpias
    return out


def _breakdown_url(compositor_meta, design_id: str = "") -> Optional[str]:
    """URL servible del desglose de la composición, o None si no se generó."""
    if not isinstance(compositor_meta, dict):
        return None
    url = compositor_meta.get("breakdown")
    if not isinstance(url, str) or not url:
        return None
    if url.startswith(("http://", "https://", "/")):
        return url
    # El valor persistido ya viene como "<design_id>/<archivo>". Prefijarlo
    # otra vez armaba /api/designs/file/<id>/<id>/<archivo>, que no resuelve.
    if design_id and url.startswith(f"{design_id}/"):
        return f"/api/designs/file/{url}"
    return f"/api/designs/file/{design_id}/{url}" if design_id else f"/api/designs/file/{url}"


def _design_response(design) -> dict:
    idea = getattr(design, "idea", None)
    return {
        # BUG-GALLERY-1 FIX: el frontend espera 'id', no 'design_id'
        "id":               design.id,
        "design_id":        design.id,          # alias legacy para compatibilidad
        "book_id":          design.book_id,
        "idea_index":       design.idea_index,
        # BUG-GALLERY-2 FIX: el frontend espera 'garment_type', no 'garment'
        "garment_type":     design.garment.value,
        "garment":          design.garment.value,   # alias legacy
        "style":            design.style.value,
        "status":           design.status.value,
        "progress":         design.progress,
        "prompt_used":      design.prompt_used,
        "image_url":        f"/api/designs/{design.id}/image" if design.image_url else None,
        # BUG-GALLERY-2 FIX: el frontend espera 'idea_nombre' para mostrar el nombre en la galería
        "idea_nombre":      idea.nombre if idea else "",
        "idea_tipo":        idea.tipo   if idea else "",
        "error":            design.error,
        "learned_style_id": design.learned_style_id,
        # Con qué tendencia se generó. Sin esto el campo respondía siempre null
        # aunque la columna existiera, y no había forma de auditar una
        # camiseta ya terminada.
        "trend_key":        getattr(design, "trend_key", None),
        "image_url_back":   f"/api/designs/{design.id}/image/back" if design.image_url_back else None,
        # v42: Tech Pack outputs (campos ahora en la entidad Design)
        "narrative":         design.narrative,
        # BUG-7 FIX: construir URL servible por el endpoint /api/designs/file/<path>
        # Los filenames se guardan en DB como rutas relativas (ej: "abc123_print.svg")
        "print_svg_url":     f"/api/designs/file/{design.print_svg_url}" if design.print_svg_url else None,
        "print_svg_layers":  design.print_svg_layers,
        "print_svg_paths":   design.print_svg_paths,
        "print_svg_mm_w":    design.print_svg_mm_w,
        "print_svg_mm_h":    design.print_svg_mm_h,
        # FIX brecha-1: Color Profile SVG
        "color_profile_svg_url": f"/api/designs/file/{design.color_profile_svg_url}" if design.color_profile_svg_url else None,
        "color_profile_data":    design.color_profile_data,
        # v48 MADWAYS compositor
        "composed_url":      f"/api/designs/file/{design.composed_url}"    if getattr(design, "composed_url",    None) else None,
        "print_asset_url":   f"/api/designs/file/{design.print_asset_url}" if getattr(design, "print_asset_url", None) else None,
        "compositor_meta":   getattr(design, "compositor_meta", None),
        # F1: el SceneGraph con las URLs de assets YA resueltas a endpoints
        # servibles, para que el creador lo pinte sin conocer el mapeo de rutas.
        "scene":             _scene_for_api(getattr(design, "compositor_meta", None), design.id),
        # F3: la hoja de contactos de la composición — la original arriba y un
        # cuadro por elemento. Queda guardada para poder revisarla DESPUÉS del
        # build, no sólo en los 6 segundos en vivo.
        "composition_breakdown_url": _breakdown_url(getattr(design, "compositor_meta", None), design.id),
        # F3: reverso independiente — arte de frente derivado + plan de complementos
        "front_art_url":     f"/api/designs/file/{design.front_art_url}" if getattr(design, "front_art_url", None) else None,
        "complement_plan":   getattr(design, "complement_plan", None),
        # Herramienta "Quitar fondo" (Studio): resultado con fondo transparente.
        "cutout_url":        f"/api/designs/file/{design.cutout_url}" if getattr(design, "cutout_url", None) else None,
    }


@router.post("/generate", status_code=202)
async def generate_design(req: GenerateRequest, c: Container = Depends(get_container)):
    try:
        book = await c.get_book.execute_async(req.book_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

    # FIX-SESSION (v62): adquisición ATÓMICA del lock (SET NX EX).
    # El design_id se pre-genera acá para poder tomar el lock ANTES de
    # crear el diseño: si otro caller ya ganó el lock, se rechaza con 409
    # sin haber creado nada (antes el check y el set eran dos operaciones
    # separadas → ventana de carrera entre ambas).
    design_id = str(uuid.uuid4())
    locked = await _set_active_generation(design_id)

    if not locked:
        # Auto-heal de sesión huérfana (p.ej. worker reiniciado a mitad
        # de generación con el lock vencido pero aún sin limpiar): si el
        # design activo ya terminó (done/error), liberar e intentar de nuevo.
        # El worker ya libera el lock al terminar (ver gpu_worker.py),
        # esto cubre solo casos límite donde esa liberación no ocurrió.
        active_id = await _get_active_generation()
        if active_id:
            try:
                existing = await c.get_design.execute_async(active_id)
                if existing.status.value in ("done", "error"):
                    await _clear_active_generation(active_id)
                    locked = await _set_active_generation(design_id)
            except Exception:
                await _clear_active_generation(active_id)
                locked = await _set_active_generation(design_id)

    if not locked:
        active_id = await _get_active_generation()
        raise HTTPException(
            status_code=409,
            detail={
                "code":      "GENERATION_IN_PROGRESS",
                "design_id": active_id,
                "message":   "Ya hay una generación activa. Espera a que termine antes de iniciar otra.",
            },
        )

    try:
        design = await c.create_design.execute_async(
            book_id          = req.book_id,
            idea_index       = req.idea_index,
            garment          = req.garment,
            style            = req.style,
            custom_prompt    = req.custom_prompt,
            learned_style_id = req.learned_style_id,
            garment_color    = req.garment_color,
            trend_key        = req.trend_key,
            design_id        = design_id,
        )
    except PipelineBusyError:
        # v73.3: el lock global de pipeline ya está tomado por otra operación
        # (análisis/generación) → 409. Liberamos el lock de sesión que tomamos
        # arriba — no hay diseño, no hay job, no dejamos sesión huérfana.
        await _clear_active_generation(design_id)
        ocupante = await c.pipeline_lock.owner()
        raise HTTPException(
            status_code=409,
            detail={
                "code":      "PIPELINE_BUSY",
                "active_id": ocupante,
                "message":   f"Ya hay un análisis/generación en curso (job={ocupante}). "
                              "Espera a que termine antes de iniciar otra operación.",
            },
        )
    except ValueError as e:
        # Falló la creación → liberar el lock recién adquirido (guardado por
        # valor, así no pisamos un lock ajeno). Sin esto quedaría "activo"
        # un diseño que nunca existió.
        await _clear_active_generation(design_id)
        raise HTTPException(status_code=400, detail=str(e))

    return {"design_id": design.id, "status": design.status.value}


@router.get("/generation/session", status_code=200)
async def get_generation_session():
    """Consultar si hay una generación activa (solo lectura).

    v62 (auditoría, P0): el endpoint DELETE público de limpieza se eliminó —
    liberar el lock "a mano" desde el cliente dejaba la GPU en estado
    inconsistente (dos jobs pisándose). El lock solo se libera desde el
    worker al terminar el job GENERATE (éxito/error), o vía auto-healing
    perezoso del backend la próxima vez que se intente generar.
    """
    active_id = await _get_active_generation()
    return {"active": active_id is not None, "design_id": active_id}


@router.get("")
async def list_designs(book_id: str | None = None, c: Container = Depends(get_container)):
    """Lista todos los diseños, opcionalmente filtrados por book_id."""
    designs = await c.design_repo.find_all_async(book_id=book_id)
    return [_design_response(d) for d in designs]



@router.get("/{design_id}/mockup", response_class=Response)
async def design_mockup(
    design_id: str,
    color: str = Query(default="1A1A1A", description="Hex color prenda MADWAYS sin #"),
    garment: Literal["tshirt", "hoodie", "longsleeve", "totebag", "cap", "poster"] = Query(default="tshirt"),
    position: Literal["center_chest", "left_chest", "full_back", "back_upper", "sleeve_left", "hem_bottom", "back_center", "chest_left", "center"] = Query(default="back_center"),
    mirror: bool = Query(default=False, description="F3: espejo left-right (flip_x) del artwork — recomendado en back/sleeve"),
    size: int = Query(default=1200, ge=600, le=3000),
    side: Literal["back", "front"] = Query(default="back", description="F3 B1: cara a componer; front usa el front_art del ComplementPlan cuando existe"),
    text_line1: str = Query(default="", description="Título / frase principal"),
    text_line2: str = Query(default="", description="Autor / subtítulo"),
    text_line3: str = Query(default="MADWAYS", description="Marca (siempre MADWAYS)"),
    text_position: str = Query(default="back_bottom", description="back_bottom|front_bottom|back_top"),
    c: Container = Depends(get_container),
) -> Response:
    """Compone el diseño sobre una prenda MADWAYS y devuelve PNG listo.

    B3 (2026-09-19): un solo router en /api/designs — el endpoint vivía en
    un router separado (`api/routers/mockup.py`). La implementación quedó
    como función reutilizable en ese módulo.
    """
    return await get_mockup(
        design_id=design_id, c=c, color=color, garment=garment,
        position=position, size=size, mirror=mirror, side=side,
        text_line1=text_line1, text_line2=text_line2,
        text_line3=text_line3, text_position=text_position,
    )


@router.get("/positions")
async def design_positions():
    """Tech pack F3: propiedades DTG de cada posición de estampado.

    Fuente de verdad: PRINT_ZONES (dims en cm + landmark — referencia desde la
    base del cuello, NUNCA desde el dobladillo, que varía con la talla).
    Read-only; listo para que la UI oculte posiciones no elegibles por prenda.
    """
    catalog = []
    for pos in F3_POSITIONS:
        zone = PRINT_ZONES.get(F3_POSITION_ZONE[pos])
        if zone is None:
            continue
        catalog.append({
            "position":            pos,
            "zone_id":             zone.zone_id,
            "label":               zone.label,
            "width_cm":            zone.width_cm,
            "height_cm":           zone.height_cm,
            "ref_from_neck_cm":    zone.ref_from_neck_cm,
            "visual_weight":       zone.visual_weight,
            "recommended_for":     zone.recommended_for,
            "mirror_recommended":  pos in ("sleeve_left", "full_back", "back_upper"),
            "allowed_garments": sorted(
                g for g, allowed in _ALLOWED_POSITIONS.items() if pos in allowed
            ),
        })
    return {"positions": catalog}


@router.get("/catalog/{filename}")
async def download_catalog(filename: str):
    from pathlib import Path
    from fastapi.responses import FileResponse
    from config import settings
    # Seguridad: solo PDFs de catálogo
    if not filename.startswith("catalog_") or not filename.endswith(".pdf"):
        raise HTTPException(status_code=400, detail="Archivo inválido")
    # FIX v38-ALTO: verificar que el path resuelto sigue dentro de outputs_dir
    # para prevenir path traversal (ej: catalog_../../etc/passwd.pdf)
    outputs_resolved = Path(settings.outputs_dir).resolve()
    path = (outputs_resolved / filename).resolve()
    if not path.is_relative_to(outputs_resolved):
        raise HTTPException(status_code=400, detail="Ruta inválida")
    if not path.exists():
        raise HTTPException(status_code=404, detail="Catálogo no encontrado")
    return FileResponse(
        str(path), media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'}
    )


@router.get("/file/{file_path:path}")
async def download_tech_pack_file(file_path: str):
    """
    FIX brecha-1/brecha-2: Sirve archivos Tech Pack (SVG de serigrafía, SVG de paleta).
    Solo permite extensiones seguras; previene path traversal.
    """
    from pathlib import Path
    from fastapi.responses import FileResponse, Response
    from config import settings

    ALLOWED_EXTENSIONS = {".svg", ".png", ".pdf"}
    safe_path = Path(file_path)
    if safe_path.suffix.lower() not in ALLOWED_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Tipo de archivo no permitido")

    outputs_resolved = Path(settings.outputs_dir).resolve()
    full_path = (outputs_resolved / safe_path).resolve()
    if not full_path.is_relative_to(outputs_resolved):
        raise HTTPException(status_code=400, detail="Ruta inválida")

    if not full_path.exists():
        # Intentar desde MinIO / storage si no está en disco
        raise HTTPException(status_code=404, detail="Archivo no encontrado")

    media_types = {".svg": "image/svg+xml", ".png": "image/png", ".pdf": "application/pdf"}
    media_type = media_types.get(safe_path.suffix.lower(), "application/octet-stream")

    return FileResponse(
        str(full_path),
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{safe_path.name}"',
            "Cache-Control": "private, max-age=86400",
        },
    )


@router.get("/{design_id}")
async def get_design(design_id: str, c: Container = Depends(get_container)):
    try:
        design = await c.get_design.execute_async(design_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return _design_response(design)


# Un arrastre son 1-2 deltas; el agente llega a 3. Pedir 10.000 no es un
# cliente honesto: es alguien midiendo cuánto aguanta el endpoint, y cada
# delta es un parse de grafo entero. 500 es holgado y sigue siendo normal.
MUTATE_MAX_DELTAS = 200


class MutateSceneRequest(BaseModel):
    # Sin default a propósito: un POST sin 'deltas' es un bug del cliente, y
    # un no-op silencioso esconde el bug hasta que alguien pregunta por qué no
    # se movió nada. Que devuelva 422.
    deltas: list[dict] = Field(..., max_length=MUTATE_MAX_DELTAS)


@router.post("/{design_id}/mutate")
async def mutate_scene(design_id: str, req: MutateSceneRequest,
                       c: Container = Depends(get_container)):
    """F2: aplica mutaciones al SceneGraph en vivo.

    Es el endpoint del copiloto. Lo usa la IA para proponer cambios y la
    persona para arrastrar una capa en el canvas — mismo camino para los dos,
    así el grafo del servidor nunca difiere de lo que se ve en pantalla.
    """
    try:
        r = await c.mutate_scene.execute_async(design_id, req.deltas, source="manual")
    except SceneCorruptError as e:
        # 409: el diseño existe y el pedido era válido, pero el dato de abajo no
        # se puede usar. No es 500 —nada se rompió acá— ni 404: no hay que
        # buscar el diseño. El frontend lo trata como no-reintentable.
        raise HTTPException(status_code=409, detail=str(e))
    except ConflictError as e:
        # 409 y no 500: el pedido era válido, sólo hubo que esperar. El cliente
        # puede reintentar sin que nadie haya hecho nada raro.
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    return {
        "design_id": design_id,
        "scene":     _scene_for_api({"scene": r["scene"]}, design_id),
        "applied":   r["applied"],
        # Lo que se pidió pero no se pudo aplicar (capa inexistente, set
        # vacío). Va explícito para que el cliente no confunda "no cambió
        # nada" con "se aplicó": antes un id fantasma volvía en applied y
        # hasta publicaba una nota de una capa que no existe.
        "ignored":   r.get("ignored") or [],
        # Las notas vuelven por la respuesta además de ir por SSE: si el
        # arrastre ocurre con el stream ya cerrado (diseño terminado), el
        # cliente igual tiene que poder mostrar quién cambió qué y por qué.
        "notes":     r.get("notes") or [],
    }


@router.get("/{design_id}/live")
async def design_live(design_id: str, c: Container = Depends(get_container)):
    """SSE: escena del diseño en vivo, mientras el worker la compone.

    El worker publica el SceneGraph en Redis en cada hito (héroe listo, cada
    extra colocado, plan cerrado, compositor). Acá se sondea ese canal y se
    empuja al creador sólo cuando cambia, para que el canvas muestre el diseño
    tomando forma sin depender del polling a la fila del diseño.

    Termina solo cuando el worker marca `done` (o al agotarse un techo de
    seguridad, para no dejar conexiones colgadas).
    """
    import asyncio
    import json as _json
    from fastapi.responses import StreamingResponse

    async def _events():
        last = None
        # Techo de seguridad: un render muy lento no debe dejar la conexión
        # abierta para siempre. El front reabre si sigue interesado.
        for _ in range(1800):  # 1800 * 1s = 30 min
            payload = None
            try:
                payload = await c.live_scene.read_async(design_id)
            except Exception:
                payload = None
            if payload and payload != last:
                last = payload
                # Mismas URLs resolubles que en GET /designs/{id}: el canvas no
                # tiene que conocer el mapeo de rutas.
                resolved = _scene_for_api({"scene": payload.get("scene")}, design_id)
                if resolved is not None:
                    payload = {**payload, "scene": resolved}
                yield f"data: {_json.dumps(payload)}\n\n"
                if payload.get("done"):
                    break
            else:
                # latido para mantener viva la conexión a través de proxies
                yield ": keep-alive\n\n"
            await asyncio.sleep(1)

    return StreamingResponse(
        _events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive",
                 "X-Accel-Buffering": "no"},
    )


@router.post("/{design_id}/build")
async def build_design(design_id: str, c: Container = Depends(get_container)):
    """F3 Asset Forge — "Construir camiseta".

    El diseño llega acá con la imagen cruda ya generada: esta llamada NO vuelve
    a pintar el arte. Encola el forge, que decide el plan de complementos sobre
    esa imagen, genera los extras que falten y arma la prenda (compositor,
    paleta, print.svg, mockup), publicando cada capa en vivo por SSE.

    Se puede volver a llamar sobre un diseño a medio forjar: no pisa lo que ya
    salió, completa lo que falta.
    """
    from core.domain.entities import DesignStatus, GpuJob, JobType

    _print_size = int(os.getenv("PRINT_SIZE", "1024"))

    try:
        design = await c.get_design.execute_async(design_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

    if not getattr(design, "image_url", ""):
        raise HTTPException(
            status_code=400,
            detail="Este diseño todavía no tiene imagen: primero tiene que generarse el arte.",
        )

    # Si la imagen aún se está pintando no hay nada que forjar todavía. Un doble
    # clic también cae acá o en el lock global de pipeline de más abajo.
    if design.status.value in ("queued", "refining_prompt", "generating", "building"):
        raise HTTPException(
            status_code=409,
            detail=f"El diseño está en proceso (status actual: {design.status.value}).",
        )

    job = GpuJob(
        id             = str(uuid.uuid4()),
        type           = JobType.BUILD,
        book_id        = design.book_id,
        design_id      = design.id,
        prompt         = design.prompt_used,
        negative       = getattr(design.idea, "negative_prompt", "") if design.idea else "",
        width          = _print_size,
        height         = _print_size,
    )
    # v73.3: lock global de pipeline — una sola operación pesada a la vez.
    if not await c.pipeline_lock.acquire(job.id):
        ocupante = await c.pipeline_lock.owner()
        raise HTTPException(
            status_code=409,
            detail={
                "code":      "PIPELINE_BUSY",
                "active_id": ocupante,
                "message":   f"Ya hay un análisis/generación en curso (job={ocupante}). "
                              "Espera a que termine antes de iniciar otra operación.",
            },
        )
    try:
        await c.job_repo.enqueue(job)
    except Exception:
        await c.pipeline_lock.release(job.id)
        raise

    try:
        await c.design_repo.update_status(design_id, DesignStatus.BUILDING, progress=5)
    except Exception:
        # El job ya está encolado: que el worker marque el estado al arrancar.
        pass
    return {
        "status":    "building",
        "design_id": design_id,
        "job_id":    job.id,
        "message":   "Construyendo la camiseta — las capas van apareciendo solas.",
    }


class RegenerateComponentRequest(BaseModel):
    # Sin default a propósito, igual que en MutateSceneRequest: un POST sin
    # descripción es un bug del cliente y un no-op silencioso esconde el bug
    # hasta que alguien pregunta por qué el componente no cambió.
    description: str = Field(..., min_length=3, max_length=600)


@router.post("/{design_id}/components/{component_id}/regenerate")
async def regenerate_component(design_id: str, component_id: str,
                               req: RegenerateComponentRequest,
                               c: Container = Depends(get_container)):
    """F3: re-dibuja UN componente con una descripción nueva.

    Rehacer el build entero para cambiar un emblema tira por tierra cinco
    minutos de cómputo y las decisiones que ya habían salido bien. Esto encola
    un BUILD con `component_spec`, y el worker redibuja sólo ese adorno y
    recompone.

    `component_id` es el id de la capa del SceneGraph (`graphic_1_badge`), que
    es lo que ya viaja en la escena y en el desglose; así el componente que se
    regenera es exactamente el que se está viendo, no uno que se busca por
    posición.
    """
    from core.domain.entities import DesignStatus, GpuJob, JobType

    _print_size = int(os.getenv("PRINT_SIZE", "1024"))

    try:
        design = await c.get_design.execute_async(design_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

    if design.status.value in ("queued", "refining_prompt", "generating", "building"):
        raise HTTPException(
            status_code=409,
            detail=f"El diseño está en proceso (status actual: {design.status.value}).",
        )

    scene = getattr(design, "compositor_meta", None) or {}
    layers = (scene.get("scene") or {}).get("layers") or []
    capa = next(
        (l for l in layers if str(l.get("id")) == component_id and l.get("kind") == "image"),
        None,
    )
    if capa is None:
        raise HTTPException(
            status_code=404,
            detail=(
                f"El diseño no tiene un componente '{component_id}'. "
                "Forjá la camiseta una vez para que existan los componentes."
            ),
        )

    # graphic_1_badge -> idx=1, role="badge". Es el mismo esquema de nombres que
    # usa el worker al dibujar los adornos, así que no hay dos truths.
    m = re.fullmatch(r"graphic_(\d+)_(.+)", component_id)
    if not m:
        raise HTTPException(status_code=400, detail=f"'{component_id}' no es un componente.")

    job = GpuJob(
        id             = str(uuid.uuid4()),
        type           = JobType.BUILD,
        book_id        = design.book_id,
        design_id      = design.id,
        prompt         = design.prompt_used,
        width          = _print_size,
        height         = _print_size,
        component_spec = {
            "component_id": component_id,
            "idx":          int(m.group(1)),
            "role":         m.group(2),
            "description":  req.description.strip(),
        },
    )
    if not await c.pipeline_lock.acquire(job.id):
        ocupante = await c.pipeline_lock.owner()
        raise HTTPException(
            status_code=409,
            detail={
                "code":      "PIPELINE_BUSY",
                "active_id": ocupante,
                "message":   f"Ya hay una operación en curso (job={ocupante}).",
            },
        )
    try:
        await c.job_repo.enqueue(job)
    except Exception:
        await c.pipeline_lock.release(job.id)
        raise

    try:
        await c.design_repo.update_status(design_id, DesignStatus.BUILDING, progress=5)
    except Exception:
        pass
    return {
        "status":       "building",
        "design_id":    design_id,
        "component_id": component_id,
        "job_id":       job.id,
        "message":      f"Redibujando '{capa.get('name') or component_id}' con la descripción nueva.",
    }


@router.post("/{design_id}/approve")
async def approve_design(design_id: str, c: Container = Depends(get_container)):
    """
    El usuario aprueba el render crudo (fondo blanco) que quedó en
    AWAITING_APPROVAL. Recién acá se genera el asset de impresión con
    fondo transparente real (rembg, con fallback a umbral por color si
    rembg no está disponible o falla) y el diseño pasa a DONE.
    """
    import asyncio
    from pathlib import Path
    from config import settings
    from core.use_cases.background_removal import remove_background_ai

    try:
        design = await c.get_design.execute_async(design_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

    if design.status.value != "awaiting_approval":
        raise HTTPException(
            status_code=400,
            detail=f"El diseño no está esperando aprobación (status actual: {design.status.value})",
        )
    if not design.image_url:
        raise HTTPException(status_code=400, detail="El diseño no tiene imagen para procesar")

    outputs_resolved = Path(settings.outputs_dir).resolve()
    src_path = (outputs_resolved / design.image_url).resolve()
    if not src_path.is_relative_to(outputs_resolved):
        raise HTTPException(status_code=400, detail="Ruta de imagen inválida")
    if not src_path.exists():
        raise HTTPException(status_code=404, detail="Archivo de imagen no encontrado")

    img_bytes = src_path.read_bytes()

    # vXX con/sin fondo: si el worker ya generó la versión sin fondo
    # (print_asset_url), reutilizarla en lugar de volver a segmentar.
    # El worker corre remove_background_ai tras Flux; acá validamos que el
    # archivo exista y sea distinto del render crudo (por imagen_url).
    existing_asset = None
    if design.print_asset_url:
        maybe = (outputs_resolved / design.print_asset_url).resolve()
        if (
            maybe.is_relative_to(outputs_resolved)
            and maybe.exists()
            and design.print_asset_url != design.image_url
        ):
            existing_asset = maybe

    if existing_asset is not None:
        print_ready_bytes = existing_asset.read_bytes()
        print_asset_fname = design.print_asset_url
    else:
        # rembg es CPU-bound y puede tardar 1-3s — no bloquear el event loop
        print_ready_bytes = await asyncio.to_thread(remove_background_ai, img_bytes)
        print_asset_fname = f"{design_id}/print_ready_{design_id[:12]}.png"
        print_asset_path = outputs_resolved / print_asset_fname
        print_asset_path.parent.mkdir(parents=True, exist_ok=True)
        print_asset_path.write_bytes(print_ready_bytes)

    await c.design_repo.approve_async(design_id, print_asset_url=print_asset_fname)

    # F4 E6: aprobación humana = ejemplo WINNER (flag V2_TEACHER_ANGULAR, off por default).
    try:
        from infrastructure.gemini import commit_winner_example
        commit_winner_example(design)
    except Exception as _we:
        import logging as _l
        _l.getLogger("designs").warning(f"commit_winner_example no crítico: {_we}")

    return {
        "design_id": design_id,
        "status": "done",
        "print_asset_url": f"/api/designs/file/{print_asset_fname}",
    }


@router.post("/{design_id}/remove-background")
async def remove_background(
    design_id: str,
    source: str = "image",
    c: Container = Depends(get_container),
):
    """
    Herramienta "Quitar fondo" del Studio: recorta el fondo de una imagen del
    diseño y deja el sujeto sobre transparencia real (PNG RGBA). A diferencia
    del asset de impresión del pipeline — que sólo sabe sacar fondos claros por
    umbral — acá el color de fondo se estima del borde, así que también funciona
    con fondos oscuros o de color.

    `source` elige qué imagen procesar: image (cruda, default), front (grafo
    frontal), back (reverso) o print (asset de impresión). El resultado queda
    en `cutout_url` y se expone como asset "Silueta".
    """
    import asyncio
    from pathlib import Path
    from config import settings
    from core.use_cases.background_removal import remove_background_auto

    try:
        design = await c.get_design.execute_async(design_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

    sources = {
        "image": getattr(design, "image_url", None),
        "front": getattr(design, "front_art_url", None),
        "back":  getattr(design, "image_url_back", None),
        "print": getattr(design, "print_asset_url", None),
    }
    if source not in sources:
        raise HTTPException(status_code=400, detail=f"source inválido: {source}")
    src_rel = sources[source]
    if not src_rel:
        raise HTTPException(status_code=400, detail=f"El diseño no tiene imagen para source={source}")

    outputs_resolved = Path(settings.outputs_dir).resolve()
    src_path = (outputs_resolved / src_rel).resolve()
    if not src_path.is_relative_to(outputs_resolved):
        raise HTTPException(status_code=400, detail="Ruta de imagen inválida")
    if not src_path.exists():
        raise HTTPException(status_code=404, detail="Archivo de imagen no encontrado")

    try:
        cut_bytes = await asyncio.to_thread(remove_background_auto, src_path.read_bytes())
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"No se pudo procesar la imagen: {e}")

    cut_fname = f"{design_id}/cutout_{source}_{design_id[:12]}.png"
    cut_path = outputs_resolved / cut_fname
    cut_path.parent.mkdir(parents=True, exist_ok=True)
    cut_path.write_bytes(cut_bytes)

    design.cutout_url = cut_fname
    await c.design_repo.save_async(design)

    return {
        "design_id":  design_id,
        "source":     source,
        "cutout_url": f"/api/designs/file/{cut_fname}",
    }


@router.post("/{design_id}/catalog-preview")
async def catalog_preview(design_id: str, c: Container = Depends(get_container)):
    """
    v62 (auditoría, P1 — brecha de comunicación): el frontend invoca
    POST /api/designs/{id}/catalog-preview, pero el endpoint NO existía
    (404) y el cliente silenciosamente caía al fallback con la imagen
    original sin marca de agua. Genera una preview baja fidelidad (512px)
    con marca de agua diagonal "BookMerch".
    """
    from pathlib import Path
    from config import settings
    from PIL import Image as PilImg, ImageDraw, ImageFont

    try:
        design = await c.get_design.execute_async(design_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

    if design.status.value != "done" or not design.image_url:
        raise HTTPException(status_code=400, detail="El diseño no tiene imagen generada")

    outputs_resolved = Path(settings.outputs_dir).resolve()
    src = (outputs_resolved / design.image_url).resolve()
    if not src.is_relative_to(outputs_resolved) or not src.exists():
        raise HTTPException(status_code=404, detail="Imagen no disponible")

    preview_fname = f"catalog_preview_{design_id[:12]}.png"
    preview_path  = outputs_resolved / preview_fname

    try:
        base = PilImg.open(src).convert("RGB")
        base.thumbnail((512, 512))
        w, h = base.size

        text_layer = PilImg.new("RGBA", (w, h), (0, 0, 0, 0))
        draw = ImageDraw.Draw(text_layer)
        font_size = max(12, int(h * 0.055))
        try:
            font = ImageFont.truetype("DejaVuSans-Bold.ttf", font_size)
        except Exception:
            font = ImageFont.load_default()
        text  = "BookMerch"
        bbox  = draw.textbbox((0, 0), text, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        # Marca de agua diagonal: capa transparente rotada 35° centrada
        wm = PilImg.new("RGBA", (int((w + th * 2) * 1.4), int(w),), (0, 0, 0, 0))
        wd = ImageDraw.Draw(wm)
        wd.text((0, 0), text, font=font, fill=(255, 255, 255, 70))
        wm = wm.rotate(35, expand=True, resample=PilImg.BICUBIC)
        mask = wm.split()[3].point(lambda a: int(a * 0.55))
        base.paste(wm, (-tw, h // 2 - th // 2), mask)

        base.save(str(preview_path), format="PNG")
    except Exception as e:
        # Si PIL falla, no romper el flujo de catálogo — el frontend
        # cae al fallback con la imagen original.
        import logging
        logging.getLogger(__name__).warning(f"catalog-preview falló: {e}")
        raise HTTPException(status_code=500, detail=f"No se pudo generar la preview: {e}")

    return {
        "preview_url": f"/api/designs/file/{preview_fname}",
        "watermarked": True,
        "design_id":   design_id,
    }


@router.get("/{design_id}/image")
async def get_design_image(design_id: str, c: Container = Depends(get_container)):
    from fastapi.responses import FileResponse
    from pathlib import Path
    from config import settings
    try:
        design = await c.get_design.execute_async(design_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    if not design.image_url:
        raise HTTPException(status_code=404, detail="Imagen no disponible aún (sigue procesándose)")
    # FIX v38-ALTO: sanitizar image_url para evitar path traversal desde la BD
    outputs_resolved = Path(settings.outputs_dir).resolve()
    path = (outputs_resolved / design.image_url).resolve()
    if not path.is_relative_to(outputs_resolved):
        raise HTTPException(status_code=400, detail="Ruta de imagen inválida")
    if not path.exists():
        raise HTTPException(status_code=404, detail="No se encontró el archivo de imagen")
    return FileResponse(str(path), media_type="image/png")


@router.get("/{design_id}/image/back")
async def get_design_image_back(design_id: str, c: Container = Depends(get_container)):
    from fastapi.responses import FileResponse
    from pathlib import Path
    from config import settings
    try:
        design = await c.get_design.execute_async(design_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
    if not getattr(design, "image_url_back", None):
        raise HTTPException(status_code=404, detail="Imagen trasera no disponible aún")
    # FIX v38-ALTO: sanitizar image_url_back para evitar path traversal desde la BD
    outputs_resolved = Path(settings.outputs_dir).resolve()
    path = (outputs_resolved / design.image_url_back).resolve()
    if not path.is_relative_to(outputs_resolved):
        raise HTTPException(status_code=400, detail="Ruta de imagen inválida")
    if not path.exists():
        raise HTTPException(status_code=404, detail="No se encontró el archivo de la imagen trasera")
    return FileResponse(str(path), media_type="image/png")


# ── Catálogo PDF con marca de agua ────────────────────────────────────────────

class CatalogRequest(BaseModel):
    design_ids: list[str]
    watermark: str = "BookMerch Studio"
    max_designs: int = 15


@router.post("/catalog")
async def generate_catalog(
    req: CatalogRequest,
    c: Container = Depends(get_container),
):
    """Genera un PDF de catálogo con los diseños seleccionados + marca de agua."""
    import io, os, uuid, time
    from pathlib import Path
    from config import settings

    if not req.design_ids:
        raise HTTPException(status_code=400, detail="Selecciona al menos 1 diseño")
    if len(req.design_ids) > req.max_designs:
        raise HTTPException(
            status_code=400,
            detail=f"Máximo {req.max_designs} diseños por catálogo"
        )

    # Recopilar diseños existentes con imagen
    designs_data = []
    for did in req.design_ids:
        try:
            d = await c.get_design.execute_async(did)
            if d.status.value == "done" and d.image_url:
                img_path = Path(settings.outputs_dir) / d.image_url
                if img_path.exists():
                    designs_data.append({
                        "design": d,
                        "img_path": str(img_path),
                    })
        except ValueError:
            pass

    if not designs_data:
        raise HTTPException(
            status_code=404,
            detail="Ninguno de los diseños seleccionados tiene imagen generada"
        )

    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.units import cm
        from reportlab.lib import colors
        from reportlab.platypus import SimpleDocTemplate, Image as RLImage, Paragraph, Spacer, Table, TableStyle
        from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
        from reportlab.pdfgen import canvas
    except ImportError:
        raise HTTPException(
            status_code=500,
            detail="reportlab no instalado en el servidor"
        )

    catalog_id = str(uuid.uuid4())[:8]
    timestamp  = int(time.time())
    filename   = f"catalog_{catalog_id}_{timestamp}.pdf"
    out_path   = Path(settings.outputs_dir) / filename

    W, H = A4  # 595 x 842 pts

    # ── Generar PDF con canvas (control total sobre marca de agua) ─────────
    c_pdf = canvas.Canvas(str(out_path), pagesize=A4)
    styles = getSampleStyleSheet()

    def _draw_watermark(c_obj, page_w, page_h, text):
        c_obj.saveState()
        c_obj.setFont("Helvetica-Bold", 42)
        c_obj.setFillColorRGB(0.85, 0.85, 0.85, alpha=0.18)
        c_obj.translate(page_w / 2, page_h / 2)
        c_obj.rotate(35)
        c_obj.drawCentredString(0, 0, text.upper())
        c_obj.rotate(-70)
        c_obj.drawCentredString(0, page_h * 0.25, text.upper())
        c_obj.drawCentredString(0, -page_h * 0.25, text.upper())
        c_obj.restoreState()

    def _draw_header(c_obj, page_w):
        c_obj.saveState()
        c_obj.setFillColorRGB(0.05, 0.05, 0.05)
        c_obj.rect(0, H - 60, page_w, 60, fill=1, stroke=0)
        c_obj.setFont("Helvetica-Bold", 18)
        c_obj.setFillColorRGB(0.91, 1.0, 0.28)  # acento amarillo neón
        c_obj.drawString(1.5 * cm, H - 38, "BookMerch Studio")
        c_obj.setFont("Helvetica", 10)
        c_obj.setFillColorRGB(0.7, 0.7, 0.7)
        from datetime import datetime
        c_obj.drawRightString(page_w - 1.5 * cm, H - 38, datetime.now().strftime("%d/%m/%Y"))
        c_obj.setFont("Helvetica", 8)
        c_obj.drawString(1.5 * cm, H - 52, "Catálogo de diseños — CONFIDENCIAL — solo para presentación al cliente")
        c_obj.restoreState()

    def _draw_footer(c_obj, page_w, page_num, total_pages):
        c_obj.saveState()
        c_obj.setFont("Helvetica", 8)
        c_obj.setFillColorRGB(0.5, 0.5, 0.5)
        c_obj.drawCentredString(page_w / 2, 0.6 * cm, f"Página {page_num} de {total_pages}")
        c_obj.drawString(1.5 * cm, 0.6 * cm, req.watermark)
        c_obj.restoreState()

    # Portada
    _draw_watermark(c_pdf, W, H, req.watermark)
    _draw_header(c_pdf, W)

    c_pdf.setFont("Helvetica-Bold", 28)
    c_pdf.setFillColorRGB(0.1, 0.1, 0.1)
    c_pdf.drawCentredString(W / 2, H / 2 + 60, "Propuesta de Diseños")
    c_pdf.setFont("Helvetica", 14)
    c_pdf.setFillColorRGB(0.4, 0.4, 0.4)
    c_pdf.drawCentredString(W / 2, H / 2 + 20, f"{len(designs_data)} diseño{'s' if len(designs_data) != 1 else ''} seleccionado{'s' if len(designs_data) != 1 else ''}")
    c_pdf.setFont("Helvetica", 11)
    c_pdf.drawCentredString(W / 2, H / 2 - 20, "Generado con BookMerch Studio · IA aplicada al diseño de merch")
    _draw_footer(c_pdf, W, 1, len(designs_data) + 1)

    # Una página por diseño
    for page_i, dd in enumerate(designs_data):
        c_pdf.showPage()
        d   = dd["design"]
        img = dd["img_path"]

        _draw_watermark(c_pdf, W, H, req.watermark)
        _draw_header(c_pdf, W)

        # Imagen del diseño (centrada, 13x13 cm máximo)
        MAX_IMG = 370  # pts ≈ 13 cm
        try:
            from PIL import Image as PilImg
            with PilImg.open(img) as pil:
                iw, ih = pil.size
            ratio = min(MAX_IMG / iw, MAX_IMG / ih)
            draw_w = iw * ratio
            draw_h = ih * ratio
        except Exception:
            draw_w = draw_h = MAX_IMG

        img_x = (W - draw_w) / 2
        img_y = H - 75 - draw_h - 10
        try:
            c_pdf.drawImage(img, img_x, img_y, width=draw_w, height=draw_h,
                           preserveAspectRatio=True, mask='auto')
        except Exception:
            c_pdf.setFillColorRGB(0.9, 0.9, 0.9)
            c_pdf.rect(img_x, img_y, draw_w, draw_h, fill=1, stroke=0)
            c_pdf.setFont("Helvetica", 10)
            c_pdf.setFillColorRGB(0.5, 0.5, 0.5)
            c_pdf.drawCentredString(W / 2, img_y + draw_h / 2, "[imagen no disponible]")

        # Info del diseño debajo de la imagen
        info_y = img_y - 20
        if d.idea:
            c_pdf.setFont("Helvetica-Bold", 14)
            c_pdf.setFillColorRGB(0.1, 0.1, 0.1)
            c_pdf.drawCentredString(W / 2, info_y, d.idea.nombre or "Diseño")
            c_pdf.setFont("Helvetica", 10)
            c_pdf.setFillColorRGB(0.5, 0.5, 0.5)
            c_pdf.drawCentredString(W / 2, info_y - 16, d.idea.tipo or "")
            if d.idea.descripcion:
                c_pdf.setFont("Helvetica", 9)
                desc = d.idea.descripcion[:160]
                c_pdf.drawCentredString(W / 2, info_y - 32, desc)

        meta_y = info_y - 56
        c_pdf.setFont("Helvetica", 9)
        c_pdf.setFillColorRGB(0.6, 0.6, 0.6)
        c_pdf.drawCentredString(W / 2, meta_y,
            f"Prenda: {d.garment.value}  ·  Estilo: {d.style.value}  ·  ID: {d.id[:8]}")

        _draw_footer(c_pdf, W, page_i + 2, len(designs_data) + 1)

    c_pdf.save()

    return {
        "filename": filename,
        "url": f"/api/designs/catalog/{filename}",
        "designs_count": len(designs_data),
        "catalog_id": catalog_id,
    }



@router.delete("/{design_id}", status_code=200)
async def delete_design(design_id: str, c: Container = Depends(get_container)):
    """
    Elimina un design y su directorio completo de archivos generados.
    FIX-DESIGNDIR: borra {outputs_dir}/{design_id}/ con todo su contenido.
    """
    import shutil
    from pathlib import Path
    from config import settings

    try:
        design = await c.get_design.execute_async(design_id)
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))

    # Eliminar de la BD
    try:
        deleted = await c.design_repo.delete_async(design_id)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Error eliminando de BD: {e}")

    # F4 E6: descarte humano = anti-ejemplo (loser), flag V2_TEACHER_ANGULAR.
    try:
        from infrastructure.gemini import commit_loser_example
        commit_loser_example(design)
    except Exception as _le:
        import logging as _l2
        _l2.getLogger("designs").warning(f"commit_loser_example no crítico: {_le}")

    # Eliminar directorio de archivos generados
    design_dir = Path(settings.outputs_dir) / design_id
    files_deleted = False
    if design_dir.exists() and design_dir.is_dir():
        try:
            design_dir.resolve().relative_to(Path(settings.outputs_dir).resolve())
            shutil.rmtree(design_dir)
            files_deleted = True
        except ValueError:
            pass  # path traversal — no borrar

    return {
        "deleted":       deleted,
        "files_deleted": files_deleted,
        "design_id":     design_id,
        "directory":     str(design_dir) if files_deleted else None,
    }
