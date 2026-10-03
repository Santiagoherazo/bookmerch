"""
Ports — interfaces abstractas del dominio.
El dominio define QUÉ necesita. La infraestructura define CÓMO.
Nadie más que la infraestructura implementa estas interfaces.
"""

from __future__ import annotations
from abc import ABC, abstractmethod
from typing import Optional
from core.domain.entities import (
    Book, Design, GpuJob, GpuState, SetupState,
    BookAnalysis, DesignIdea, OllamaConfig, LlmMode,
)
from core.domain.complements import ComplementPlan


# ── Repositorios (persistencia) ───────────────────────────────────────────

class BookRepository(ABC):
    @abstractmethod
    def save(self, book: Book) -> None: ...

    @abstractmethod
    def find_by_id(self, book_id: str) -> Optional[Book]: ...

    @abstractmethod
    def update_status(self, book_id: str, status, progress: int = None) -> None: ...

    @abstractmethod
    def update_analysis(self, book_id: str, analysis: BookAnalysis, ideas: list[DesignIdea]) -> None: ...

    @abstractmethod
    def update_error(self, book_id: str, error: str) -> None: ...

    # FIX v37: métodos que existían en la implementación pero faltaban en la interfaz
    def append_ideas(self, book_id: str, new_ideas: list) -> None:
        """Añade ideas a las existentes sin pisar el análisis. Default no-op."""
        ...

    # Métodos async — no son abstractos porque Redis no los implementa
    # (solo PostgreSQL los expone). Los routers los llaman directamente
    # sobre la instancia concreta PostgresBookRepository.
    async def save_async(self, book: Book) -> None: ...
    async def find_by_id_async(self, book_id: str) -> Optional[Book]: ...
    async def update_status_async(self, book_id: str, status, progress: int = None) -> None: ...
    async def update_analysis_async(self, book_id: str, analysis: BookAnalysis, ideas: list) -> None: ...
    async def update_error_async(self, book_id: str, error: str) -> None: ...
    async def append_ideas_async(self, book_id: str, new_ideas: list) -> None: ...

    # v72 — dedup por content_hash (solo PostgreSQL). Defaults no-op para
    # los repos que no lo implementan (Redis en modo ensamblaje).
    def find_by_hash(self, content_hash: str) -> Optional[Book]: return None
    async def find_by_hash_async(self, content_hash: str) -> Optional[Book]: return None
    def find_all(self, limit: int = 200) -> list[Book]: return []
    async def find_all_async(self, limit: int = 200) -> list[Book]: return []


class DesignRepository(ABC):
    @abstractmethod
    def save(self, design: Design) -> None: ...

    @abstractmethod
    def find_by_id(self, design_id: str) -> Optional[Design]: ...

    @abstractmethod
    def find_by_book_id(self, book_id: str) -> list[Design]: ...

    @abstractmethod
    def update_status(self, design_id: str, status, progress: int = None) -> None: ...

    @abstractmethod
    def update_result(self, design_id: str, image_url: str, prompt_used: str) -> None: ...

    @abstractmethod
    def update_error(self, design_id: str, error: str) -> None: ...

    # FIX v37: métodos que existían en la implementación pero faltaban en la interfaz
    def update_progress(self, design_id: str, progress: int) -> None: ...
    def update_result_back(self, design_id: str, image_url_back: str) -> None: ...
    def find_all(self, book_id: str | None = None, limit: int = 200) -> list: ...

    # Métodos async para los routers FastAPI
    async def save_async(self, design: Design) -> None: ...
    async def find_by_id_async(self, design_id: str) -> Optional[Design]: ...
    async def find_by_book_id_async(self, book_id: str) -> list[Design]: ...
    async def delete_async(self, design_id: str) -> bool: ...
    async def find_all_async(self, book_id: str | None = None, limit: int = 200) -> list: ...
    async def update_status_async(self, design_id: str, status, progress: int = None) -> None: ...
    async def update_result_async(self, design_id: str, image_url: str, prompt_used: str) -> None: ...
    async def approve_async(self, design_id: str, print_asset_url: str) -> None: ...
    async def update_progress_async(self, design_id: str, progress: int) -> None: ...
    async def update_result_back_async(self, design_id: str, image_url_back: str) -> None: ...
    async def update_error_async(self, design_id: str, error: str) -> None: ...

    # v42: Tech Pack outputs
    def update_result_narrative(self, design_id: str, narrative: dict) -> None: ...
    def update_result_print_svg(
        self,
        design_id:     str,
        print_svg_url: str,
        ink_layers:    list,
        has_outlines:  bool,
        canvas_mm:     tuple,
    ) -> None: ...

    # FIX brecha-1: Color Profile SVG persistence
    def update_result_color_profile(
        self,
        design_id:             str,
        color_profile_svg_url: str,
        color_profile_data:    dict,
    ) -> None: ...

    # vXX con/sin fondo: persistir solo print_asset_url (asset transparente),
    # sin tocar composed_url ni compositor_meta (a diferencia de
    # update_result_composed). Lo usa el worker tras generar el PNG sin fondo.
    def update_result_print_asset(self, design_id: str, print_asset_url: str) -> None: ...
    async def update_result_print_asset_async(self, design_id: str, print_asset_url: str) -> None: ...


class GpuJobRepository(ABC):
    @abstractmethod
    async def enqueue(self, job: GpuJob) -> None: ...

    @abstractmethod
    async def dequeue(self, timeout: int = 30) -> Optional[GpuJob]: ...

    @abstractmethod
    async def update_job_status(self, job_id: str, status: str, ttl_seconds: int | None = None) -> None: ...

    @abstractmethod
    async def update_job_error(self, job_id: str, error: str) -> None: ...

    @abstractmethod
    async def queue_length(self) -> int: ...

    @abstractmethod
    async def list_pending(self) -> list[GpuJob]: ...

    @abstractmethod
    async def find_by_id_async(self, job_id: str) -> Optional[GpuJob]:
        """v62 (auditoría, P1): busca un job por id. None si no existe/expiró."""

    @abstractmethod
    async def clear_queue(self) -> int: ...


# ── Servicios externos (driven ports) ─────────────────────────────────────

class LlmPort(ABC):
    """Puerto hacia cualquier LLM (local u remoto)."""

    @abstractmethod
    async def analyze_book(self, text: str, progress_callback=None) -> BookAnalysis: ...

    @abstractmethod
    async def generate_ideas(self, analysis: BookAnalysis, client_brief: str | None = None, blueprint=None, narrative_seeds_section: str | None = None) -> list[DesignIdea]: ...

    @abstractmethod
    async def generate_variations(self, source_idea: DesignIdea, n: int = 3, genero: str = "", mood: str = "",
                                   tono_dominante: str = "") -> list[DesignIdea]:
        """v58.2: variaciones de ejecución visual de una idea ya elegida."""
        ...

    @abstractmethod
    async def refine_prompt(self, idea: DesignIdea, garment: str, style: str, learned_style: dict | None = None,
                             blueprint_context: str | None = None, tono_dominante: str = "",
                             trend_key: str | None = None,
                             trend_section: str = "") -> dict: ...

    @abstractmethod
    async def ping(self) -> dict: ...

    @abstractmethod
    async def unload(self) -> None: ...

    @abstractmethod
    async def plan_complements(
        self, render_image: bytes, garment: str, style: str,
        analysis: Optional[BookAnalysis] = None,
        idea: Optional[DesignIdea] = None,
        diptych_hint: str = "", typography_hint: str = "",
    ) -> ComplementPlan:
        """
        Paso 2 del pipeline de complementos: analiza el render central ya
        generado (llava) y decide qué complementos van — wordmark, sello,
        copy editorial, y cómo resolver el diseño del frente — junto con
        dónde va cada uno. diptych_hint/typography_hint son las directivas
        de NarrativeDiptych/TypographyDirective del blueprint, si existen,
        usadas como contexto de la decisión (no como reemplazo).
        """
        ...


class ImageGeneratorPort(ABC):
    """Puerto hacia el motor de generación de imágenes (ComfyUI/Flux)."""

    @abstractmethod
    async def generate(self, prompt: str, negative: str, width: int, height: int,
                       design_dir=None, name_hint=None, target_size=None) -> str: ...

    @abstractmethod
    async def unload(self) -> None: ...

    @abstractmethod
    async def ping(self) -> dict: ...


class FileStoragePort(ABC):
    """Puerto hacia el almacenamiento de archivos."""

    @abstractmethod
    def save_upload(self, content: bytes, filename: str, book_id: str) -> str: ...

    @abstractmethod
    def read_file(self, path: str) -> str: ...

    def save_bytes(self, filename: str, data: bytes, content_type: str = "application/octet-stream") -> str:
        """Guarda bytes directamente en outputs_dir. Retorna la ruta relativa."""
        ...

    def save_file(self, src_path: str, dest_filename: str) -> str:
        """Copia un archivo temporal a outputs_dir. Retorna la ruta relativa."""
        ...


# ── Configuración dinámica ────────────────────────────────────────────────

class LlmConfigPort(ABC):
    """Puerto para leer y cambiar la configuración del LLM en caliente."""

    @abstractmethod
    async def get_mode(self) -> LlmMode: ...

    @abstractmethod
    async def set_mode(self, mode: LlmMode) -> None: ...

    @abstractmethod
    async def get_config(self) -> OllamaConfig: ...


class GpuStatePort(ABC):
    """Puerto para leer y escribir el estado de la GPU."""

    @abstractmethod
    async def get_state(self) -> GpuState: ...

    @abstractmethod
    async def set_owner(self, owner) -> None: ...

    @abstractmethod
    async def set_idle(self) -> None: ...


class PipelineLockPort(ABC):
    """v73.3 — Lock global de pipeline.

    Permite un solo análisis/generación en curso a la vez: cualquier nuevo
    job ANALYZE / MORE_IDEAS / VARIATIONS / GENERATE es rechazado (409)
    mientras un pipeline esté activo. El lock se libera SOLO cuando el job
    termina por completo (done/error), nunca antes — evita que procesos en
    background queden activos pisándose entre sí.
    """

    @abstractmethod
    async def acquire(self, owner: str, ttl: int = 5400) -> bool:
        """Intenta tomar el lock (SET NX). owner = job_id. False si ocupado."""

    @abstractmethod
    async def is_busy(self) -> bool:
        """Devuelve True si hay un pipeline en curso."""

    @abstractmethod
    async def owner(self) -> Optional[str]:
        """job_id que posee el lock (para mensajes de error). None si libre."""

    @abstractmethod
    async def release(self, owner: str) -> bool:
        """Libera el lock SOLO si el poseedor actual es owner (compare-and-del)."""

    @abstractmethod
    async def refresh(self, owner: str, ttl: int = 5400) -> bool:
        """Extiende el TTL solo si el poseedor actual es owner (compare-and-expire)."""

    @abstractmethod
    async def force_set(self, owner: str, ttl: int = 5400) -> None:
        """Sobrescribe el lock de forma incondicional (recovery/rebind de jobs
        reencolados cuyo job_id cambió)."""

    @abstractmethod
    async def force_clear(self) -> None:
        """Limpia el lock sin condiciones (arranque con lock huérfano)."""


class SetupStatePort(ABC):
    """Puerto para el estado del setup inicial."""

    @abstractmethod
    async def get_state(self) -> SetupState: ...

    @abstractmethod
    async def set_phase(self, phase: str) -> None: ...

    @abstractmethod
    async def mark_ollama_ready(self) -> None: ...

    @abstractmethod
    async def mark_flux_ready(self) -> None: ...

    @abstractmethod
    async def mark_complete(self) -> None: ...

    @abstractmethod
    async def reset(self) -> None: ...
