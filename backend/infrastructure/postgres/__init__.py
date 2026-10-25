"""
Infraestructura PostgreSQL — implementa BookRepository y DesignRepository
usando SQLAlchemy async con asyncpg.

Redis sigue siendo el backend para:
  - GpuJobRepository (cola BLPOP / RPUSH)
  - GpuStatePort (gpu:owner, gpu:status)
  - SetupStatePort
  - LlmConfigPort
  - Heartbeat del worker
  - Rate limiting del gateway

PostgreSQL es el backend para:
  - BookRepository  (persistencia permanente de libros y análisis)
  - DesignRepository (persistencia permanente de diseños)
  - BookAnalysisCacheRepository (caché por hash SHA-256 del PDF)

=== ARQUITECTURA DE EVENT LOOPS ===

FastAPI/uvicorn (WebContainer):
  - Tiene su propio event loop activo (loop de uvicorn).
  - Los routers son async def y llaman a los métodos *_async() directamente
    con await. NO usan los wrappers sync. Cero conflicto.

GPU Worker (WorkerContainer):
  - Es un proceso sync puro. No hay loop activo al arrancar.
  - container.py llama init_engine_for_worker() que crea UN loop dedicado
    en un hilo background y lo mantiene vivo durante toda la vida del proceso.
  - Los wrappers sync (save, find_by_id, etc.) usan _run_sync_worker() que
    envía la coroutine a ese loop con asyncio.run_coroutine_threadsafe().
  - El engine y el connection pool viven en ese loop dedicado → coherente.
"""

from __future__ import annotations
import json, time, hashlib, asyncio, threading, concurrent.futures
from typing import Optional

from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy import String, Integer, Text, Float, select, update, func, ForeignKey, desc
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert

from core.domain.entities import (
    Book, BookStatus, BookAnalysis, DesignIdea,
    Design, DesignStatus, GarmentType, DesignStyle,
)
from core.ports import BookRepository, DesignRepository


# ── Engine globals ─────────────────────────────────────────────────────────

_engine          = None
_session_factory = None

# Loop dedicado para el worker (proceso sync)
_worker_loop: asyncio.AbstractEventLoop | None = None
_worker_loop_thread: threading.Thread | None   = None


# ── Helper: ejecutar coroutine desde el worker (proceso sync) ─────────────

# BUG-6 FIX: timeout de _run_sync_worker era hardcodeado — ahora configurable via env.
# Aumentar PG_SYNC_TIMEOUT_S si la DB está bajo carga o la red es lenta (default: 30s).
import os as _os
_PG_SYNC_TIMEOUT = int(_os.getenv("PG_SYNC_TIMEOUT_S", "30"))


def _run_sync_worker(coro):
    """
    Envía una coroutine al loop dedicado del worker y espera el resultado.
    Solo válido después de init_engine_for_worker().
    """
    if _worker_loop is None:
        raise RuntimeError(
            "_run_sync_worker llamado sin haber inicializado el loop del worker. "
            "Llama init_engine_for_worker() al arrancar el worker."
        )
    future = asyncio.run_coroutine_threadsafe(coro, _worker_loop)
    # Timeout configurable via PG_SYNC_TIMEOUT_S (default 30s).
    # Lanza concurrent.futures.TimeoutError si la query tarda demasiado.
    return future.result(timeout=_PG_SYNC_TIMEOUT)


# ── ORM Models ────────────────────────────────────────────────────────────

class Base(DeclarativeBase):
    pass


class BookRow(Base):
    __tablename__ = "books"

    id:           Mapped[str] = mapped_column(String(64), primary_key=True)
    filename:     Mapped[str] = mapped_column(String(512))
    path:         Mapped[str] = mapped_column(String(1024))
    status:       Mapped[str] = mapped_column(String(32), default="uploaded")
    progress:     Mapped[int] = mapped_column(Integer, default=0)
    error:        Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    client_brief: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    analysis:     Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    ideas:        Mapped[Optional[list]] = mapped_column(JSONB, nullable=True)
    content_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    # BUG-1 FIX: created_at faltaba en BookRow pero find_all_async la usaba en ORDER BY
    created_at:   Mapped[float] = mapped_column(Float, default=time.time)


class DesignRow(Base):
    __tablename__ = "designs"

    id:               Mapped[str] = mapped_column(String(64), primary_key=True)
    # FIX v38-ALTO: FK a books.id para integridad referencial (evitar diseños huérfanos)
    book_id:          Mapped[str] = mapped_column(String(64), ForeignKey("books.id", ondelete="CASCADE"), index=True)
    idea_index:       Mapped[int] = mapped_column(Integer, default=0)
    garment:          Mapped[str] = mapped_column(String(32), default="tshirt")
    style:            Mapped[str] = mapped_column(String(32), default="lineart")
    status:           Mapped[str] = mapped_column(String(32), default="queued")
    progress:         Mapped[int] = mapped_column(Integer, default=0)
    prompt_used:      Mapped[str] = mapped_column(Text, default="")
    image_url:        Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    image_url_back:   Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    error:            Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    idea:             Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    learned_style_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    trend_key:        Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    created_at:       Mapped[float] = mapped_column(Float, default=time.time)
    # v42: Tech Pack outputs
    narrative:             Mapped[Optional[dict]]  = mapped_column(JSONB,    nullable=True)
    print_svg_url:         Mapped[Optional[str]]   = mapped_column(Text,     nullable=True)
    print_svg_layers:      Mapped[Optional[dict]]  = mapped_column(JSONB,    nullable=True)
    print_svg_paths:       Mapped[Optional[int]]   = mapped_column(Integer,  nullable=True)
    print_svg_mm_w:        Mapped[Optional[float]] = mapped_column(Float,    nullable=True)
    print_svg_mm_h:        Mapped[Optional[float]] = mapped_column(Float,    nullable=True)
    # FIX brecha-1: Color Profile SVG + palette data
    color_profile_svg_url: Mapped[Optional[str]]   = mapped_column(Text,     nullable=True)
    color_profile_data:    Mapped[Optional[dict]]  = mapped_column(JSONB,    nullable=True)
    # v48 MADWAYS compositor
    composed_url:          Mapped[Optional[str]]  = mapped_column(Text,  nullable=True)
    print_asset_url:       Mapped[Optional[str]]  = mapped_column(Text,  nullable=True)
    compositor_meta:       Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    # F3: reverso independiente
    front_art_url:         Mapped[Optional[str]]  = mapped_column(Text,  nullable=True)
    complement_plan:       Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)
    # Herramienta "Quitar fondo" (Studio): PNG RGBA recortado a demanda.
    cutout_url:            Mapped[Optional[str]]  = mapped_column(Text,  nullable=True)


class AnalysisCacheRow(Base):
    __tablename__ = "analysis_cache"

    content_hash: Mapped[str]   = mapped_column(String(64), primary_key=True)
    analysis:     Mapped[dict]  = mapped_column(JSONB)
    ideas:        Mapped[list]  = mapped_column(JSONB)
    web_research: Mapped[Optional[dict]] = mapped_column(JSONB, nullable=True)  # FIX-RESEARCH
    created_at:   Mapped[float] = mapped_column(Float, default=time.time)


class IdeaFeedbackRow(Base):
    """Feedback humano sobre ideas (FASE 1). Última acción por (book, idea)."""

    __tablename__ = "idea_feedback"

    book_id:    Mapped[str] = mapped_column(
        String(64), ForeignKey("books.id", ondelete="CASCADE"), primary_key=True)
    idea_index: Mapped[int] = mapped_column(Integer, primary_key=True)
    action:     Mapped[str] = mapped_column(String(16), default="like")
    created_at: Mapped[float] = mapped_column(Float, default=time.time)


# ── Engine factory — FastAPI ──────────────────────────────────────────────

def _normalize_url(postgres_url: str) -> str:
    url = postgres_url
    if url.startswith("postgresql://") and "+asyncpg" not in url:
        url = url.replace("postgresql://", "postgresql+asyncpg://", 1)
    elif url.startswith("postgres://") and "+asyncpg" not in url:
        url = url.replace("postgres://", "postgresql+asyncpg://", 1)
    return url


# Columnas agregadas después de crear la tabla por primera vez. create_all NO
# altera tablas ya existentes: en volúmenes ya poblados las columnas nuevas
# faltarían y todo INSERT/SELECT que las toque revienta (le pasó a
# front_art_url/complement_plan, que hubo que agregar a mano). Un ALTER
# IF NOT EXISTS es idempotente y corre en cada arranque sobre volúmenes viejos.
_MISSING_COLUMNS = (
    "ALTER TABLE designs ADD COLUMN IF NOT EXISTS cutout_url TEXT",
    "ALTER TABLE designs ADD COLUMN IF NOT EXISTS front_art_url TEXT",
    "ALTER TABLE designs ADD COLUMN IF NOT EXISTS complement_plan JSONB",
)


def _ensure_columns_sync(conn):
    from sqlalchemy import text as _text
    for ddl in _MISSING_COLUMNS:
        conn.execute(_text(ddl))


def init_engine(postgres_url: str):
    """
    Inicializa el engine async para FastAPI.
    Llamar una sola vez en el startup event de uvicorn.
    El engine usa el loop activo de uvicorn.
    """
    global _engine, _session_factory
    url = _normalize_url(postgres_url)
    _engine = create_async_engine(
        url, pool_size=5, max_overflow=10,
        pool_pre_ping=True, echo=False,
    )
    _session_factory = async_sessionmaker(_engine, expire_on_commit=False)
    return _engine


def worker_mode() -> bool:
    """True si el engine vive en el loop DEDICADO del worker.

    Cuando es así, los métodos *_async() no se pueden await-ar desde el loop
    del job: sus sesiones quedan atadas al loop equivocado. Hay que pasar por
    los wrappers sync (_run_sync_worker), que sí son seguros desde cualquier
    hilo. FastAPI nunca entra en este modo.
    """
    return _worker_loop is not None


def init_engine_for_worker(postgres_url: str):
    """
    Inicializa el engine async para el GPU Worker (proceso sync puro).

    Crea un event loop dedicado en un hilo background que vive durante
    toda la vida del proceso. El engine y su connection pool existen
    en ese loop, garantizando coherencia entre llamadas.

    Llamar UNA SOLA VEZ al arrancar WorkerContainer.
    """
    # Solo _worker_loop y _worker_loop_thread se asignan en este scope.
    # _engine y _session_factory se asignan dentro del _init() anidado,
    # que tiene su propia declaración global correcta.
    global _worker_loop, _worker_loop_thread

    # Crear loop dedicado
    loop = asyncio.new_event_loop()

    def _run_loop(lp: asyncio.AbstractEventLoop):
        asyncio.set_event_loop(lp)
        lp.run_forever()

    thread = threading.Thread(target=_run_loop, args=(loop,), daemon=True, name="pg-worker-loop")
    thread.start()

    _worker_loop        = loop
    _worker_loop_thread = thread

    # Inicializar engine EN ese loop
    url = _normalize_url(postgres_url)

    async def _init():
        global _engine, _session_factory
        _engine = create_async_engine(
            url, pool_size=3, max_overflow=5,
            pool_pre_ping=True, echo=False,
        )
        _session_factory = async_sessionmaker(_engine, expire_on_commit=False)
        # Crear tablas si no existen
        async with _engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.run_sync(_ensure_columns_sync)

    future = asyncio.run_coroutine_threadsafe(_init(), loop)
    future.result(timeout=30)  # esperar hasta 30s para la conexión inicial


async def create_tables():
    """Crea tablas (FastAPI startup). Solo para el contexto FastAPI."""
    # CRIT-2 FIX: guard para evitar AttributeError si init_engine() falló silenciosamente.
    if _engine is None:
        raise RuntimeError(
            "Engine de PostgreSQL no inicializado. "
            "Asegúrate de llamar init_engine() antes de create_tables()."
        )
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_ensure_columns_sync)


def get_session() -> AsyncSession:
    if _session_factory is None:
        raise RuntimeError(
            "Session factory no inicializada. "
            "Llama init_engine() o init_engine_for_worker() antes de usar la DB."
        )
    return _session_factory()


# ── Serialización ─────────────────────────────────────────────────────────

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
        "web_research":    getattr(a, "web_research", None),  # FIX-RESEARCH: contexto internet
        "tono_dominante":    getattr(a, "tono_dominante", ""),
        "tono_distribucion": getattr(a, "tono_distribucion", {}),
        "chunks_analizados": getattr(a, "chunks_analizados", 0),
        "cobertura_pct":     getattr(a, "cobertura_pct", 0.0),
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
        web_research=d.get("web_research", None),  # FIX-RESEARCH: restaurar desde caché
        tono_dominante=d.get("tono_dominante", ""),
        tono_distribucion=d.get("tono_distribucion", {}),
        chunks_analizados=d.get("chunks_analizados", 0),
        cobertura_pct=d.get("cobertura_pct", 0.0),
    )


def _idea_to_dict(i: DesignIdea) -> dict:
    return {
        "nombre": i.nombre, "tipo": i.tipo, "descripcion": i.descripcion,
        "elemento_central": i.elemento_central, "paleta": i.paleta,
        "prompt_en": i.prompt_en, "negative_prompt": i.negative_prompt,
        "fuente_narrativa": getattr(i, "fuente_narrativa", ""),
        "composicion":      getattr(i, "composicion",      ""),
        # FASE 0: salida ampliada opcional — no rompe ideas cached previas.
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
        # FASE 0: campos opcionales con default — retrosave sin quiebre.
        angulo=d.get("angulo", ""),
        tension=d.get("tension", ""),
    )


def _row_to_book(row: BookRow) -> Book:
    return Book(
        id=row.id, filename=row.filename, path=row.path,
        status=BookStatus(row.status),
        progress=row.progress,
        error=row.error,
        client_brief=row.client_brief,
        content_hash=row.content_hash,
        created_at=float(row.created_at) if row.created_at is not None else None,
        analysis=_dict_to_analysis(row.analysis) if row.analysis else None,
        ideas=[_dict_to_idea(i) for i in (row.ideas or [])],
    )


def _row_to_design(row: DesignRow) -> Design:
    return Design(
        id=row.id, book_id=row.book_id,
        idea_index=row.idea_index,
        garment=GarmentType(row.garment),
        style=DesignStyle(row.style),
        status=DesignStatus.coerce(row.status),
        progress=row.progress,
        prompt_used=row.prompt_used or "",
        image_url=row.image_url,
        image_url_back=row.image_url_back,
        error=row.error,
        idea=_dict_to_idea(row.idea) if row.idea else None,
        learned_style_id=row.learned_style_id,
        trend_key=row.trend_key,
        # v42: Tech Pack fields
        narrative=row.narrative,
        print_svg_url=row.print_svg_url,
        print_svg_layers=row.print_svg_layers,
        print_svg_paths=row.print_svg_paths,
        print_svg_mm_w=row.print_svg_mm_w,
        print_svg_mm_h=row.print_svg_mm_h,
        color_profile_svg_url=row.color_profile_svg_url,
        color_profile_data=row.color_profile_data,
        composed_url=row.composed_url,
        print_asset_url=row.print_asset_url,
        compositor_meta=row.compositor_meta,
        front_art_url=row.front_art_url,
        complement_plan=row.complement_plan,
        cutout_url=row.cutout_url,
    )


# ── Repositorios ──────────────────────────────────────────────────────────

class PostgresBookRepository(BookRepository):
    """
    BookRepository sobre PostgreSQL con SQLAlchemy async.

    Contexto FastAPI  → usar métodos *_async() con await directamente.
    Contexto Worker   → usar métodos sync (save, find_by_id, …) que internamente
                        delegan al loop dedicado via _run_sync_worker().
    """

    # ── wrappers sync (worker) ────────────────────────────────────────────

    def save(self, book: Book) -> None:
        _run_sync_worker(self.save_async(book))

    def find_by_id(self, book_id: str) -> Optional[Book]:
        return _run_sync_worker(self.find_by_id_async(book_id))

    def find_by_hash(self, content_hash: str) -> Optional[Book]:
        return _run_sync_worker(self.find_by_hash_async(content_hash))

    def find_all(self, limit: int = 200) -> list[Book]:
        return _run_sync_worker(self.find_all_async(limit))

    def update_status(self, book_id: str, status, progress: int = None) -> None:
        _run_sync_worker(self.update_status_async(book_id, status, progress))

    def update_analysis(self, book_id: str, analysis: BookAnalysis, ideas: list) -> None:
        _run_sync_worker(self.update_analysis_async(book_id, analysis, ideas))

    def update_error(self, book_id: str, error: str) -> None:
        _run_sync_worker(self.update_error_async(book_id, error))

    def append_ideas(self, book_id: str, new_ideas: list) -> None:
        _run_sync_worker(self.append_ideas_async(book_id, new_ideas))

    # ── métodos async (FastAPI y worker-loop interno) ─────────────────────

    async def save_async(self, book: Book) -> None:
        async with get_session() as s:
            existing = await s.get(BookRow, book.id)
            if existing:
                existing.filename     = book.filename
                existing.path         = book.path
                existing.status       = book.status.value
                existing.progress     = book.progress
                existing.error        = book.error
                existing.client_brief = book.client_brief
                existing.content_hash = book.content_hash
                existing.analysis     = _analysis_to_dict(book.analysis) if book.analysis else None
                existing.ideas        = [_idea_to_dict(i) for i in book.ideas]
            else:
                s.add(BookRow(
                    id=book.id, filename=book.filename, path=book.path,
                    status=book.status.value, progress=book.progress,
                    error=book.error, client_brief=book.client_brief,
                    content_hash=book.content_hash,
                    analysis=_analysis_to_dict(book.analysis) if book.analysis else None,
                    ideas=[_idea_to_dict(i) for i in book.ideas],
                ))
            await s.commit()

    async def find_by_id_async(self, book_id: str) -> Optional[Book]:
        async with get_session() as s:
            row = await s.get(BookRow, book_id)
            # FIX EJ-6 D1: aceptar prefijos cortos (8+ hex del UUID) y resolver al
            # registro completo — GET /api/books/{prefijo}/status devolvía 404
            # porque era un lookup exacto de PK. Fallback additivo: solo se usa
            # cuando el lookup exacto no encuentra nada.
            if row is None and book_id and len(book_id) < 36:
                prefix = (book_id.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_"))
                rows = (await s.execute(
                    select(BookRow).where(BookRow.id.like(f"{prefix}%", escape="\\"))
                    .order_by(BookRow.id).limit(1)
                )).scalars().all()
                row = rows[0] if rows else None
            return _row_to_book(row) if row else None

    async def update_status_async(self, book_id: str, status, progress: int = None) -> None:
        vals = {"status": status.value if hasattr(status, "value") else status}
        if progress is not None:
            vals["progress"] = progress
        vals["error"] = None  # F2.1: el error stale solo vive mientras status==ERROR; transición → limpiar
        async with get_session() as s:
            await s.execute(update(BookRow).where(BookRow.id == book_id).values(**vals))
            await s.commit()

    async def update_analysis_async(self, book_id: str, analysis: BookAnalysis, ideas: list) -> None:
        async with get_session() as s:
            await s.execute(
                update(BookRow).where(BookRow.id == book_id).values(
                    analysis=_analysis_to_dict(analysis),
                    ideas=[_idea_to_dict(i) for i in ideas],
                    status=BookStatus.DONE.value,
                    progress=100,
                    error=None,  # F2.1: éxito limpia el error stale del run previo
                )
            )
            await s.commit()

    async def update_error_async(self, book_id: str, error: str) -> None:
        async with get_session() as s:
            await s.execute(
                update(BookRow).where(BookRow.id == book_id).values(
                    status=BookStatus.ERROR.value, error=error
                )
            )
            await s.commit()

    async def append_ideas_async(self, book_id: str, new_ideas: list) -> None:
        async with get_session() as s:
            # FIX v38-BAJO: SELECT FOR UPDATE para evitar race condition cuando dos
            # requests de more-ideas llegan simultáneamente y se sobreescriben mutuamente.
            result = await s.execute(
                select(BookRow).where(BookRow.id == book_id).with_for_update()
            )
            row = result.scalar_one_or_none()
            if row is None:
                return
            existing = list(row.ideas or [])
            existing.extend([_idea_to_dict(i) for i in new_ideas])
            await s.execute(
                update(BookRow).where(BookRow.id == book_id).values(ideas=existing)
            )
            await s.commit()

    async def find_all_async(self, limit: int = 200) -> list[Book]:
        # FIX BUG-NEW-9: añadir paginación con límite
        async with get_session() as s:
            stmt = select(BookRow).order_by(BookRow.created_at.desc()).limit(limit)
            result = await s.execute(stmt)
            return [_row_to_book(r) for r in result.scalars()]

    def set_content_hash(self, book_id: str, content_hash: str) -> None:
        """BUG-9 FIX: wrapper sync para el worker (usa el loop dedicado de background)."""
        _run_sync_worker(self.set_content_hash_async(book_id, content_hash))

    async def set_content_hash_async(self, book_id: str, content_hash: str) -> None:
        async with get_session() as s:
            await s.execute(
                update(BookRow).where(BookRow.id == book_id).values(content_hash=content_hash)
            )
            await s.commit()

    async def find_by_hash_async(self, content_hash: str) -> Optional[Book]:
        # v72.1: pueden existir varias filas con el mismo hash (duplicados
        # históricos). Preferir un libro ya analizado (done) y, en igualdad
        # de condiciones, el más reciente — nunca fallar con MultipleResults.
        async with get_session() as s:
            rows = (await s.scalars(
                select(BookRow)
                .where(BookRow.content_hash == content_hash)
                .order_by(
                    desc(BookRow.status == "done"),  # done primero (desc ⇒ true arriba)
                    BookRow.created_at.desc(),
                )
                .limit(1)
            )).all()
            row = rows[0] if rows else None
            return _row_to_book(row) if row else None


class PostgresDesignRepository(DesignRepository):
    """
    DesignRepository sobre PostgreSQL.
    Misma arquitectura dual-loop que PostgresBookRepository.
    """

    # ── wrappers sync (worker) ────────────────────────────────────────────

    def save(self, design: Design) -> None:
        _run_sync_worker(self.save_async(design))

    def find_by_id(self, design_id: str) -> Optional[Design]:
        return _run_sync_worker(self.find_by_id_async(design_id))

    def find_by_book_id(self, book_id: str) -> list[Design]:
        return _run_sync_worker(self.find_by_book_id_async(book_id))

    def update_status(self, design_id: str, status, progress: int = None) -> None:
        _run_sync_worker(self.update_status_async(design_id, status, progress))

    def update_result(self, design_id: str, image_url: str, prompt_used: str) -> None:
        _run_sync_worker(self.update_result_async(design_id, image_url, prompt_used))

    def update_result_composed(
        self,
        design_id:       str,
        composed_url:    str,
        print_asset_url: str,
        layers_applied:  Optional[list] = None,
        filters_applied: Optional[list] = None,
        scene:           Optional[dict] = None,
        breakdown:       Optional[str] = None,
    ) -> None:
        _run_sync_worker(self.update_result_composed_async(
            design_id, composed_url, print_asset_url,
            list(layers_applied or []), list(filters_applied or []),
            scene, breakdown,
        ))

    async def update_result_composed_async(
        self,
        design_id:       str,
        composed_url:    str,
        print_asset_url: str,
        layers_applied:  Optional[list] = None,
        filters_applied: Optional[list] = None,
        scene:           Optional[dict] = None,
        breakdown:       Optional[str] = None,
    ) -> None:
        async with get_session() as s:
            _meta = {
                "layers_applied":  list(layers_applied or []),
                "filters_applied": list(filters_applied or []),
            }
            # F0: SceneGraph — lo que leerá el creador para el render en vivo.
            if scene:
                _meta["scene"] = scene
            # F3: la hoja de contactos de la composición. Va en la MISMA
            # escritura y no en una aparte porque esta arma `_meta` de cero:
            # un segundo update posterior borra lo que se haya escrito antes.
            if breakdown:
                _meta["breakdown"] = breakdown
            await s.execute(
                update(DesignRow).where(DesignRow.id == design_id).values(
                    composed_url    = composed_url,
                    print_asset_url = print_asset_url,
                    compositor_meta = _meta,
                )
            )
            await s.commit()

    def update_error(self, design_id: str, error: str) -> None:
        _run_sync_worker(self.update_error_async(design_id, error))

    def update_scene(self, design_id: str, scene: dict) -> None:
        """F2: guarda el SceneGraph mutado. Mergea en compositor_meta preservando
        las claves de capas/filtros que ya estaban."""
        _run_sync_worker(self.update_scene_async(design_id, scene))

    async def update_scene_async(self, design_id: str, scene: dict) -> None:
        async with get_session() as s:
            cur = await s.execute(
                select(DesignRow).where(DesignRow.id == design_id)
            )
            row = cur.scalar_one_or_none()
            if not row:
                return
            meta = dict(row.compositor_meta or {})
            meta["scene"] = scene
            await s.execute(
                update(DesignRow).where(DesignRow.id == design_id).values(
                    compositor_meta=meta,
                )
            )
            await s.commit()

    def update_result_complement(self, design_id: str, plan: dict, front_art_url: str) -> None:
        _run_sync_worker(self.update_result_complement_async(design_id, plan, front_art_url))

    def update_progress(self, design_id: str, progress: int) -> None:
        _run_sync_worker(self.update_progress_async(design_id, progress))

    def update_result_back(self, design_id: str, image_url_back: str) -> None:
        _run_sync_worker(self.update_result_back_async(design_id, image_url_back))

    async def update_result_complement_async(self, design_id: str, plan: dict, front_art_url: str) -> None:
        async with get_session() as s:
            await s.execute(
                update(DesignRow).where(DesignRow.id == design_id).values(
                    complement_plan = plan,
                    front_art_url   = front_art_url,
                )
            )
            await s.commit()

    def find_all(self, book_id: str | None = None, limit: int = 200) -> list:
        return _run_sync_worker(self.find_all_async(book_id=book_id, limit=limit))

    # ── métodos async ─────────────────────────────────────────────────────

    def delete(self, design_id: str) -> bool:
        """Elimina un design de la BD. Retorna True si existía."""
        return _run_sync_worker(self.delete_async(design_id))

    async def delete_async(self, design_id: str) -> bool:
        async with get_session() as s:
            row = await s.get(DesignRow, design_id)
            if row:
                await s.delete(row)
                await s.commit()
                return True
            return False

    async def save_async(self, design: Design) -> None:
        async with get_session() as s:
            existing = await s.get(DesignRow, design.id)
            data = dict(
                book_id=design.book_id, idea_index=design.idea_index,
                garment=design.garment.value, style=design.style.value,
                status=design.status.value, progress=design.progress,
                prompt_used=design.prompt_used, image_url=design.image_url,
                image_url_back=design.image_url_back, error=design.error,
                idea=_idea_to_dict(design.idea) if design.idea else None,
                learned_style_id=design.learned_style_id,
                trend_key=design.trend_key,
                # FIX BUG-NEW-4: incluir campos Tech Pack en save_async
                narrative=design.narrative,
                print_svg_url=design.print_svg_url,
                print_svg_layers=design.print_svg_layers,
                print_svg_paths=design.print_svg_paths,
                print_svg_mm_w=design.print_svg_mm_w,
                print_svg_mm_h=design.print_svg_mm_h,
                color_profile_svg_url=design.color_profile_svg_url,
                color_profile_data=design.color_profile_data,
                composed_url=getattr(design, 'composed_url', None),
                print_asset_url=getattr(design, 'print_asset_url', None),
                compositor_meta=getattr(design, 'compositor_meta', None),
                front_art_url=getattr(design, 'front_art_url', None),
                complement_plan=getattr(design, 'complement_plan', None),
                cutout_url=getattr(design, 'cutout_url', None),
            )
            if existing:
                for k, v in data.items():
                    setattr(existing, k, v)
            else:
                s.add(DesignRow(id=design.id, **data))
            await s.commit()

    async def find_by_id_async(self, design_id: str) -> Optional[Design]:
        async with get_session() as s:
            row = await s.get(DesignRow, design_id)
            return _row_to_design(row) if row else None

    async def find_by_book_id_async(self, book_id: str) -> list[Design]:
        async with get_session() as s:
            result = await s.execute(
                select(DesignRow).where(DesignRow.book_id == book_id)
                .order_by(DesignRow.created_at.desc())
            )
            return [_row_to_design(r) for r in result.scalars()]

    async def find_all_async(self, book_id: str | None = None, limit: int = 200) -> list[Design]:
        async with get_session() as s:
            q = select(DesignRow).order_by(DesignRow.created_at.desc()).limit(limit)
            if book_id:
                q = q.where(DesignRow.book_id == book_id)
            result = await s.execute(q)
            return [_row_to_design(r) for r in result.scalars()]

    @property
    def requires_sync_calls(self) -> bool:
        """Ver worker_mode(): los *_async() no son await-ables desde el loop
        del job cuando el engine quedó en el loop dedicado del worker."""
        return _worker_loop is not None

    def find_stuck(self, statuses: list, older_than: float, limit: int = 50) -> list:
        """Wrapper sync para el worker, que no usa las sesiones async."""
        return _run_sync_worker(self.find_stuck_async(statuses, older_than, limit))

    async def find_stuck_async(self, statuses: list, older_than: float,
                               limit: int = 50) -> list:
        """IDs de designs en estado de trabajo y más viejos que `older_than`.

        El filtro de edad va en SQL a propósito: la entidad Design no expone
        created_at, así que filtrar en Python obligaría a traer todos los
        designs y clock-skew nos dejaría pasar renders recién encolados.
        """
        vals = [s.value if hasattr(s, "value") else s for s in statuses]
        async with get_session() as s:
            rows = await s.execute(
                select(DesignRow.id)
                .where(DesignRow.status.in_(vals), DesignRow.created_at < older_than)
                .limit(limit)
            )
            return [r[0] for r in rows.all()]

    async def update_status_async(self, design_id: str, status, progress: int = None) -> None:
        vals = {"status": status.value if hasattr(status, "value") else status}
        if progress is not None:
            vals["progress"] = progress
        async with get_session() as s:
            await s.execute(update(DesignRow).where(DesignRow.id == design_id).values(**vals))
            await s.commit()

    # F3 Asset Forge: annotate a partial failure WITHOUT moving the design to
    # ERROR. The forge is deliberately "keep whatever arrived": the raw artwork
    # and the layers that did get built are still perfectly usable, and clicking
    # "Construir camiseta" again tops up what is missing. Forcing status=ERROR
    # would throw away minutes of work over a single failed extra, so the status
    # stays where the person can act on it and the reason lives in `error`.
    def update_build_error(self, design_id: str, error: str) -> None:
        _run_sync_worker(self.update_build_error_async(design_id, error))

    async def update_build_error_async(self, design_id: str, error: str) -> None:
        async with get_session() as s:
            await s.execute(
                update(DesignRow).where(DesignRow.id == design_id).values(error=error)
            )
            await s.commit()

    async def update_result_async(self, design_id: str, image_url: str, prompt_used: str) -> None:
        async with get_session() as s:
            await s.execute(
                update(DesignRow).where(DesignRow.id == design_id).values(
                    # v60: antes iba directo a DONE. Ahora el render crudo (fondo
                    # blanco) queda en AWAITING_APPROVAL — recién pasa a DONE cuando
                    # el usuario aprueba (POST /api/designs/{id}/approve), que es
                    # cuando se genera el asset de impresión con fondo transparente.
                    status=DesignStatus.AWAITING_APPROVAL.value,
                    image_url=image_url,
                    prompt_used=prompt_used,
                    progress=100,
                )
            )
            await s.commit()

    async def update_progress_async(self, design_id: str, progress: int) -> None:
        async with get_session() as s:
            await s.execute(
                update(DesignRow).where(DesignRow.id == design_id).values(
                    progress=max(0, min(100, progress))
                )
            )
            await s.commit()

    async def approve_async(self, design_id: str, print_asset_url: str) -> None:
        """
        El usuario aprobó el render crudo (AWAITING_APPROVAL) — guarda el
        asset de impresión (fondo transparente, generado en el momento de
        aprobar, no antes) y recién ahí pasa a DONE.
        """
        async with get_session() as s:
            await s.execute(
                update(DesignRow).where(DesignRow.id == design_id).values(
                    status=DesignStatus.DONE.value,
                    print_asset_url=print_asset_url,
                )
            )
            await s.commit()

    async def update_result_back_async(self, design_id: str, image_url_back: str) -> None:
        # ALTO-5 FIX: actualizar también progress al guardar la imagen de reverso.
        # Sin este fix, si el job falla después de este punto el diseño queda en
        # status "generating" con progress=95 aunque ya tiene imagen — spinner eterno.
        # BUG-NUEVO-B FIX: no degradar progress de 100 a 98. update_result() ya marcó
        # el diseño como DONE con progress=100. update_result_back solo agrega la imagen
        # de reverso sin tocar status ni progress.
        async with get_session() as s:
            await s.execute(
                update(DesignRow).where(DesignRow.id == design_id).values(
                    image_url_back=image_url_back,
                )
            )
            await s.commit()

    async def update_result_print_asset_async(self, design_id: str, print_asset_url: str) -> None:
        # vXX con/sin fondo: persistir SOLO print_asset_url sin tocar status ni
        # progress (mismo patrón que update_result_back_async).
        async with get_session() as s:
            await s.execute(
                update(DesignRow).where(DesignRow.id == design_id).values(
                    print_asset_url=print_asset_url,
                )
            )
            await s.commit()

    def update_result_print_asset(self, design_id: str, print_asset_url: str) -> None:
        _run_sync_worker(self.update_result_print_asset_async(design_id, print_asset_url))

    async def update_error_async(self, design_id: str, error: str) -> None:
        async with get_session() as s:
            await s.execute(
                update(DesignRow).where(DesignRow.id == design_id).values(
                    status=DesignStatus.ERROR.value, error=error
                )
            )
            await s.commit()

    # v42: Tech Pack outputs

    def update_result_narrative(self, design_id: str, narrative: dict) -> None:
        _run_sync_worker(self.update_result_narrative_async(design_id, narrative))

    async def update_result_narrative_async(self, design_id: str, narrative: dict) -> None:
        async with get_session() as s:
            await s.execute(
                update(DesignRow).where(DesignRow.id == design_id).values(
                    narrative=narrative
                )
            )
            await s.commit()

    def update_result_print_svg(
        self,
        design_id:     str,
        print_svg_url: str,
        ink_layers:    list,
        has_outlines:  bool,
        canvas_mm:     tuple,
    ) -> None:
        _run_sync_worker(self.update_result_print_svg_async(
            design_id, print_svg_url, ink_layers, has_outlines, canvas_mm
        ))

    async def update_result_print_svg_async(
        self,
        design_id:     str,
        print_svg_url: str,
        ink_layers:    list,
        has_outlines:  bool,
        canvas_mm:     tuple,
    ) -> None:
        async with get_session() as s:
            await s.execute(
                update(DesignRow).where(DesignRow.id == design_id).values(
                    print_svg_url    = print_svg_url,
                    print_svg_layers = ink_layers,
                    print_svg_paths  = sum(l.get("path_count", 0) if isinstance(l, dict) else 0 for l in ink_layers),
                    print_svg_mm_w   = canvas_mm[0] if canvas_mm else None,
                    print_svg_mm_h   = canvas_mm[1] if canvas_mm else None,
                )
            )
            await s.commit()

    # FIX brecha-1: Color Profile SVG persistence
    def update_result_color_profile(
        self,
        design_id:          str,
        color_profile_svg_url: str,
        color_profile_data: dict,
    ) -> None:
        _run_sync_worker(self.update_result_color_profile_async(
            design_id, color_profile_svg_url, color_profile_data
        ))

    async def update_result_color_profile_async(
        self,
        design_id:             str,
        color_profile_svg_url: str,
        color_profile_data:    dict,
    ) -> None:
        async with get_session() as s:
            await s.execute(
                update(DesignRow).where(DesignRow.id == design_id).values(
                    color_profile_svg_url = color_profile_svg_url,
                    color_profile_data    = color_profile_data,
                )
            )
            await s.commit()


# ── Caché de análisis ─────────────────────────────────────────────────────

class AnalysisCacheRepository:
    """Cachea el análisis LLM por hash SHA-256 del PDF."""

    # ALTO-4 FIX: añadir wrappers síncronos para que el worker use la misma
    # interfaz que PostgresBookRepository y PostgresDesignRepository.
    # Antes el worker llamaba manualmente _run_sync_worker(cache_repo.get_async(...)),
    # lo que rompe el patrón de arquitectura y es propenso a errores de refactorización.

    def get(self, content_hash: str) -> tuple[Optional[BookAnalysis], list[DesignIdea]]:
        """Wrapper síncrono para uso desde el GPU Worker."""
        return _run_sync_worker(self.get_async(content_hash))

    def set(self, content_hash: str, analysis: BookAnalysis, ideas: list[DesignIdea]) -> None:
        """Wrapper síncrono para uso desde el GPU Worker."""
        _run_sync_worker(self.set_async(content_hash, analysis, ideas))

    async def get_async(self, content_hash: str) -> tuple[Optional[BookAnalysis], list[DesignIdea]]:
        async with get_session() as s:
            row = await s.get(AnalysisCacheRow, content_hash)
            if not row:
                return None, []
            analysis = _dict_to_analysis(row.analysis)
            # FIX-RESEARCH: restaurar web_research desde la columna dedicada si existe
            if row.web_research and not analysis.web_research:
                analysis.web_research = row.web_research
            return analysis, [_dict_to_idea(i) for i in row.ideas]

    async def set_async(self, content_hash: str, analysis: BookAnalysis, ideas: list[DesignIdea]) -> None:
        async with get_session() as s:
            existing = await s.get(AnalysisCacheRow, content_hash)
            analysis_dict = _analysis_to_dict(analysis)
            ideas_list    = [_idea_to_dict(i) for i in ideas]
            if not existing:
                s.add(AnalysisCacheRow(
                    content_hash=content_hash,
                    analysis=analysis_dict,
                    ideas=ideas_list,
                    web_research=analysis_dict.get("web_research"),  # FIX-RESEARCH: cachear research
                ))
                await s.commit()
            else:
                # FIX C: siempre actualizar analysis e ideas cuando el row ya existe.
                # Antes solo se actualizaba si web_research era nuevo — las ideas generadas
                # nunca se persistían en el caché si el hash ya estaba registrado.
                existing.analysis = analysis_dict
                if ideas_list:  # no sobreescribir con lista vacía (ej: llamada de cache-research parcial)
                    existing.ideas = ideas_list
                # También actualizar web_research si se añadió
                if analysis_dict.get("web_research"):
                    existing.web_research = analysis_dict["web_research"]
                await s.commit()

    def compute_hash(self, content: bytes) -> str:
        return hashlib.sha256(content).hexdigest()


# ── Feedback humano de ideas (FASE 1) ──────────────────────────────────────

class PostgresIdeaFeedbackRepository:
    """Persiste el feedback like/dislike del usuario por (book_id, idea_index).

    Upsert: la última acción gana (`ON CONFLICT (book_id, idea_index)` actualiza
    el campo `action` y el timestamp). Solo lectura del resto del sistema.
    """

    # ── wrappers sync (worker, si algún día lo necesita) ──────────────────

    def upsert(self, book_id: str, idea_index: int, action: str) -> dict:
        return _run_sync_worker(self.upsert_async(book_id, idea_index, action))

    def counts(self, book_id: str) -> dict:
        return _run_sync_worker(self.counts_async(book_id))

    # ── métodos async (FastAPI) ────────────────────────────────────────────

    async def upsert_async(self, book_id: str, idea_index: int, action: str) -> dict:
        async with get_session() as s:
            stmt = pg_insert(IdeaFeedbackRow).values(
                book_id=book_id, idea_index=idea_index, action=action,
                created_at=time.time(),
            )
            stmt = stmt.on_conflict_do_update(
                index_elements=[IdeaFeedbackRow.book_id, IdeaFeedbackRow.idea_index],
                set_={
                    "action": stmt.excluded.action,
                    "created_at": stmt.excluded.created_at,
                },
            )
            await s.execute(stmt)
            await s.commit()
            return await self._counts_in(s, book_id)

    async def counts_async(self, book_id: str) -> dict:
        async with get_session() as s:
            return await self._counts_in(s, book_id)

    @staticmethod
    async def _counts_in(s: AsyncSession, book_id: str) -> dict:
        rows = (await s.execute(
            select(IdeaFeedbackRow.action, func.count())
            .where(IdeaFeedbackRow.book_id == book_id)
            .group_by(IdeaFeedbackRow.action)
        )).all()
        counts = {"like": 0, "dislike": 0}
        for action, n in rows:
            if action in counts:
                counts[action] = n
        return counts


