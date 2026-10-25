"""
Domain Entities — corazón de la arquitectura hexagonal.
Sin dependencias de frameworks, sin imports de infraestructura.
Estos son los objetos de negocio puros.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


# ── Value Objects ─────────────────────────────────────────────────────────

class BookStatus(str, Enum):
    UPLOADED          = "uploaded"
    QUEUED            = "queued"
    EXTRACTING        = "extracting"
    ANALYZING         = "analyzing"
    GENERATING_IDEAS  = "generating_ideas"
    DONE              = "done"
    ERROR             = "error"


class DesignStatus(str, Enum):
    QUEUED             = "queued"
    REFINING_PROMPT    = "refining_prompt"
    GENERATING         = "generating"
    # F3 Asset Forge: el arte crudo ya está y se está construyendo la prenda
    # (plan de complementos, extras, mockup). Es un estado aparte de GENERATING
    # a propósito: durante el forjado no se está pintando nada con Flux, se está
    # armando la camiseta — y la UI tiene que poder decirlo sin mentirse.
    BUILDING           = "building"
    AWAITING_APPROVAL  = "awaiting_approval"  # render crudo listo, esperando aprobación del usuario
    DONE               = "done"               # aprobado + asset de impresión (fondo transparente) generado
    ERROR              = "error"

    @classmethod
    def coerce(cls, value) -> "DesignStatus":
        """Coacción tolerante al deserializar.

        Un valor histórico o no-enum (p.ej. 'failed', 'failed: timeout') NO debe
        tumbar la lista entera de diseños con un ValueError — pasó: una sola fila
        con status 'failed' hacía 500 en GET /api/designs y dejaba el Estudio y
        el Historial en blanco. Los alias conocidos y cualquier valor
        desconocido se mapean a ERROR, que es la verdad útil: hay algo que
        atender, pero el resto de los diseños se sigue mostrando.
        """
        if isinstance(value, cls):
            return value
        try:
            return cls(str(value))
        except ValueError:
            return cls.ERROR


class GpuOwner(str, Enum):
    # v26: eliminado alias QWEN (causaba ValueError en Python 3.11+ con str Enum)
    OLLAMA = "ollama"
    FLUX   = "flux"
    FREE   = "libre"


class LlmMode(str, Enum):
    LOCAL  = "local"
    REMOTE = "remote"


class JobType(str, Enum):
    ANALYZE    = "analyze"
    GENERATE   = "generate"
    MORE_IDEAS = "more_ideas"
    VARIATIONS = "variations"  # v58.2: variaciones de una idea existente
    # F3 Asset Forge: el forge es una fase SEPARADA de la generación. GENERATE
    # se detiene en la imagen cruda; BUILD es lo que el creador dispara con el
    # botón "Construir camiseta" (plan de complementos, extras, compositor,
    # mockup y artefactos de producción). Separarlos permite ver el arte al
    # instante en vez de esperar los ~10 min del guion completo.
    BUILD      = "build"


class GarmentType(str, Enum):
    TSHIRT     = "tshirt"
    HOODIE     = "hoodie"
    TOTEBAG    = "totebag"
    CAP        = "cap"
    POSTER     = "poster"
    LONGSLEEVE = "longsleeve"


class DesignStyle(str, Enum):
    LINEART     = "lineart"
    VINTAGE     = "vintage"
    MINIMAL     = "minimal"
    GOTHIC      = "gothic"
    PSYCHEDELIC = "psychedelic"
    BOTANICAL   = "botanical"
    BRUTALIST   = "brutalist"


# ── Aggregates ────────────────────────────────────────────────────────────

@dataclass
class BookAnalysis:
    titulo:            str
    autor:             str
    temas:             list[str]
    imagenes_iconicas: list[str]
    citas:             list[str]
    mood:              str
    paleta_sugerida:   list[str]
    # ── Extracción detallada (v2) ─────────────────────────────────────────
    personajes:        list[dict]  = field(default_factory=list)  # {nombre, descripcion, visual}
    escenarios:        list[dict]  = field(default_factory=list)  # {nombre, descripcion, atmosfera}
    situaciones:       list[str]   = field(default_factory=list)  # momentos clave narrativos
    acciones:          list[str]   = field(default_factory=list)  # verbos/acciones icónicas
    frases_iconicas:   list[str]   = field(default_factory=list)  # frases memorables
    simbolos:          list[str]   = field(default_factory=list)  # objetos/símbolos recurrentes
    genero:            str         = ""                            # género literario
    epoca:             str         = ""                            # época/período
    web_research:      Optional[dict] = field(default=None)       # contexto real de internet (BookResearch.to_dict())
    # ── Lectura profunda multi-chunk (v59) ──────────────────────────────────
    # tono_dominante: calculado objetivamente agregando la clasificación de
    # tono de CADA fragmento leído del libro completo (no una sola opinión
    # subjetiva del LLM sobre los primeros párrafos). Determina qué paleta
    # de dirección creativa y qué técnicas visuales se usan más adelante —
    # ya no se fuerza "oscuro y filosófico" en libros luminosos.
    tono_dominante:      str              = ""   # luminoso|oscuro|romantico|humor|filosofico|aventura|neutral
    tono_distribucion:   dict             = field(default_factory=dict)  # {"luminoso": 0.6, "oscuro": 0.1, ...}
    chunks_analizados:   int              = 0    # cuántos fragmentos del libro se leyeron realmente
    cobertura_pct:       float            = 0.0  # % del texto total cubierto por la lectura

    @classmethod
    def empty(cls) -> "BookAnalysis":
        return cls(
            titulo="Desconocido", autor="Desconocido",
            temas=[], imagenes_iconicas=[], citas=[], mood="", paleta_sugerida=[],
        )


@dataclass
class DesignIdea:
    nombre:           str
    tipo:             str
    descripcion:      str
    elemento_central: str
    paleta:           list[str]
    prompt_en:        str
    negative_prompt:  str
    fuente_narrativa: str = ""  # personaje/escenario/frase que originó la idea
    composicion:      str = ""  # distribución espacial del diseño (v48 MADWAYS)
    # FASE 0 brain/diseño: giro creativo explícito de la idea. Opcionales con
    # default vacío → el contrato desplegado no cambia (campos no emitidos hoy
    # por el LLM). La rotación/forzado vive en F2; acá solo viajan y se persisten.
    angulo:           str = ""  # una de las 8 etiquetas de brain-v2 (ver ANGLES en api/routers/books.py)
    tension:          str = ""  # qué resitúa lo representado (disonancia, sin sentido)
    angulo_detail:    str = ""  # F2 proposer v2: 1 línea que argumenta cómo se aplica el ángulo


@dataclass
class Book:
    id:       str
    filename: str
    path:     str
    status:   BookStatus  = BookStatus.UPLOADED
    progress: int          = 0
    analysis: Optional[BookAnalysis] = None
    ideas:    list[DesignIdea]       = field(default_factory=list)
    error:    Optional[str]          = None
    client_brief: Optional[str]      = None   # expectativas del cliente
    # v72: content_hash — SHA-256 del PDF/TXT, para dedup de subidas y caché de análisis.
    content_hash: Optional[str]      = None
    # v72: created_at — epoch float, solo lectura (lo puebla Postgres al mapear filas).
    created_at:   Optional[float]    = None

    def is_ready_for_design(self) -> bool:
        return self.status == BookStatus.DONE and len(self.ideas) > 0

    def get_idea(self, index: int) -> Optional[DesignIdea]:
        if 0 <= index < len(self.ideas):
            return self.ideas[index]
        return None


@dataclass
class Design:
    id:               str
    book_id:          str
    idea_index:       int
    garment:          GarmentType
    style:            DesignStyle
    status:           DesignStatus      = DesignStatus.QUEUED
    prompt_used:      str               = ""
    image_url:        Optional[str]     = None
    idea:             Optional[DesignIdea] = None
    error:            Optional[str]     = None
    learned_style_id: Optional[str]    = None
    # Tendencia de diseño con la que se generó. Antes vivía sólo en el GpuJob:
    # la API devolvía null y no había forma de saber después con qué tendencia
    # se había hecho una camiseta.
    trend_key:        Optional[str]    = None
    progress:         int               = 0
    image_url_back:   Optional[str]    = None   # phantom mannequin reverso
    # v42: Tech Pack outputs
    narrative:             Optional[dict]  = None
    print_svg_url:         Optional[str]   = None
    print_svg_layers:      Optional[dict]  = None
    print_svg_paths:       Optional[int]   = None
    print_svg_mm_w:        Optional[float] = None
    print_svg_mm_h:        Optional[float] = None
    # Color Profile SVG
    color_profile_svg_url: Optional[str]   = None
    color_profile_data:    Optional[dict]  = None
    # v48 MADWAYS compositor
    composed_url:          Optional[str]   = None
    print_asset_url:       Optional[str]   = None
    compositor_meta:       Optional[dict]  = None
    # F3: reverso independiente — arte de frente derivado + plan de complementos
    front_art_url:         Optional[str]   = None
    # F3 herramienta "Quitar fondo": PNG RGBA del arte con el fondo recortado
    # (fondo transparente), generado a demanda desde el Studio.
    cutout_url:            Optional[str]   = None
    complement_plan:       Optional[dict]  = None


@dataclass
class GpuJob:
    id:         str
    type:       JobType
    status:     str  = "queued"
    book_id:    Optional[str] = None
    design_id:  Optional[str] = None
    prompt:     Optional[str] = None
    negative:   Optional[str] = None
    width:      int = 512
    height:     int = 512
    client_brief:  Optional[str] = None   # brief del cliente para personalizar ideas
    blueprint:     Optional[str] = None   # JSON serializado del DesignBlueprint (v42)
    garment_color: Optional[str] = None   # v48 MADWAYS: hex color de prenda (ej: 1A1A1A)
    trend_key:     Optional[str] = None   # FIX: tendencia de diseño seleccionada
    force_regenerate: bool = False        # v58.1: ignora caché y fuerza nuevo análisis/ideas
    source_idea_index: Optional[int] = None  # v58.2: índice de la idea base para variaciones
    n_variations:      int = 3               # v58.2: cuántas variaciones generar
    brief:             Optional[dict] = None  # FASE 0: brief estructurado BriefSpec (si V2_BRIEF=on)
    # F3: regeneración de UN componente. {component_id, role, idx, description}.
    # Viaja como parte del BUILD para que el_worker pueda recolocar sólo ese
    # adorno y recomponer, en vez de rehacer el build entero.
    component_spec:    Optional[dict] = None


@dataclass
class GpuState:
    owner:     GpuOwner = GpuOwner.FREE
    status:    str      = "idle"
    queue_len: int      = 0


@dataclass
class SetupState:
    ready:       bool = False
    phase:       str  = "pending"
    # FIX v38-BAJO: renombrado de qwen_ready → ollama_ready (Qwen eliminado en v26)
    ollama_ready: bool = False
    flux_ready:   bool = False


@dataclass
class OllamaConfig:
    url:   str
    token: str
    model: str
    mode:  LlmMode
    proposer_model: str = ""  # FASE 2: modelo del paso proposer (OLLAMA_PROPOSER_MODEL); vacío = usar model