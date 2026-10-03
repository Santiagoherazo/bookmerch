"""
Infraestructura Redis — implementa los repositorios y puertos de estado
usando Redis como backend. Toda la serialización/deserialización aquí.

v19: Logger dedicado BookMerchLogger("redis") con archivo /logs/bookmerch_redis.log
     Loguea conexiones, operaciones críticas, errores y latencias.
"""

from __future__ import annotations
import asyncio, json, os, sys, datetime, time
from typing import Optional
import redis as redis_lib
import redis.asyncio as redis_async

from core.domain.entities import (
    Book, BookStatus, BookAnalysis, DesignIdea,
    Design, DesignStatus, GarmentType, DesignStyle,
    GpuJob, GpuState, GpuOwner, JobType,
    SetupState, LlmMode, OllamaConfig,
)
from core.ports import (
    BookRepository, DesignRepository, GpuJobRepository,
    GpuStatePort, SetupStatePort, LlmConfigPort, PipelineLockPort,
)
from core.use_cases.book_use_cases import PipelineLockUnavailableError


# ── Logger dedicado para Redis ────────────────────────────────────────────

_redis_logger = None

def _get_logger():
    global _redis_logger
    if _redis_logger is None:
        try:
            _backend_dir = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            if _backend_dir not in sys.path:
                sys.path.insert(0, _backend_dir)
            from bm_logger import get_logger
            _redis_logger = get_logger(
                "redis",
                log_dir=os.getenv("LOG_DIR", "/logs"),
                redis_url=os.getenv("REDIS_URL"),  # el logger de redis se conecta a redis para publicar… con cuidado
            )
        except Exception:
            class _FallbackLogger:
                def __getattr__(self, name):
                    def _log(msg, **kw):
                        t = datetime.datetime.now().strftime("%H:%M:%S")
                        print(f"[Redis {t}] [{name.upper()}] {msg}", flush=True)
                    return _log
                def step(self, name):
                    class _Ctx:
                        def __enter__(s): return s
                        def __exit__(s, *a): return False
                    return _Ctx()
                def phase(self, t): return self
            _redis_logger = _FallbackLogger()
    return _redis_logger


# ── Clientes Redis ────────────────────────────────────────────────────────

def _now_iso() -> str:
    """Marca temporal ISO utc usada para cuentas regresivas (started_at de jobs)."""
    return datetime.datetime.now(datetime.timezone.utc).isoformat()


def _make_async_redis(url: str) -> redis_async.Redis:
    """
    Cliente Redis ASYNC — usado por los puertos que se llaman desde
    endpoints FastAPI (auth_settings, gpu_state, setup_state, llm_config,
    job_repo). Antes estos usaban el cliente SÍNCRONO de arriba, lo cual
    bloqueaba el event loop completo (no solo el request en curso) durante
    cada operación — con socket_timeout=10, un Redis momentáneamente lento
    podía trabar el backend entero hasta 10 segundos por request.

    redis.asyncio.Redis.from_url() no conecta de inmediato (conexión
    perezosa en el primer comando real), así que no hace falta un ping
    aquí — este helper es sync porque construir el objeto cliente no
    requiere red todavía.
    """
    return redis_async.from_url(
        url,
        decode_responses=True,
        socket_connect_timeout=5,
        socket_timeout=10,
        retry_on_timeout=True,
    )


def _make_redis(url: str) -> redis_lib.Redis:
    """Cliente Redis para operaciones rápidas (GET, SET, HSET, LPUSH...)."""
    L = _get_logger()
    try:
        r = redis_lib.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=5,
            socket_timeout=10,
            retry_on_timeout=True,
        )
        t0 = time.monotonic()
        r.ping()
        latency_ms = (time.monotonic() - t0) * 1000
        L.ok(f"Conectado a Redis — url={url}  latencia={latency_ms:.1f}ms")
        return r
    except Exception as e:
        L.error(f"Error conectando a Redis — url={url}  error={type(e).__name__}: {e}")
        # Retornar el cliente igual — puede reconectar solo en operaciones posteriores
        return redis_lib.from_url(
            url,
            decode_responses=True,
            socket_connect_timeout=5,
            socket_timeout=10,
            retry_on_timeout=True,
        )


def _make_redis_blocking(url: str) -> redis_lib.Redis:
    """Cliente Redis exclusivo para BLPOP. socket_timeout=None obligatorio."""
    L = _get_logger()
    L.debug(f"Creando cliente Redis bloqueante (para BLPOP) — url={url}")
    return redis_lib.from_url(
        url,
        decode_responses=True,
        socket_connect_timeout=5,
        socket_timeout=None,
        retry_on_timeout=False,
    )


def _make_async_redis_blocking(url: str) -> redis_async.Redis:
    """
    Cliente Redis ASYNC exclusivo para BLPOP. socket_timeout=None obligatorio:
    el timeout de la espera lo controla el propio comando BLPOP (parámetro
    `timeout=`), no el socket. Si se usa _make_async_redis() (socket_timeout=10)
    para esto, el socket corta la lectura antes de que BLPOP pueda responder
    con "no hay job" en timeouts >10s, y cada dequeue() termina en
    TimeoutError en vez de devolver None limpiamente.
    """
    L = _get_logger()
    L.debug(f"Creando cliente Redis async bloqueante (para BLPOP) — url={url}")
    return redis_async.from_url(
        url,
        decode_responses=True,
        socket_connect_timeout=5,
        socket_timeout=None,
        retry_on_timeout=False,
    )


# ── Serialización / Deserialización ───────────────────────────────────────

def _book_to_dict(book: Book) -> dict:
    return {
        "id": book.id, "filename": book.filename, "path": book.path,
        "status": book.status.value, "progress": book.progress,
        "error": book.error,
        "client_brief": book.client_brief,
        "content_hash": book.content_hash,
        "created_at":   book.created_at,
        "analysis": _analysis_to_dict(book.analysis) if book.analysis else None,
        "ideas": [_idea_to_dict(i) for i in book.ideas],
    }


def _dict_to_book(d: dict) -> Book:
    return Book(
        id=d["id"], filename=d["filename"], path=d["path"],
        status=BookStatus(d.get("status", "uploaded")),
        progress=d.get("progress", 0),
        error=d.get("error"),
        client_brief=d.get("client_brief"),
        content_hash=d.get("content_hash"),
        created_at=d.get("created_at"),
        analysis=_dict_to_analysis(d["analysis"]) if d.get("analysis") else None,
        ideas=[_dict_to_idea(i) for i in d.get("ideas", [])],
    )


def _analysis_to_dict(a: BookAnalysis) -> dict:
    return {
        "titulo": a.titulo, "autor": a.autor,
        "genero": getattr(a, "genero", ""),
        "epoca":  getattr(a, "epoca",  ""),
        "temas": a.temas, "imagenes_iconicas": a.imagenes_iconicas,
        "citas": a.citas, "mood": a.mood, "paleta_sugerida": a.paleta_sugerida,
        "personajes":      getattr(a, "personajes", []),
        "escenarios":      getattr(a, "escenarios", []),
        "situaciones":     getattr(a, "situaciones", []),
        "acciones":        getattr(a, "acciones", []),
        "frases_iconicas": getattr(a, "frases_iconicas", []),
        "simbolos":        getattr(a, "simbolos", []),
        "web_research":    getattr(a, "web_research", None),  # FIX: web_research faltaba — se perdía al serializar a Redis
    }


def _dict_to_analysis(d: dict) -> BookAnalysis:
    return BookAnalysis(
        titulo=d.get("titulo", ""), autor=d.get("autor", ""),
        genero=d.get("genero", ""), epoca=d.get("epoca", ""),
        temas=d.get("temas", []), imagenes_iconicas=d.get("imagenes_iconicas", []),
        citas=d.get("citas", []), mood=d.get("mood", ""),
        paleta_sugerida=d.get("paleta_sugerida", []),
        personajes=d.get("personajes", []),
        escenarios=d.get("escenarios", []),
        situaciones=d.get("situaciones", []),
        acciones=d.get("acciones", []),
        frases_iconicas=d.get("frases_iconicas", []),
        simbolos=d.get("simbolos", []),
        web_research=d.get("web_research", None),  # FIX: restaurar web_research al deserializar
    )


def _idea_to_dict(i: DesignIdea) -> dict:
    return {
        "nombre": i.nombre, "tipo": i.tipo, "descripcion": i.descripcion,
        "elemento_central": i.elemento_central, "paleta": i.paleta,
        "prompt_en": i.prompt_en, "negative_prompt": i.negative_prompt,
        "fuente_narrativa": getattr(i, "fuente_narrativa", ""),
        "composicion":      getattr(i, "composicion",      ""),
        # FASE 0: salida ampliada opcional (angulo/tension) — default vacío.
        "angulo":           getattr(i, "angulo", ""),
        "tension":          getattr(i, "tension", ""),
    }


def _dict_to_idea(d: dict) -> DesignIdea:
    return DesignIdea(
        nombre=d.get("nombre", ""), tipo=d.get("tipo", ""),
        descripcion=d.get("descripcion", ""),
        elemento_central=d.get("elemento_central", ""),
        paleta=d.get("paleta", []),
        prompt_en=d.get("prompt_en", ""),
        negative_prompt=d.get("negative_prompt", ""),
        fuente_narrativa=d.get("fuente_narrativa", ""),
        composicion=d.get("composicion", ""),
        # FASE 0: campos opcionales — no rompen ideas cached/desplegadas.
        angulo=d.get("angulo", ""),
        tension=d.get("tension", ""),
    )


def _design_to_dict(d: Design) -> dict:
    return {
        "id": d.id, "book_id": d.book_id, "idea_index": d.idea_index,
        "garment": d.garment.value, "style": d.style.value,
        "status": d.status.value, "prompt_used": d.prompt_used,
        "image_url": d.image_url, "error": d.error,
        "idea": _idea_to_dict(d.idea) if d.idea else None,
        "learned_style_id": d.learned_style_id,
        "trend_key":        getattr(d, "trend_key", None),
        "progress": d.progress,
        "image_url_back": d.image_url_back,
        # FIX A2: campos Tech Pack faltaban en la serialización Redis —
        # se perdían al leer el design de vuelta desde Redis tras guardarlos.
        "narrative":             getattr(d, "narrative",             None),
        "print_svg_url":         getattr(d, "print_svg_url",         None),
        "print_svg_layers":      getattr(d, "print_svg_layers",      None),
        "print_svg_paths":       getattr(d, "print_svg_paths",       None),
        "print_svg_mm_w":        getattr(d, "print_svg_mm_w",        None),
        "print_svg_mm_h":        getattr(d, "print_svg_mm_h",        None),
        "color_profile_svg_url": getattr(d, "color_profile_svg_url", None),
        "color_profile_data":    getattr(d, "color_profile_data",    None),
        "composed_url":          getattr(d, "composed_url",          None),
        "print_asset_url":       getattr(d, "print_asset_url",       None),
        "compositor_meta":       getattr(d, "compositor_meta",       None),
        # F3: arte de frente y plan de complementos. Faltaban los dos, así que
        # al releer un diseño desde Redis el arte del frente volvía None y con
        # él se caía la composición: el mismo fallo que ya arregló "FIX A2" para
        # los campos Tech Pack, repetido dos endpoints más.
        "front_art_url":         getattr(d, "front_art_url",         None),
        "complement_plan":       getattr(d, "complement_plan",       None),
    }


def _dict_to_design(d: dict) -> Design:
    return Design(
        id=d["id"], book_id=d["book_id"],
        idea_index=d.get("idea_index", 0),
        garment=GarmentType(d.get("garment", "tshirt")),
        style=DesignStyle(d.get("style", "lineart")),
        status=DesignStatus.coerce(d.get("status", "queued")),
        prompt_used=d.get("prompt_used", ""),
        image_url=d.get("image_url"),
        error=d.get("error"),
        idea=_dict_to_idea(d["idea"]) if d.get("idea") else None,
        learned_style_id=d.get("learned_style_id"),
        trend_key=d.get("trend_key"),
        progress=d.get("progress", 0),
        image_url_back=d.get("image_url_back"),
        # FIX A2: restaurar campos Tech Pack al deserializar
        front_art_url=d.get("front_art_url"),
        complement_plan=d.get("complement_plan"),
        narrative=d.get("narrative"),
        print_svg_url=d.get("print_svg_url"),
        print_svg_layers=d.get("print_svg_layers"),
        print_svg_paths=d.get("print_svg_paths"),
        print_svg_mm_w=d.get("print_svg_mm_w"),
        print_svg_mm_h=d.get("print_svg_mm_h"),
        color_profile_svg_url=d.get("color_profile_svg_url"),
        color_profile_data=d.get("color_profile_data"),
        composed_url=d.get("composed_url"),
        print_asset_url=d.get("print_asset_url"),
        compositor_meta=d.get("compositor_meta"),
    )


def _job_to_dict(j: GpuJob) -> dict:
    return {
        "id": j.id, "type": j.type.value, "status": j.status,
        "book_id": j.book_id, "design_id": j.design_id,
        "prompt": j.prompt, "negative": j.negative,
        "width": j.width, "height": j.height,
        "client_brief": j.client_brief,
        "blueprint": j.blueprint,  # FIX BUG-NEW-1: incluir blueprint en serialización Redis
        "garment_color": j.garment_color,  # BUG-NUEVO-A FIX: faltaba — el worker siempre recibía None
        "trend_key": j.trend_key,              # FIX: tendencia de moda seleccionada
        # FIX EJ-7: faltaban v58.1/v58.2 del GpuJob — el worker recibía
        # force_regenerate=False y source_idea_index=None → el job VARIATIONS
        # se descartaba silenciosamente tras enqueue ("idea_index inválido (None)").
        "force_regenerate": j.force_regenerate,
        "source_idea_index": j.source_idea_index,
        "n_variations": j.n_variations,
        "brief": j.brief,
        # F3: al pedir "cambiale el estilo a este componente" no se re-encola
        # un build entero, sino este parche. Sin él en el _dict_to_job el worker
        # lo recibiría como None y reharía todo.
        "component_spec": j.component_spec,
    }


def _dict_to_job(d: dict) -> GpuJob:
    return GpuJob(
        id=d["id"], type=JobType(d["type"]), status=d.get("status", "queued"),
        book_id=d.get("book_id"), design_id=d.get("design_id"),
        prompt=d.get("prompt"), negative=d.get("negative"),
        width=d.get("width", 512), height=d.get("height", 512),
        client_brief=d.get("client_brief"),
        blueprint=d.get("blueprint"),
        garment_color=d.get("garment_color"),  # BUG-NUEVO-A FIX: deserializar garment_color (ahora también serializado en _job_to_dict)
        trend_key=d.get("trend_key"),               # FIX: deserializar tendencia
        force_regenerate=d.get("force_regenerate", False),  # FIX EJ-7
        source_idea_index=d.get("source_idea_index"),       # FIX EJ-7 (v58.2)
        n_variations=d.get("n_variations", 3),             # FIX EJ-7 (v58.2)
        brief=d.get("brief"),
        component_spec=d.get("component_spec"),
    )


# ── Mixin de logging para repositorios ────────────────────────────────────

def _timed_op(op_name: str, func, *args, **kwargs):
    """Ejecuta una operación Redis midiendo latencia y logueando errores."""
    L   = _get_logger()
    t0  = time.monotonic()
    try:
        result = func(*args, **kwargs)
        elapsed_ms = (time.monotonic() - t0) * 1000
        if elapsed_ms > 100:  # solo loguear ops lentas (>100ms)
            L.warn(f"Operación lenta: {op_name}  {elapsed_ms:.0f}ms")
        else:
            L.debug(f"{op_name}  {elapsed_ms:.0f}ms")
        return result
    except redis_lib.ConnectionError as e:
        elapsed_ms = (time.monotonic() - t0) * 1000
        L.error(f"Redis ConnectionError en {op_name}: {e}  ({elapsed_ms:.0f}ms)")
        raise
    except redis_lib.TimeoutError as e:
        elapsed_ms = (time.monotonic() - t0) * 1000
        L.error(f"Redis TimeoutError en {op_name}: {e}  ({elapsed_ms:.0f}ms)")
        raise
    except Exception as e:
        elapsed_ms = (time.monotonic() - t0) * 1000
        L.error(f"Redis error en {op_name}: {type(e).__name__}: {e}  ({elapsed_ms:.0f}ms)")
        raise


# ── Repositorios ──────────────────────────────────────────────────────────

class RedisBookRepository(BookRepository):
    def __init__(self, redis_url: str):
        L = _get_logger()
        L.phase("INIT — RedisBookRepository")
        self._r = _make_redis(redis_url)
        L.ok("RedisBookRepository listo")

    def _key(self, book_id: str) -> str:
        return f"book:{book_id}"

    def save(self, book: Book) -> None:
        L = _get_logger()
        payload = json.dumps(_book_to_dict(book))
        _timed_op(f"SET {self._key(book.id)} status={book.status.value}", self._r.set, self._key(book.id), payload)
        L.debug(f"Book guardado: id={book.id}  status={book.status.value}  ideas={len(book.ideas)}")

    def find_by_id(self, book_id: str) -> Optional[Book]:
        raw = _timed_op(f"GET book:{book_id}", self._r.get, self._key(book_id))
        if not raw:
            return None
        return _dict_to_book(json.loads(raw))

    def update_status(self, book_id: str, status, progress: int = None) -> None:
        L = _get_logger()
        book = self.find_by_id(book_id)
        if not book:
            L.warn(f"update_status: book {book_id} no encontrado en Redis")
            return
        book.status = status
        if progress is not None:
            book.progress = progress
        self.save(book)
        L.info(f"Book status actualizado: id={book_id}  status={status}  progress={progress}")

    def update_analysis(self, book_id: str, analysis: BookAnalysis, ideas: list[DesignIdea]) -> None:
        L = _get_logger()
        book = self.find_by_id(book_id)
        if not book:
            L.error(f"update_analysis: book {book_id} no encontrado en Redis")
            return
        book.analysis = analysis
        book.ideas    = ideas
        book.status   = BookStatus.DONE
        book.progress = 100
        self.save(book)
        L.ok(f"Book análisis guardado: id={book_id}  ideas={len(ideas)}  título='{analysis.titulo}'")

    def update_error(self, book_id: str, error: str) -> None:
        L = _get_logger()
        book = self.find_by_id(book_id)
        if not book:
            L.warn(f"update_error: book {book_id} no encontrado")
            return
        book.status = BookStatus.ERROR
        book.error  = error
        self.save(book)
        L.error(f"Book error registrado: id={book_id}  error={error[:200]}")

    def append_ideas(self, book_id: str, new_ideas: list) -> None:
        """Añade ideas adicionales a las existentes (para more_ideas job)."""
        L = _get_logger()
        book = self.find_by_id(book_id)
        if not book:
            L.error(f"append_ideas: book {book_id} no encontrado")
            return
        book.ideas = (book.ideas or []) + list(new_ideas)
        self.save(book)
        L.ok(f"append_ideas: {len(new_ideas)} ideas añadidas — total={len(book.ideas)}")


class RedisDesignRepository(DesignRepository):
    def __init__(self, redis_url: str):
        L = _get_logger()
        self._r = _make_redis(redis_url)
        L.ok("RedisDesignRepository listo")

    def _key(self, design_id: str) -> str:
        return f"design:{design_id}"

    _ALL_KEY = "designs:all"  # índice global para la galería

    def save(self, design: Design) -> None:
        L = _get_logger()
        _timed_op(f"SET design:{design.id}", self._r.set, self._key(design.id), json.dumps(_design_to_dict(design)))
        _timed_op(f"ZADD book:{design.book_id}:designs", self._r.zadd,
                  f"book:{design.book_id}:designs", {design.id: time.time()})
        # índice global para GET /api/designs (galería)
        _timed_op("ZADD designs:all", self._r.zadd,
                  self._ALL_KEY, {design.id: time.time()})
        L.debug(f"Design guardado: id={design.id}  book={design.book_id}  status={design.status.value}")

    def find_all(self, book_id: str | None = None, limit: int = 200) -> list["Design"]:
        """Lista todos los diseños (galería global) opcionalmente filtrados por book_id."""
        if book_id:
            return self.find_by_book_id(book_id)
        ids = _timed_op("ZREVRANGE designs:all", self._r.zrevrange,
                        self._ALL_KEY, 0, limit - 1)
        return [d for did in ids if (d := self.find_by_id(did))]

    async def find_all_async(self, book_id: str | None = None, limit: int = 200) -> list["Design"]:
        """FIX A3: wrapper async para find_all — el router llama await c.design_repo.find_all_async().
        RedisDesignRepository es síncrono pero el router espera un awaitable; sin este método
        el endpoint GET /api/designs lanza AttributeError en producción con backend Redis."""
        return self.find_all(book_id=book_id, limit=limit)

    def find_by_id(self, design_id: str) -> Optional[Design]:
        raw = _timed_op(f"GET design:{design_id}", self._r.get, self._key(design_id))
        return _dict_to_design(json.loads(raw)) if raw else None

    def find_by_book_id(self, book_id: str) -> list[Design]:
        ids = _timed_op(f"ZRANGE book:{book_id}:designs", self._r.zrange,
                        f"book:{book_id}:designs", 0, -1)
        return [d for did in ids if (d := self.find_by_id(did))]

    def update_status(self, design_id: str, status, progress: int = None) -> None:
        L = _get_logger()
        d = self.find_by_id(design_id)
        if not d:
            L.warn(f"update_status: design {design_id} no encontrado")
            return
        d.status = status
        if progress is not None:
            d.progress = progress
        self.save(d)
        L.info(f"Design status: id={design_id}  status={status}  progress={progress}")

    def update_progress(self, design_id: str, progress: int) -> None:
        """Actualiza solo el progreso del diseño (0-100) para la barra de progreso."""
        L = _get_logger()
        d = self.find_by_id(design_id)
        if not d:
            return
        d.progress = max(0, min(100, progress))
        self.save(d)
        L.debug(f"Design progress: id={design_id}  progress={d.progress}%")

    def update_result(self, design_id: str, image_url: str, prompt_used: str) -> None:
        L = _get_logger()
        d = self.find_by_id(design_id)
        if not d:
            L.error(f"update_result: design {design_id} no encontrado")
            return
        d.status      = DesignStatus.DONE
        d.image_url   = image_url
        d.prompt_used = prompt_used
        self.save(d)
        L.ok(f"Design resultado guardado: id={design_id}  imagen={image_url}")

    def update_result_back(self, design_id: str, image_url_back: str) -> None:
        """Guarda la imagen del reverso (phantom mannequin)."""
        # BUG-NUEVO-B FIX: no tocar progress ni status — update_result() ya marcó DONE/100.
        # El patrón anterior ponía progress=98 regresando desde 100, causando un parpadeo
        # de progreso hacia atrás en el frontend.
        L = _get_logger()
        d = self.find_by_id(design_id)
        if not d:
            L.error(f"update_result_back: design {design_id} no encontrado")
            return
        d.image_url_back = image_url_back
        self.save(d)
        L.ok(f"Design reverso guardado: id={design_id}  imagen_back={image_url_back}")

    def update_scene(self, design_id: str, scene: dict) -> None:
        """F2: guarda el SceneGraph mutado. Mergea en compositor_meta preservando
        las claves de capas/filtros que ya estaban."""
        d = self.find_by_id(design_id)
        if not d:
            return
        meta = dict(getattr(d, "compositor_meta", None) or {})
        meta["scene"] = scene
        d.compositor_meta = meta
        self.save(d)

    def update_result_composed(
        self,
        design_id:       str,
        composed_url:    str,
        print_asset_url: str,
        layers_applied:  Optional[list] = None,
        filters_applied: Optional[list] = None,
        scene:           Optional[dict] = None,
    ) -> None:
        d = self.find_by_id(design_id)
        if not d:
            return
        d.composed_url    = composed_url
        d.print_asset_url = print_asset_url
        d.compositor_meta = {
            "layers_applied":  list(layers_applied  or []),
            "filters_applied": list(filters_applied or []),
        }
        # F0: el SceneGraph viaja acá para que el creador pueda mostrar las
        # capas y la IA pueda mutarlas en vivo. El PNG queda como un export.
        if scene:
            d.compositor_meta["scene"] = scene
        self.save(d)

    def update_error(self, design_id: str, error: str) -> None:
        L = _get_logger()
        d = self.find_by_id(design_id)
        if not d:
            return
        d.status = DesignStatus.ERROR
        d.error  = error
        self.save(d)
        L.error(f"Design error: id={design_id}  error={error[:200]}")

    # FIX A4: métodos Tech Pack ausentes en el backend Redis.
    # gpu_worker.py los invoca vía getattr(..., None) + callable check, por lo que
    # fallan silenciosamente, dejando narrative/SVG/color_profile sin persistir.

    def update_result_narrative(self, design_id: str, narrative: dict) -> None:
        d = self.find_by_id(design_id)
        if not d:
            return
        d.narrative = narrative
        self.save(d)

    def update_result_print_asset(self, design_id: str, print_asset_url: str) -> None:
        """Persiste SOLO print_asset_url (PNG sin fondo) sin tocar composed_url
        ni compositor_meta (a diferencia de update_result_composed)."""
        d = self.find_by_id(design_id)
        if not d:
            return
        d.print_asset_url = print_asset_url
        self.save(d)

    async def update_result_print_asset_async(self, design_id: str, print_asset_url: str) -> None:
        self.update_result_print_asset(design_id, print_asset_url)

    async def update_result_narrative_async(self, design_id: str, narrative: dict) -> None:
        self.update_result_narrative(design_id, narrative)

    def update_result_print_svg(
        self,
        design_id:     str,
        print_svg_url: str,
        ink_layers:    list,
        has_outlines:  bool,
        canvas_mm:     tuple,
    ) -> None:
        d = self.find_by_id(design_id)
        if not d:
            return
        d.print_svg_url    = print_svg_url
        d.print_svg_layers = ink_layers
        d.print_svg_paths  = sum(l.get("path_count", 0) if isinstance(l, dict) else 0 for l in ink_layers)
        d.print_svg_mm_w   = canvas_mm[0] if canvas_mm else None
        d.print_svg_mm_h   = canvas_mm[1] if canvas_mm else None
        self.save(d)

    def update_result_color_profile(
        self,
        design_id:             str,
        color_profile_svg_url: str,
        color_profile_data:    dict,
    ) -> None:
        d = self.find_by_id(design_id)
        if not d:
            return
        d.color_profile_svg_url = color_profile_svg_url
        d.color_profile_data    = color_profile_data
        self.save(d)


class RedisGpuJobRepository(GpuJobRepository):
    QUEUE_KEY  = "gpu:queue"
    JOB_PREFIX = "bookmerch:job:"
    # FIX EJ-5 (task 3, stuck jobs): dequeue() marca "processing" con TTL.
    # Antes quedaba SIN expirar — si el worker moría a mitad de job, el key
    # "processing" quedaba huérfano para siempre y job_recovery (que sí lee
    # esos keys) solo podía reencolarlo en el siguiente restart. El TTL es
    # mayor que el peor caso de un job vivo (refine + deadline ComfyUI 20min):
    # si un job lleva >1h como "processing", está muerto y el key expira solo.
    _PROCESSING_TTL = 3600   # 1h — mayor que el deadline real de un job (~22 min)

    def __init__(self, redis_url: str):
        L = _get_logger()
        # v59.4: cliente async — antes era síncrono y cada operación (incluso
        # enqueue() llamado desde routers FastAPI) bloqueaba el event loop
        # completo, no solo el request que la pidió.
        self._r          = _make_async_redis(redis_url)
        self._r_blocking = _make_async_redis_blocking(redis_url)  # BLPOP async, ver dequeue()
        L.ok("RedisGpuJobRepository listo (async)")

    async def enqueue(self, job: GpuJob) -> None:
        L = _get_logger()
        await self._r.set(f"{self.JOB_PREFIX}{job.id}", json.dumps(_job_to_dict(job)))
        await self._r.rpush(self.QUEUE_KEY, job.id)
        queue_len = await self._r.llen(self.QUEUE_KEY) or 0
        L.info(f"Job encolado: id={job.id}  type={job.type.value}  "
               f"design={job.design_id}  queue_len={queue_len}")

    async def dequeue(self, timeout: int = 30) -> Optional[GpuJob]:
        L = _get_logger()
        L.debug(f"BLPOP esperando job (timeout={timeout}s)...")
        result = await self._r_blocking.blpop(self.QUEUE_KEY, timeout=timeout)
        if not result:
            return None
        _, job_id = result
        # FIX: BLPOP saca el id de la lista, pero los datos del job están en
        # otra key. Si la lectura falla en medio (Redis reiniciado, conexión
        # caída, blip de red), el job ya no está en la cola y nadie lo tiene:
        # el diseño se queda en 'queued' para siempre, sin trabajo ni error que
        # lo explique. Pasó de verdad — un generate respondió 202 y su job
        # desapareció mientras el worker terminaba el anterior contra el Redis
        # que se le había cerrado. Se devuelve al frente de la cola: si al
        # reintento tampoco se puede leer, el worker se va a reiniciar y en el
        # arranque el rescate lo encuentra, pero un blip no puede comerse un
        # job entero.
        try:
            raw = await self._r.get(f"{self.JOB_PREFIX}{job_id}")
            if not raw:
                L.warn(f"Job {job_id} en cola pero sin datos en Redis — descartando")
                return None
            job = _dict_to_job(json.loads(raw))
            # FIX v38-CRIT-2: marcar el job como "processing" en Redis para que
            # el orphan recovery al reinicio pueda detectarlo y reencolarlo.
            # FIX EJ-5: con TTL (ver _PROCESSING_TTL) para que un job huérfano
            # nunca quede forever sin expirar.
            await self.update_job_status(job_id, "processing", ttl_seconds=self._PROCESSING_TTL)
        except Exception as exc:
            L.warn(
                f"Job {job_id} ya desencolado pero ilegible ({type(exc).__name__}: "
                f"{exc}) — se reinserta en la cabeza de la cola en vez de perderlo"
            )
            await self._devolver_al_frente(job_id)
            return None
        L.info(f"Job desencolado: id={job.id}  type={job.type.value}  design={job.design_id}")
        return job

    async def _devolver_al_frente(self, job_id: str) -> None:
        """Reinserta un job desencolado en la cabeza de la cola.

        RPUSHLPUSH con la misma lista es el idiom de push-a-front: el id sale
        por la cola y vuelve a entrar primero, así no se reordena detrás de los
        jobs que llegaron después. El sleep evita el loop caliente cuando Redis
        sigue caído: sin él, el worker que-sense este job una y otra vez sin
        llegar nunca a esperar de verdad.
        """
        try:
            await self._r.rpushlpush(self.QUEUE_KEY, self.QUEUE_KEY, job_id)
        except Exception as exc:
            _get_logger().warn(f"No se pudo reinsertar el job {job_id}: {exc}")
        await asyncio.sleep(3)

    async def update_job_status(self, job_id: str, status: str, ttl_seconds: int | None = None) -> None:
        raw = await self._r.get(f"{self.JOB_PREFIX}{job_id}")
        if not raw:
            return
        d = json.loads(raw)
        d["status"] = status
        # v76: el inicio del procesamiento se marca una sola vez para que el
        # frontend pueda mostrar una cuenta regresiva real (deadline = started_at
        # + deadline del tipo). Sin esto el "Proceso en curso" del Home solo podía
        # ser un cronómetro de elapsed, que es justo lo que se pidió reemplazar.
        if status == "processing" and not d.get("started_at"):
            d["started_at"] = _now_iso()
        if ttl_seconds:
            await self._r.set(f"{self.JOB_PREFIX}{job_id}", json.dumps(d), ex=ttl_seconds)
        else:
            await self._r.set(f"{self.JOB_PREFIX}{job_id}", json.dumps(d))

    async def update_job_error(self, job_id: str, error: str) -> None:
        L = _get_logger()
        L.error(f"Job error: id={job_id}  error={error[:200]}")
        # v61-FIX: TTL 24h — antes quedaba sin expirar para siempre, y como
        # nada marcaba "done"/"error" tampoco, el job_recovery del arranque
        # lo reencolaba en CADA reinicio del worker, por siempre (crítico #1
        # de la auditoría — confirmado real: dequeue() marcaba "processing"
        # pero ningún handler llamaba a update_job_status/update_job_error
        # después de terminar). Ver gpu_worker.py: ahora los 4 handlers
        # llaman a esto (o a update_job_status con "done") al terminar.
        await self.update_job_status(job_id, f"error:{error[:200]}", ttl_seconds=86400)

    async def queue_length(self) -> int:
        return await self._r.llen(self.QUEUE_KEY)

    async def list_pending(self) -> list[GpuJob]:
        ids = await self._r.lrange(self.QUEUE_KEY, 0, -1)
        jobs = []
        for jid in ids:
            raw = await self._r.get(f"{self.JOB_PREFIX}{jid}")
            if raw:
                jobs.append(_dict_to_job(json.loads(raw)))
        return jobs

    async def find_by_id_async(self, job_id: str) -> Optional[GpuJob]:
        """v62 (auditoría, P1): devuelve el job por id o None si no existe."""
        raw = await self._r.get(f"{self.JOB_PREFIX}{job_id}")
        if not raw:
            return None
        try:
            return _dict_to_job(json.loads(raw))
        except Exception as e:
            _get_logger().warn(f"Job {job_id} corrupto en Redis: {e}")
            return None

    async def clear_queue(self) -> int:
        L    = _get_logger()
        count = await self._r.llen(self.QUEUE_KEY)
        await self._r.delete(self.QUEUE_KEY)
        L.warn(f"Cola vaciada: {count} job(s) eliminados")
        return count


# ── Puertos de estado ─────────────────────────────────────────────────────

class RedisGpuStatePort(GpuStatePort):
    def __init__(self, redis_url: str):
        L = _get_logger()
        self._r = _make_async_redis(redis_url)  # v59.4: async
        L.ok("RedisGpuStatePort listo (async)")

    async def get_state(self) -> GpuState:
        owner  = await self._r.get("gpu:owner")  or "libre"
        status = await self._r.get("gpu:status") or "idle"
        return GpuState(
            # FIX v22: compatibilidad con valor legacy "qwen" almacenado en Redis pre-v22
            owner=GpuOwner("ollama") if owner == "qwen" else (
                GpuOwner(owner) if owner in GpuOwner._value2member_map_ else GpuOwner.FREE
            ),
            status=status,
        )

    async def set_owner(self, owner) -> None:
        L = _get_logger()
        val = owner.value if hasattr(owner, "value") else str(owner)
        await self._r.set("gpu:owner",  val)
        await self._r.set("gpu:status", "busy")
        L.info(f"GPU owner → {val}  status=busy")

    async def set_idle(self) -> None:
        L = _get_logger()
        await self._r.set("gpu:owner",  GpuOwner.FREE.value)
        await self._r.set("gpu:status", "idle")
        L.info("GPU → idle  owner=libre")


class RedisSetupStatePort(SetupStatePort):
    def __init__(self, redis_url: str):
        L = _get_logger()
        self._r = _make_async_redis(redis_url)  # v59.4: async
        L.ok("RedisSetupStatePort listo (async)")

    async def get_state(self) -> SetupState:
        ready        = await self._r.get("setup:ready")
        phase        = await self._r.get("setup:phase")
        ollama_ready = await self._r.get("setup:ollama_ready")
        flux_ready   = await self._r.get("setup:flux_ready")
        return SetupState(
            ready        = ready == "1",
            phase        = phase or "pending",
            ollama_ready = ollama_ready == "1",
            flux_ready   = flux_ready == "1",
        )

    async def set_phase(self, phase: str) -> None:
        L = _get_logger()
        await self._r.set("setup:phase", phase)
        L.info(f"Setup phase → {phase}")

    async def mark_ollama_ready(self) -> None:
        L = _get_logger()
        await self._r.set("setup:ollama_ready", "1")
        L.ok("Setup: Ollama/Qwen listo ✓")

    async def mark_flux_ready(self) -> None:
        L = _get_logger()
        await self._r.set("setup:flux_ready", "1")
        L.ok("Setup: Flux listo ✓")

    async def mark_complete(self) -> None:
        L = _get_logger()
        await self._r.set("setup:ready", "1")
        await self._r.set("setup:phase", "complete")
        L.ok("Setup completo — sistema listo ✓")

    async def reset(self) -> None:
        L = _get_logger()
        for key in ("setup:ready", "setup:ollama_ready", "setup:flux_ready"):
            await self._r.set(key, "0")
        await self._r.set("setup:phase", "pending")
        L.warn("Setup reseteado a pending")


class RedisLlmConfigPort(LlmConfigPort):
    _MODE_KEY  = "llm:mode"
    _MODEL_KEY = "llm:model"

    def __init__(self, redis_url: str, default_config: OllamaConfig,
                 remote_url: str = "", remote_token: str = ""):
        L = _get_logger()
        self._r            = _make_async_redis(redis_url)  # v59.4: async
        self._default      = default_config
        self._remote_url   = remote_url
        self._remote_token = remote_token
        L.ok(f"RedisLlmConfigPort listo (async) — modo por defecto={default_config.mode.value}")

    async def get_mode(self) -> LlmMode:
        raw = await self._r.get(self._MODE_KEY)
        try:
            return LlmMode(raw) if raw else self._default.mode
        except ValueError:
            return self._default.mode

    async def set_mode(self, mode: LlmMode) -> None:
        L = _get_logger()
        await self._r.set(self._MODE_KEY, mode.value)
        L.info(f"LLM modo cambiado → {mode.value}")

    async def set_model(self, model: str) -> None:
        """Persiste el modelo activo en Redis — sobrevive reinicios del backend.
        F5: reemplaza la mutación de os.environ (que nunca era leída por el
        runtime, porque OllamaConfig se construye desde settings cacheados)."""
        L = _get_logger()
        await self._r.set(self._MODEL_KEY, model)
        L.info(f"LLM modelo activado en runtime → {model}")

    async def clear_model(self) -> None:
        """Revertir al modelo default del .env (elimina el override)."""
        L = _get_logger()
        await self._r.delete(self._MODEL_KEY)
        L.info(f"LLM modelo revertido a default → {self._default.model}")

    async def get_config(self) -> OllamaConfig:
        mode  = await self.get_mode()
        raw   = await self._r.get(self._MODEL_KEY)
        # F5: si hay modelo activado en runtime, se usa para el paso de ideas
        # (proposer_model) y el chat general (model). Sin override → defaults.
        model     = raw or self._default.model
        proposer  = raw or self._default.proposer_model
        if mode == LlmMode.REMOTE and self._remote_url:
            return OllamaConfig(
                url=self._remote_url, token=self._remote_token,
                model=model, mode=mode, proposer_model=proposer,
            )
        return OllamaConfig(
            url=self._default.url, token=self._default.token,
            model=model, mode=mode, proposer_model=proposer,
        )


class RedisPipelineLock(PipelineLockPort):
    """v73.3 — Lock global de pipeline sobre una clave Redis única.

    Semántica:
      - acquire(): SET NX EX (atómico) — solo un job gana la carrera.
      - release(): Lua compare-and-del — NO libera si el poseedor cambió
        (nunca pisa un lock ajeno).
      - refresh(): Lua compare-and-expire — el worker extiende el TTL mientras
        procesa el job, sin riesgo de extender un lock de otro job.
      - force_set(): recovery/rebind de jobs reencolados con job_id nuevo.
      - force_clear(): arranque, si el lock quedó huérfano sin job que lo avale.
    """

    _KEY = "bookmerch:pipeline:busy"
    _KEY_PID = "bookmerch:pipeline:busy:pid"

    # Lua: liberar solo si el valor actual == owner.
    _RELEASE_LUA = (
        "if redis.call('get', KEYS[1]) == ARGV[1] "
        "then return redis.call('del', KEYS[1]) else return 0 end"
    )
    # Lua: extender TTL solo si el valor actual == owner.
    _REFRESH_LUA = (
        "if redis.call('get', KEYS[1]) == ARGV[1] "
        "then return redis.call('expire', KEYS[1], ARGV[2]) else return 0 end"
    )

    def __init__(self, redis_url: str):
        L = _get_logger()
        self._r = _make_async_redis(redis_url)  # async — no bloquea el event loop
        L.ok("RedisPipelineLock listo (async) — lock global de pipeline")

    # ── Redis caído: no es lock ocupado, es lock ilegible ────────────────
    #
    # `exists`/`set`/`get` sin try dejaban subir la ConnectionError hasta
    # FastAPI: un Redis reiniciado devolvía 500 con traceback en generate y en
    # analyze. Lo que no se puede verificar no es "no hay nada corriendo": es
    # "no sé". Se traduce a PipelineLockUnavailableError y el router lo
    # responde 503, que es lo que el cliente puede reintentar.
    _REDIS_FATAL = (
        redis_lib.exceptions.ConnectionError,
        redis_lib.exceptions.TimeoutError,
    )

    async def _preguntar(self, what: str, coro):
        try:
            return await coro
        except self._REDIS_FATAL as exc:
            _get_logger().warn(
                f"Redis no responde preguntando por el pipeline lock ({what}): {exc}"
            )
            raise PipelineLockUnavailableError(str(exc)) from exc

    async def _best_effort(self, what: str, coro) -> bool:
        """Para operaciones de limpieza: si Redis no está, se registra y sigue.

        Un release fallido no deja el lock para siempre: el próximo acquire()
        corre reap_if_orphan(), que compara el PID dueño contra /proc y libera
        solo si ese proceso ya no existe (el backend se reinició, o este worker
        murió). Perder el error acá sí sería peor: taparía la excepción real que
       .sina estamos limpiando.
        """
        try:
            return await coro
        except self._REDIS_FATAL as exc:
            _get_logger().warn(
                f"Redis no responde en {what}; se sigue (el lock se recupera por "
                f"PID huérfano o TTL): {exc}"
            )
            return False

    async def acquire(self, owner: str, ttl: int = 5400, reap_orphans: bool = True) -> bool:
        # Antes de rendirse, comprobar si el lock actual es de un worker muerto.
        if reap_orphans and await self._preguntar("existe", self._r.exists(self._KEY)):
            try:
                await self.reap_if_orphan()
            except Exception:
                pass
        ok = bool(await self._preguntar("set nx", self._r.set(
            self._KEY, owner, nx=True, ex=ttl,
        )))
        if ok:
            # Registrar el PID dueño para poder distinguir "job en curso" de
            # "lock huérfano de un worker que ya no existe". Los workers de
            # uvicorn comparten el namespace del container, así que /proc/<pid>
            # es verificable desde cualquiera de los dos.
            await self._best_effort("set pid", self._r.set(
                self._KEY_PID,
                f"{os.getpid()}:{self._proc_start_token(os.getpid())}",
                ex=ttl,
            ))
            _get_logger().ok(f"Pipeline lock ADQUIRIDO por job={owner} (ttl={ttl}s)")
        else:
            _get_logger().warn(
                f"Pipeline lock OCUPADO — actual={await self.owner()} — job {owner} rechazado"
            )
        return ok

    @staticmethod
    def _proc_start_token(pid: int) -> str:
        """Identidad verificable de un proceso: PID + cuándo arrancó.

        Un PID solo no alcanza: el kernel recicla PIDs, así que un worker que
        murió hace un rato puede dejar un /proc/<pid> vivo que pertenece a otro
        proceso. Sumando el start-time de /proc/<pid>/stat (campo 22, que no
        cambia nunca para un proceso dado) el par ya no se puede confundir con
        otro. Es la misma técnica que usa systemd para identificar procesos.
        """
        try:
            with open(f"/proc/{pid}/stat", "rb") as fh:
                raw = fh.read()
            # El comm puede traer espacios y paréntesis: todo lo que está
            # después del último ')' es el resto del stat, donde el campo 22
            # es el índice 19 contando desde state.
            rest = raw[raw.rindex(b")") + 2:].split()
            return rest[19].decode()
        except (OSError, ValueError, IndexError):
            return ""

    async def owner_pid(self) -> Optional[str]:
        return await self._r.get(self._KEY_PID)

    async def reap_if_orphan(self) -> Optional[str]:
        """Libera el lock si su dueño es un worker que ya no existe.

        Un SIGKILL (OOM) salta el try/finally, así que el lock queda tomado con
        el PID de un proceso inexistente. Esperar al TTL convertía un crash de
        segundos en minutos de "ya hay un análisis en curso". Sólo reapea si el
        PID no existe en /proc; si existe, el job está vivo y no se toca.

        Devuelve el owner reapeado, o None si no había nada que limpiar.
        """
        raw = await self.owner_pid()
        if not raw:
            return None
        try:
            pid_s, _, start_s = raw.partition(":")
            pid = int(pid_s)
        except ValueError:
            return None  # formato desconocido: no se puede afirmar nada

        if not os.path.isdir(f"/proc/{pid}"):
            pass  # el proceso ya no existe
        else:
            guardado = start_s.strip()
            if not guardado:
                return None  # sin start-time no se puede distinguir: asumir vivo
            if self._proc_start_token(pid) == guardado:
                return None  # el dueño sigue vivo: no tocar
            # el PID se recicló: el dueño real ya no está

        actual = await self.owner()
        if not actual:
            return None
        reaped = await self.release(actual)
        if reaped:
            _get_logger().warn(
                f"Pipeline lock HUÉRFANO reapeado (job={actual}, pid={pid} no corresponde "
                "a ningún worker vivo) — el worker murió sin ejecutar el release"
            )
            return actual
        return None

    async def is_busy(self) -> bool:
        return bool(await self._preguntar("is_busy", self._r.exists(self._KEY)))

    async def owner(self) -> Optional[str]:
        return await self._preguntar("owner", self._r.get(self._KEY))

    async def release(self, owner: str) -> bool:
        released = bool(await self._best_effort("release", self._r.eval(
            self._RELEASE_LUA, 1, self._KEY, owner,
        )))
        if released:
            # El PID va con el lock: dejarlo puesto haría que el próximo acquire
            # se adjudique un owner viejo, y reap_if_orphan() podría leer un
            # PID desactualizado.
            await self._best_effort("borrar pid", self._r.delete(self._KEY_PID))
            _get_logger().ok(f"Pipeline lock LIBERADO (job={owner})")
        return released

    async def refresh(self, owner: str, ttl: int = 5400) -> bool:
        ok = bool(await self._best_effort("refresh", self._r.eval(
            self._REFRESH_LUA, 1, self._KEY, owner, ttl,
        )))
        # Renovar SÓLO el lock dejaba caducar la key del PID: el heartbeat
        # mantiene el lock vivo indefinidamente pero el PID se iba a los 300s,
        # y a partir de ahí reap_if_orphan() encontraba pid=None y volvía al
        # comportamiento de esperar el TTL. Se renueva sólo si el refresh tuvo
        # éxito, o sea si seguimos siendo el dueño.
        if ok:
            await self._best_effort("renovar pid", self._r.expire(self._KEY_PID, ttl))
        return ok

    async def force_set(self, owner: str, ttl: int = 5400) -> None:
        await self._r.set(self._KEY, owner, ex=ttl)
        _get_logger().warn(f"Pipeline lock REBINDEADO → job={owner} (ttl={ttl}s)")

    async def force_clear(self) -> None:
        _get_logger().warn("Pipeline lock LIMPIADO (force_clear)")
        await self._r.delete(self._KEY)


# ── Escena en vivo (F1) ────────────────────────────────────────────────────

class RedisLiveScenePort:
    """Canal de la escena en vivo para el creador.

    El worker publica el SceneGraph a medida que compone (héroe listo, cada
    extra colocado, plan cerrado…) y la SSE de GET /designs/{id}/live lo lee
    para pintar el canvas sin esperar al render final.

    Va en Redis, no en Postgres, porque es escritura frecuente y efímera: no
    interesa persistir cada frame, sólo que el diseñador vea el diseño tomar
    forma. El grafo definitivo sí se guarda en compositor_meta->scene.
    """

    TTL = 60 * 60  # 1 h: margen de sobra para un render, y se autolimpia

    def __init__(self, redis_url: str):
        self._r  = _make_redis(redis_url)          # sync — publica el worker
        # Sin cliente async propio: los dos loops que tocan este puerto (el del
        # worker y el del backend) tampoco pueden-atarse al mismo objeto.
        # Ver _in_worker_thread.

    def _key(self, design_id: str) -> str:
        return f"bookmerch:live:{design_id}"

    async def _in_worker_thread(self, _fn, *_a, **_kw):
        """Corre un comando Redis sin atarlo a ningún event loop.

        Este puerto se comparte entre el loop del worker (que publica y ahora
        también lee antes de consultar al agente) y el loop del backend (que
        lee para la SSE). Un cliente de redis.asyncio creado una vez en
        __init__ queda atado al loop que lo construyó: esperarlo desde el otro
        loop revienta con "got Future attached to a different loop", que es
        justo lo que pasaba y hacía que el agente nunca refinara nada (se
        degradaba en silencio a "no crítico").

        Un GET de Redis tarda microsegundos y el pool sync es seguro entre
        hilos, así que el salto a hilo sale más barato que el bug.
        """
        return await asyncio.to_thread(_fn, *_a, **_kw)

    def publish(self, design_id: str, scene: Optional[dict],
                status: str = "", done: bool = False,
                notes: Optional[list] = None,
                progress: Optional[int] = None,
                phase: str = "") -> None:
        """Publica el estado actual del diseño. `done` marca el cierre para que
        la SSE sepa que puede terminar.

        `notes` son las decisiones que acabaron de aplicarse (actor, capa y
        motivo). Viajan con el payload para que la persona vea *por qué* la IA
        movió algo, no sólo que se movió: sin eso no hay copiloto, hay magia.

        `progress` y `phase` son la barra del forjado. El forjado tarda varios
        minutos y la escena en vivo sólo cambia cuando sale una capa: entre
        capa y capa el canal queda mudo, y sin esto la pantalla parece colgada
        aunque esté trabajando. El número (%) y la etiqueta de la fase en curso
        son lo único que contesta "¿sigue trabajando?" sin adivinar.
        """
        payload = {
            "scene":  scene,
            "status": status,
            "done":   bool(done),
            "ts":     time.time(),
        }
        if progress is not None:
            payload["progress"] = int(progress)
        if phase:
            payload["phase"] = phase
        if notes:
            payload["notes"] = notes
        try:
            self._r.set(self._key(design_id), json.dumps(payload), ex=self.TTL)
        except Exception as e:
            _get_logger().warn(f"live_scene publish falló: {e}")

    async def read_async(self, design_id: str) -> Optional[dict]:
        raw = await self._in_worker_thread(self._r.get, self._key(design_id))
        if not raw:
            return None
        try:
            return json.loads(raw)
        except Exception:
            return None

    async def clear_async(self, design_id: str) -> None:
        await self._in_worker_thread(self._r.delete, self._key(design_id))

    # ── Mutaciones concurrentes ───────────────────────────────────────
    # El lock va acá, y no en el caso de uso, porque tiene que cruzar
    # PROCESOS: el worker y el backend mutan el mismo diseño desde loops
    # distintos, así que un asyncio.Lock local no serviría de nada.
    _MUT_TTL = 10          # cejilla: si el dueño muere, el lock se libera solo

    # Liberar sólo si el valor actual == owner (nunca pisar el lock de otro).
    _MUT_RELEASE_LUA = (
        "if redis.call('get', KEYS[1]) == ARGV[1] "
        "then return redis.call('del', KEYS[1]) else return 0 end"
    )

    def _mut_key(self, design_id: str) -> str:
        return f"bookmerch:scene:lock:{design_id}"

    async def acquire_mutation_async(self, design_id: str, owner: str) -> bool:
        return bool(await self._in_worker_thread(
            self._r.set, self._mut_key(design_id), owner, nx=True, ex=self._MUT_TTL))

    async def release_mutation_async(self, design_id: str, owner: str) -> None:
        try:
            await self._in_worker_thread(
                self._r.eval, self._MUT_RELEASE_LUA, 1, self._mut_key(design_id), owner)
        except Exception:
            # Si el Lua no está disponible, el TTL (10 s) sigue liberando.
            pass


