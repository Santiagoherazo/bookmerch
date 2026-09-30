"""
Container — Composition Root.

WebContainer:    usado por el backend FastAPI (HTTP)
WorkerContainer: usado por el GPU Worker (proceso background)

Ambos comparten Redis para la cola de jobs y estado GPU.
PostgreSQL se usa para Book y Design (persistencia permanente).
Redis se mantiene para GpuJobRepository, GpuStatePort, SetupStatePort, LlmConfigPort.

=== INICIALIZACIÓN DEL ENGINE POSTGRES ===

FastAPI (WebContainer):
  - init_engine() se llama en el @startup event de main.py, DENTRO del loop
    de uvicorn. El engine usa ese loop. Los endpoints llaman *_async() con await.

Worker (WorkerContainer):
  - init_engine_for_worker() se llama en _build() del WorkerContainer.
    Crea un loop dedicado en un hilo background y lo mantiene vivo.
    Los wrappers sync del repo usan run_coroutine_threadsafe() sobre ese loop.
"""

from __future__ import annotations
import time
import logging

from config import settings
from core.domain.entities import LlmMode, OllamaConfig

# ── Infraestructura Redis (cola + estado) ─────────────────────────────────
from infrastructure.redis import (
    RedisGpuJobRepository,
    RedisGpuStatePort,
    RedisSetupStatePort,
    RedisLlmConfigPort,
    RedisPipelineLock,
    RedisLiveScenePort,
)

# ── Infraestructura PostgreSQL (persistencia) ─────────────────────────────
from infrastructure.postgres import (
    PostgresBookRepository,
    PostgresDesignRepository,
    PostgresIdeaFeedbackRepository,
    AnalysisCacheRepository,
    init_engine_for_worker,
)

# ── Adaptadores externos ──────────────────────────────────────────────────
from infrastructure.ollama   import OllamaLlmAdapter
from infrastructure.comfyui  import ComfyUIAdapter
from infrastructure.storage  import LocalFileStorageAdapter
from infrastructure.orchestrator_client import OrchestratorLlmAdapter, OrchestratorImageAdapter

# ── Casos de uso ──────────────────────────────────────────────────────────
from core.use_cases import (
    UploadBookUseCase, GetBookUseCase, TriggerAnalysisUseCase,
    CreateDesignUseCase, GetDesignUseCase,
    MutateSceneUseCase,
    GetGpuStatusUseCase, ClearGpuQueueUseCase,
    GetSetupStatusUseCase, SwitchLlmModeUseCase, GetLlmModeUseCase,
)

from pathlib import Path

logger = logging.getLogger(__name__)


def _make_llm_config(redis_url: str) -> RedisLlmConfigPort:
    default_cfg = OllamaConfig(
        url=settings.ollama_local_url,
        token=settings.ollama_local_token,
        model=settings.ollama_model,
        mode=LlmMode(settings.llm_default_mode),
        proposer_model=settings.ollama_proposer_model,
    )
    return RedisLlmConfigPort(
        redis_url=redis_url,
        default_config=default_cfg,
        remote_url=settings.ollama_remote_url,
        remote_token=settings.ollama_remote_token,
    )


class WebContainer:
    """
    Container para el backend FastAPI.
    El engine Postgres se inicializa en el @startup event de main.py ANTES
    de que se cree este container — por eso _build() solo instancia los repos.
    """

    def __init__(self):
        self._build()

    def _build(self):
        redis_url = settings.redis_url

        # PostgreSQL repos (el engine ya fue inicializado por main.py @startup)
        self.book_repo   = PostgresBookRepository()
        self.design_repo = PostgresDesignRepository()
        self.cache_repo  = AnalysisCacheRepository()
        self.feedback_repo = PostgresIdeaFeedbackRepository()  # FASE 1: like/dislike

        # Redis repos (cola + estado)
        self.job_repo      = RedisGpuJobRepository(redis_url)
        self.gpu_state     = RedisGpuStatePort(redis_url)
        self.setup_state   = RedisSetupStatePort(redis_url)
        self.llm_config    = _make_llm_config(redis_url)
        self.pipeline_lock = RedisPipelineLock(redis_url)  # v73.3
        self.live_scene    = RedisLiveScenePort(redis_url)  # F1: escena en vivo

        # Adaptadores
        self.llm = OllamaLlmAdapter(self.llm_config)
        self.flux = ComfyUIAdapter(
            comfyui_url=settings.comfyui_url,
            flux_model=settings.flux_model,
            output_dir=Path(settings.outputs_dir),
        )
        self.storage = LocalFileStorageAdapter(
            uploads_dir=Path(settings.uploads_dir),
            max_pdf_pages=settings.max_pdf_pages,
            outputs_dir=Path(settings.outputs_dir),  # FIX BUG-NEW-6: pasar outputs_dir explícito
        )

        # Casos de uso
        self.upload_book      = UploadBookUseCase(self.book_repo, self.storage)
        self.get_book         = GetBookUseCase(self.book_repo)
        self.trigger_analysis = TriggerAnalysisUseCase(self.book_repo, self.job_repo, self.cache_repo,
                                                   pipeline_lock=self.pipeline_lock)
        self.create_design    = CreateDesignUseCase(self.design_repo, self.book_repo, self.job_repo,
                                                pipeline_lock=self.pipeline_lock)
        self.get_design       = GetDesignUseCase(self.design_repo)
        self.mutate_scene     = MutateSceneUseCase(self.design_repo, self.live_scene)  # F2
        self.get_gpu_status   = GetGpuStatusUseCase(self.gpu_state, self.job_repo, self.llm, self.flux)
        self.clear_gpu_queue  = ClearGpuQueueUseCase(self.job_repo, self.gpu_state)
        self.get_setup        = GetSetupStatusUseCase(self.setup_state)
        self.switch_llm_mode  = SwitchLlmModeUseCase(self.llm_config, self.llm)
        self.get_llm_mode     = GetLlmModeUseCase(self.llm_config, self.llm)


class WorkerContainer:
    """
    Container para el GPU Worker.
    Llama init_engine_for_worker() que crea un loop dedicado en background
    para todas las operaciones Postgres del worker.
    """

    def __init__(self):
        self._build()

    def _build(self):
        redis_url = settings.redis_url

        # FIX v37: inicializar el engine Postgres con loop dedicado para el worker.
        # Esto crea un hilo background con su propio asyncio loop, instala el
        # engine en ese loop, y crea las tablas si no existen.
        # Los repos sync usan run_coroutine_threadsafe() sobre ese loop.
        logger.info("WorkerContainer: inicializando engine Postgres con loop dedicado...")
        init_engine_for_worker(settings.postgres_url)
        logger.info("WorkerContainer: engine Postgres listo")

        # PostgreSQL repos
        self.book_repo   = PostgresBookRepository()
        self.design_repo = PostgresDesignRepository()
        self.cache_repo  = AnalysisCacheRepository()

        # Redis repos
        self.job_repo    = RedisGpuJobRepository(redis_url)
        self.gpu_state   = RedisGpuStatePort(redis_url)
        self.setup_state = RedisSetupStatePort(redis_url)
        self.llm_config  = _make_llm_config(redis_url)
        self.pipeline_lock = RedisPipelineLock(redis_url)  # v73.3
        self.live_scene  = RedisLiveScenePort(redis_url)   # F1: escena en vivo
        # F2: el agente afina el grafo con el MISMO caso de uso que el arrastre
        # manual. Un solo camino de mutación, o aparecen dos verdades.
        self.mutate_scene = MutateSceneUseCase(self.design_repo, self.live_scene)

        # Adaptadores con GPU — hablan con el orquestador, no con Ollama/
        # ComfyUI directo. El orquestador es el único proceso que gestiona
        # la VRAM (ver orchestrator/). self.llm_config queda instanciado
        # arriba solo porque algunos casos de uso lo siguen necesitando
        # (switch_llm_mode/get_llm_mode leen/escriben el modo en Redis),
        # pero OllamaLlmAdapter/ComfyUIAdapter ya no se instancian acá.
        self.llm  = OrchestratorLlmAdapter(settings.orchestrator_url, redis_url)
        self.flux = OrchestratorImageAdapter(settings.orchestrator_url)
        self.storage = LocalFileStorageAdapter(
            uploads_dir=Path(settings.uploads_dir),
            max_pdf_pages=settings.max_pdf_pages,
            outputs_dir=Path(settings.outputs_dir),  # FIX BUG-NEW-6: pasar outputs_dir explícito
        )


# ── Singletons lazy ───────────────────────────────────────────────────────

_web_container:    WebContainer    | None = None
_worker_container: WorkerContainer | None = None


def get_container() -> WebContainer:
    """Retorna el WebContainer singleton. Usado por FastAPI via Depends.
    
    BAJO-5 FIX: el startup event pre-inicializa el container para que esta
    función nunca entre en el bloque de reintentos durante requests normales.
    Si de todas formas llega aquí (startup falló), usa time.sleep() —
    es una función sync y no puede usar asyncio.sleep(). El impacto es mínimo
    porque: (a) ocurre una sola vez hasta que el container queda vivo, y
    (b) la alternativa (convertir get_container a async) rompería Depends().
    """
    global _web_container
    if _web_container is not None:
        return _web_container

    last_err = None
    for attempt in range(5):
        try:
            _web_container = WebContainer()
            logger.info(f"WebContainer inicializado (intento {attempt + 1})")
            return _web_container
        except Exception as e:
            last_err = e
            wait = min(2 ** attempt, 10)   # cap en 10s máximo por intento
            logger.warning(
                f"WebContainer init fallido (intento {attempt + 1}/5): {e} — reintentando en {wait}s"
            )
            if attempt < 4:
                time.sleep(wait)

    raise RuntimeError(f"Servicio no disponible: {last_err}")


def get_worker_container() -> WorkerContainer:
    """Retorna el WorkerContainer singleton. Usado por gpu_worker.py."""
    global _worker_container
    if _worker_container is not None:
        return _worker_container

    last_err = None
    for attempt in range(5):
        try:
            _worker_container = WorkerContainer()
            logger.info(f"WorkerContainer inicializado (intento {attempt + 1})")
            return _worker_container
        except Exception as e:
            last_err = e
            wait = min(2 ** attempt, 10)   # cap en 10s máximo por intento
            logger.warning(
                f"WorkerContainer init fallido (intento {attempt + 1}/5): {e} — reintentando en {wait}s"
            )
            if attempt < 4:
                time.sleep(wait)

    raise RuntimeError(f"Worker no disponible: {last_err}")
