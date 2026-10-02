"""Design use cases.

v37: Se agregan versiones async (execute_async) para uso desde FastAPI.
     Los métodos sync originales se mantienen para el worker.
"""
from __future__ import annotations
import os as _os
import uuid
from core.domain.entities import Design, DesignStatus, GpuJob, JobType, GarmentType, DesignStyle
from core.ports import DesignRepository, BookRepository, GpuJobRepository, PipelineLockPort
from core.use_cases.book_use_cases import PipelineBusyError

_PRINT_SIZE = int(_os.getenv("PRINT_SIZE", "1024"))


class CreateDesignUseCase:
    def __init__(
        self,
        design_repo:  DesignRepository,
        book_repo:    BookRepository,
        job_repo:     GpuJobRepository,
        pipeline_lock: PipelineLockPort | None = None,  # v73.3: lock global de pipeline
    ):
        self._designs  = design_repo
        self._books    = book_repo
        self._jobs     = job_repo
        self._pipeline = pipeline_lock

    def _build_design_and_job(self, book, book_id, idea_index, garment, style,
                               custom_prompt, learned_style_id, garment_color=None,
                               trend_key="", design_id=None):
        # v62 (auditoría, P0): aceptar design_id pre-generado por el router para
        # poder adquirir el lock de generación de forma ATÓMICA (SET NX) ANTES
        # de crear el diseño — así dos pushes simultáneos no crean diseños duplicados.
        if design_id is None:
            design_id = str(uuid.uuid4())
        if not book.ideas or idea_index >= len(book.ideas):
            raise ValueError(
                f"Idea index {idea_index} out of range (book has {len(book.ideas or [])} ideas)"
            )
        idea = book.ideas[idea_index]
        try:
            garment_type = GarmentType(garment)
        except ValueError:
            garment_type = GarmentType.TSHIRT
        try:
            design_style = DesignStyle(style)
        except ValueError:
            design_style = DesignStyle.LINEART

        prompt   = custom_prompt.strip() if custom_prompt else idea.prompt_en
        negative = idea.negative_prompt

        # La tendencia elegida tiene que entrar en el prompt, no sólo en el
        # job: `build_trend_prompt` vivía únicamente en el router de skills, así
        # que seleccionar "y2k_revival" no cambiaba nada del resultado. Import
        # local porque infrastructure.skills arrastra más dependencias que este
        # módulo de dominio.
        if trend_key:
            try:
                from infrastructure.skills import CURRENT_TRENDS, build_trend_prompt
            except Exception:
                CURRENT_TRENDS, build_trend_prompt = {}, None
            if trend_key in CURRENT_TRENDS:
                prompt, _trend_negative = build_trend_prompt(
                    prompt, trend_key, style, garment,
                )

        design = Design(
            id               = design_id,
            book_id          = book_id,
            idea_index       = idea_index,
            garment          = garment_type,
            style            = design_style,
            prompt_used      = prompt,
            idea             = idea,
            learned_style_id = learned_style_id or None,
            # Se guarda para que la API pueda decir con qué tendencia se generó
            # esta camiseta: hasta ahora la columna no existía y el valor se
            # perdía al salir del job.
            trend_key        = trend_key or None,
        )
        # v42: Generar DesignBlueprint si el libro tiene analisis
        blueprint_json = None
        if book.analysis:
            try:
                from core.use_cases.blueprint_integration import (
                    build_blueprint, blueprint_to_job_field,
                )
                bp = build_blueprint(book.analysis)
                blueprint_json = blueprint_to_job_field(bp)
            except Exception:
                pass  # no critico — el pipeline funciona sin blueprint

        job = GpuJob(
            id            = str(uuid.uuid4()),
            type          = JobType.GENERATE,
            design_id     = design.id,
            book_id       = book_id,
            prompt        = prompt,
            negative      = negative,
            width         = _PRINT_SIZE,
            height        = _PRINT_SIZE,
            blueprint     = blueprint_json,
            garment_color = garment_color or "1A1A1A",  # v48 MADWAYS
            trend_key     = trend_key or "",              # FIX: tendencia seleccionada
        )
        return design, job

    def execute(
        self,
        book_id:          str,
        idea_index:       int,
        garment:          str  = "tshirt",
        style:            str  = "lineart",
        custom_prompt:    str  = "",
        learned_style_id: str  = "",
        garment_color:    str  = "1A1A1A",
        trend_key:        str  = "",
        design_id:        str  = "",
    ) -> Design:
        """Sync — DEPRECADO. job_repo es async-only desde v59.4 (ver
        infrastructure/redis) — este método no se usa en ningún lugar del
        código actual (confirmado); si se llega a necesitar de nuevo, debe
        convertirse a async como execute_async."""
        book = self._books.find_by_id(book_id)
        if not book:
            raise ValueError(f"Libro no encontrado ({book_id})")
        design, job = self._build_design_and_job(
            book, book_id, idea_index, garment, style, custom_prompt, learned_style_id,
            garment_color, trend_key, design_id or None,
        )
        self._designs.save(design)
        self._jobs.enqueue(job)  # FIXME: ya no funciona — enqueue() es async, ver docstring
        return design

    async def execute_async(
        self,
        book_id:          str,
        idea_index:       int,
        garment:          str  = "tshirt",
        style:            str  = "lineart",
        custom_prompt:    str  = "",
        learned_style_id: str  = "",
        garment_color:    str  = "1A1A1A",
        trend_key:        str  = "",
        design_id:        str  = "",
    ) -> Design:
        """Async — usado por los endpoints FastAPI."""
        book = await self._books.find_by_id_async(book_id)
        if not book:
            raise ValueError(f"Libro no encontrado ({book_id})")
        design, job = self._build_design_and_job(
            book, book_id, idea_index, garment, style, custom_prompt, learned_style_id,
            garment_color, trend_key, design_id or None,
        )
        # v73.3: lock global de pipeline — tomar ANTES de crear el diseño.
        # Si hay otro pipeline en curso se rechaza con PipelineBusyError y el
        # router libera el lock de sesión de generación recién adquirido (no
        # dejamos un diseño huérfano en "queued" sin job que lo procese).
        if self._pipeline is not None and not await self._pipeline.acquire(job.id):
            raise PipelineBusyError()
        try:
            await self._designs.save_async(design)
            await self._jobs.enqueue(job)
        except Exception:
            if self._pipeline is not None:
                await self._pipeline.release(job.id)
            raise
        return design


class GetDesignUseCase:
    def __init__(self, design_repo: DesignRepository):
        self._designs = design_repo

    def execute(self, design_id: str) -> Design:
        """Sync — usado por el worker."""
        design = self._designs.find_by_id(design_id)
        if not design:
            raise ValueError(f"Diseño no encontrado ({design_id})")
        return design

    async def execute_async(self, design_id: str) -> Design:
        """Async — usado por los endpoints FastAPI."""
        design = await self._designs.find_by_id_async(design_id)
        if not design:
            raise ValueError(f"Diseño no encontrado ({design_id})")
        return design
