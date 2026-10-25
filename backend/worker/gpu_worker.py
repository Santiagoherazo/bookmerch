#!/usr/bin/env python3
"""
BookMerch — GPU Worker.

Unico proceso que toca la GPU. Comparte la VRAM entre Ollama (LLM)
y ComfyUI (Flux): NUNCA ambos activos al mismo tiempo.

Flujo por job:
  ANALYZE  -> liberar Flux -> cargar Ollama -> analizar -> descargar Ollama
  GENERATE -> refinar prompt (Ollama) -> liberar Ollama -> generar (Flux) -> descargar Flux

Logging:
  - Cada job tiene un JOB_ID y STEP_ID unicos
  - Todo se guarda en /logs/bookmerch_worker.log (rotado 10 MB x 5)
  - Errores criticos en /logs/bookmerch_worker.errors.log
  - La ultima linea de log se publica en Redis (log:worker:last_line)
"""

from __future__ import annotations

import asyncio
import dataclasses
import json
import os
import sys
import time
import re
import traceback
from pathlib import Path as _Path   # FIX: necesario para _design_dir en handle_generate

import httpx

# ── Ajustar sys.path para imports del backend ─────────────────────────────
_WORKER_DIR  = os.path.dirname(os.path.abspath(__file__))
_BACKEND_DIR = os.path.dirname(_WORKER_DIR)
sys.path.insert(0, _BACKEND_DIR)

# ── Logger ────────────────────────────────────────────────────────────────
from bm_logger import get_logger
from core.use_cases.blueprint_integration import (
    blueprint_from_job_field,
    enrich_prompt_with_blueprint,
    enrich_negative_with_blueprint,
    get_blueprint_context_for_refine,
    strip_color_impositions,
)
from core.use_cases.layer_compositor import LayerCompositor as _LayerCompositor
# FASE 1: única fuente de los nombres de categoría débil (idea_score los define).
from core.use_cases.idea_score import _LOCALES_DEBILES
from core.use_cases.scene_mutation import ConflictError  # F2: lock de escena
# El mínimo de composición vive en el dominio, no en el prompt: lo importa el
# forjado a nivel de módulo para que el corte de extras nunca dependa de que
# un import local haya funcionado.
from core.domain.complements import MAX_EXTRA_ELEMENTS

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379")
LOG_DIR   = os.getenv("LOG_DIR",   "/logs")

L = get_logger("worker", log_dir=LOG_DIR, redis_url=REDIS_URL)

# F3: lado mayor, en px, con el que se piden los elementos pequeños del forge
# (insignias, sellos, bordes). Vacío = PRINT_SIZE, o sea el comportamiento de
# siempre. Ponerlo (p.ej. 512) abarata esos Flux ~4x y baja el riesgo de OOM en
# VAEDecode, a cambio de un asset de impresión algo más suave: por eso NO viene
# puesto. El arte central y el frente no se tocan: siempre a tamaño de impresión.
_FORGE_EXTRAS_SIZE = int(os.getenv("FORGE_EXTRAS_SIZE", "").strip() or 0) or None

# ══════════════════════════════════════════════════════════════════════════
#  HELPERS EJ-7 — calidad y completitud de metadata e ideas del analyze
# ══════════════════════════════════════════════════════════════════════════

# FIX EJ-7 (mejora 1): el LLM a veces no encuentra el título/autor en el texto
# y devuelve "Desconocido" — en lugar de dejar esos metadatos inútiles (que
# se filtran a la UI y a la web research), se derivan del nombre del archivo.
# Regla: "Tempestades_de_acero_Ernst_Junger.pdf" → título "Tempestades de
# acero", autor "Ernst Junger" (texto tras los últimos 2 segmentos '_', solo
# si parece nombre de persona, i.e. hay >=1 segmento de título antes).
_STOP_MINUSCULA = {"de", "del", "y", "e", "o", "u", "en", "el", "la", "los",
                   "las", "a", "al", "un", "una", "con", "por", "para", "que",
                   "no", "sin", "sobre", "entre", "tras"}

# Fase 2B: los elementos gráficos extra se componen ENCIMA del arte central, así
# que Flux debe devolver un recorte aislado sobre fondo blanco plano y uniforme.
# La quitarre de fondo por umbral (la usada en el worker, porque rembg no cabe en
# el cgroup de 1.5 GB) asume fondo casi blanco y homogéneo: si el prompt pide una
# escena, las esquinas varían de color, el umbral no marca nada y el extra acaba
# pegado como un rectángulo opaco sobre la camiseta.
_ISOLATED_SUBJECT = (
    "single subject isolated on a plain pure white background, "
    "studio product cutout, no scenery, no ground, no environment"
)


def _trend_section_de(trend_key):
    """La sección de tendencia armada, o cadena vacía si no se puede.

    Import perezoso a propósito: `infrastructure.skills` arrastra más de lo
    que el worker necesita al arrancar. Si el import falla la tendencia se
    pierde, pero el build sigue en vez de morir en el import.
    """
    if not trend_key:
        return ""
    try:
        from infrastructure.skills import build_trend_section
        return build_trend_section(trend_key)
    except Exception:
        return ""


def _scene_fallback(design_id: str, complement_plan: Optional[dict],
                    graphic_assets: Optional[list[dict]]) -> Optional[dict]:
    """SceneGraph mínimo cuando LayerCompositor no llegó a correr.

    El creador necesita capas SIEMPRE para poder mostrar algo y para que la
    IA tenga sobre qué trabajar. Antes de F0, un fallo del compositor dejaba
    la pantalla vacía sin salida; ahora al menos hay un grafo con el arte y
    los extras colocados con la misma geometría que se pintarían.
    """
    try:
        from core.use_cases.layer_compositor import LayerCompositor as _LC
        _short = str(design_id)[:12]
        _lc = _LC.__new__(_LC)
        _sc = _lc.build_scene(
            target_size     = 1024,
            complement_plan = complement_plan,
            graphic_assets  = graphic_assets,
            hero_url        = f"artwork_{_short}.png",
            front_url       = f"front_art_{_short}.png",
            side            = "back",
        )
        return _sc.to_dict()
    except Exception:
        return None


def _publish_live_scene(c, design_id: str, complement_plan: Optional[dict],
                        graphic_assets: Optional[list[dict]],
                        status: str = "generating", done: bool = False,
                        scene: Optional[dict] = None,
                        progress: Optional[int] = None,
                        phase: str = "") -> None:
    """Publica la escena actual en Redis para el canvas en vivo.

    Se llama en los hitos del pipeline (héroe listo, cada extra colocado, fin)
    para que el creador vea el diseño tomar forma SIN esperar al render final.
    Es best-effort: si Redis falla, el pipeline sigue — nunca debe tumbar un
    trabajo de varios minutos por un fallo de telemetría.

    `progress` (0-100) y `phase` (etiqueta legible de lo que está haciendo)
    son lo que mantiene viva la barra: la escena sola cambia una vez por capa,
    y el forjado pasa minutos entre capa y capa.
    """
    port = getattr(c, "live_scene", None)
    if not callable(getattr(port, "publish", None)):
        return
    try:
        payload = scene or _scene_fallback(design_id, complement_plan, graphic_assets)
        # Se publica aunque la escena salga vacía si hay progreso que contar.
        # El `if payload:` de antes ataba el avance del forjado a que el
        # compositor tuviera grafo: si _scene_fallback falla, no se publicaba
        # NADA y la barra se quedaba en 0 durante minutos sin explicación.
        # La escena es una cosa y el avance otra; el front ya distingue.
        if payload or progress is not None or phase:
            port.publish(design_id, payload, status=status, done=done,
                         progress=progress, phase=phase)
    except Exception:
        pass


# Etapas del forjado con su peso en la barra. Los porcentajes NO son lineales
# con el tiempo a propósito: `complement_plan` se lleva casi todo (ahí llama a
# Flux por el arte frontal y por cada extra) y `madways_compositor` también es
# lento porque renderiza la prenda. Repartir parejo haría que la barra avanzara
# a tirones y se quedara clavada justo en lo que más tarda.
_BUILD_STEPS = (
    ("complement_plan",     5,  "Preparando los complementos"),
    ("layer_compositor",   58,  "Armando las capas"),
    ("composition_breakdown", 62, "Creando composición"),
    ("color_profile",      64,  "Midiendo los colores"),
    ("narrative_copy",     69,  "Escribiendo la historia"),
    ("print_svg",          77,  "Preparando el archivo de impresión"),
    ("madways_compositor", 86,  "Renderizando la camiseta"),
    ("version_sin_fondo",  93,  "Recortando el fondo"),
    ("agente_afina",       97,  "Afinando la composición"),
    ("listo",             100,  "Camiseta lista"),
)


def _build_progress(c, design_id: str, step: Optional[str] = None,
                    pct: Optional[int] = None, phase: str = "",
                    scene: Optional[dict] = None) -> None:
    """Deja el forjado a la vista: % en la BD + fase en el canal en vivo.

    Los dos lados se escriben juntos a propósito. La BD es la fuente de verdad
    (sobrevive a que se caiga el canal) y el SSE es lo que se ve al instante
    (sobrevive a que nadie esté mirando la BD). Update de progreso y publicación
    son best-effort por separado: que falle la telemetría NO puede tumbar un build de
    varios minutos, así que los except se tragan el error.
    """
    if pct is None or phase == "":
        for _s, _p, _label in _BUILD_STEPS:
            if _s == step:
                pct, phase = _p, _label
                break
    try:
        if pct is not None:
            c.design_repo.update_progress(design_id, int(pct))
    except Exception:
        pass
    # `scene` va acá y no en una llamada aparte a propósito: publicar el fase
    # y el contenido por separado abre una ventana de un solo publish donde el
    # front ve el progreso sin la imagen (o al revés), y el % se pisa con el
    # siguiente publish. Una sola publicación = lo que se ve es lo que hay.
    _publish_live_scene(c, design_id, None, [], status="building",
                        progress=pct, phase=phase, scene=scene)


def _estilizar_titulo(texto: str) -> str:
    palabras = [w for w in texto.split() if w]
    salida = []
    for i, w in enumerate(palabras):
        if i > 0 and w.lower() in _STOP_MINUSCULA:
            salida.append(w.lower())
        else:
            salida.append(w[:1].upper() + w[1:])
    return " ".join(salida)


def _metadata_fallback(analysis, filename: str) -> None:
    """Deriva titulo/autor del filename si el análisis los dejó vacíos/'Desconocido'.

    Defensivo: nunca reemplaza un valor real detectado por el LLM — solo actúa
    cuando titulo/autor están vacíos o son exactamente "Desconocido".
    """
    stem = (filename or "").rsplit(".", 1)[0]
    partes = [p.strip() for p in stem.split("_") if p.strip()]
    if len(partes) >= 3:
        titulo_fb = " ".join(partes[:-2])
        autor_fb  = " ".join(partes[-2:])
    elif len(partes) == 2:
        # "libro_prueba" → título completo, sin autor (no parece nombre)
        titulo_fb, autor_fb = " ".join(partes), ""
    else:
        titulo_fb, autor_fb = " ".join(partes), "" if partes else ""

    titulo_actual = (getattr(analysis, "titulo", "") or "").strip()
    autor_actual  = (getattr(analysis, "autor",  "") or "").strip()
    if (not titulo_actual or titulo_actual == "Desconocido") and titulo_fb:
        analysis.titulo = _estilizar_titulo(titulo_fb)
        L.info(f"FIX-EJ7 metadata: título derivado del filename → '{analysis.titulo}'")
    if (not autor_actual or autor_actual == "Desconocido") and autor_fb:
        # Solo confiar si la cola parece nombre propio (>=2 segmentos con
        # iniciales mayúsculas era la norma al venir de '_'); evitamos tonterías
        # del tipo autor="Libro Prueba" cuando el archivo se llama así.
        if len(autor_fb.split()) >= 2:
            analysis.autor = autor_fb
            L.info(f"FIX-EJ7 metadata: autor derivado del filename → '{analysis.autor}'")


# FIX EJ-7 (mejora 2): validación post-parse de las ideas del ANALYZE.
# El dedup interno de generate_ideas (infra/ollama, `_dedupe_ideas`) tiene un
# guarda de cantidad mínima que puede dejar pasar duplicados exactos, y no
# valida longitud de prompt. Acá se aplica EL MISMO criterio de dedup
# (nombre normalizado + solapamiento de elemento_central) más una barra de
# prompt mínimo, descartando con aviso para no entregar a la UI ideas que el
# modelo repitió o escribió en 25-50 palabras (le faltan composición/detalle).
# _LOCALES_DEBILES se importa de core.use_cases.idea_score (única fuente).


def _central_overlap(a: str, b: str) -> float:
    ta = set(a.lower().split())
    tb = set(b.lower().split())
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / min(len(ta), len(tb))


def _prune_analyze_ideas(ideas: list, min_prompt_words: int = 60,
                         existing_ideas: list | None = None) -> list:
    """Dedup (nombre exacto + elemento_central solapado) y barra de prompt mínimo.

    Replica el mismo criterio de `_dedupe_ideas` (infra/ollama) pero sobre
    objetos DesignIdea ya parseados, y SIN el guarda de cantidad mínima que
    dejaba pasar duplicados exactos en el analyze. Descarta con aviso en log.

    v74: `existing_ideas` permite dedup contra el HISTÓRICO del libro, no solo
    contra el lote nuevo — en more-ideas el modelo reciclaba conceptos entre
    lotes (mismo elemento_central con distinto nombre) y se guardaban dos
    "Puerta Secreto" conceptualmente iguales. Es el mismo criterio de
    elemento_central solapado pero mirando la lista de ideas ya persistidas.
    """
    if not ideas:
        return ideas
    aceptadas = []
    vistos_nombres = set()
    # v74: nombres y centros ya existentes en el libro contra los que dedupear
    centros_previos: list[str] = []
    vistos_previos:  set[str]  = set()
    if existing_ideas:
        for ok in existing_ideas:
            on = (getattr(ok, "nombre", "") or "").strip()
            if on:
                vistos_previos.add(" ".join(on.lower().split()))
            oc = (getattr(ok, "elemento_central", "") or "").strip()
            if oc and len(oc.split()) >= 3:
                centros_previos.append(oc)
    for idea in ideas:
        nombre = (getattr(idea, "nombre", "") or "").strip()
        clave  = " ".join(nombre.lower().split())
        prompt_len = len((getattr(idea, "prompt_en", "") or "").split())

        # 1) Duplicado exacto de nombre normalizado → descartar el segundo+
        if clave in vistos_nombres or (clave and clave in vistos_previos):
            origen = "lote" if clave in vistos_nombres else "libro"
            L.warn(f"Prune-EJ7: idea duplicada (nombre igual, {origen}) descartada → '{nombre}'")
            continue
        # 1b) Duplicado por elemento_central muy solapado (mismo concepto,
        #     nombre distinto) → descartar también, contra el lote y el histórico
        centro = (getattr(idea, "elemento_central", "") or "").strip()
        centro_repetido = False
        if len(centro.split()) >= 3:
            for oc in (oc for ok in aceptadas
                       if (oc := (getattr(ok, "elemento_central", "") or "").strip())):
                if _central_overlap(centro, oc) >= 0.7:
                    centro_repetido = True
                    break
            if not centro_repetido:
                for oc in centros_previos:
                    if _central_overlap(centro, oc) >= 0.7:
                        centro_repetido = True
                        break
        if centro_repetido:
            L.warn(f"Prune-EJ7: idea duplicada (elemento_central solapado) descartada → '{nombre}'")
            continue

        # 2) Nombre genérico == su propio tipo (ej: "botánica narrativa con…"):
        #    el naming guide prohibe nombrar la idea como la categoría
        tipo = (getattr(idea, "tipo", "") or "").strip().lower()
        if clave.split()[0] in _LOCALES_DEBILES or (tipo and clave.startswith(tipo)):
            L.warn(f"Prune-EJ7: idea genérica (nombre=su propio tipo) descartada → '{nombre}'")
            continue

        # 3) Prompt corto (<min_prompt_words palabras) → no cumple la barra
        if prompt_len < min_prompt_words:
            L.warn(f"Prune-EJ7: prompt corto ({prompt_len} palabras < {min_prompt_words}) "
                   f"descartado → '{nombre}'")
            continue

        vistos_nombres.add(clave)
        aceptadas.append(idea)

    if not aceptadas:
        # Ninguna idea pasó la barra (p. ej. modelo local degradado): no devolver
        # el lote al completo con basura de 20 palabras; conservar hasta 4 con el
        # prompt más largo como última red para que la UI no quede vacía.
        if existing_ideas:
            # v74: si ya hay ideas en el libro, no repetir el fallback de 4 —
            # la UI no está vacía, mejor no guardar duplicados/basura. Solo
            # repescar las 2 de prompt más largo si además no chocan contra
            # el histórico (red de seguridad mínima).
            repesca = sorted(
                (i for i in ideas if not _choca_historico(i, vistos_previos, centros_previos)),
                key=lambda i: len((getattr(i, "prompt_en", "") or "").split()),
                reverse=True,
            )[:2]
            L.warn(f"Prune-EJ7: ninguna pasó la barra ({len(ideas)} crudas) — "
                   f"histórico presente, repescando {len(repesca)} sin colisión")
            return repesca
        mejores = sorted(ideas,
                         key=lambda i: len((getattr(i, "prompt_en", "") or "").split()),
                         reverse=True)[:4]
        L.warn(f"Prune-EJ7: ninguna pasó la barra — conservando {len(mejores)} de prompt más largo")
        return mejores
    if len(aceptadas) < 4:
        L.warn(f"Prune-EJ7: solo {len(aceptadas)} ideas válidas de {len(ideas)} — "
               f"devolviendo las válidas (sin relajar dedup)")

    L.info(f"Prune-EJ7: {len(ideas)} ideas crudas → {len(aceptadas)} tras dedup+barra")
    return aceptadas


def _choca_historico(idea, vistos_previos: set, centros_previos: list) -> bool:
    """True si la idea vuelve a chocar contra el histórico del libro."""
    nombre = (getattr(idea, "nombre", "") or "").strip()
    clave  = " ".join(nombre.lower().split())
    if clave and clave in vistos_previos:
        return True
    centro = (getattr(idea, "elemento_central", "") or "").strip()
    if len(centro.split()) < 3:
        return False
    return any(_central_overlap(centro, oc) >= 0.7 for oc in centros_previos)

# ── Imports del backend ───────────────────────────────────────────────────
from container import get_worker_container as get_container
from config import settings
from core.domain.entities import BookStatus, DesignStatus, GpuOwner, JobType

# ── Configuracion ─────────────────────────────────────────────────────────
OLLAMA_URL   = os.getenv("OLLAMA_LOCAL_URL", "http://ollama:11434")
COMFYUI_URL  = os.getenv("COMFYUI_URL",      "http://comfyui:18188")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL",     "llama3.1:8b")

# v72 — robustez del análisis: reintento único con backoff y rescate de
# libros atascados en analyzing (el job murió y su key Redis expiró).
_ANALYZE_RETRYABLE = (
    httpx.ReadTimeout,
    httpx.ConnectError,
    httpx.RemoteProtocolError,
    httpx.TimeoutException,
    asyncio.TimeoutError,
)
_ANALYZE_RETRY_BACKOFF_S = 45.0
# jobs ANALYZE que ya se reintentaron una vez (1 solo retry por proceso)
_analyze_retried: set[str] = set()

# Estados "en proceso" que pueden quedar huérfanos (job perdido + key expirada)
_STUCK_STATUSES = {s.value for s in (
    BookStatus.QUEUED, BookStatus.EXTRACTING,
    BookStatus.ANALYZING, BookStatus.GENERATING_IDEAS,
)}
# AWAITING_APPROVAL NO va acá a propósito: es un estado de reposo legítimo
# (el render terminó y espera a la persona), no un job muerto.
# BUILDING sí va: si el worker murió a mitad del forge, el diseño queda
# esperando un job que ya no existe.
_STUCK_DESIGN_STATUSES = {s.value for s in (
    DesignStatus.QUEUED, DesignStatus.REFINING_PROMPT, DesignStatus.GENERATING,
    DesignStatus.BUILDING,
)}
# un libro recién creado no se toca (evita carreras en el primer arranque)
_STUCK_MIN_AGE_S = 600.0

# v73.3 — maestro de tareas de teacher en background. Las tareas de evaluación
# (Gemini/SelfTeacher) se lanzan como asyncio.create_task SUELTOS: si se quedan
# corriendo cuando arranca el siguiente job (p.ej. una generación Flux), cargan
# Ollama por encima de ComfyUI → RAM duplicada y OOM. Acá se registran para
# drenarlas (esperarlas) ANTES de procesar el siguiente job.
_TEACHER_TASKS: set[asyncio.Task] = set()


def _spawn_teacher(coro) -> asyncio.Task:
    """Lanza una corutina de teacher en background y la registra para drenarla."""
    task = asyncio.create_task(coro)
    _TEACHER_TASKS.add(task)
    task.add_done_callback(_TEACHER_TASKS.discard)
    return task


async def _drain_teacher_tasks() -> None:
    """Espera (con tope) las tareas de teacher pendientes. Debe llamarse al
    inicio del procesamiento de cada job, antes de tocar Ollama o ComfyUI."""
    pending = list(_TEACHER_TASKS)
    if not pending:
        return
    L.info(f"Drenando {len(pending)} tarea(s) de teacher en background del job anterior — esperando...")
    for t in pending:
        try:
            await asyncio.wait_for(t, timeout=120)
        except Exception as _te:
            L.debug(f"  Teacher task finalizada con excepción (no crítico): {_te}")
    _TEACHER_TASKS.clear()

# v73.3 — tipos de job que participan del lock global de pipeline. El worker
# debe refrescar el TTL mientras los procesa y liberar el lock SOLO al
# terminar por completo (done/error). En el reintento transitorio de ANALYZE
# el lock NO se libera: el job se reencola y sigue siendo el mismo pipeline.
_PIPELINE_JOB_TYPES = frozenset({
    JobType.ANALYZE, JobType.MORE_IDEAS,
    JobType.VARIATIONS, JobType.GENERATE,
    JobType.BUILD,
})


# ══════════════════════════════════════════════════════════════════════════
#  HANDLER — ANALYZE
# ══════════════════════════════════════════════════════════════════════════

async def handle_analyze(job, c) -> None:
    book_id  = job.book_id
    job_ctx  = f"job={job.id} book={book_id}"

    # v73: liberar RAM del host si ComfyUI quedó residente de un generate previo
    # antes de que Ollama cargue qwen (evita el congelamiento por swap).
    try:
        await _ensure_comfyui_freed_before_llm("pre-ANALYZE")
    except Exception as _ram_guard_err:
        L.warn(f"Guard RAM pre-ANALYZE falló (no crítico): {_ram_guard_err}")

    # v58.4: session_id explícito por análisis — deja trazabilidad clara de que
    # cada libro arranca una sesión creativa propia, sin relación con análisis
    # anteriores de otros libros. No se persiste como estado compartido en
    # ningún lado; existe solo para logging y para futura auditoría si hace falta.
    import uuid as _uuid_session
    session_id = str(_uuid_session.uuid4())[:8]
    L.phase(f"ANALYZE — {job_ctx} session={session_id}")
    L.info(
        f"Nueva sesión creativa independiente (session={session_id}) — "
        f"sin contexto de análisis previos de otros libros. El few-shot learning "
        f"de Gemini Teacher solo aplicará si existe historial para EL MISMO género "
        f"de este libro específico."
    )

    with L.step("validate_book"):
        book = c.book_repo.find_by_id(book_id)
        if not book:
            L.warn(f"Libro {book_id} no encontrado en DB — descartando job")
            return
        L.ok(f"Libro encontrado: id={book_id} filename={book.filename!r}")

    try:
        # ── Paso 1: extraer texto del PDF/EPUB ───────────────────────────
        with L.step("extract_text"):
            c.book_repo.update_status(book_id, BookStatus.EXTRACTING, progress=10)
            L.info(f"Extrayendo texto de: {getattr(book, 'path', '?')}")
            t0   = time.monotonic()
            text = c.storage.read_file(book.path)
            elapsed = time.monotonic() - t0
            L.ok(f"Texto extraido: {len(text):,} caracteres en {elapsed:.2f}s")

        # ── Paso 2-B: consultar caché SHA-256 (FIX BUG-NEW-13) ───────────
        content_hash = None
        cache_hit    = False
        analysis     = None   # FIX: inicializar para evitar NameError si caché falla
        ideas        = []     # FIX: inicializar para evitar NameError en web_research/stats
        try:
            raw_bytes    = __import__("pathlib").Path(book.path).read_bytes()
            content_hash = c.cache_repo.compute_hash(raw_bytes)
            # BUG-9 FIX: usar wrapper sync (set_content_hash, no set_content_hash_async)
            # El WorkerContainer usa un loop dedicado de background para Postgres.
            # Llamar a *_async directamente desde el loop del worker causaría
            # "Task attached to a different loop" — siempre usar métodos sync en el worker.
            c.book_repo.set_content_hash(book_id, content_hash)
            # ALTO-4 FIX: usar wrappers síncronos del repo en lugar de _run_sync_worker manual.
            # AnalysisCacheRepository ahora expone get() y set() síncronos.
            cached_analysis, cached_ideas = c.cache_repo.get(content_hash)
            # v58.1: force_regenerate ignora el caché — útil cuando el usuario
            # sube el mismo libro y quiere ideas/estilos distintos a los anteriores.
            if getattr(job, "force_regenerate", False):
                L.info(f"force_regenerate=True — ignorando caché aunque exista (hash={content_hash[:12]}…)")
            elif cached_analysis and cached_ideas:
                L.ok(f"Caché hit — hash={content_hash[:12]}… — saltando análisis LLM")
                cache_hit = True
                analysis  = cached_analysis
                ideas     = cached_ideas
        except Exception as _ce:
            L.warn(f"Caché lookup falló (no crítico): {_ce}")

        # ── FIX EJ-7 (mejora 1): metadatos defensivos ─────────────────────
        # Si el LLM no encontró título/autor (vacío o "Desconocido"), derivarlos
        # del filename ANTES de usarlos en web_research / ideas / save, para no
        # propagar "Desconocido" a la UI ni a los prompts.
        if analysis is not None:
            _metadata_fallback(analysis, getattr(book, "filename", ""))

        # ── Paso 3: analizar con LLM ──────────────────────────────────────
        if not cache_hit:
            with L.step("llm_analyze"):
                c.book_repo.update_status(book_id, BookStatus.ANALYZING, progress=30)
                L.info(f"Enviando {len(text):,} chars a Ollama para analisis...")
                t0 = time.monotonic()

                def _on_chunk_progress(done: int, total: int) -> None:
                    # v59: la lectura ahora toma varios fragmentos — mapear
                    # el avance real a la franja 30-60% en vez de un salto
                    # fijo, para que el usuario vea que sí está progresando
                    # durante los libros largos (que ahora toman más tiempo
                    # porque se leen de verdad, no solo los primeros 10k chars).
                    pct = 30 + int(30 * done / max(total, 1))
                try:
                    _publish_live_scene(c, design_id, None, [], status="error", done=True)
                except Exception:
                    pass

                analysis = await c.llm.analyze_book(text, progress_callback=_on_chunk_progress)
                elapsed  = time.monotonic() - t0
                L.ok(f"Analisis completado en {elapsed:.2f}s "
                     f"(cobertura={getattr(analysis, 'cobertura_pct', '?')}%  "
                     f"tono_dominante={getattr(analysis, 'tono_dominante', '?')!r})")
                L.debug(f"  titulo={getattr(analysis, 'titulo', '?')!r}  "
                        f"temas={getattr(analysis, 'temas', [])[:3]}  "
                        f"mood={getattr(analysis, 'mood', '?')!r}")

                # v58.7 — Capa A: detectar intensidad ANTES de elegir profesor.
                # Este es el primer punto del pipeline donde se puede detectar
                # — el resultado se reutiliza más abajo para ideas/composición/
                # combinación dentro de esta misma sesión de análisis.
                from infrastructure.gemini import detect_content_intensity as _detect_intensity0
                _intensity0 = _detect_intensity0(
                    genero   = getattr(analysis, "genero", ""),
                    mood     = getattr(analysis, "mood", ""),
                    temas    = getattr(analysis, "temas", []),
                    simbolos = getattr(analysis, "simbolos", []),
                )
                _route_to_gemini_analysis = _intensity0["route_to_gemini"]
                L.info(
                    f"Detección de intensidad (análisis): {_intensity0['intensidad']} — "
                    f"{'Gemini Teacher' if _route_to_gemini_analysis else 'Self Teacher'} "
                    f"— señales: {_intensity0['señales']}"
                )

                # v58.5/v58.7 — Gemini Teacher (o Self Teacher): evaluar calidad
                # de EXTRACCIÓN narrativa en background. Solo se envía metadata
                # ya estructurada (personajes, símbolos, situaciones) — NUNCA
                # el texto crudo del libro.
                try:
                    _analysis_dict_for_teacher = {
                        "personajes":      getattr(analysis, "personajes", []),
                        "simbolos":        getattr(analysis, "simbolos", []),
                        "situaciones":     getattr(analysis, "situaciones", []),
                        "frases_iconicas": getattr(analysis, "frases_iconicas", []),
                    }
                    if _route_to_gemini_analysis:
                        from infrastructure.gemini import get_teacher as _get_gt_analysis
                        _gt_analysis = _get_gt_analysis()
                        if _gt_analysis:
                            _spawn_teacher(_gt_analysis.evaluate_and_teach_analysis(
                                analysis_dict = _analysis_dict_for_teacher,
                                titulo        = getattr(analysis, "titulo", ""),
                                genero        = getattr(analysis, "genero", ""),
                            ))
                            L.info("GeminiTeacher: tarea de evaluación de ANÁLISIS lanzada en background")
                    else:
                        from infrastructure.self_teacher import get_self_teacher as _get_st_analysis
                        _st_analysis = _get_st_analysis()
                        if _st_analysis:
                            _spawn_teacher(_st_analysis.evaluate_and_teach_analysis_self(
                                analysis_dict = _analysis_dict_for_teacher,
                                titulo        = getattr(analysis, "titulo", ""),
                                genero        = getattr(analysis, "genero", ""),
                                chat_fn       = c.llm._chat,
                            ))
                            L.info("SelfTeacher: tarea de evaluación de ANÁLISIS lanzada en background (sin Gemini)")
                except Exception as _gta_err:
                    L.debug(f"Teacher analysis evaluation setup falló (no crítico): {_gta_err}")
        else:
            # cache hit: actualizar status a GENERATING_IDEAS para completar el flujo
            c.book_repo.update_status(book_id, BookStatus.GENERATING_IDEAS, progress=65)

        # ── Paso 4-A: web research (siempre, incluso en cache_hit sin research) ──
        # FIX-RESEARCH: enriquecer análisis con contexto cultural real de internet.
        with L.step("web_research"):
            if analysis is None:
                L.warn("Análisis es None (LLM falló o caché vacío) — saltando web research")
            else:
                _has_research = bool(getattr(analysis, "web_research", None))
                if _has_research:
                    L.ok("Web research ya incluido en el análisis cacheado — saltando")
                else:
                    try:
                        from infrastructure.web_research import research_book as _research_book
                        L.info(
                            f"Iniciando web research para '{analysis.titulo}' "
                            f"por '{analysis.autor}'…"
                        )
                        # FIX v58: ejecutar research_book y research_design_trends en paralelo
                        # research_design_trends busca tendencias actuales de diseño gráfico
                        # aplicables al género/mood del libro, enriqueciendo el creative brief.
                        from infrastructure.web_research import research_design_trends as _research_trends
                        _research, _trends = await asyncio.gather(
                            _research_book(
                                titulo=analysis.titulo,
                                autor=analysis.autor,
                                genero=getattr(analysis, "genero", ""),
                                epoca=getattr(analysis, "epoca", ""),
                            ),
                            _research_trends(
                                genero=getattr(analysis, "genero", ""),
                                temas=getattr(analysis, "temas", [])[:6],
                                mood=getattr(analysis, "mood", ""),
                            ),
                            return_exceptions=True,
                        )
                        # Manejar excepciones individuales (research es best-effort)
                        if isinstance(_research, Exception):
                            L.warn(f"research_book falló (no crítico): {_research}")
                            _research = None
                        if isinstance(_trends, Exception):
                            L.warn(f"research_design_trends falló (no crítico): {_trends}")
                            _trends = None

                        if _research is not None and not _research.is_empty():
                            # FIX v58: inyectar tendencias de diseño en el research object
                            if _trends and _trends.get("to_prompt"):
                                # Añadir tendencias al campo referencias_viz para que lleguen al LLM
                                _trends_snippet = _trends["to_prompt"]
                                if _trends_snippet not in _research.referencias_viz:
                                    _research.tendencias_diseno = _trends.get("estilos_graficos", []) + _trends.get("composicion", [])
                                    L.info(f"Tendencias de diseño inyectadas: {len(_research.tendencias_diseno)} snippets")
                            analysis.web_research = _research.to_dict()
                            L.ok(
                                f"Web research completado — "
                                f"critica={len(_research.critica_cultural)}  "
                                f"autor={len(_research.contexto_autor)}  "
                                f"arte={len(_research.arte_existente)}  "
                                f"viz={len(_research.referencias_viz)}  "
                                f"tendencias={len(_research.tendencias_diseno)}"  # FIX v58
                            )
                            # Persistir en caché para próximas generaciones
                            if content_hash:
                                try:
                                    _cached_ideas_for_research = ideas if cache_hit else []
                                    c.cache_repo.set(content_hash, analysis, _cached_ideas_for_research)
                                    L.info(f"Web research cacheado — hash={content_hash[:12]}…")
                                except Exception as _cre:
                                    L.warn(f"Cache update con web_research falló (no crítico): {_cre}")
                        else:
                            L.warn("Web research devolvió resultados vacíos — continuando sin él")
                    except Exception as _re:
                        L.warn(f"Web research falló (no crítico, continuando): {_re}")

        # ── Paso 4-B: generar ideas de merch ──────────────────────────────
        with L.step("llm_generate_ideas"):
            c.book_repo.update_status(book_id, BookStatus.GENERATING_IDEAS, progress=65)
            client_brief = getattr(job, "client_brief", None) or getattr(book, "client_brief", None)
            # ── FASE 0: brief estructurado (BriefSpec) viajando en el job ──
            # Aplicación MÍNIMA que no rompe el contrato: n_ideas/mood/tecnicas/
            # vetos se aplican dentro de generate_ideas. angulos/positions/paleta
            # solo se persisten y loguean como pendientes de F2/F3 (sin fallar).
            structured_brief = getattr(job, "brief", None)
            if structured_brief:
                _pd = []
                for _k in ("angulos", "positions", "paleta"):
                    if structured_brief.get(_k):
                        _pd.append(f"{_k}→{'F3' if _k == 'positions' else 'F2'}")
                _applied = [k for k in ("n_ideas", "mood", "tecnicas", "vetos")
                            if structured_brief.get(k)]
                L.info(
                    f"Brief estructurado (F0) detectado en job — aplicando: {_applied or 'ninguno'}; "
                    f"pendiente de Fase 2/3: {_pd or 'ninguno'}"
                )
            if client_brief:
                L.info(f"Brief del cliente detectado ({len(client_brief)} chars) — personalizando ideas...")
            else:
                L.info("Generando 15 ideas creativas de merch con Ollama...")
            t0    = time.monotonic()
            try:
                from core.use_cases.blueprint_integration import build_blueprint as _build_bp
                _live_blueprint = _build_bp(analysis)
                L.info(f"Blueprint generado — modo={_live_blueprint.composition_mode.value}  tono={_live_blueprint.visual_tone.value}")
            except Exception as _bp_err:
                _live_blueprint = None
                L.warn(f"Blueprint no pudo construirse (no crítico): {_bp_err}")

            # ── NarrativeMatrix + PermutationSelector ──────────────────────
            # Genera semillas de permutación cruzada antes de llamar al LLM.
            # Transforma ideas genéricas en composiciones con identidad real.
            _seeds_section: str | None = None
            try:
                from core.use_cases.narrative_matrix import NarrativeMatrix as _NarrMatrix
                from core.use_cases.permutation_selector import PermutationSelector as _PermSel

                _matrix   = _NarrMatrix(analysis)
                _selector = _PermSel()
                _all_seeds = _matrix.build(max_seeds=25)

                if _all_seeds:
                    _selected_seeds = _selector.select(
                        seeds  = _all_seeds,
                        n      = 15,
                        brief  = client_brief or "",
                        run_id = str(book_id),
                    )
                    _seeds_section = _selector.to_prompt_section(
                        seeds   = _selected_seeds,
                        titulo  = getattr(analysis, "titulo", ""),
                        genero  = getattr(analysis, "genero", ""),
                    )
                    L.info(
                        f"NarrativeMatrix: {len(_all_seeds)} semillas candidatas → "
                        f"{len(_selected_seeds)} seleccionadas ({len(_seeds_section)} chars)"
                    )
                else:
                    L.warn("NarrativeMatrix: sin semillas — análisis insuficiente para permutaciones")
            except Exception as _nm_err:
                _seeds_section = None
                L.warn(f"NarrativeMatrix falló (no crítico, continuando sin semillas): {_nm_err}")

            # v58: buscar referencias visuales en internet justo antes de generar ideas.
            # Cada generación obtiene referencias frescas — no son cacheadas.
            _visual_refs_section: str = ""
            try:
                from infrastructure.web_research import research_visual_references as _research_viz
                _visual_refs_section = await _research_viz(
                    titulo   = getattr(analysis, "titulo", ""),
                    autor    = getattr(analysis, "autor", ""),
                    temas    = getattr(analysis, "temas",    [])[:6],
                    genero   = getattr(analysis, "genero",   ""),
                    mood     = getattr(analysis, "mood",     ""),
                    simbolos = getattr(analysis, "simbolos", [])[:4],
                )
                if _visual_refs_section:
                    L.info(f"Referencias visuales obtenidas ({len(_visual_refs_section)} chars) — inyectando en generate_ideas")
                else:
                    L.info("research_visual_references: sin resultados útiles — continuando sin ellas")
            except Exception as _viz_err:
                L.warn(f"research_visual_references falló (no crítico): {_viz_err}")

            # Inyectar referencias visuales en el narrative_seeds_section
            # (ya que generate_ideas lo pasa directamente al prompt)
            _combined_seeds = "\n\n".join(filter(None, [_seeds_section, _visual_refs_section]))

            # v58.4: log explícito del aislamiento de sesión — el few-shot learning
            # de Gemini Teacher (si existe) SOLO aplicará para el género normalizado
            # de ESTE libro. Sin contaminación cruzada con géneros distintos.
            _genero_log = getattr(analysis, "genero", "") or "(sin género detectado)"
            L.info(
                f"session={session_id} — generando ideas para género='{_genero_log}' "
                f"— few-shots (si existen) se filtran estrictamente por este género"
            )

            # Cerebro técnico v1: matchear el análisis del libro contra la
            # documentación técnica subida (estampado, color, prendas…) y
            # inyectar la directiva de VIABILIDAD DE PRODUCCIÓN en las ideas.
            # No usa LLM: es scoring determinista sobre el index.json.
            _technical_section_ideas: str = ""
            try:
                from infrastructure.technical_brain import get_technical_section_for_analysis
                _analysis_dict = (
                    dataclasses.asdict(analysis)
                    if hasattr(analysis, "__dataclass_fields__")
                    else {}
                )
                _technical_section_ideas = get_technical_section_for_analysis(_analysis_dict)
                if _technical_section_ideas:
                    L.info(f"Cerebro técnico: directiva de producción para IDEAS "
                           f"({len(_technical_section_ideas)} chars)")
            except Exception as _te:
                L.warn(f"Cerebro técnico (ideas) falló (no crítico): {_te}")

            # v72: cache hit completo → reutilizar LAS IDEAS cacheadas y saltar
            # el LLM. Antes el caché solo ahorraba el análisis, pero generate_ideas
            # se re-ejecutaba siempre (~20 min). El frontend llama con
            # force_regenerate=true por defecto (ideas frescas), así que este
            # tramo SOLO aplica a flujos con force=false: subidas duplicadas,
            # recovery de libros colgados, scripts. Reusa el resultado textual.
            if cache_hit and ideas:
                L.ok(
                    f"Cache hit COMPLETO — reutilizando {len(ideas)} ideas del hash "
                    f"(force_regenerate=false) — sin llamada LLM"
                )
            else:
                ideas = await c.llm.generate_ideas(
                    analysis,
                    client_brief           = client_brief,
                    blueprint              = _live_blueprint,
                    narrative_seeds_section= _combined_seeds or None,
                    technical_section      = _technical_section_ideas or None,
                    brief                  = structured_brief,  # FASE 0: brief estructurado
                )

            # v58.6 — CAPA A: detección de intensidad ANTES de decidir el
            # profesor a usar. Esto se ejecuta siempre (es local, sin red),
            # y determina si esta sesión rutea a Gemini Teacher (normal) o
            # a Self Teacher (contenido que Gemini bloquearía de todos modos).
            from infrastructure.gemini import detect_content_intensity as _detect_intensity
            _intensity = _detect_intensity(
                genero   = getattr(analysis, "genero", ""),
                mood     = getattr(analysis, "mood", ""),
                temas    = getattr(analysis, "temas", []),
                simbolos = getattr(analysis, "simbolos", []),
            )
            _route_to_gemini = _intensity["route_to_gemini"]
            L.info(
                f"Detección de intensidad: {_intensity['intensidad']} — "
                f"{'Gemini Teacher' if _route_to_gemini else 'Self Teacher (Ollama auto-crítica)'} "
                f"— señales: {_intensity['señales']}"
            )

            # v58 — Gemini Teacher (o Self Teacher, según ruteo): evaluar ideas
            # en background (non-blocking). Si detecta baja calidad, genera
            # ejemplos ideales que mejorarán las próximas generaciones.
            # No afecta latencia — ambos corren como asyncio.create_task.
            if ideas:
                try:
                    import json as _json
                    _ideas_json = _json.dumps(
                        [{"nombre": i.nombre, "tipo": i.tipo,
                          "descripcion": i.descripcion,
                          "prompt_en": getattr(i, "prompt_en", "")[:200]}
                         for i in ideas[:5]],
                        ensure_ascii=False
                    )

                    if _route_to_gemini:
                        from infrastructure.gemini import get_teacher as _get_gt
                        _gt = _get_gt()
                        if _gt and _gt._db._path.parent.exists():
                            _spawn_teacher(_gt.evaluate_and_teach_ideas(
                                ideas_json = _ideas_json,
                                genero     = getattr(analysis, "genero", ""),
                                mood       = getattr(analysis, "mood", ""),
                                titulo     = getattr(analysis, "titulo", ""),
                                local_chat_fn = c.llm._chat,  # F4: fallback local ante 429/timeout
                            ))
                            L.info("GeminiTeacher: tarea de evaluación lanzada en background")
                    else:
                        # v58.6 — Capa B: contenido de intensidad alta, Ollama
                        # se autoevalúa sin pasar por ningún filtro externo.
                        from infrastructure.self_teacher import get_self_teacher as _get_st
                        _st = _get_st()
                        if _st:
                            _spawn_teacher(_st.evaluate_and_teach_ideas_self(
                                ideas_json = _ideas_json,
                                genero     = getattr(analysis, "genero", ""),
                                mood       = getattr(analysis, "mood", ""),
                                titulo     = getattr(analysis, "titulo", ""),
                                chat_fn    = c.llm._chat,
                            ))
                            L.info("SelfTeacher: tarea de auto-evaluación lanzada en background (sin Gemini)")
                except Exception as _gte_route:
                    L.debug(f"Teacher routing setup falló (no crítico): {_gte_route}")

            # v58.7: composición y combinación ahora también rutean entre
            # Gemini Teacher y Self Teacher, igual que ideas y refine —
            # consistencia completa del sistema de 3 capas en todos los
            # puntos donde se evalúa contenido potencialmente sensible.
            if ideas:
                try:
                    # v58.3: evaluar específicamente el campo "composicion" —
                    # el usuario reportó que Ollama es bueno en concepto pero
                    # vago describiendo distribución espacial. Tarea separada
                    # porque el criterio de evaluación es distinto (proporciones,
                    # jerarquía visual) al de las ideas en general.
                    _comp_data = [
                        {"nombre": i.nombre, "tipo": i.tipo, "composicion": getattr(i, "composicion", "")}
                        for i in ideas[:8] if getattr(i, "composicion", "")
                    ]

                    if _comp_data:
                        if _route_to_gemini:
                            from infrastructure.gemini import get_teacher as _get_gt
                            _gt = _get_gt()
                            if _gt and _gt._db._path.parent.exists():
                                _spawn_teacher(_gt.evaluate_and_teach_composition(
                                    ideas_with_composicion = _comp_data,
                                    genero                 = getattr(analysis, "genero", ""),
                                    titulo                 = getattr(analysis, "titulo", ""),
                                ))
                                L.info("GeminiTeacher: tarea de evaluación de COMPOSICIÓN lanzada en background")
                        else:
                            from infrastructure.self_teacher import get_self_teacher as _get_st_comp
                            _st_comp = _get_st_comp()
                            if _st_comp:
                                _spawn_teacher(_st_comp.evaluate_and_teach_composition_self(
                                    ideas_with_composicion = _comp_data,
                                    genero                 = getattr(analysis, "genero", ""),
                                    titulo                 = getattr(analysis, "titulo", ""),
                                    chat_fn                = c.llm._chat,
                                ))
                                L.info("SelfTeacher: tarea de evaluación de COMPOSICIÓN lanzada en background (sin Gemini)")

                    # v58.5: evaluar combinación de elementos narrativos —
                    # "cómo el prompt combina personaje+símbolo+situación
                    # del libro" que el usuario pidió enseñar explícitamente.
                    # Solo se evalúan 2 ideas representativas del lote (no las
                    # 8) — evaluar todas sería redundante y más costo de API
                    # sin ganancia real de señal.
                    if _route_to_gemini:
                        from infrastructure.gemini import get_teacher as _get_gt_combo
                        _gt_combo = _get_gt_combo()
                        if _gt_combo:
                            for _idea_sample in ideas[:2]:
                                if getattr(_idea_sample, "fuente_narrativa", "") and getattr(_idea_sample, "elemento_central", ""):
                                    _spawn_teacher(_gt_combo.evaluate_and_teach_combinations(
                                        idea_nombre      = _idea_sample.nombre,
                                        fuente_narrativa = _idea_sample.fuente_narrativa,
                                        elemento_central = _idea_sample.elemento_central,
                                        genero           = getattr(analysis, "genero", ""),
                                        titulo           = getattr(analysis, "titulo", ""),
                                    ))
                            L.info("GeminiTeacher: tareas de evaluación de COMBINACIÓN lanzadas en background")
                    else:
                        from infrastructure.self_teacher import get_self_teacher as _get_st_combo
                        _st_combo = _get_st_combo()
                        if _st_combo:
                            for _idea_sample in ideas[:2]:
                                if getattr(_idea_sample, "fuente_narrativa", "") and getattr(_idea_sample, "elemento_central", ""):
                                    _spawn_teacher(_st_combo.evaluate_and_teach_combinations_self(
                                        idea_nombre      = _idea_sample.nombre,
                                        fuente_narrativa = _idea_sample.fuente_narrativa,
                                        elemento_central = _idea_sample.elemento_central,
                                        genero           = getattr(analysis, "genero", ""),
                                        titulo           = getattr(analysis, "titulo", ""),
                                        chat_fn          = c.llm._chat,
                                    ))
                            L.info("SelfTeacher: tareas de evaluación de COMBINACIÓN lanzadas en background (sin Gemini)")
                except Exception as _gte:
                    L.debug(f"Teacher background task setup: {_gte}")
            elapsed = time.monotonic() - t0
            L.ok(f"{len(ideas)} ideas generadas en {elapsed:.2f}s")
            if not ideas:
                raise RuntimeError(
                    "Ollama devolvio 0 ideas — respuesta JSON truncada o vacia. "
                    "Intenta de nuevo; si persiste, usa un libro mas corto."
                )
            for idx, idea in enumerate(ideas[:3]):
                L.debug(f"  idea[{idx}]: nombre={idea.nombre!r}  tipo={idea.tipo!r}")

            # Guardar en caché (incluye el web_research recién obtenido)
            if content_hash:
                try:
                    c.cache_repo.set(content_hash, analysis, ideas)
                    L.ok(f"Caché guardada — hash={content_hash[:12]}…")
                except Exception as _cs:
                    L.warn(f"Caché write falló (no crítico): {_cs}")

        # ── Paso 5: guardar en DB ─────────────────────────────────────────
        with L.step("save_analysis"):
            # FIX EJ-7 (mejora 2): saneamiento de la salida de ideas ANTES de
            # persistir — dedup de nombres y elemento_central solapado, barra de
            # prompt >= 60 palabras, y descarte con aviso en log. Cubre a los
            # libros ya cacheados y a los recién generados.
            # FIX EJ-7.1: repasar metadatos ANTES de persistir (el llm_analyze
            # pudo volver a escribir titulo/autor="Desconocido" tras el primer
            # fallback de la línea 269).
            try:
                if analysis is not None:
                    _metadata_fallback(analysis, getattr(book, "filename", ""))
            except Exception as _mf:
                L.warn(f"Metadata fallback post-llm falló (no crítico): {_mf}")
            ideas = _prune_analyze_ideas(ideas) if ideas else ideas
            c.book_repo.update_analysis(book_id, analysis, ideas)
            L.ok(f"Analisis guardado en DB — book_id={book_id}  ideas={len(ideas)}")

        # ── Paso 6: trackear ideas en estadísticas ─────────────────────────
        try:
            import redis as _redis_lib
            _r = _redis_lib.from_url(REDIS_URL, decode_responses=True,
                                     socket_connect_timeout=3, socket_timeout=5)
            pipe = _r.pipeline()
            for idea in ideas:
                nombre = getattr(idea, "nombre", "") or ""
                tipo   = getattr(idea, "tipo",   "") or ""
                if nombre:
                    pipe.zincrby("stats:ideas:generated", 1, nombre)
                if tipo:
                    pipe.hincrby("stats:ideas:types:generated", tipo, 1)
            pipe.incrby("stats:ideas:total_generated", len(ideas))
            pipe.execute()
            L.debug(f"Stats: {len(ideas)} ideas trackeadas en Redis")
        except Exception as _stats_err:
            L.warn(f"Stats tracking falló (no crítico): {_stats_err}")

    except Exception as e:
        L.error(f"ERROR en ANALYZE book={book_id}: {type(e).__name__}: {e}", exc=e)
        try:
            c.book_repo.update_error(book_id, str(e))
        except Exception as db_err:
            L.error(f"  Ademas fallo update_error en DB: {db_err}")
        # FIX v38-ALTO: re-lanzar para que el loop principal incremente jobs_failed
        raise
    finally:
        # La liberación de VRAM ahora la decide el orquestador (solo swapea
        # cuando el próximo lote en cola necesita el otro modelo) — acá solo
        # queda marcar el status como idle para el panel de monitoreo.
        try:
            await c.gpu_state.set_idle()
        except Exception:
            pass


# ══════════════════════════════════════════════════════════════════════════
#  HANDLER — GENERATE
# ══════════════════════════════════════════════════════════════════════════


async def handle_more_ideas(job, c) -> None:
    """Genera un nuevo lote de 15 ideas adicionales sobre el mismo libro analizado."""
    book_id = job.book_id
    job_ctx = f"job={job.id} book={book_id}"

    try:
        await _ensure_comfyui_freed_before_llm("pre-MORE_IDEAS")
    except Exception as _ram_guard_err:
        L.warn(f"Guard RAM pre-MORE_IDEAS falló (no crítico): {_ram_guard_err}")

    L.phase(f"MORE_IDEAS — {job_ctx}")

    with L.step("validate_book"):
        book = c.book_repo.find_by_id(book_id)
        if not book or not book.analysis:
            L.warn(f"Libro {book_id} no encontrado o sin análisis — descartando job")
            return

    try:
        with L.step("llm_more_ideas"):
            client_brief = getattr(job, "client_brief", None)
            existing_names = [i.nombre for i in book.ideas]
            # Modificamos el brief para forzar ideas diferentes
            avoid_note = (
                f"\n\nIMPORTANTE: Ya existen {len(book.ideas)} ideas generadas. "
                f"Crea ideas COMPLETAMENTE DIFERENTES y originales. "
                f"Evita estos nombres y conceptos ya usados: {', '.join(existing_names[:10])}."
            )
            combined_brief = ((client_brief or "") + avoid_note).strip()
            L.info(f"Generando 15 ideas adicionales (total actual: {len(book.ideas)})...")
            t0 = time.monotonic()
            try:
                from core.use_cases.blueprint_integration import build_blueprint as _build_bp2
                _live_blueprint2 = _build_bp2(book.analysis)
            except Exception:
                _live_blueprint2 = None

            # Regenerar semillas con rotación distinta (run_id con sufijo para diversidad)
            _seeds_section2: str | None = None
            try:
                from core.use_cases.narrative_matrix import NarrativeMatrix as _NM2
                from core.use_cases.permutation_selector import PermutationSelector as _PS2
                _m2 = _NM2(book.analysis)
                _s2 = _PS2()
                _all2 = _m2.build(max_seeds=25)
                if _all2:
                    _sel2 = _s2.select(
                        seeds  = _all2,
                        n      = 15,
                        brief  = combined_brief,
                        run_id = f"{book_id}_more",  # run_id diferente → semillas rotadas
                    )
                    _seeds_section2 = _s2.to_prompt_section(
                        seeds   = _sel2,
                        titulo  = getattr(book.analysis, "titulo", ""),
                        genero  = getattr(book.analysis, "genero", ""),
                    )
                    L.info(f"NarrativeMatrix (more_ideas): {len(_sel2)} semillas rotadas")
            except Exception as _nm2_err:
                L.warn(f"NarrativeMatrix (more_ideas) falló (no crítico): {_nm2_err}")

            # Cerebro técnico v1: misma directiva de producción que en ANALYZE.
            _technical_section_more: str = ""
            try:
                from infrastructure.technical_brain import get_technical_section_for_analysis
                _analysis_dict2 = (
                    dataclasses.asdict(book.analysis)
                    if hasattr(book.analysis, "__dataclass_fields__")
                    else {}
                )
                _technical_section_more = get_technical_section_for_analysis(_analysis_dict2)
                if _technical_section_more:
                    L.info(f"Cerebro técnico: directiva de producción para MORE_IDEAS "
                           f"({len(_technical_section_more)} chars)")
            except Exception as _te2:
                L.warn(f"Cerebro técnico (more_ideas) falló (no crítico): {_te2}")

            new_ideas = await c.llm.generate_ideas(
                book.analysis,
                client_brief            = combined_brief,
                blueprint               = _live_blueprint2,
                narrative_seeds_section = _seeds_section2,
                technical_section       = _technical_section_more or None,
            )
            elapsed = time.monotonic() - t0
            L.ok(f"{len(new_ideas)} ideas nuevas generadas en {elapsed:.2f}s")
            if not new_ideas:
                raise RuntimeError("Ollama devolvió 0 ideas adicionales")

        with L.step("save_more_ideas"):
            # FIX EJ-7 (mejora 2): mismo saneamiento que en ANALYZE — dedup +
            # barra de prompt antes de agregar al libro.
            # v74: para more-ideas la barra baja de 60 a 40 (el prompt_en de la
            # semilla no va directo a Flux: pasa por refine_prompt que lo
            # expande a 80+), y se dedupea contra las ideas YA en el libro,
            # que era donde el modelo reciclaba conceptos entre lotes.
            # v75: la barra baja de 40 a 25 — en producción el 7B colapsa el
            # prompt_en a una mediana de ~26 palabras (medido: 421 descartes
            # por "prompt corto" en more-ideas, pico en 24-32), y el 60% de
            # esos descartes están en 25-39 palabras: semillas completas que
            # refine_prompt expande igual a 80+. Bajar la barra rescata ~252
            # ideas/lote sin coste de tiempo ni relajar el dedup histórico.
            new_ideas = _prune_analyze_ideas(
                new_ideas,
                min_prompt_words = 25,
                existing_ideas   = book.ideas,
            ) if new_ideas else new_ideas
            c.book_repo.append_ideas(book_id, new_ideas)
            L.ok(f"Ideas adicionales guardadas — total ahora: {len(book.ideas) + len(new_ideas)}")

        # Trackear en stats
        try:
            import redis as redis_lib, os
            r = redis_lib.from_url(os.getenv("REDIS_URL", "redis://redis:6379"), decode_responses=True)
            pipe = r.pipeline()
            for idea in new_ideas:
                nombre = getattr(idea, "nombre", "")
                tipo   = getattr(idea, "tipo", "")
                if nombre:
                    pipe.zincrby("stats:ideas:generated", 1, nombre)
                if tipo:
                    pipe.hincrby("stats:ideas:types:generated", tipo, 1)
            pipe.incrby("stats:ideas:total_generated", len(new_ideas))
            pipe.execute()
        except Exception:
            pass

        L.ok(f"MORE_IDEAS completado — {job_ctx}")

    except Exception as e:
        L.error(f"ERROR en handle_more_ideas: {type(e).__name__}: {e}", exc=e)
        # FIX v38-ALTO: re-lanzar para que el loop principal incremente jobs_failed
        raise
    finally:
        # La liberación de VRAM ahora la decide el orquestador — acá solo
        # queda marcar el status como idle para el panel de monitoreo.
        try:
            await c.gpu_state.set_idle()
        except Exception:
            pass


async def handle_variations(job, c) -> None:
    """
    v58.2: genera N variaciones de EJECUCIÓN visual de una idea ya elegida
    por el usuario. El concepto narrativo se mantiene — cambia la técnica,
    el encuadre, el nivel de abstracción y la paleta.
    """
    book_id     = job.book_id
    idea_index  = getattr(job, "source_idea_index", None)
    n_variations = getattr(job, "n_variations", 3) or 3
    job_ctx     = f"job={job.id} book={book_id} idea_index={idea_index}"

    try:
        await _ensure_comfyui_freed_before_llm("pre-VARIATIONS")
    except Exception as _ram_guard_err:
        L.warn(f"Guard RAM pre-VARIATIONS falló (no crítico): {_ram_guard_err}")

    L.phase(f"VARIATIONS — {job_ctx}")

    with L.step("validate_book_and_idea"):
        book = c.book_repo.find_by_id(book_id)
        if not book or not book.analysis:
            L.warn(f"Libro {book_id} no encontrado o sin análisis — descartando job")
            return
        if idea_index is None or not (0 <= idea_index < len(book.ideas)):
            L.warn(f"idea_index inválido ({idea_index}) para {len(book.ideas)} ideas — descartando job")
            return
        source_idea = book.ideas[idea_index]
        L.ok(f"Idea base: '{source_idea.nombre}' (tipo={source_idea.tipo})")

    try:
        with L.step("llm_generate_variations"):
            t0 = time.monotonic()
            new_variations = await c.llm.generate_variations(
                source_idea    = source_idea,
                n              = n_variations,
                genero         = getattr(book.analysis, "genero", ""),
                mood           = getattr(book.analysis, "mood", ""),
                tono_dominante = getattr(book.analysis, "tono_dominante", ""),
            )
            elapsed = time.monotonic() - t0
            L.ok(f"{len(new_variations)} variaciones generadas en {elapsed:.2f}s")
            if not new_variations:
                raise RuntimeError("Ollama devolvió 0 variaciones")

            # v58.2 — Gemini Teacher: evaluar variaciones en background (igual que ideas normales)
            try:
                from infrastructure.gemini import get_teacher as _get_gt_var
                _gt_var = _get_gt_var()
                if _gt_var:
                    import json as _json_var
                    _var_json = _json_var.dumps(
                        [{"nombre": v.nombre, "tipo": v.tipo,
                          "descripcion": v.descripcion,
                          "prompt_en": v.prompt_en[:200]}
                         for v in new_variations],
                        ensure_ascii=False
                    )
                    _spawn_teacher(_gt_var.evaluate_and_teach_ideas(
                        ideas_json = _var_json,
                        genero     = getattr(book.analysis, "genero", ""),
                        mood       = getattr(book.analysis, "mood", ""),
                        titulo     = f"{getattr(book.analysis, 'titulo', '')} (variación de: {source_idea.nombre})",
                    ))
            except Exception as _gtv_err:
                L.debug(f"GeminiTeacher variations background: {_gtv_err}")

        with L.step("save_variations"):
            # Las variaciones se agregan al final de la lista de ideas del libro,
            # marcadas implícitamente por compartir fuente_narrativa con el original.
            c.book_repo.append_ideas(book_id, new_variations)
            L.ok(f"Variaciones guardadas — total ideas ahora: {len(book.ideas) + len(new_variations)}")

        # Trackear en stats
        try:
            import redis as redis_lib, os
            r = redis_lib.from_url(os.getenv("REDIS_URL", "redis://redis:6379"), decode_responses=True)
            pipe = r.pipeline()
            for v in new_variations:
                if v.nombre:
                    pipe.zincrby("stats:variations:generated", 1, v.nombre)
            pipe.incrby("stats:variations:total_generated", len(new_variations))
            pipe.hincrby("stats:variations:by_source_idea", source_idea.nombre, len(new_variations))
            pipe.execute()
        except Exception:
            pass

        L.ok(f"VARIATIONS completado — {job_ctx}")

    except Exception as e:
        L.error(f"ERROR en handle_variations: {type(e).__name__}: {e}", exc=e)
        raise
    finally:
        # La liberación de VRAM ahora la decide el orquestador — acá solo
        # queda marcar el status como idle para el panel de monitoreo.
        try:
            await c.gpu_state.set_idle()
        except Exception:
            pass


async def handle_generate(job, c) -> None:
    """GENERATE — refina el prompt y pinta el arte crudo. Y nada más.

    F3: hasta acá llegaba la fase de generación. El compositor, los extras, el
    print.svg y el mockup viven en `_forge`, que corre como job aparte (BUILD)
    cuando la persona aprieta "Construir camiseta". Ver handle_build.
    """
    design_id    = job.design_id
    # FIX-DESIGNDIR: path al directorio exclusivo de esta generación.
    # Se crea en el paso flux_generate pero se declara aquí para que el forge
    # (_load_forge_ctx) pueda recalcular el mismo path desde la DB.
    _outputs_dir = os.getenv("OUTPUTS_DIR", os.getenv("DATA_DIR", "/app/outputs"))
    _design_dir  = _Path(_outputs_dir) / design_id
    job_ctx   = f"job={job.id} design={design_id}"

    L.phase(f"GENERATE — {job_ctx}")

    with L.step("validate_design"):
        design = c.design_repo.find_by_id(design_id)
        if not design:
            L.warn(f"Design {design_id} no encontrado en DB — descartando")
            return
        L.ok(f"Design encontrado: id={design_id} "
             f"garment={getattr(design, 'garment', '?')} "
             f"style={getattr(design, 'style', '?')}")

    try:
        raw_prompt = job.prompt or (design.idea.prompt_en if design.idea else "")
        negative   = job.negative or ""
        # CRIT-1 FIX: inicializar prompt/negative aquí para que siempre estén definidos
        # incluso si design.idea es None y el bloque if design.idea: nunca se ejecuta.
        # Sin esto, el bloque de enriquecimiento de blueprint lanzaría NameError.
        prompt   = raw_prompt
        # FIX EJ-3 (generación de imágenes): cargar el análisis del libro en este
        # scope. Antes `analysis` no existía aquí → NameError que reventaba
        # research_flux_techniques() y refine_prompt() → el refinamiento SIEMPRE
        # caía al prompt original (log: "Refinamiento fallo (NameError) — usando
        # prompt original") y la imagen salía sin estilo/learned_style/técnica injertados.
        _book_for_analysis = c.book_repo.find_by_id(design.book_id) if design.book_id else None
        analysis           = _book_for_analysis.analysis if _book_for_analysis else None
        L.debug(f"Prompt base: {raw_prompt!r:.120}")
        L.debug(f"Negative:    {negative!r:.80}")
        L.debug(f"Dimensiones: {job.width}x{job.height}")

        # BUG-2 FIX: blueprint debe inicializarse ANTES del bloque if design.idea
        # para evitar NameError cuando design.idea es None y el bloque de enriquecimiento
        # intenta usar la variable (que no estaría definida en ese scope).
        blueprint = blueprint_from_job_field(getattr(job, "blueprint", None))

        # ── Paso 1: refinar prompt con Ollama ─────────────────────────────
        with L.step("refine_prompt"):
            c.design_repo.update_status(design_id, DesignStatus.REFINING_PROMPT, progress=10)

            # FIX B: inicializar learned_style AQUÍ (fuera de if design.idea) para que
            # el bloque LayerCompositor (Paso 4-A) pueda usarlo sin NameError cuando
            # design.idea es None y el bloque if design.idea: no se ejecuta.
            learned_style = None
            # Igual que learned_style: la usa el refine y también el paso 4-A.5
            # (motivo del frente), que corre fuera del if design.idea.
            _color_directive = ""

            if design.idea:
                L.info("Refinando prompt con Ollama...")

                # ── Cargar estilo aprendido si el diseño lo tiene ────────
                # v39: leer DesignBlueprint (ya cargado antes del step)
                if blueprint:
                    L.info(
                        f"Blueprint cargado: bloque={blueprint.block.value} "
                        f"({blueprint.block_label}) subgénero='{blueprint.subgenre}' "
                        f"confianza={blueprint.confidence:.0%}"
                    )
                if getattr(design, "learned_style_id", None):
                    try:
                        from pathlib import Path
                        from infrastructure.skills import StyleLearnerDB
                        data_dir = Path(os.getenv("DATA_DIR", "/app/uploads"))
                        _style_db = StyleLearnerDB(data_dir)
                        learned_style = _style_db.get_style(design.learned_style_id)
                        if learned_style:
                            L.info(f"Estilo aprendido cargado: {learned_style.get('name')} "
                                   f"(id={design.learned_style_id})")
                        else:
                            L.warn(f"Estilo aprendido {design.learned_style_id} no encontrado en DB")
                    except Exception as e:
                        L.warn(f"No se pudo cargar estilo aprendido: {e}")
                else:
                    # ── AUTO-SELECCIÓN de estilo aprendido (Fase 1) ────────
                    # El Studio (StudioView) nunca pasa learned_style_id, así que
                    # el pipeline elige el mejor estilo aprendido según la idea y
                    # el análisis del libro. Fallback: seguir sin estilo.
                    try:
                        from pathlib import Path
                        from infrastructure.skills import StyleLearnerDB
                        from core.use_cases.style_matcher import select_best_style
                        data_dir = Path(os.getenv("DATA_DIR", "/app/uploads"))
                        _style_db = StyleLearnerDB(data_dir)
                        _styles = _style_db.list_styles()
                        _idea_dict = {
                            "nombre":           design.idea.nombre,
                            "tipo":             design.idea.tipo,
                            "descripcion":      design.idea.descripcion,
                            "elemento_central": design.idea.elemento_central,
                            "composicion":      getattr(design.idea, "composicion", ""),
                            "prompt_en":        design.idea.prompt_en,
                            "paleta":           design.idea.paleta,
                        }
                        _analysis_dict = None
                        if analysis:
                            _analysis_dict = {
                                "genero":             getattr(analysis, "genero", ""),
                                "mood":               getattr(analysis, "mood", ""),
                                "tono_dominante":     getattr(analysis, "tono_dominante", ""),
                                "temas":              getattr(analysis, "temas", []),
                                "simbolos":           getattr(analysis, "simbolos", []),
                                "imagenes_iconicas":  getattr(analysis, "imagenes_iconicas", []),
                                "personajes":         getattr(analysis, "personajes", []),
                                "paleta_sugerida":    getattr(analysis, "paleta_sugerida", []),
                            }
                        learned_style = select_best_style(
                            _styles,
                            idea=_idea_dict,
                            analysis=_analysis_dict,
                            garment=design.garment.value,
                        )
                        if learned_style:
                            L.info(
                                f"Estilo aprendido AUTO-SELECCIONADO: "
                                f"{learned_style.get('name')} (id={learned_style.get('id')})"
                            )
                        else:
                            L.info("Sin match de estilo aprendido — generando sin estilo de referencia")
                    except Exception as _as_err:
                        L.warn(f"Auto-selección de estilo aprendido falló (no crítico): {_as_err}")

                c.design_repo.update_progress(design_id, 20)
                # v58: buscar técnicas de Flux en internet justo antes de refinar.
                # Cada refinamiento consulta internet — siempre técnicas frescas.
                _flux_tech_section: str = ""
                try:
                    from infrastructure.web_research import research_flux_techniques as _research_flux
                    _flux_tech_section = await _research_flux(
                        idea_nombre      = design.idea.nombre,
                        idea_tipo        = design.idea.tipo,
                        idea_descripcion = design.idea.descripcion,
                        estilo           = design.style.value,
                        genero           = getattr(analysis, "genero", "") if analysis else "",
                    )
                    if _flux_tech_section:
                        L.info(f"Técnicas Flux obtenidas ({len(_flux_tech_section)} chars) — inyectando en refine_prompt")
                    else:
                        L.info("research_flux_techniques: sin resultados — continuando sin ellas")
                except Exception as _ft_err:
                    L.warn(f"research_flux_techniques falló (no crítico): {_ft_err}")

                t0 = time.monotonic()
                try:
                    # Cerebro técnico v1: matchear la IDEA + PRENDA contra la
                    # documentación técnica (scoring determinista, sin LLM).
                    _technical_section_refine: str = ""
                    try:
                        from infrastructure.technical_brain import get_technical_section_for_idea
                        _idea_dict = {
                            "nombre":           design.idea.nombre,
                            "tipo":             design.idea.tipo,
                            "descripcion":      design.idea.descripcion,
                            "elemento_central": design.idea.elemento_central,
                            "composicion":      getattr(design.idea, "composicion", ""),
                            "prompt_en":        design.idea.prompt_en,
                        }
                        _technical_section_refine = get_technical_section_for_idea(
                            _idea_dict,
                            garment=design.garment.value,
                        )
                        if _technical_section_refine:
                            L.info(f"Cerebro técnico: directiva de producción para REFINE "
                                   f"({len(_technical_section_refine)} chars)")
                    except Exception as _tr:
                        L.warn(f"Cerebro técnico (refine) falló (no crítico): {_tr}")

                    refined  = await c.llm.refine_prompt(
                        idea              = design.idea,
                        garment           = design.garment.value,
                        style             = design.style.value,
                        learned_style     = learned_style,
                        # Sin esto la tendencia se perdía: refine_prompt
                        # reconstruye el prompt desde la idea y pisaba lo que
                        # generate había aplicado.
                        trend_key         = getattr(design, "trend_key", None)
                                          or getattr(job, "trend_key", None) or None,
                        # La sección va ARMADA, no la clave: el orquestrador
                        # corre en otro contenedor sin `infrastructure.skills`,
                        # así que si le mandamos sólo la clave no puede
                        # resolver CURRENT_TRENDS y la tendencia se pierde
                        # sin error. La redacción queda en un solo lado.
                        trend_section     = _trend_section_de(
                                          getattr(design, "trend_key", None)
                                          or getattr(job, "trend_key", None) or None),
                        blueprint_context = get_blueprint_context_for_refine(blueprint),
                        flux_tech_section = _flux_tech_section or None,
                        tono_dominante    = getattr(analysis, "tono_dominante", "") if analysis else "",
                        technical_section = _technical_section_refine or None,
                    )

                    # v58.6 — CAPA A+C: detectar intensidad y rutear entre
                    # Gemini Teacher y Self Teacher. handle_generate no carga
                    # el book completo por defecto, así que lo obtenemos aquí
                    # (best-effort, no crítico si falla). De paso corrige un
                    # bug preexistente: "analysis" nunca estuvo definido en
                    # este scope — el código original habría lanzado NameError
                    # si esta rama se ejecutaba.
                    _route_to_gemini_refine = True
                    _genero_for_refine = ""
                    if refined and refined.get("prompt"):
                        try:
                            _book_for_intensity = c.book_repo.find_by_id(design.book_id)
                            if _book_for_intensity and _book_for_intensity.analysis:
                                _genero_for_refine = getattr(_book_for_intensity.analysis, "genero", "")
                                from infrastructure.gemini import detect_content_intensity as _detect_intensity2
                                _intensity2 = _detect_intensity2(
                                    genero   = _genero_for_refine,
                                    mood     = getattr(_book_for_intensity.analysis, "mood", ""),
                                    temas    = getattr(_book_for_intensity.analysis, "temas", []),
                                    simbolos = getattr(_book_for_intensity.analysis, "simbolos", []),
                                )
                                _route_to_gemini_refine = _intensity2["route_to_gemini"]
                        except Exception as _di_err:
                            L.debug(f"Detección de intensidad para refine falló (no crítico): {_di_err}")

                    # v58 — Gemini Teacher (o Self Teacher v58.6): evaluar prompt en background
                    if refined and refined.get("prompt"):
                        try:
                            if _route_to_gemini_refine:
                                from infrastructure.gemini import get_teacher as _get_gt2
                                _gt2 = _get_gt2()
                                if _gt2:
                                    _spawn_teacher(_gt2.evaluate_and_teach_refine(
                                        prompt_ollama = refined.get("prompt", ""),
                                        idea_nombre   = design.idea.nombre,
                                        idea_tipo     = design.idea.tipo,
                                        genero        = _genero_for_refine,
                                        estilo        = design.style.value,
                                    ))
                                    L.info("GeminiTeacher: evaluación de prompt lanzada en background")
                            else:
                                from infrastructure.self_teacher import get_self_teacher as _get_st2
                                _st2 = _get_st2()
                                if _st2:
                                    _spawn_teacher(_st2.evaluate_and_teach_refine_self(
                                        prompt_ollama = refined.get("prompt", ""),
                                        idea_nombre   = design.idea.nombre,
                                        idea_tipo     = design.idea.tipo,
                                        genero        = _genero_for_refine,
                                        estilo        = design.style.value,
                                        chat_fn       = c.llm._chat,
                                    ))
                                    L.info("SelfTeacher: evaluación de prompt lanzada en background (sin Gemini)")
                        except Exception as _gte2:
                            L.debug(f"Teacher refine background: {_gte2}")
                    elapsed  = time.monotonic() - t0
                    prompt   = refined.get("prompt",          raw_prompt)
                    negative = refined.get("negative_prompt", negative)
                    model_rec = refined.get("model_recommendation", "flux-art")
                    L.ok(f"Prompt refinado en {elapsed:.2f}s — modelo recomendado: {model_rec}")
                    L.debug(f"  prompt final:    {prompt!r:.150}")
                    L.debug(f"  negative final:  {negative!r:.80}")
                except Exception as e:
                    L.warn(f"Refinamiento fallo ({type(e).__name__}: {e}) — usando prompt original")
                    prompt = raw_prompt

            # FIX BUG-NEW-3: enriquecer prompt/negative con datos del blueprint
            # FIX grayscale: la directiva de color del estilo aprendido se
            # inyecta al FINAL del prompt (Flux da más peso a los tokens
            # finales) para que su paleta viva prevalezca sobre el sufijo del
            # bloque literario. (_color_directive se inicializó fuera del
            # if design.idea para que el paso 4-A.5 también pueda usarla.)
            try:
                from core.use_cases.style_matcher import build_color_directive
                _color_directive = build_color_directive(learned_style)
            except Exception as _cd_err:
                L.debug(f"build_color_directive no disponible: {_cd_err}")

            # FIX grayscale (2): la descripción refinada suele dictar el medio
            # ("linocut black ink", "single ink", "1 color"), y eso gana a la
            # directiva de color aunque vaya al final. Si el estilo tiene color
            # que defender, se limpian esas imposiciones también del prompt
            # refinado. Solo cuando hay directiva: un estilo realmente monocromo
            # debe conservar su "black ink".
            if _color_directive and prompt:
                _stripped = strip_color_impositions(prompt)
                if _stripped != prompt:
                    L.info(
                        f"Descripción refinada saneada (medio monocromo removido "
                        f"para respetar la paleta del estilo): "
                        f"{' '.join(prompt.split()[:6])!r}… → {' '.join(_stripped.split()[:6])!r}…"
                    )
                    prompt = _stripped

            if blueprint:
                prompt   = enrich_prompt_with_blueprint(prompt, blueprint, _color_directive)
                negative = enrich_negative_with_blueprint(negative, blueprint)
                if _color_directive:
                    L.info(f"Directiva de color del estilo inyectada: {_color_directive[:90]}")
                L.debug(f"  prompt enriquecido con blueprint:    {prompt!r:.150}")
                L.debug(f"  negative enriquecido con blueprint:  {negative!r:.80}")
            else:
                if _color_directive:
                    prompt = f"{prompt.strip()} {_color_directive}"
                    L.info(f"Directiva de color del estilo inyectada (sin blueprint): {_color_directive[:90]}")
                # FIX BUG-4 v44: NO sobreescribir prompt con raw_prompt aquí.
                # Cuando no hay blueprint pero sí hubo refinamiento exitoso de Ollama,
                # prompt ya contiene el valor refinado y no debe pisarse.
                # raw_prompt solo se usa como fallback si el refinamiento falló (manejado arriba).
                L.info("Sin blueprint — usando prompt base o refinado sin enriquecimiento de género")

            c.design_repo.update_progress(design_id, 35)

        # ── Paso 2: generar imagen con Flux ───────────────────────────────
        with L.step("generate_image_flux"):
            c.design_repo.update_status(design_id, DesignStatus.GENERATING, progress=40)

            # Publicar progreso simulado durante la generación (Flux no da % real)
            async def _flux_progress_ticker(design_id: str, start_pct: int = 42, end_pct: int = 90):
                """Avanza el progreso gradualmente mientras Flux genera."""
                pct = start_pct
                step = 2
                while pct < end_pct:
                    await asyncio.sleep(6)
                    pct = min(pct + step, end_pct)
                    try:
                        c.design_repo.update_progress(design_id, pct)
                    except Exception:
                        pass

            ticker_task = asyncio.create_task(_flux_progress_ticker(design_id))

            # FIX-DESIGNDIR: crear directorio exclusivo para esta generación
            # Estructura: {outputs_dir}/{design_id}/
            #   artwork_{id12}.png        ← imagen principal Flux (v58.8: incluye design_id[:12])
            #   mockup_front_{id12}.png   ← mockup compositor frente
            #   mockup_back_{id12}.png    ← mockup compositor reverso
            #   palette.svg        ← perfil de color
            #   print.svg          ← arte vectorial DTG
            _design_dir.mkdir(parents=True, exist_ok=True)
            L.info(f"Directorio de generación: {_design_dir}")

            L.info(f"Enviando a ComfyUI: {job.width}x{job.height}  prompt={prompt!r:.100}")
            t0 = time.monotonic()
            try:
                fname = await c.flux.generate(
                    prompt      = prompt,
                    negative    = negative,
                    width       = job.width,
                    height      = job.height,
                    design_dir  = _design_dir,
                )
            finally:
                ticker_task.cancel()
                try:
                    await ticker_task
                except asyncio.CancelledError:
                    pass

            elapsed = time.monotonic() - t0
            L.ok(f"Imagen generada en {elapsed:.2f}s — archivo: {fname}")
            c.design_repo.update_progress(design_id, 95)
            # F1: el héroe ya existe → primer frame de la escena en vivo.
            _publish_live_scene(c, design_id, None, [], status="generating")

        # ── Paso 3: guardar resultado en DB ───────────────────────────────
        with L.step("save_design_result"):
            c.design_repo.update_result(design_id, image_url=fname, prompt_used=prompt)
            c.design_repo.update_progress(design_id, 100)
            L.ok(f"Resultado guardado en DB — design_id={design_id} imagen={fname}")

        # ── F3: la generación se detiene acá ────────────────────────────
        # El render crudo ya está guardado y es lo primero que se ve. A partir
        # de este punto la camiseta la construye la persona con el botón
        # "Construir camiseta" (JobType.BUILD → handle_build). Antes el mismo
        # guion seguía ~10 min por el plan, los extras y el mockup sin que la
        # persona hubiera visto nada: la espera era el problema, no el
        # trabajo. El forge sigue publicando cada capa en vivo, así que ahora
        # se ve crecer en vez de esperar a que termine.
        _design_dir.mkdir(parents=True, exist_ok=True)
        try:
            c.design_repo.update_status(design_id, DesignStatus.AWAITING_APPROVAL, progress=100)
        except Exception as e_st:
            L.warn(f"No se pudo marcar awaiting_approval tras la imagen: {e_st}")
        _publish_live_scene(c, design_id, None, [], status="awaiting_approval", done=True)
        L.ok(f"F3: imagen lista — esperando 'Construir camiseta' (design={design_id})")

    except Exception as e:
        L.error(f"ERROR en GENERATE design={design_id}: {type(e).__name__}: {e}", exc=e)
        # F1: cerrar el stream en vivo con el error, para que el canvas no
        # quede esperando para siempre.
        try:
            _publish_live_scene(c, design_id, None, [], status="error", done=True)
        except Exception:
            pass
        # FIX BUG-NEW-7: cancelar ticker antes de marcar error para evitar que
        # un update_progress posterior sobreescriba el status de error en BD.
        _ticker = locals().get("ticker_task")
        if _ticker and not _ticker.done():
            _ticker.cancel()
            try:
                await _ticker
            except (asyncio.CancelledError, Exception):
                pass
        try:
            c.design_repo.update_error(design_id, str(e))
        except Exception as db_err:
            L.error(f"  Ademas fallo update_error en DB: {db_err}")
        # FIX v38-ALTO: re-lanzar para que el loop principal incremente jobs_failed
        raise
    finally:
        # La liberación de VRAM ahora la decide el orquestador — acá solo
        # queda marcar el status como idle para el panel de monitoreo.
        try:
            await c.gpu_state.set_idle()
        except Exception:
            pass
        # FIX-SESSION: limpiar sesión de generación activa en Redis
        try:
            import redis as _r_sess
            _r_sess_client = _r_sess.from_url(REDIS_URL, decode_responses=True,
                                               socket_connect_timeout=3, socket_timeout=3)
            current_active = _r_sess_client.get("bookmerch:generation:active_design_id")
            if current_active == design_id:
                _r_sess_client.delete("bookmerch:generation:active_design_id")
                L.info(f"Sesión de generación liberada — design_id={design_id}")
        except Exception as _se:
            L.warn(f"  Limpieza de sesión Redis falló (no crítico): {_se}")

        # ── OPT-V2 (auditoría): liberar RAM del host tras cada generación ──
        # ComfyUI retiene ~7.5 GB de pesos en caché aunque esté ocioso (--lowvram
        # mantiene todo cargado en RAM para descargar/recargar a VRAM por capa).
        # Eso dejaba el host a 13/15 GB con swap → el PC se colgaba con el resto
        # de apps mientras nadie generaba. Bajamos los modelos con POST /free.
        # Antes esto reiniciaba el contenedor por docker.sock — el socket equivalía
        # a root sobre el host para liberar RAM, o sea, un martillo enorme para
        # una operación que ComfyUI hace por HTTP. Ver _comfyui_free_memory.
        if await _comfyui_free_memory():
            L.info("ComfyUI: /free enviado (HTTP 200) — liberado NO VERIFICADO desde el "
                   "contenedor; el watchdog del host lo confirma cada 60 s")
        else:
            L.warn("No se pudo liberar ComfyUI con /free (error)")


async def handle_build(job, c) -> None:
    """F3 Asset Forge — entrada del job BUILD.

    Corre el forge sobre una imagen que YA existe: no regenera el arte crudo.
    Si algo falla a mitad, se conserva lo que alcanzó a salir (el catch del
    handler marca error sin borrar la escena ni los assets ya compuestos).
    """
    design_id = job.design_id
    L.phase(f"BUILD — job={job.id} design={design_id}")

    with L.step("validate_design"):
        design = c.design_repo.find_by_id(design_id)
        if not design:
            L.warn(f"Design {design_id} no encontrado en DB — descartando")
            return
        L.ok(f"Design encontrado: id={design_id} "
             f"garment={getattr(design, 'garment', '?')} "
             f"style={getattr(design, 'style', '?')}")
        # Sin arte crudo no hay nada que forjar. Se corta ANTES de marcar
        # 'building': si se marcara después y fallara, el diseño quedaría en un
        # estado que promete un forjado que nunca empezó, esperando que lo
        # rescate el sweeper. Mejor no entrar.
        if not getattr(design, "image_url", ""):
            raise RuntimeError(
                f"el diseño {design_id} no tiene image_url — no hay arte crudo "
                f"para forjar (no debería encolar un BUILD así)"
            )

    # El API ya lo marcó al encolar; se repite acá porque un job reencolado
    # desde Redis puede haber pasado por un reinicio del worker en el medio.
    try:
        c.design_repo.update_status(design_id, DesignStatus.BUILDING, progress=5)
    except Exception as e_bs:
        L.warn(f"No se pudo marcar el diseño como 'en construcción': {e_bs}")

    # Primer aviso por el canal: sin esto, entre que el usuario pulsa el botón y
    # que arranca el primer hito del forge pasa un rato sin noticias, y la
    # pantalla parece no haber recibido nada.
    _build_progress(c, design_id, "complement_plan")

    try:
        ctx = _load_forge_ctx(c, job, design)
        await _forge(c, job, design, ctx)
    except Exception as e_bld:
        # F3 "dejar lo que llegó": el forge no borra nada. Los pasos internos ya
        # son best-effort (complement_plan, cada extra, el compositor…), así que
        # un fallo acá es del esqueleto. Lo que importa es no dejar el diseño
        # clavado en "generating" —madways_compositor pone GENERATING/95 antes de
        # morir— y no colgar al canvas esperando frames que no van a llegar.
        L.error(f"ERROR en BUILD design={design_id}: {type(e_bld).__name__}: {e_bld}",
                exc=e_bld)
        _msg = f"Forjado a medias: {type(e_bld).__name__}: {e_bld}"
        try:
            # El diseño sigue siendo usable: hay imagen y hay capas. Se devuelve
            # a awaiting_approval para que el botón vuelva a estar disponible y
            # un relanzamiento complete lo que falte, en vez de perder el trabajo.
            if getattr(design, "image_url", ""):
                c.design_repo.update_status(
                    design_id, DesignStatus.AWAITING_APPROVAL, progress=100)
            _upd = getattr(c.design_repo, "update_build_error", None)
            if _upd and callable(_upd):
                _upd(design_id, _msg)
            else:
                L.warn("update_build_error no disponible — el motivo queda sólo en el log")
        except Exception as db_err:
            L.error(f"  Ademas fallo el marcado de error parcial en DB: {db_err}")
        try:
            # El % alcanzado queda en pantalla: es la diferencia entre "va por
            # la mitad" y "falló", y sin él la barra salta de golpe al final.
            _pct = 0
            try:
                _pct = int(getattr(c.design_repo.get(design_id), "progress", 0) or 0)
            except Exception:
                pass
            _publish_live_scene(c, design_id, None, [], status="error", done=True,
                                progress=_pct, phase=f"Paró en {_pct}%")
        except Exception:
            pass
        # El job se marca fallido igual: el job falló, aunque el diseño no.
        raise
    finally:
        try:
            await c.gpu_state.set_idle()
        except Exception:
            pass

@dataclasses.dataclass
class _ForgeCtx:
    """Todo lo que el forge necesita para correr, re-derivado desde el design.

    F3: al separar el forge de la generación, el forge deja de depender de
    variables vivas en handle_generate. Cada campo se recupera de la DB, así
    que un BUILD se puede encolar en cualquier momento y corre igual — no hace
    falta que la generación siga caliente en memoria.
    """
    design_id:    str
    hero_fname:   str                 # image_url (el render crudo que ve la persona)
    negative:     str                 # negative del idea, enriquecido con el blueprint
    blueprint:    object              # DesignBlueprint re-derivado del análisis del libro
    analysis:     object              # análisis del libro (lo usa plan_complements y el agente)
    learned_style: dict               # estilo aprendido (puede ser None)
    color_directive: str              # directiva de color derivada del estilo
    prompt:       str                 # prompt refinado+enriquecido (design.prompt_used)
    outputs_dir:  _Path
    design_dir:   _Path


def _load_forge_ctx(c, job, design) -> "_ForgeCtx":
    """Re-construye el contexto del forge desde la DB.

    Todo lo que la fase de generación tenía en memoria vive persistido o es
    derivable: el blueprint sale de build_blueprint(book.analysis) —el mismo
    camino que usa el enqueue—, el estilo de learned_style_id, y el prompt
    final en design.prompt_used. Si algo falta, se degrada a vacío en vez de
    tumbar el trabajo: el forge igual puede pintar el arte solo.
    """
    design_id = design.id
    book   = c.book_repo.find_by_id(design.book_id) if design.book_id else None
    analysis = getattr(book, "analysis", None) if book else None

    blueprint = None
    if analysis:
        try:
            from core.use_cases.blueprint_integration import build_blueprint
            blueprint = build_blueprint(analysis)
        except Exception as e_bp:
            L.warn(f"F3: no se pudo re-derivar el blueprint ({e_bp}) — el forge sigue sin él")

    learned_style = None
    if getattr(design, "learned_style_id", None):
        try:
            data_dir = _Path(os.getenv("DATA_DIR", "/app/uploads"))
            from infrastructure.skills import StyleLearnerDB
            learned_style = StyleLearnerDB(data_dir).get_style(design.learned_style_id)
            if not learned_style:
                L.warn(f"F3: estilo aprendido {design.learned_style_id} no está en la DB")
        except Exception as e_st:
            L.warn(f"F3: no se pudo cargar el estilo aprendido ({e_st})")

    color_directive = ""
    if learned_style:
        try:
            from core.use_cases.color_directive import build_color_directive
            color_directive = build_color_directive(learned_style)
        except Exception as e_cd:
            L.debug(f"build_color_directive no disponible: {e_cd}")

    negative = getattr(job, "negative", "") or (
        getattr(design.idea, "negative_prompt", "") if getattr(design, "idea", None) else ""
    )
    if blueprint:
        try:
            negative = enrich_negative_with_blueprint(negative, blueprint)
        except Exception:
            pass

    hero = getattr(design, "image_url", "") or ""
    outputs_dir = _Path(os.getenv("OUTPUTS_DIR", os.getenv("DATA_DIR", "/app/outputs")))
    if not hero:
        raise RuntimeError(
            f"el diseño {design_id} no tiene image_url — no hay arte crudo para forjar"
        )
    return _ForgeCtx(
        design_id       = design_id,
        hero_fname      = hero,
        negative        = negative,
        blueprint       = blueprint,
        analysis        = analysis,
        learned_style   = learned_style,
        color_directive = color_directive,
        prompt          = getattr(design, "prompt_used", "") or "",
        outputs_dir     = outputs_dir,
        design_dir      = outputs_dir / design_id,
    )


def _render_component(
    role: str,
    description: str,
    palette,
    hero_path,
    design_id: str,
    idx: int,
    short: str,
    text: str = "",
) -> tuple:
    """Dibuja un componente del forjado y lo devuelve como (bytes, nombre).

    Se ejecuta en el hilo del executor porque es CPU puro: dibujar en el bucle
    de eventos pararía el while de la fase de extras, que es lo que hace que la
    barra de progreso se congele durante minutos.

    Devuelve (None, None) si el adorno no tiene tinta: un componente vacío es
    peor que uno ausente, porque en el desglose se ve como un cuadro en negro y
    hace creer que la composición falló cuando lo que faltó fue el adorno.
    """
    import io as _io
    from PIL import Image as _Image, ImageStat as _Stat

    from core.use_cases.ornaments import (
        derive_ink_color, ink_coverage, render_ornament,
    )

    # La paleta del plan suele ser inservible para dibujar — el diseño de
    # prueba traía ["#FFFFFF", "#0000"], blanco y transparente — así que si no
    # hay color usable el matiz se saca del propio hero.
    hero_mean = None
    try:
        if hero_path is not None and _Path(hero_path).exists():
            with _Image.open(hero_path) as _h:
                _rgb = _h.convert("RGB").resize((64, 64))
            hero_mean = _Stat.Stat(_rgb).mean
    except Exception:
        hero_mean = None

    ink = derive_ink_color(palette or [], hero_mean)
    img = render_ornament(
        role=role, description=description or "",
        ink=ink, design_id=f"{design_id}|{idx}", text=text or "",
    )

    coverage = ink_coverage(img)
    if coverage < 0.012:
        return None, None

    name = f"graphic_{idx}_{role}_{short}.png"
    buf = _io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue(), name


async def _regen_component(c, job, design, ctx: _ForgeCtx) -> None:
    """F3: redibuja UN componente y recompone, sin pasar por Flux.

    Es el atajo para "cambiale el estilo a este emblema". El build completo pide
    el plan al LLM, llama a Flux por el frente y por cada extra, y tarda ~202 s;
    acá se reusa el hero y el plan que ya están en disco, así que lo único que
    corre es un dibujo de CPU (~0,3 s) más el render del mockup.

    Lo que NO hace, a propósito: no vuelve a pedir el plan de complementos. Si
    lo hiciera, el LLM podría pedir otro número de extras y el componente que
    la persona está mirando desaparecería de la composición — que es
    justamente la sorpresa que hay que evitarle.
    """
    spec       = job.component_spec or {}
    design_id  = ctx.design_id
    _design_dir = ctx.design_dir
    _outputs_dir = ctx.outputs_dir
    _did_short = design_id[:12]
    component_id = str(spec.get("component_id") or "")
    description  = str(spec.get("description") or "").strip()
    role         = str(spec.get("role") or "")
    idx          = int(spec.get("idx") or 0)

    if not (component_id and description and role and idx):
        L.warn(f"component_spec incompleto, no se regenera nada: {spec}")
        return

    _build_progress(c, design_id, f"redibujando {component_id}", pct=20)
    with L.step(f"regen_component:{component_id}"):
        hero_path = _Path(ctx.hero_fname)
        if not hero_path.is_absolute():
            hero_path = _Path(_outputs_dir) / ctx.hero_fname
        if not hero_path.exists():
            raise FileNotFoundError(f"No se encuentra el arte base: {hero_path}")

        plan_for_meta = getattr(design, "complement_plan", None) or {}

        # 1. Dibujar el adorno nuevo con la descripción nueva.
        _orn_bytes, _orn_name = await asyncio.get_running_loop().run_in_executor(
            None,
            lambda: _render_component(
                role=role, description=description,
                palette=plan_for_meta.get("dominant_palette"),
                hero_path=hero_path,
                # La semilla lleva la descripción, así que "más floral" da algo
                # distinto de lo anterior y dos pedidos iguales dan lo mismo.
                design_id=f"{design_id}|{component_id}|{description}",
                idx=idx, short=_did_short,
            ),
        )
        if not _orn_bytes:
            L.warn(
                f"{component_id}: la descripción nueva no produjo un adorno con "
                f"tinta — se conserva el anterior"
            )
            _build_progress(c, design_id, "sin cambios", pct=100)
            return

        _el_path = _design_dir / _orn_name
        _el_path.write_bytes(_orn_bytes)
        try:
            c.storage.save_bytes(f"{design_id}/{_orn_name}", _orn_bytes,
                                 content_type="image/png")
        except Exception:
            pass

        # 2. Reconstruir la lista de assets desde la escena persistida. Los
        #    extras NO viven en la DB como lista: viven como capas del grafo.
        #    Ése es el mismo dato que ve el creador, así que no puede divergir.
        scene_old = (getattr(design, "compositor_meta", None) or {}).get("scene") or {}
        layers_old = scene_old.get("layers") or []
        graphic_assets: list[dict] = []
        for l in layers_old:
            lid = str(l.get("id") or "")
            if not lid.startswith("graphic_"):
                continue
            mm = re.fullmatch(r"graphic_(\d+)_(.+)", lid)
            if not mm:
                continue
            url = str(l.get("asset_url") or "")
            fname = url.rsplit("/", 1)[-1] if url else f"graphic_{mm.group(1)}_{mm.group(2)}_{_did_short}.png"
            if lid == component_id:
                fname = _orn_name
            _lmeta = l.get("meta") or {}
            graphic_assets.append({
                "role":     mm.group(2),
                "side":     l.get("side") or "back",
                "scale":    (l.get("transform") or {}).get("scale") or 1.0,
                "path":     str(_design_dir / fname),
                "filename": fname,
                "caption":  _lmeta.get("caption") or "",
                "ink":      _lmeta.get("ink"),
                "description": (
                    description if lid == component_id else (_lmeta.get("description") or "")
                ),
            })
        if not any(g["filename"] == _orn_name for g in graphic_assets):
            L.warn(f"{component_id}: no estaba en la escena, sólo se actualizó el archivo")

        # 3. Volver a componer con el grafo entero: el cambio de un extra tiene
        #    que verse en el mockup y en el desglose, no sólo en su cuadro.
        _compositor = _LayerCompositor()
        result = await asyncio.get_running_loop().run_in_executor(
            None,
            lambda: _compositor.compose(
                flux_image_path   = hero_path,
                blueprint         = ctx.blueprint,
                target_size       = job.width,
                generate_print_asset = False,
                learned_style     = ctx.learned_style,
                complement_plan   = plan_for_meta,
                graphic_assets    = graphic_assets,
                side              = "back",
            ),
        )
        scene_json = result.scene_json or None
        if not scene_json:
            L.warn("regen: el compositor no devolvió grafo; se reconstruye")
            scene_json = _scene_fallback(
                design_id, plan_for_meta, graphic_assets
            )

        # El grafo del compositor trae la capa con el nombre viejo del archivo.
        # Se apunta al nuevo para que el navegador no sirva el PNG cacheado:
        # el archivo se llama igual que antes, así que sin este token el quadro
        # seguiría enseñando el adorno viejo y parecería que el botón no hizo
        # nada.
        _v = int(time.time())
        _cache_bust = f"?v={_v}"
        if scene_json:
            for l in scene_json.get("layers", []):
                if str(l.get("id")) == component_id:
                    l["asset_url"] = f"/api/designs/file/{design_id}/{_orn_name}{_cache_bust}"
                    l["meta"] = {
                        **(l.get("meta") or {}),
                        "description": description,
                        "ink": _orn_coverage(_orn_bytes),
                    }

        _build_progress(c, design_id, "recomponiendo", pct=55,
                        scene=scene_json)

        # 4. Desglose actualizado: es el registro de qué se compuso.
        breakdown_name = f"composition_breakdown_{_did_short}.png"
        breakdown_url  = f"{design_id}/{breakdown_name}"
        try:
            import io as _io2
            from PIL import Image as _PILImage2
            _hoja = await asyncio.get_running_loop().run_in_executor(
                None,
                lambda: _compositor.build_composition_breakdown(
                    hero=_PILImage2.open(hero_path).convert("RGBA"),
                    blueprint=ctx.blueprint, learned_style=ctx.learned_style,
                    plan=plan_for_meta, graphic_assets=graphic_assets,
                    size=job.width,
                ),
            )
            _buf = _io2.BytesIO()
            _hoja.save(_buf, format="PNG")
            (_design_dir / breakdown_name).write_bytes(_buf.getvalue())
            try:
                c.storage.save_bytes(f"{design_id}/{breakdown_name}",
                                     _buf.getvalue(), content_type="image/png")
            except Exception:
                pass
            L.ok(f"Desglose actualizado — {breakdown_name}")
        except Exception as e_bd:
            L.warn(f"regen: desglose fallo (no critico): {e_bd}")

        # 5. Mockup: sin esto el 3D seguiría mostrando la prenda vieja.
        try:
            from api.routers.mockup import compose_madways_mockup
            from core.use_cases.layer_compositor import render_scene_print
            _back_src  = _design_dir / f"print_flat_{_did_short}.png"
            if not _back_src.exists():
                _pf = render_scene_print(scene_json, _design_dir, size=job.width)
                if _pf:
                    _back_src.write_bytes(_pf)
            # F3: el frente impreso es el GRAFO compuesto (capas front|both),
            # igual que en el build — no el motivo suelto de Flux. Si no, tras
            # redibujar un componente el 3D/mockup frontal volvía a mostrar el
            # "arte central" crudo (que en realidad pertenece al dorso).
            _front_src = None
            try:
                _front_layers = [
                    l for l in (scene_json.get("layers") or [])
                    if isinstance(l, dict)
                    and (str(l.get("side", "both")).lower() in ("front", "both"))
                    and l.get("visible", True)
                ]
                if _front_layers:
                    _ffg = render_scene_print(
                        {"layers": _front_layers, "meta": scene_json.get("meta"),
                         "canvas": scene_json.get("canvas")},
                        _design_dir, size=job.width,
                    )
                    if _ffg:
                        _front_src = _design_dir / f"print_flat_front_{_did_short}.png"
                        _front_src.write_bytes(_ffg)
                        _upd_fa = getattr(c.design_repo, "update_result_complement", None)
                        if _upd_fa and callable(_upd_fa):
                            _upd_fa(
                                design_id,
                                plan_for_meta or {},
                                f"{design_id}/print_flat_front_{_did_short}.png",
                            )
            except Exception as _efr:
                L.warn(f"regen: grafo frontal fallo (no critico): {_efr}")
            if not _front_src:
                _front_src = _back_src
            _garment_val   = design.garment.value if design.garment else "tshirt"
            _garment_color = getattr(job, "garment_color", None) or "1A1A1A"
            composed_front = await asyncio.get_running_loop().run_in_executor(
                None,
                lambda: compose_madways_mockup(
                    design_path=str(_front_src), color_hex=_garment_color,
                    garment=_garment_val, position="center_chest",
                    canvas_size=job.width, text_cfg=None,
                ),
            )
            composed_back = await asyncio.get_running_loop().run_in_executor(
                None,
                lambda: compose_madways_mockup(
                    design_path=str(_back_src), color_hex=_garment_color,
                    garment=_garment_val, position="full_back",
                    canvas_size=job.width, text_cfg=None,
                ),
            )
            (_design_dir / f"mockup_front_{_did_short}.png").write_bytes(composed_front)
            (_design_dir / f"mockup_back_{_did_short}.png").write_bytes(composed_back)
        except Exception as e_mk:
            L.warn(f"regen: mockup fallo (no critico): {e_mk}")

        _update_composed = getattr(c.design_repo, "update_result_composed", None)
        if _update_composed and callable(_update_composed):
            _update_composed(
                design_id,
                composed_url       = f"{design_id}/mockup_front_{_did_short}.png{_cache_bust}",
                print_asset_url    = getattr(design, "print_asset_url", None) or ctx.hero_fname,
                layers_applied     = result.layers_applied,
                filters_applied    = result.filters_applied,
                breakdown          = breakdown_url,
                scene              = scene_json,
            )
        if getattr(design, "image_url_back", None):
            try:
                c.design_repo.update_result_back(
                    design_id,
                    image_url_back=f"{design_id}/mockup_back_{_did_short}.png",
                )
            except Exception:
                pass

        _publish_live_scene(
            c, design_id, plan_for_meta, graphic_assets,
            status="awaiting_approval", done=True, scene=scene_json,
            progress=100, phase=f"{component_id} redibujado",
        )
        L.ok(
            f"{component_id} redibujado — «{description[:60]}» · "
            f"ink {100 * _orn_coverage(_orn_bytes):.1f}% de cobertura"
        )
        # El estado en la DB también, no sólo por SSE. El endpoint puso
        # BUILDING al encolar y _publish_live_scene no escribe en la DB: sin
        # esta línea el diseño se quedaba en 'building' para siempre con el
        # progreso en 100, y la UI seguía esperando algo que ya había pasado.
        try:
            c.design_repo.update_status(
                design_id, DesignStatus.AWAITING_APPROVAL, progress=100,
            )
        except Exception:
            pass
        try:
            c.design_repo.update_progress(design_id, 100)
        except Exception:
            pass
        try:
            await c.pipeline_lock.release(job.id)
        except Exception:
            pass


def _orn_coverage(png_bytes: bytes) -> float:
    """Cobertura de tinta de un PNG ya serializado, para el log."""
    import io as _io3
    from PIL import Image as _PILImage3
    from core.use_cases.ornaments import ink_coverage
    try:
        return ink_coverage(_PILImage3.open(_io3.BytesIO(png_bytes)))
    except Exception:
        return 0.0


async def _forge(c, job, design, ctx: _ForgeCtx) -> None:
    """F3 Asset Forge — ComplementPlan → compositor → producción → agente.

    Acá vive todo lo que pasaba después de la imagen: el plan de
    complementos (que ve el render crudo), el arte de frente, los extras
    gráficos, el compositor con el SceneGraph, los artefactos de producción
    (paleta Pantone, print.svg, mockup MADWAYS) y el pase final del agente.

    Cada extra cae como capa nueva en vivo apenas está listo, para que la
    camiseta se vea tomando forma mientras se forja.
    """
    design_id     = ctx.design_id
    _outputs_dir  = ctx.outputs_dir
    _design_dir   = ctx.design_dir
    fname         = ctx.hero_fname
    negative      = ctx.negative
    blueprint     = ctx.blueprint
    analysis      = ctx.analysis
    learned_style = ctx.learned_style
    _color_directive = ctx.color_directive
    prompt        = ctx.prompt

    # F3: "cambiale esto a más floral". Es un BUILD con component_spec, así que
    # entra por acá y corta todo lo de abajo: no se vuelve a pedir el plan al
    # LLM, no se llama a Flux y no se redibujan los otros adornos. Reusa el
    # hero y el plan que ya están en disco. Medido: el build completo pasó de
    # ~202 s a ~14 s.
    if getattr(job, "component_spec", None):
        return await _regen_component(c, job, design, ctx)

    # ── Paso 4-A.5: ComplementPlan (Fase 2) ──────────────────────────
    # Va ANTES del compositor: el LLM ve el render ya generado y decide
    # wordmark / seal / body_copy / estrategia del frente, y el compositor
    # necesita ese plan para renderizar los complementos como capas. Antes
    # el plan se calculaba en 4-D.5 (después del compositor), así que los
    # complementos se planificaban y se descartaban.
    front_art_path = None
    plan_for_meta = None
    # Fase 2B: se declara FUERA del try porque layer_compositor (step 4-A,
    # fuera de este bloque) lo consume. Antes vivía dentro del try y, si
    # complement_plan fallaba, el compositor reventaba con
    # "cannot access free variable 'graphic_assets'".
    graphic_assets: list[dict] = []
    _build_progress(c, design_id, "complement_plan")
    with L.step("complement_plan"):
        try:
            _did_short_c = design_id[:12]
            flux_cp_path = _Path(fname) if _Path(fname).is_absolute() else _Path(
                _outputs_dir, fname
            )
            _garment_cp = design.garment.value if design.garment else "tshirt"
            plan = None
            if flux_cp_path.exists():
                plan = await c.llm.plan_complements(
                    render_image    = flux_cp_path.read_bytes(),
                    garment         = _garment_cp,
                    style           = design.style.value,
                    analysis        = analysis,
                    idea            = design.idea,
                    diptych_hint    = blueprint.narrative_diptych.to_prompt_directive()
                                     if (blueprint and getattr(blueprint, "narrative_diptych", None)) else "",
                    typography_hint = blueprint.typography.to_prompt_directive()
                                     if (blueprint and getattr(blueprint, "typography", None)) else "",
                )
            plan_for_meta = plan.to_dict() if plan else None

            # Arte independiente del frente según el plan (CROP / GENERATE / fallback)
            if plan and plan.front_design and plan.front_design.strategy.value != "none":
                from core.use_cases.front_art import crop_front_art

                if plan.front_design.strategy.value == "generate" and plan.front_design.generate_hint:
                    try:
                        # El motivo del frente hereda la directiva de color del
                        # estilo para no salir de otra paleta (o en gris).
                        _front_prompt = plan.front_design.generate_hint
                        if _color_directive:
                            _front_prompt = f"{_front_prompt} {_color_directive}"
                        _build_progress(c, design_id, pct=25, phase="Dibujando el frente")
                        _fname_front = await c.flux.generate(
                            prompt     = _front_prompt,
                            negative   = negative,
                            width      = job.width,
                            height     = job.height,
                            design_dir = _design_dir,
                            # CRÍTICO: sin name_hint esta imagen se guardaba como
                            # artwork_<id>.png y PISABA el arte principal del
                            # diseño (el que ve el Studio). El nombre además tiene
                            # que coincidir con el que se persiste como
                            # front_art_url más abajo, o la URL del frente da 404
                            # y el visor 3D se queda sin estampa frontal.
                            name_hint  = "front_art",
                        )
                        _front_cand = _Path(_fname_front) if _Path(_fname_front).is_absolute() else _Path(
                            _outputs_dir, _fname_front
                        )
                        if _front_cand.exists():
                            front_art_path = _front_cand
                    except Exception as _genf:
                        L.warn(f"complement_plan: GENERATE falló ({_genf}) — degradando a CROP")

                if not front_art_path:
                    _front_bytes = await asyncio.get_running_loop().run_in_executor(
                        None,
                        lambda: crop_front_art(
                            flux_bytes = flux_cp_path.read_bytes(),
                            crop_hint  = plan.front_design.crop_hint or "",
                        ),
                    )
                    front_art_path = _design_dir / f"front_art_{_did_short_c}.png"
                    front_art_path.write_bytes(_front_bytes)
                    try:
                        c.storage.save_bytes(
                            f"{design_id}/front_art_{_did_short_c}.png",
                            _front_bytes,
                            content_type="image/png",
                        )
                    except Exception:
                        pass

            # ── Fase 2B: elementos gráficos extra, cada uno dibujado en CPU ──
            #
            # El mínimo de composición se garantiza ACÁ, antes de dibujar, y no
            # confiando en que el LLM devuelva quince cosas: devolvía 1–3 y el
            # `[:3]` de abajo se comía el resto. Con la garantía en el dominio,
            # el forjado dibuja lo que el plan propone y completa con el
            # inventario si sobra hueco, así que el conteo deja de depender del
            # humor del modelo.
            if plan is not None:
                try:
                    from core.domain.complements import (
                        ensure_minimum_elements, MIN_COMPOSITION_ELEMENTS,
                    )
                    _before = plan.count_layers()
                    # per_side: no para hasta que el reverso Y el frente
                    # lleguen al mínimo. Medido: con la garantía sólo por
                    # prenda total quedaban 13 de un lado y 18 del otro.
                    _added = ensure_minimum_elements(
                        plan, side="both", per_side=True,
                    )
                    _after = plan.count_layers()
                    if _added:
                        L.info(
                            f"composición corta ({_before} capas) → {_added} elementos "
                            f"del inventario añadidos: {_after} capas "
                            f"(mínimo {MIN_COMPOSITION_ELEMENTS})"
                        )
                except Exception as _min_exc:
                    L.warn(f"no se pudo completar la composición: {_min_exc}")

            if plan and getattr(plan, "graphic_elements", None):
                for _i, _el in enumerate(
                    plan.graphic_elements[:MAX_EXTRA_ELEMENTS], start=1
                ):
                    try:
                        # La descripción del plan es la que elige la familia del
                        # adorno. La directiva de color NO se le mezcla: habla de
                        # tonos ("ocre apagado") y eso no debe decidir si sale un
                        # floral o un geométrico — el color sale de la paleta.
                        _el_desc = _el.prompt or ""
                        # Sub-progreso por componente. Antes esto cubría una
                        # llamada a Flux de ~134 s por extra; ahora cada adorno
                        # tarda ~0,3 s, pero el paso se reporta igual para que
                        # la barra avance por componente y no de golpe.
                        _n_extras = min(len(plan.graphic_elements), MAX_EXTRA_ELEMENTS)
                        _build_progress(
                            c, design_id,
                            pct     = 30 + int(20 * (_i - 1) / max(1, _n_extras)),
                            phase   = f"Generando extra {_i} de {_n_extras}"
                                      f" ({_el.role.value})",
                        )
                        # Aislamiento: el extra se pega ENCIMA del arte, así que
                        # tiene que llegar como recorte, no como escena. Sin
                        # esto Flux devuelve un paisaje a sangre y la quitarre
                        # de fondo por umbral (que asume fondo casi blanco y
                        # uniforme) no toca nada: el extra queda opaco y se
                        # pega como un rectángulo sobre la camiseta.
                        # ── El adorno se DIBUJA, no se genera ────────────────
                        # Antes esto era una llamada a Flux por componente. Medido
                        # sobre el diseño de prueba: 5 de 6 devolvieron lienzos
                        # en blanco (94–100% de píxeles blancos, ~0% de tinta),
                        # a 134 s cada uno, y el recorte de fondo los terminaba
                        # borrando hasta dejarlos en 0.0%. Además ComfyUI se
                        # mataba por RAM a mitad de camino y el fallo quedaba
                        # como un WARN con el build reportando `OK`.
                        #
                        # Un ornamento geométrico no necesita un modelo de
                        # difusión para existir. Se dibuja en CPU en ~270 ms,
                        # nunca sale vacío y da lo mismo en cada corrida. La
                        # descripción del plan sigue mandando: es la que elige
                        # la familia del adorno, así que "más floral" o "más
                        # geométrico" siguen pidiendo un dibujo distinto.
                        from core.use_cases.ornaments import (
                            derive_ink_color, ink_coverage, render_ornament,
                        )
                        _orn_bytes, _orn_name = await asyncio.get_running_loop().run_in_executor(
                            None,
                            lambda: _render_component(
                                role=_el.role.value,
                                description=_el_desc,
                                palette=getattr(plan, "dominant_palette", None),
                                hero_path=flux_cp_path,
                                design_id=design_id,
                                idx=_i,
                                short=_did_short_c,
                                text=getattr(_el, "text", "") or "",
                            ),
                        )
                        # Un componente vacío es peor que uno ausente: se ve un
                        # cuadro en negro y el desglose miente. Se descarta y se
                        # dice, en vez de contarlo como generado.
                        if not _orn_bytes:
                            L.warn(
                                f"graphic_elements[{_i}] ({_el.role.value}) descartado: "
                                f"el adorno salió sin tinta"
                            )
                            continue
                        _el_name = _orn_name
                        _el_path = _design_dir / _el_name
                        _el_path.write_bytes(_orn_bytes)
                        try:
                            c.storage.save_bytes(
                                f"{design_id}/{_el_name}", _orn_bytes, content_type="image/png",
                            )
                        except Exception:
                            pass
                        graphic_assets.append({
                            "role": _el.role.value, "side": _el.side.value,
                            "scale": _el.scale, "path": str(_el_path),
                            "filename": _el_name, "caption": _el.caption,
                            # Viajan a la capa para que el creador muestre la
                            # tinta real de cada cuadro sin abrir el PNG.
                            "ink": _orn_coverage(_orn_bytes),
                            "description": _el_desc,
                            "text": getattr(_el, "text", "") or "",
                        })
                        # F1: cada componente nuevo aparece en vivo en el canvas.
                        _publish_live_scene(c, design_id, plan_for_meta, graphic_assets)
                    except Exception as _ele:
                        L.warn(f"graphic_elements[{_i}] ({_el.role.value}) falló: {_ele}")

            _update_cp = getattr(c.design_repo, "update_result_complement", None)
            if _update_cp and callable(_update_cp):
                _update_cp(
                    design_id,
                    plan_for_meta or {},
                    f"{design_id}/{front_art_path.name}" if front_art_path else "",
                )
            L.ok(
                f"ComplementPlan OK — front_strategy="
                f"{plan.front_design.strategy.value if plan and plan.front_design else 'none'} "
                f"front_art={'yes' if front_art_path else 'no'} "
                f"wordmark={bool(plan and plan.wordmark and plan.wordmark.text)} "
                f"seal={bool(plan and plan.seal and plan.seal.text)} "
                f"copy={bool(plan and plan.body_copy)} "
                f"graphics={len(graphic_assets)}"
            )
            if graphic_assets:
                for _ga in graphic_assets:
                    L.info(
                        f"  ↳ graphic {_ga['role']} ({_ga['side']}, "
                        f"scale={_ga['scale']:.2f}) → {_ga['filename']}"
                    )
            # F1: el plan (texto) ya está decidido → mostrarlo en vivo aunque
            # no haya extras gráficos.
            _publish_live_scene(c, design_id, plan_for_meta, graphic_assets)
        except Exception as e_cp2:
            L.warn(f"complement_plan falló (no crítico) — reverso usa arte completo: {e_cp2}")
            L.warn(f"complement_plan traceback:\n{traceback.format_exc()}")

    # ── Paso 4-A: LayerCompositor — 4 capas + filtros de producción ───
    compositor_result = None
    scene_json: Optional[dict] = None
    # F3: el PNG que se imprime. sale del grafo, no del hero crudo.
    print_flat_path = None
    print_flat_name = f"print_flat_{design_id[:12]}.png"
    breakdown_name = f"composition_breakdown_{design_id[:12]}.png"
    breakdown_url = None
    _build_progress(c, design_id, "layer_compositor")
    with L.step("layer_compositor"):
        try:
            # FIX BUG-NEW-15: LayerCompositor ya importado en el módulo (línea 41), no reimportar aquí
            _compositor = _LayerCompositor()
            # fname es la ruta relativa; construir path absoluto desde _design_dir
            flux_path = _Path(fname) if _Path(fname).is_absolute() else _Path(
                _outputs_dir, fname
            )
            if flux_path.exists():
                compositor_result = await asyncio.get_running_loop().run_in_executor(
                    None,
                    lambda: _compositor.compose(
                        flux_image_path       = flux_path,
                        blueprint             = blueprint,
                        target_size           = job.width,
                        generate_print_asset  = True,
                        learned_style         = learned_style,
                        complement_plan       = plan_for_meta,
                        graphic_assets        = graphic_assets,
                        side                  = "back",
                    )
                )
                L.ok(
                    f"LayerCompositor OK — capas: {compositor_result.layers_applied} "
                    f"filtros: {compositor_result.filters_applied}"
                )
                # F0: el grafo del diseño viaja a la DB dentro de
                # compositor_meta. Es lo que va a leer el creador para
                # mostrar las capas y lo que la IA va a mutar en vivo.
                if compositor_result.scene_json:
                    scene_json = compositor_result.scene_json
                    L.ok(
                        f"SceneGraph emitido — {len(scene_json.get('layers', []))} "
                        f"capas listas para el creador"
                    )
                    # F1: el grafo definitivo del compositor reemplaza al
                    # parcial en el canvas en vivo.
                    _publish_live_scene(
                        c, design_id, plan_for_meta, graphic_assets,
                        status="generating", scene=scene_json,
                    )
                    # F3: el desglose. Antes de seguir, se muestra la
                    # composición ARMADA POR PARTES — la original arriba y un
                    # cuadro por elemento abajo — para que se lea cada pieza y
                    # se vea cuál salió vacía. Es la fase donde más puede
                    # salir mal y era la más opaca.
                    try:
                        import io as _io
                        from PIL import Image as _PILImage
                        _hero_img = _PILImage.open(flux_path).convert("RGBA")
                        _hoja = _compositor.build_composition_breakdown(
                            hero=_hero_img, blueprint=blueprint,
                            learned_style=learned_style, plan=plan_for_meta,
                            graphic_assets=graphic_assets, size=job.width,
                        )
                        _buf = _io.BytesIO()
                        _hoja.save(_buf, format="PNG")
                        (_design_dir / breakdown_name).write_bytes(_buf.getvalue())
                        try:
                            c.storage.save_bytes(
                                f"{design_id}/{breakdown_name}", _buf.getvalue(),
                                content_type="image/png")
                        except Exception:
                            pass
                        _bd_scene = {
                            "canvas": job.width,
                            "layers": [{
                                "z": 0, "id": "breakdown", "kind": "image",
                                "name": "desglose de la composicion",
                                "asset_url": breakdown_name, "visible": True,
                                "locked": True, "blend": "normal",
                                "natural_size": [job.width, job.width],
                                "transform": {"x": 0.5, "y": 0.5,
                                              "scale": 1.0, "opacity": 1.0,
                                              "rotation": 0.0},
                                "fill": [255, 255, 255, 255], "meta": {},
                            }],
                        }
                        # Una sola publicación: fase + imagen juntas. Y una
                        # espera acotada, porque el compositor entero corre en
                        # ~400ms — sin esto el desglose es un parpadeo que
                        # nadie lee, y un desglose que no se lee no sirve.
                        _dw = float(os.getenv("F3_BREAKDOWN_DWELL", "6"))
                        _build_progress(
                            c, design_id, "composition_breakdown",
                            scene=_bd_scene,
                        )
                        breakdown_url = f"{design_id}/{breakdown_name}"
                        L.ok(
                            f"Desglose de la composición — {breakdown_name} "
                            f"({_dw:g}s para leerlo)"
                        )
                        await asyncio.sleep(_dw)
                    except Exception as e_bd:
                        L.warn(f"desglose de composición fallo (no critico): {e_bd}")
                    # F3: el MISMO grafo, renderizado a PNG transparente, es lo
                    # que se imprime. Antes MADWAYS recibía el hero crudo de
                    # Flux, así que en la camiseta salía la misma imagen
                    # adelante y atrás y las capas (titular, sello, extras) sólo
                    # existían en el editor.
                    try:
                        from core.use_cases.layer_compositor import render_scene_print
                        _print_png = render_scene_print(
                            scene_json, _design_dir, size=job.width)
                        if _print_png:
                            (_design_dir / print_flat_name).write_bytes(_print_png)
                            try:
                                c.storage.save_bytes(
                                    f"{design_id}/{print_flat_name}", _print_png,
                                    content_type="image/png")
                            except Exception:
                                pass
                            print_flat_path = _design_dir / print_flat_name
                            L.ok(
                                f"Print del grafo renderizado — {print_flat_name} "
                                f"({len(_print_png) // 1024} KB, {len(scene_json.get('layers', []))} capas)"
                            )
                    except Exception as e_pr:
                        L.warn(f"render del grafo para impression fallo (no critico): {e_pr}")
            else:
                L.warn(f"LayerCompositor: archivo no encontrado en {flux_path} (no crítico)")
        except Exception as e_comp:
            L.warn(f"LayerCompositor falló (no crítico): {e_comp}")
            L.warn(f"layer_compositor traceback:\n{traceback.format_exc()}")

    # ── Paso 4-B: ColorProfileGenerator — Pantone TPX ────────────────
    color_profile = None
    _build_progress(c, design_id, "color_profile")
    with L.step("color_profile"):
        try:
            if compositor_result and compositor_result.composed_png:
                from core.use_cases.color_profile import ColorProfileGenerator as _CPGen
                _cp_gen = _CPGen(n_colors=5)
                color_profile = await asyncio.get_running_loop().run_in_executor(
                    None,
                    lambda: _cp_gen.from_png_bytes(compositor_result.composed_png)
                )
                L.ok(
                    f"ColorProfile OK — {color_profile.ink_count} tintas: "
                    f"{color_profile.pantone_string}"
                )
                # ── FIX brecha-1: persistir SVG de paleta en storage + DB ──
                if color_profile.svg_bytes:
                    # FIX-DESIGNDIR: guardar palette.svg dentro del directorio del design
                    cp_svg_fname = f"{design_id}/palette.svg"
                    cp_svg_path  = _design_dir / "palette.svg"
                    try:
                        c.storage.save_bytes(cp_svg_fname, color_profile.svg_bytes, content_type="image/svg+xml")
                    except AttributeError:
                        import tempfile as _tf
                        with _tf.NamedTemporaryFile(delete=False, suffix="_palette.svg") as _f:
                            _f.write(color_profile.svg_bytes)
                        c.storage.save_file(_f.name, cp_svg_fname)
                    # También escribir directamente en disco como fallback
                    try:
                        cp_svg_path.write_bytes(color_profile.svg_bytes)
                    except Exception:
                        pass
                    _update_cp = getattr(c.design_repo, "update_result_color_profile", None)
                    if _update_cp and callable(_update_cp):
                        _update_cp(design_id, cp_svg_fname, {
                            "ink_count":     color_profile.ink_count,
                            "pantone_string": color_profile.pantone_string,
                            "swatches": [
                                {
                                    "hex":          sw.hex,
                                    "pantone_name": sw.pantone_code,
                                    "pantone_code": sw.pantone_code,
                                    "weight":       sw.weight_pct,
                                }
                                for sw in color_profile.swatches
                            ],
                        })
                        L.ok(f"ColorProfile SVG persistido → {cp_svg_fname}")
        except Exception as e_cp:
            L.warn(f"ColorProfile falló (no crítico): {e_cp}")

    # ── Paso 4-C: NarrativeCopyGenerator — copy editorial ────────────
    _build_progress(c, design_id, "narrative_copy")
    with L.step("narrative_copy"):
        try:
            if design.idea:
                from core.use_cases.narrative_copy import NarrativeCopyGenerator as _NCGen
                _nc_gen = _NCGen(
                    ollama_url = os.getenv("OLLAMA_LOCAL_URL", "http://ollama:11434"),
                    model      = os.getenv("OLLAMA_MODEL", "llama3.1:8b"),
                    use_llm    = True,
                )
                # BUG-3 FIX: era 3 llamadas find_by_id al mismo libro → 1 sola
                book_title = ""
                author     = ""
                if design.book_id:
                    _bk_narr = c.book_repo.find_by_id(design.book_id)
                    if _bk_narr and _bk_narr.analysis:
                        book_title = _bk_narr.analysis.titulo
                        author     = _bk_narr.analysis.autor
                book_title = book_title or getattr(design.idea, "nombre", "")
                narrative = await _nc_gen.generate(
                    book_title    = book_title,
                    author        = author,
                    blueprint     = blueprint,
                    color_profile = color_profile,
                    language      = "es",
                )
                # Guardar narrative en DB si el repo lo soporta
                _update_narrative = getattr(c.design_repo, "update_result_narrative", None)
                if _update_narrative and callable(_update_narrative):
                    narrative_dict = {
                        "headline":     narrative.headline,
                        "tagline":      narrative.tagline,
                        "body_copy":    narrative.body_copy,
                        "pitch_line":   narrative.pitch_line,
                        "hashtags":     narrative.hashtags,
                        "generated_by": narrative.generated_by,
                    }
                    _update_narrative(design_id, narrative_dict)
                L.ok(
                    f"NarrativeCopy OK ({narrative.generated_by}) — "
                    f'headline: {narrative.headline!r:.60}'
                )
        except Exception as e_nc:
            L.warn(f"NarrativeCopy falló (no crítico): {e_nc}")

    # ── Paso 4-D: PrintSVGGenerator — archivo de serigrafía ──────────
    _build_progress(c, design_id, "print_svg")
    with L.step("print_svg"):
        try:
            if color_profile and compositor_result and compositor_result.print_asset_png:
                from core.use_cases.print_svg import PrintSVGGenerator as _SVGGen
                _svg_gen = _SVGGen()
                _bk2 = c.book_repo.find_by_id(design.book_id) if design.book_id else None
                _title_svg  = (_bk2.analysis.titulo if _bk2 and _bk2.analysis else "")
                _author_svg = (_bk2.analysis.autor  if _bk2 and _bk2.analysis else "")
                svg_result = await asyncio.get_running_loop().run_in_executor(
                    None,
                    lambda: _svg_gen.from_print_asset(
                        png_bytes     = compositor_result.print_asset_png,
                        color_profile = color_profile,
                        design_id     = design_id,
                        book_title    = _title_svg,
                        author        = _author_svg,
                    )
                )
                # FIX-DESIGNDIR: guardar print.svg dentro del directorio del design
                print_svg_fname = f"{design_id}/print.svg"
                print_svg_path  = _design_dir / "print.svg"
                try:
                    c.storage.save_bytes(
                        print_svg_fname,
                        svg_result.svg_bytes,
                        content_type="image/svg+xml",
                    )
                except Exception:
                    import tempfile
                    with tempfile.NamedTemporaryFile(suffix=".svg", delete=False) as tf:
                        tf.write(svg_result.svg_bytes)
                        tf_path = tf.name
                    c.storage.save_file(tf_path, print_svg_fname)
                # También escribir directamente en disco como fallback
                try:
                    print_svg_path.write_bytes(svg_result.svg_bytes)
                except Exception:
                    pass
                _update_svg = getattr(c.design_repo, "update_result_print_svg", None)
                if _update_svg and callable(_update_svg):
                    _update_svg(
                        design_id     = design_id,
                        print_svg_url = print_svg_fname,
                        ink_layers    = [
                            {
                                "pantone_code": l.pantone_code,
                                "hex_color":    l.hex_color,
                                "label":        l.label,
                                "is_substrate": l.is_substrate,
                                "path_count":   l.path_count,
                                "coverage_pct": l.coverage_pct,
                            }
                            for l in svg_result.ink_layers
                        ],
                        has_outlines  = svg_result.has_outlines,
                        canvas_mm     = svg_result.canvas_mm,
                    )
                L.ok(
                    f"PrintSVG OK — {svg_result.ink_count} tintas, "
                    f"{svg_result.path_count} paths → {print_svg_fname}"
                )
        except Exception as e_svg:
            L.warn(f"PrintSVG falló (no crítico): {e_svg}")

    # ── Paso 4-E: compositor MADWAYS — mockup real sobre prenda ─────
    _build_progress(c, design_id, "madways_compositor")
    with L.step("madways_compositor"):
        try:
            c.design_repo.update_status(design_id, DesignStatus.GENERATING, progress=95)
            L.info("Compositor MADWAYS: generando mockup real sobre prenda...")

            from api.routers.mockup import compose_madways_mockup, TextConfig

            # v58.8: nombres incluyen design_id[:12] para ser identificables
            # fuera de su directorio y no colisionar en caché del browser.
            # Se define acá arriba porque el render del frente por caras también
            # lo usa; antes vivía al final del bloque, así que el intento de
            # generar print_flat_front explotaba con un NameError silencioso y
            # las dos caras terminaban imprimiendo el mismo arte.
            _did_short = design_id[:12]

            flux_path = _Path(fname) if _Path(fname).is_absolute() else _Path(_outputs_dir) / fname

            if not flux_path.exists():
                raise FileNotFoundError(f"Artwork no encontrado: {flux_path}")

            garment_val   = design.garment.value if design.garment else "tshirt"
            garment_color = getattr(job, "garment_color", None) or "1A1A1A"

            # Texto tipográfico desde el libro
            book_title_txt = ""
            author_txt     = ""
            if design.book_id:
                try:
                    _bk = c.book_repo.find_by_id(design.book_id)
                    if _bk and _bk.analysis:
                        book_title_txt = getattr(_bk.analysis, "titulo", "") or ""
                        author_txt     = getattr(_bk.analysis, "autor",  "") or ""
                except Exception:
                    pass

            text_cfg = TextConfig(
                line1    = book_title_txt[:60],
                line2    = author_txt[:60],
                line3    = "MADWAYS",
                position = "back_bottom",
            )

            # Generar mockup de frente y reverso
            loop = asyncio.get_running_loop()

            # FIX v58: frente — artwork dominante sin texto. La zona del
            # frente es 'center_chest' (era "back_center", que NO existe en
            # PRINT_ZONES: _resolve_position lo disolvía en silencio a
            # _SIDE_DEFAULT["front"] y el tamaño pedido se perdía).
            # F3: el DORSO imprime el GRAFO (hero + titular + sello + extras),
            # que es lo que el compositor declara como side="back". Antes
            # imprimía el hero crudo de Flux, así que esas capas no llegaban.
            #
            # El FRENTE usa el render del grafo filtrado por caras: así aparecen
            # adornos, wordmark y sello de ese lado. No recortamos al estilo del
            # front_art (crop), para evitar que queden fuera las piezas.
            from core.use_cases.layer_compositor import render_scene_print
            _front_from_graph = None
            front_art_path = None
            try:
                front_layers = [
                    l for l in (scene_json.get("layers") or [])
                    if isinstance(l, dict)
                    and (str(l.get("side", "both")).lower() in ("front", "both"))
                    and l.get("visible", True)
                ]
                if front_layers:
                    scene_front = {
                        "layers": front_layers,
                        "meta": scene_json.get("meta"),
                        "canvas": scene_json.get("canvas"),
                    }
                    _front_from_graph = render_scene_print(scene_front, _design_dir, size=job.width)
                    if _front_from_graph:
                        fname_front_graph = _design_dir / f"print_flat_front_{_did_short}.png"
                        fname_front_graph.write_bytes(_front_from_graph)
                        front_art_path = fname_front_graph
                        # F3: publicar el GRAFO COMPUESTO como front_art_url — el
                        # visor 3D y el mockup frontal deben mostrar las MISMAS
                        # capas (motivo + adornos + textos del lado frontal) que
                        # el diseño. Antes front_art_url apuntaba al motivo suelto
                        # de Flux (el "arte central" va en el dorso), así que el 3D
                        # mostraba otra imagen en vez de los componentes.
                        _upd_fa = getattr(c.design_repo, "update_result_complement", None)
                        if _upd_fa and callable(_upd_fa):
                            try:
                                _upd_fa(
                                    design_id,
                                    plan_for_meta or {},
                                    f"{design_id}/print_flat_front_{_did_short}.png",
                                )
                            except Exception as _e_fa:
                                L.warn(f"no se pudo publicar front_art_url del grafo: {_e_fa}")
            except Exception as e_fg:
                L.warn(f"no se pudo generar print_flat_front: {e_fg}")
            _front_src = _Path(front_art_path) if front_art_path else print_flat_path
            _back_src = print_flat_path or flux_path
            L.info(
                f"MADWAYS — frente: {_Path(_front_src).name if _front_src else '(sin arte)'}"
                f" | dorso: {_Path(_back_src).name}"
            )
            composed_front = await loop.run_in_executor(
                None,
                lambda: compose_madways_mockup(
                    design_path=str(_front_src if _front_src else _back_src),
                    color_hex=garment_color,
                    garment=garment_val,
                    position="center_chest",
                    canvas_size=job.width,
                    text_cfg=None,  # FIX v58: sin texto en frente — artwork habla solo
                )
            )
            # FIX v58: reverso — artwork grande + texto editorial con título y autor
            composed_back = await loop.run_in_executor(
                None,
                lambda: compose_madways_mockup(
                    design_path=str(_back_src),
                    color_hex=garment_color,
                    garment=garment_val,
                    position="full_back",
                    canvas_size=job.width,
                    text_cfg=text_cfg,  # FIX v58: texto solo en reverso
                )
            )

            fname_composed      = f"{design_id}/mockup_front_{_did_short}.png"
            fname_composed_back = f"{design_id}/mockup_back_{_did_short}.png"

            (_design_dir / f"mockup_front_{_did_short}.png").write_bytes(composed_front)
            (_design_dir / f"mockup_back_{_did_short}.png").write_bytes(composed_back)

            c.design_repo.update_result_back(design_id, image_url_back=fname_composed_back)

            _update_composed = getattr(c.design_repo, "update_result_composed", None)
            if _update_composed and callable(_update_composed):
                _update_composed(
                    design_id,
                    composed_url    = fname_composed,
                    print_asset_url = fname,
                    layers_applied  = ["garment_template", "artwork", "text_madways", "vignette"],
                    filters_applied = ["remove_white_bg", "blend_mode", "madways_vignette"],
                    # F3: el desglose viaja en ESTA escritura. compositor_meta se
                    # arma de cero acá, así que un update aparte posterior lo
                    # borraría (y lo borraba).
                    breakdown       = breakdown_url,
                    # F0: el grafo ya emitido por LayerCompositor. Si el
                    # compositor no corrió (flujo sin madways), el grafo se
                    # construye igual desde los assets para que el creador
                    # nunca se quede sin capas que mostrar.
                    scene = scene_json or _scene_fallback(
                        design_id, plan_for_meta, graphic_assets
                    ),
                )

            L.ok(
                f"Compositor MADWAYS OK — "
                f"frente: {fname_composed} | "
                f"reverso: {fname_composed_back} | "
                f"{len(composed_front)//1024}KB + {len(composed_back)//1024}KB"
            )

        except Exception as e_back:
            L.warn(f"Compositor MADWAYS falló (no crítico): {e_back} — continuando sin mockup")

    # ── Paso 4-E.5: versión SIN FONDO (PNG transparente) ─────────────
    # El render crudo (image_url) es la versión "con fondo" para aprobación;
    # el asset de impresión sin fondo (print_asset_url) se generaba recién
    # al aprobar. Ahora se genera acá, tras el compositor, para que desde
    # la generación existan AMBAS versiones (con y sin fondo).
    _build_progress(c, design_id, "version_sin_fondo")
    with L.step("version_sin_fondo"):
        try:
            # F3: relleno por regiones, NO remove_background_ai. Con
            # BOOKMERCH_REMBG sin poner a 1, remove_background_ai cae al umbral
            # por color, y ese umbral no recorta un fondo: borra los píxeles
            # claros. Medido sobre este mismo hero, 22,6% de tinta:
            #
            #     umbral global  ->  15,1 puntos de dibujo de menos
            #     relleno por borde ->  conserva el blanco encerrado
            #
            # Es el asset que va a imprenta, así que la diferencia no es
            # cosmética: es el dibujo de la camiseta.
            from core.use_cases.background_removal import remove_background_auto
            flux_bytes = flux_path.read_bytes()
            nobg_bytes = await asyncio.get_running_loop().run_in_executor(
                None, lambda: remove_background_auto(flux_bytes, crop=False)
            )
            nobg_fname = f"{design_id}/artwork_nobg_{design_id[:12]}.png"
            (_design_dir / f"artwork_nobg_{design_id[:12]}.png").write_bytes(nobg_bytes)
            try:
                c.storage.save_bytes(nobg_fname, nobg_bytes, content_type="image/png")
            except Exception:
                pass
            _update_asset = getattr(c.design_repo, "update_result_print_asset", None)
            if _update_asset and callable(_update_asset):
                _update_asset(design_id, nobg_fname)
            else:
                _cur = c.design_repo.find_by_id(design_id) if hasattr(c.design_repo, "find_by_id") else None
                _upd_c = getattr(c.design_repo, "update_result_composed", None)
                if _upd_c and callable(_upd_c):
                    _upd_c(design_id, getattr(_cur, "composed_url", "") or "", nobg_fname)
            L.ok(f"Versión sin fondo OK — {len(nobg_bytes)//1024}KB → {nobg_fname}")
        except Exception as e_nobg:
            L.warn(f"Versión sin fondo falló (no crítico): {e_nobg}")

    # ── Paso 4-F: asegurar estado AWAITING_APPROVAL (fix auditoría) ────
    # update_result (Paso 3) ya puso AWAITING_APPROVAL/100 tras el render
    # Flux, pero el paso madways_compositor lo pisa con GENERATING/95 →
    # el diseño quedaba atascado en "generating" y nunca llegaba a la
    # pantalla de aprobación del frontend. Restauramos el estado final.
    _approved_ok = True
    with L.step("marcar_aprobacion_pendiente"):
        try:
            c.design_repo.update_status(design_id, DesignStatus.AWAITING_APPROVAL, progress=100)
            L.ok(f"Diseño listo para aprobación — status=awaiting_approval (100%)")
        except Exception as e_aa:
            L.warn(f"No se pudo marcar aprobación pendiente (no crítico): {e_aa}")

    # ── Paso 4-F.5 (F2): el agente afina la composición EN VIVO ────────
    # Corre ANTES de cerrar el stream, a propósito: así la persona ve a la
    # IA ajustando sobre el mismo grafo que tiene delante, no una versión
    # distinta que aparece recién al recargar. Usa el mismo
    # MutateSceneUseCase que el arrastre manual —una sola verdad— y cada
    # ajuste viaja por SSE con su motivo, para que se pueda discutir.
    # Es best-effort: si el LLM falla o tarda, el diseño ya está listo.
    _passes = int(getattr(settings, "agent_refine_passes", 0) or 0)
    if _passes > 0 and scene_json:
        with L.step("agente_afina_composicion"):
            _build_progress(c, design_id, "agente_afina")
            _ag_analysis = locals().get("analysis")
            _notas: list[str] = []
            for _i in range(_passes):
                try:
                    _cur = await c.mutate_scene.load_scene_async(design_id)
                    # `_cur` sale de la base: si el jsonb está corrupto puede
                    # ser una lista y `_cur.get` reventaría con
                    # AttributeError, que el except de abajo se comería como
                    # "el LLM falló". Un dato feo se dice como tal.
                    if not isinstance(_cur, dict) or len(_cur.get("layers") or []) < 2:
                        if _cur is not None and not isinstance(_cur, dict):
                            L.warn(f"El diseño {design_id} tiene la escena corrupta; el agente no afina")
                        break
                    _deltas = await c.llm.refine_composition(
                        scene=_cur,
                        idea=getattr(design, "idea", None),
                        garment=design.garment.value if getattr(design, "garment", None) else "tshirt",
                        style=design.style.value if getattr(design, "style", None) else "lineart",
                        visual_tone=getattr(_ag_analysis, "tono_dominante", "") if _ag_analysis else "",
                        notas_previas=_notas,
                    )
                    if not _deltas:
                        L.ok(f"Agente pase {_i + 1}: la composición ya está bien — sin cambios")
                        break
                    # El lock de escena puede estar tomado por la persona
                    # arrastrando en ese instante. Se reintenta: abandonar el
                    # pase entero por eso sería darle la razón a la carrera.
                    _res = None
                    for _try in range(3):
                        try:
                            _res = await c.mutate_scene.execute_async(
                                design_id, _deltas, source="agente")
                            break
                        except ConflictError as e_conf:
                            if _try == 2:
                                raise e_conf
                            await asyncio.sleep(0.2 * (_try + 1))
                    if _res is None:
                        continue
                    # Si no refrescáramos scene_json, el publish de cierre
                    # (done=True, más abajo) republicaría el grafo viejo y
                    # el canvas vería los ajustes del agente desaparecer.
                    if _res.get("scene"):
                        scene_json = _res["scene"]
                    _n = len(_res.get("applied") or [])
                    for _d in _deltas:
                        if _d.get("reason"):
                            _notas.append(_d["reason"])
                    L.ok(f"Agente pase {_i + 1}: {_n} ajuste(s) aplicados en vivo")
                except Exception as e_ag:
                    L.warn(f"Agente pase {_i + 1} falló (no crítico): {e_ag}")
                    break

    # F1: cerrar el stream en vivo — el canvas deja de escuchar.
    # El 100 va también a la BD: el agente (agente_afina, 97%) corre DESPUÉS
    # de marcar_aprobacion_pendiente y se come ese 100. Sin reescribirlo, la
    # barra moría en 97% justo cuando el trabajo ya estaba hecho.
    try:
        c.design_repo.update_progress(design_id, 100)
    except Exception:
        pass
    _publish_live_scene(
        c, design_id, plan_for_meta, graphic_assets,
        status="awaiting_approval", done=True, scene=scene_json,
        progress=100, phase="Camiseta lista",
    )



async def _comfyui_free_memory() -> bool:
    """Descarga los modelos de ComfyUI y libera memoria vía su propia API /free.

    SEGURIDAD: esto reemplaza al restart del contenedor por docker.sock. El socket
    de Docker equivale a root sobre el host (con él se puede lanzar cualquier
    container con `-v /:/host` y tomar el host entero) y sólo se usaba para dos
    cosas triviales: reiniciar ComfyUI y leer su RSS. ComfyUI ya expone
    `POST /free` justamente para descargar modelos — o sea que el restart era un
    martillo mucho más grande que la operación pedida, y además costaba 30-60s de
    recarga en el próximo job.

    No usa el socket, no toca VRAM (eso lo sigue gobernando el orquestador) y es
    idempotente: si no hay nada cargado, el /free es instantáneo y no-op.

    OJO — EL HTTP 200 NO SIGNIFICA QUE SE LIBERÓ (medido 2026-09-27):
    con los modelos de Flux cargados, POST /free respondió 200 y el RSS del
    contenedor no se movió: 8.387 GiB -> 8.386 GiB tras 20 s. El allocator de
    PyTorch en este build (--lowvram) no devuelve la memoria al kernel. Por eso
    este bool sólo significa "el request se envió", NO "la RAM se liberó", y este
    módulo nunca debe reportarlo como éxito: la verificación real corre en el
    host, en el timer `bookmerch-comfyui-ram-watchdog.timer`, que sí puede medir
    el RSS con docker y reiniciar el contenedor si sigue reteniendo.
    """
    try:
        async with httpx.AsyncClient(timeout=30.0) as c:
            r = await c.post(
                f"{COMFYUI_URL}/free",
                json={"unload_models": True, "free_memory": True},
            )
            return r.status_code == 200
    except Exception as e:
        L.warn(f"ComfyUI /free falló ({type(e).__name__}: {e})")
        return False


def _comfyui_rss_bytes() -> int:
    """DEPRECADO — devolvía 0 siempre. Se conserva sólo como no-op de transición.

    Leía el RSS del contenedor por el socket de Docker, que ya no se monta
    (ver _comfyui_free_memory). No hay reemplazo por HTTP: la API de ComfyUI sólo
    expone `/system_stats` y esa imagen no reporta `ram_*` (sin psutil), y con
    --lowvram los pesos viven en RAM y seoltip a VRAM por capa, así que el VRAM
    libre tampoco sirve como proxy del RSS. La decisión dejó de ser "medir y
    decidir": ahora siempre se libera, que es la acción que queríamos.
    """
    return 0




# (v73 usaba aquí _COMFYUI_RSS_IDLE_LIMIT y _COMFYUI_FREED_POLL_S para medir el
#  RSS por docker.sock y decidir si reiniciar. Se fueron con el socket: ahora
#  siempre se llama POST /free, sin umbral ni polling.)


async def _ensure_comfyui_freed_before_llm(ctx: str = "") -> None:
    """v73 — ANTES de un paso LLM (Ollama): que ComfyUI suelte la RAM que retiene.

    Con --lowvram ComfyUI deja ~4.5-7.5 GB de pesos de Flux residentes en el host
    aunque esté ocioso; si encima se carga un modelo de Ollama, el host entra en
    swap y se congela.

    ANTES: medir RSS por docker.sock y, si superaba el umbral, reiniciar el
    contenedor. Ahora: `POST /free` (models fuera + gc), que es la acción que se
    buscaba, sin root sobre el host y sin 30-60s de recarga después.

    PERO /free NO LIBERA (medido): devuelve 200 y el RSS no se mueve. Así que
    esto ya NO se considera "la protección" — es sólo un intento barato y
    best-effort. La protección real es el watchdog del host
    (`bookmerch-comfyui-ram-watchdog.timer`), que mide el RSS de verdad y
    reinicia el contenedor si sigue reteniendo. Este mensaje dice exactamente
    eso para que nadie confíe en un "OK" que no significa nada.
    """
    if await _comfyui_free_memory():
        L.info(f"ComfyUI: /free enviado (200) antes del paso LLM ({ctx}) — NO "
               f"verificado; la garantía real es el watchdog del host, no esto")
    else:
        L.warn(f"/free falló antes del paso LLM ({ctx}) — prosiguiendo; "
               f"cubierto por el watchdog del host")


# ══════════════════════════════════════════════════════════════════════════
#  ESPERAR SETUP DEL DOWNLOADER
# ══════════════════════════════════════════════════════════════════════════


async def _prereqs_ready(c) -> bool:
    """True si el setup real está listo: Ollama con su modelo y ComfyUI vivas."""
    try:
        ollama = await c.llm.ping()
        flux   = await c.flux.ping()
        return bool(ollama.get("ok") and ollama.get("model_ready") and flux.get("ok"))
    except Exception:
        return False


async def wait_for_setup(c) -> None:
    """
    Espera a que el model-downloader marque setup:ready=1 en Redis.
    Loguea el progreso de fase cada 30s.
    El worker NUNCA bloquea el arranque si ya esta listo.
    """
    L.phase("ESPERA SETUP")
    L.info("Verificando estado del setup (setup:ready en Redis)...")

    state = await c.setup_state.get_state()
    if state.ready:
        L.ok("Setup ya completado — arrancando worker inmediatamente")
        L.debug(f"  ollama_ready={state.ollama_ready}  flux_ready={state.flux_ready}  phase={state.phase!r}")
        return

    L.info("Setup no completado — esperando al downloader (máx 30 min antes de reiniciar)...")

    # FIX self-heal: Redis corre sin persistencia y puede perder las keys
    # setup:* en un reinicio aunque el model-downloader ya haya terminado
    # (es one-shot y no vuelve a correr). Si los prerrequisitos reales ya
    # están listos (Ollama con modelo + ComfyUI), marcamos el setup completo.
    if await _prereqs_ready(c):
        await c.setup_state.mark_ollama_ready()
        await c.setup_state.mark_flux_ready()
        await c.setup_state.mark_complete()
        L.ok("Setup self-heal: Ollama y ComfyUI ya estaban listos — setup marcado completo")
        return

    last_phase = None
    i = 0
    # FIX v38-BAJO: límite de 900 iteraciones × 2s = 30 min de espera máxima.
    # Si el model-downloader crashea sin marcar setup:ready=1, el worker no
    # quedará bloqueado eternamente — saldrá con SystemExit y Docker lo reiniciará.
    MAX_WAIT_ITERATIONS = 900
    while i < MAX_WAIT_ITERATIONS:  # FIX: reemplaza while True sin escape
        await asyncio.sleep(2)
        try:
            state = await c.setup_state.get_state()
        except Exception as e:
            if i % 30 == 0:
                L.warn(f"  Redis no responde: {e} — reintentando...")
            continue

        i += 1
        if state.ready:
            L.ok(f"Setup completado! ollama={state.ollama_ready} flux={state.flux_ready} ({i * 2}s)")
            return

        # Loguear cambios de fase
        if state.phase != last_phase:
            L.info(f"  Setup fase: {state.phase!r} | ollama={state.ollama_ready} flux={state.flux_ready}")
            last_phase = state.phase

        # Progreso periodico
        if i > 0 and i % 30 == 0:
            L.info(f"  ...{i * 2}s esperando — fase actual: {state.phase!r}")
            # Re-chequear prerrequisitos reales por si el worker arrancó
            # antes de que Ollama/ComfyUI estuvieran listos (self-heal).
            if await _prereqs_ready(c):
                await c.setup_state.mark_ollama_ready()
                await c.setup_state.mark_flux_ready()
                await c.setup_state.mark_complete()
                L.ok(f"Setup self-heal: prerrequisitos listos tras {i * 2}s — continuando")
                return
            # Tambien loguear el ultimo mensaje del downloader si esta en Redis
            try:
                import redis as redis_lib
                r = redis_lib.from_url(REDIS_URL, decode_responses=True, socket_timeout=2)
                last_line = r.get("log:downloader:last_line") or r.get("log:last_line") or ""
                if last_line:
                    L.debug(f"  Downloader ultimo log: {last_line[:120]}")
            except Exception:
                pass

    # FIX v38-BAJO: si se agota el tiempo de espera, salir para que Docker reinicie
    L.error(f"Tiempo de espera agotado tras {MAX_WAIT_ITERATIONS * 2}s. El model-downloader no completó el setup. Saliendo para reinicio.")
    raise SystemExit(1)


# ══════════════════════════════════════════════════════════════════════════
#  MAIN LOOP
# ══════════════════════════════════════════════════════════════════════════

async def _recover_stuck_designs(c, r) -> int:
    """Marca como fallidos los designs cuyo render se perdió a mitad de camino.

    Caso real (2026-10-01): un reinicio del worker en pleno GENERATE dejó el
    design clavado en 'generating' 80% para siempre. El job de Redis se
    reencolaba o expiraba, pero nadie volvía a mirar la fila del design: en la
    UI quedaba generando indefinidamente, sin error y sin forma de saber qué
    pasó. Los libros ya tenían este rescate (_recover_stuck_books); a los
    designs les faltaba.

    A diferencia de los libros NO se reencola el render: son ~20 min de GPU y
    ya se gastaron. Se marca ERROR para que la persona decida si reintenta.
    Sólo entra lo que no tiene ningún job vivo en Redis, con antigüedad
    suficiente para no pisar un render recién encolado. Devuelve cuántos marcó.
    """
    import json as _json_recovery

    recovered = 0
    try:
        JOB_PREFIX = "bookmerch:job:"
        active_dids: set[str] = set()
        cursor = 0
        while True:
            cursor, keys = r.scan(cursor, match=f"{JOB_PREFIX}*", count=200)
            for key in keys:
                raw = r.get(key)
                if not raw:
                    continue
                try:
                    did = _json_recovery.loads(raw).get("design_id")
                except Exception:
                    continue
                if did:
                    active_dids.add(did)
            if cursor == 0:
                break

        now = time.time()
        # La edad se filtra en SQL: la entidad Design no trae created_at.
        stuck_ids = c.design_repo.find_stuck(
            sorted(_STUCK_DESIGN_STATUSES), now - _STUCK_MIN_AGE_S,
        )
        for did in stuck_ids:
            if did in active_dids:
                continue
            try:
                # F3: un diseño atascado.forjándose conserva la imagen y las
                # capas que salieron, así que no se tira a la basura: vuelve a
                # "listo para construir" y el botón retoma lo que falte. Sólo se
                # marca ERROR cuando no hay ni arte crudo que salvar.
                _has_art = False
                _was_building = False
                try:
                    _d = c.design_repo.find_by_id(did)
                    _has_art = bool(getattr(_d, "image_url", ""))
                    _was_building = getattr(_d, "status", None) == DesignStatus.BUILDING
                except Exception:
                    pass
                if _has_art and _was_building:
                    c.design_repo.update_status(did, DesignStatus.AWAITING_APPROVAL, progress=100)
                    c.live_scene.publish(did, None, status="awaiting_approval", done=True, notes=[{
                        "source": "sistema",
                        "op":     "design_stuck",
                        "layer":  "",
                        "reason": "El forjado se interrumpió (el worker se reinició). "
                                  "Podés volver a construir la camiseta: conserva lo "
                                  "que ya salió.",
                    }])
                else:
                    c.design_repo.update_status(did, DesignStatus.ERROR)
                    c.live_scene.publish(did, None, status="error", done=True, notes=[{
                        "source": "sistema",
                        "op":     "design_stuck",
                        "layer":  "",
                        "reason": "El render se interrumpió (el worker se reinició). "
                                  "Podés regenerarlo.",
                    }])
            except Exception as e:
                L.warn(f"  No se pudo marcar el design {did} como fallido: {e}")
                continue
            recovered += 1
            L.warn(f"  Design huérfano recuperado: {did}")
    except Exception as e:
        L.warn(f"Rescate de designs atascados: no se pudo verificar — {e}")
    return recovered


async def _recover_stuck_books(c, r) -> int:
    """Reencola libros cuyo job se perdió y quedaron en estado intermedio.

    v72 — caso real (Kamasutra 2026-09-22): un job ANALYZE cuyo worker murió
    deja el book en 'analyzing'; la key Redis del job ('bookmerch:job:*')
    expira a los 3600s (_PROCESSING_TTL) y job_recovery (que solo mira Redis)
    ya no lo encuentra al arrancar → libro atascado para siempre.

    Fix: además de escanear Redis, consultar la DB por libros con estado
    en curso (queued/extracting/analyzing/generating_ideas) que NO tengan
    ningún job vivo en Redis y sean mayores a _STUCK_MIN_AGE_S → reencolar
    un ANALYZE nuevo (la caché de content_hash hace el re-proceso rápido
    si el libro ya se analizó). Devuelve cuántos recuperó.
    """
    import json as _json_recovery
    import uuid as _uuid_recovery
    from core.domain.entities import GpuJob, JobType as _JobType
    from infrastructure.redis import _job_to_dict

    recovered = 0
    try:
        # book_ids que tienen un job vivo (cualquier estado) en Redis
        JOB_PREFIX = "bookmerch:job:"
        active_bids: set[str] = set()
        cursor = 0
        while True:
            cursor, keys = r.scan(cursor, match=f"{JOB_PREFIX}*", count=200)
            for key in keys:
                raw = r.get(key)
                if not raw:
                    continue
                try:
                    active_bids.add(_json_recovery.loads(raw).get("book_id"))
                except Exception:
                    continue
            if cursor == 0:
                break

        now = time.time()
        for b in c.book_repo.find_all():
            if b.status.value not in _STUCK_STATUSES:
                continue
            if b.id in active_bids:
                continue
            # clamp: timestamps futuros (clock skew) → age=0 → nunca se tocan
            age = max(0.0, (now - b.created_at) if b.created_at else 0.0)
            if age < _STUCK_MIN_AGE_S:
                continue
            job = GpuJob(
                id           = str(_uuid_recovery.uuid4()),
                type         = _JobType.ANALYZE,
                book_id      = b.id,
            )
            r.set(f"{JOB_PREFIX}{job.id}", _json_recovery.dumps(_job_to_dict(job)))
            r.rpush("gpu:queue", job.id)
            # v73.3: el lock global queda tomado por el NUEVO job id. Si era el
            # mismo pipeline que estaba activo (crash del worker), lo rebindea;
            # si el lock expiró, lo retoma — el análisis recuperado manda.
            try:
                await c.pipeline_lock.force_set(job.id)
            except Exception as _pl:
                L.warn(f"  No se pudo rebindear pipeline lock (no crítico): {_pl}")
            try:
                c.book_repo.update_status(b.id, BookStatus.QUEUED, 0)
            except Exception as _db_err:
                L.warn(f"  No se pudo resetear status de {b.id}: {_db_err}")
            recovered += 1
            L.warn(
                f"  Libro atascado recuperado: {b.id} ({b.filename} — "
                f"status={b.status.value} age≈{age/60:.0f}min) — reencolando ANALYZE"
            )
        if recovered:
            L.warn(f"Stuck-books recovery: {recovered} libro(s) reencolado(s)")
        return recovered
    except Exception as e:
        L.warn(f"Stuck-books recovery: falló el escaneo (no crítico): {e}")
        return 0


async def main():
    L.header("BookMerch GPU Worker")
    L.info(f"Log completo en: {L.log_file_path()}")
    L.dump_env()

    L.info(f"  OLLAMA_URL:   {OLLAMA_URL}")
    L.info(f"  COMFYUI_URL:  {COMFYUI_URL}")
    L.info(f"  OLLAMA_MODEL: {OLLAMA_MODEL}")
    L.info(f"  LOG_DIR:      {LOG_DIR}")
    L.info("  Gestión de VRAM: delegada al orquestador (ver ORCHESTRATOR_URL)")

    # Inicializar container
    with L.step("init_container"):
        c = get_container()
        await c.gpu_state.set_idle()  # limpiar estado por si hubo crash anterior
        llm_mode = (await c.llm_config.get_mode()).value
        L.ok(f"Container inicializado — modo LLM: {llm_mode}")

    # Esperar al downloader
    await wait_for_setup(c)

    # ── Validar nodos de ComfyUI (detecta ComfyUI-GGUF faltante al arranque) ──
    with L.step("validate_comfyui_nodes"):
        try:
            missing = await c.flux.validate_nodes()  # BUG-8 FIX: atributo es c.flux, no c.image_generator
            if missing:
                L.error(
                    f"⚠ Worker arrancando con nodos faltantes: {missing} — "
                    f"las generaciones fallarán con 400 Bad Request hasta que "
                    f"se instalen. Reinicia el contenedor de ComfyUI."
                )
            else:
                L.ok("ComfyUI nodes OK")
        except AttributeError:
            pass  # c.flux puede no ser ComfyUIAdapter en modo CPU (no tiene validate_nodes)


    # ── Job recovery: reencolar jobs huérfanos al arranque ─────────────────
    # FIX v38-CRIT-2: El mecanismo anterior usaba "bookmerch:jobs:processing",
    # clave que RedisGpuJobRepository.dequeue() nunca escribía → siempre vacía.
    # Nuevo mecanismo: escanear claves bookmerch:job:* en Redis y reencolar los
    # que tengan status "processing" (stuck jobs de sesiones anteriores).
    # Esto funciona porque enqueue() persiste el objeto JSON del job en
    # "bookmerch:job:{id}" antes de hacer RPUSH a gpu:queue.
    #
    # FIX EJ-5 (task 3): además de "processing", recuperar jobs "queued"
    # huérfanos (worker murió entre blpop y marcar processing: el job salió
    # de la cola pero nunca fue marcado ni procesado → su key quedaba "queued"
    # y fuera de gpu:queue, y el recovery viejo no lo tocaba: se perdía
    # para siempre). Con un job "queued" dentro de la cola NO se toca (normal).
    with L.step("job_recovery"):
        try:
            import redis as _redis_lib
            _r_recovery = _redis_lib.from_url(REDIS_URL, decode_responses=True,
                                               socket_connect_timeout=3, socket_timeout=3)
            import json as _json_recovery
            QUEUE_KEY  = "gpu:queue"
            JOB_PREFIX = "bookmerch:job:"

            # Obtener IDs ya en cola para no duplicar
            queued_ids = set(_r_recovery.lrange(QUEUE_KEY, 0, -1))

            recovered = 0
            cursor = 0
            while True:
                cursor, keys = _r_recovery.scan(cursor, match=f"{JOB_PREFIX}*", count=100)
                for key in keys:
                    raw = _r_recovery.get(key)
                    if not raw:
                        continue
                    try:
                        job_data = _json_recovery.loads(raw)
                    except Exception:
                        continue
                    job_id = job_data.get("id", "")
                    status = job_data.get("status", "")
                    # Reencolar solo jobs huérfanos: "processing" (worker murió
                    # a mitad de job) o "queued" fuera de la cola (murió entre
                    # blpop y el marcado). Jobs "done"/"error:*" jamás se tocan.
                    if status in ("processing", "queued") and job_id and job_id not in queued_ids:
                        # Resetear status a queued antes de reencolar
                        job_data["status"] = "queued"
                        _r_recovery.set(key, _json_recovery.dumps(job_data))
                        _r_recovery.rpush(QUEUE_KEY, job_id)
                        queued_ids.add(job_id)
                        recovered += 1
                        # v73.3: rebindear el lock global al job reencolado —
                        # era el pipeline activo durante el crash del worker.
                        try:
                            await c.pipeline_lock.force_set(job_id)
                        except Exception:
                            pass
                        L.info(f"  Job huérfano reencolado: {job_id} (type={job_data.get('type')} prev_status={status})")
                if cursor == 0:
                    break

            if recovered:
                L.warn(f"Job recovery: {recovered} job(s) huérfano(s) reencolado(s)")
            else:
                L.ok("Job recovery: no hay jobs huérfanos")

            # v72: además de jobs huérfanos en Redis, rescatar libros cuyo job
            # ya expiró (key del job perdida tras >3600s) y quedaron en
            # queued/extracting/analyzing/generating_ideas sin job vivo.
            recovered += await _recover_stuck_books(c, _r_recovery)
            recovered += await _recover_stuck_designs(c, _r_recovery)

            # v73.3: sanity del pipeline lock tras el recovery. Si quedó un
            # lock cuya clave de job ya no existe y la cola está vacía, era
            # basura de un crash → limpiarlo para no bloquear la app 90 min.
            try:
                if await c.pipeline_lock.is_busy():
                    owner_id = await c.pipeline_lock.owner()
                    owner_job = await c.job_repo.find_by_id_async(owner_id) if owner_id else None
                    qlen = await c.job_repo.queue_length()
                    if not owner_job and qlen == 0:
                        await c.pipeline_lock.force_clear()
                    elif owner_job:
                        L.info(f"  Pipeline lock vigente para job={owner_id} (hay job que lo avala)")
            except Exception as e:
                L.warn(f"Pipeline lock sanity: no se pudo validar — {e}")
        except Exception as e:
            L.warn(f"Job recovery: no se pudo verificar (Redis no disponible): {e}")

    # Loop principal
    L.phase("LOOP PRINCIPAL")
    idle_count  = 0
    jobs_done   = 0
    jobs_failed = 0

    # FIX v38-BAJO: heartbeat como asyncio task independiente para que siga
    # latiendo aunque el worker esté bloqueado en un job largo (Ollama/Flux).
    # Antes era _beat() llamado en cada iteración del loop → silencio durante jobs.
    import redis as _redis_lib
    _r_hb = _redis_lib.from_url(REDIS_URL, decode_responses=True,
                                 socket_connect_timeout=5, socket_timeout=5)
    HEARTBEAT_KEY = "bookmerch:worker:heartbeat"
    HEARTBEAT_TTL = 30  # segundos — si el worker muere, expira solo

    async def _heartbeat_loop():
        """Publica el heartbeat cada 10s de forma independiente al loop de jobs."""
        while True:
            try:
                _r_hb.setex(HEARTBEAT_KEY, HEARTBEAT_TTL, "1")
            except Exception:
                pass
            await asyncio.sleep(10)

    _hb_task = asyncio.create_task(_heartbeat_loop())

    while True:
        try:
            job = await c.job_repo.dequeue(timeout=30)

            if job is None:
                idle_count += 1
                # Log idle cada 5 min (o al primer ciclo idle tras arranque)
                if idle_count == 1 or idle_count % 10 == 0:
                    state = await c.gpu_state.get_state()
                    mode  = (await c.llm_config.get_mode()).value
                    L.debug(
                        f"Idle — jobs_done={jobs_done} jobs_failed={jobs_failed} "
                        f"LLM={mode} GPU_owner={state.owner.value} "
                        f"(VRAM: ver GET {settings.orchestrator_url}/health)"
                    )
                    # El rescate de atascados sólo corría en el arranque. Un
                    # design al que se le pierde el job (Redis reiniciado deja
                    # la cola vacía y design.status sigue en queued) quedaba
                    # esperando a que alguien reiniciara el worker a mano: en la
                    # UI decía "en cola" para siempre, sin error. Con la cola
                    # vacía no hay nada que este rescate pueda pisar, así que
                    # se repite cada 5 min de reposo.
                    try:
                        _stuck = await _recover_stuck_designs(c, _r_hb)
                        _stuck += await _recover_stuck_books(c, _r_hb)
                        if _stuck:
                            L.warn(f"Rescate en reposo: {_stuck} atascado(s) recuperados")
                    except Exception as _rs:
                        L.warn(f"Rescate en reposo: no se pudo verificar — {_rs}")
                continue

            idle_count = 0
            L.info(f"Job recibido — type={job.type.value} id={job.id}")

            # v73.3: refresh del lock global de pipeline. El TTL del acquire (90
            # min) cubre hasta el peor job, pero si el worker está procesando este
            # job, el lock debe seguir válido mientras tanto. Compare-and-expire:
            # solo extiende si el poseedor actual es este mismo job.
            if job.type in _PIPELINE_JOB_TYPES:
                try:
                    await c.pipeline_lock.refresh(job.id)
                except Exception as _rl:
                    L.warn(f"  No se pudo refrescar el pipeline lock: {_rl}")

            # v73.3: drenar tareas de teacher en background pendientes del job
            # anterior ANTES de empezar el siguiente (evita cargas de Ollama
            # encima de Flux y procesos en segundo plano que quedan activos).
            await _drain_teacher_tasks()

            # v61-FIX (auditoría, crítico #1): antes esto solo contaba
            # jobs_done/jobs_failed en memoria del proceso — el estado en
            # Redis se quedaba en "processing" para siempre (sin TTL),
            # así que job_recovery lo reencolaba en CADA reinicio del
            # worker, sin importar si ya había terminado hace horas. Ahora
            # cada rama marca el resultado real en Redis (TTL 24h) antes de
            # seguir — así job_recovery solo agarra jobs genuinamente
            # huérfanos (worker murió a mitad de un job), no todo el
            # historial completo.
            if job.type == JobType.ANALYZE:
                try:
                    await handle_analyze(job, c)
                    jobs_done += 1
                    await c.job_repo.update_job_status(job.id, "done", ttl_seconds=86400)
                except _ANALYZE_RETRYABLE as e:
                    # v72: reintento único con backoff para errores transitorios
                    # de red/RPC (ReadTimeout 1200s vs jobs de 22 min). Un error
                    # hard (RuntimeError de datos, etc.) NO entra acá → error real.
                    if job.id not in _analyze_retried:
                        _analyze_retried.add(job.id)
                        try:
                            c.book_repo.update_status(job.book_id, BookStatus.QUEUED, 0)
                        except Exception as _rs:
                            L.warn(f"  No se pudo resetear {job.book_id} a queued: {_rs}")
                        raw = _r_hb.get(f"bookmerch:job:{job.id}")
                        if raw:
                            d = json.loads(raw)
                            d["status"] = "queued"
                            _r_hb.set(f"bookmerch:job:{job.id}", json.dumps(d))
                            _r_hb.rpush("gpu:queue", job.id)
                        L.warn(
                            f"ANALYZE transitorio ({type(e).__name__}: {str(e)[:120]}) — "
                            f"reintento único en {_ANALYZE_RETRY_BACKOFF_S:.0f}s (job={job.id})"
                        )
                        await asyncio.sleep(_ANALYZE_RETRY_BACKOFF_S)
                        continue
                    jobs_failed += 1
                    await c.job_repo.update_job_error(job.id, str(e))
                except Exception as e:
                    jobs_failed += 1
                    await c.job_repo.update_job_error(job.id, str(e))
            elif job.type == JobType.GENERATE:
                try:
                    await handle_generate(job, c)
                    jobs_done += 1
                    await c.job_repo.update_job_status(job.id, "done", ttl_seconds=86400)
                except Exception as e:
                    jobs_failed += 1
                    await c.job_repo.update_job_error(job.id, str(e))
            elif job.type == JobType.BUILD:
                # F3 Asset Forge. A diferencia de GENERATE, un fallo acá NO
                # invalida el trabajo ya hecho: la imagen existe y las capas que
                # salieron bien siguen en la escena. handle_build reporta el
                # error en el diseño sin borrar nada, así que relanzar el forge
                # completa lo que faltaba en vez de arrancar de cero.
                try:
                    await handle_build(job, c)
                    jobs_done += 1
                    await c.job_repo.update_job_status(job.id, "done", ttl_seconds=86400)
                except Exception as e:
                    jobs_failed += 1
                    await c.job_repo.update_job_error(job.id, str(e))
            elif job.type == JobType.MORE_IDEAS:
                try:
                    await handle_more_ideas(job, c)
                    jobs_done += 1
                    await c.job_repo.update_job_status(job.id, "done", ttl_seconds=86400)
                except Exception as e:
                    jobs_failed += 1
                    await c.job_repo.update_job_error(job.id, str(e))
            elif job.type == JobType.VARIATIONS:
                try:
                    await handle_variations(job, c)
                    jobs_done += 1
                    await c.job_repo.update_job_status(job.id, "done", ttl_seconds=86400)
                except Exception as e:
                    jobs_failed += 1
                    await c.job_repo.update_job_error(job.id, str(e))
            else:
                L.warn(f"Tipo de job desconocido: {job.type!r} — descartando")
                await c.job_repo.update_job_error(job.id, f"tipo de job desconocido: {job.type!r}")

            # v73.3: liberar el lock global de pipeline SOLO al terminar este
            # job por completo. En el reintento transitorio de ANALYZE (continue
            # arriba) no llegamos acá → el lock permanece (el job está vivo).
            if job.type in _PIPELINE_JOB_TYPES:
                try:
                    await c.pipeline_lock.release(job.id)
                except Exception as _rr:
                    L.warn(f"  No se pudo liberar el pipeline lock: {_rr}")

            L.debug(f"Jobs completados: {jobs_done} | fallidos: {jobs_failed}")

        except KeyboardInterrupt:
            L.info("Worker detenido por el usuario (KeyboardInterrupt)")
            L.info(f"  Resumen: {jobs_done} jobs completados, {jobs_failed} fallidos")
            _hb_task.cancel()
            break

        except Exception as e:
            jobs_failed += 1
            L.error(
                f"ERROR no capturado en loop principal: {type(e).__name__}: {e}",
                exc=e,
            )
            # v73.3: si un error escapó a mitad de un job de pipeline, intentar
            # liberar su lock para no dejar el pipeline bloqueando 90 min.
            try:
                _jb = locals().get("job")
                if _jb is not None and _jb.type in _PIPELINE_JOB_TYPES:
                    try:
                        await c.pipeline_lock.release(_jb.id)
                    except Exception:
                        pass
            except Exception:
                pass
            L.warn("Reintentando en 2s...")
            await asyncio.sleep(2)


if __name__ == "__main__":
    asyncio.run(main())
