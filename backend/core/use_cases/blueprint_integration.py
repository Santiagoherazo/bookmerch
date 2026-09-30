"""
Integración del GenreRouter en el pipeline existente.

Este módulo es el único punto de contacto entre el nuevo sistema de blueprints
y el código v38 existente. No modifica los archivos originales — los extiende.

INSTRUCCIONES DE USO:
  1. En design_use_cases.py → _build_design_and_job(): llamar blueprint_for_job()
  2. En gpu_worker.py → _handle_generate(): llamar enrich_prompt_with_blueprint()
  3. En ollama/__init__.py → refine_prompt(): acepta blueprint_context opcional

Cambios mínimos en archivos existentes:
  - entities.py      → añadir campo `blueprint` a GpuJob (opcional, str JSON)
  - design_use_cases.py → inyectar blueprint en _build_design_and_job()
  - gpu_worker.py    → leer blueprint y pasarlo a refine_prompt()
  - ollama/__init__.py → añadir blueprint_context al prompt de refinamiento
"""

from __future__ import annotations
import json
import re
from typing import Optional

from core.domain.entities import BookAnalysis, GpuJob
from core.domain.design_blueprint import DesignBlueprint
from core.use_cases.genre_router import GenreRouter

_router = GenreRouter()


# ── Saneado de directivas cromáticas heredadas (FIX grayscale) ─────────────
# El blueprint se persiste en el design cuando se crean las ideas, así que los
# designs viejos llevan en su prompt_suffix la paleta que el router imponía por
# entonces ("high contrast black and white", "2-color visual", "muted tones",
# "limited color", ...). Corregir _BLOCK_PROMPT_CONFIG NO alcanza para esos
# blueprints: hay que sanear en runtime, en el momento de componer el prompt.
#
# El sufijo sigue fijando técnica y composición — lo que se elimina son solo las
# frases que IMPOSICIÓNAN un esquema de color. El color lo decide el estilo
# aprendido (color_directive) o, si no hay, la idea.

_MONOCHROME_PATTERNS = (
    r"high contrast black and white",
    r"black and white",
    r"black & white",
    r"grayscale",
    r"greyscale",
    r"monochrome",
    r"monochromatic",
    r"2-?color visual",
    r"limited color",
    r"muted tones",
    r"limited palette",
    r"no gradients",
    r"no fine gradients",
    # El medio monocromo que dicta refine_prompt gana a la directiva de color
    # aunque la directiva vaya al final. Ejemplo real (job 476f6c6f):
    # "ilustración en linocut black ink" + "COLOR OBLIGATORIO ... #FF9900"
    # → salía 0.9% de saturación.
    r"\bblack ink\b",
    r"\bsingle[- ]ink\b",
    r"\bone[- ]?ink\b",
    r"\bone[- ]colou?r\b",
    r"\bin black and white\b",
    r"\bblack[- ]and[- ]white\b",
    # El refine_prompt mezcla español e inglés, así que la imposerción monocroma
    # también llega en Castellano.
    r"un solo color",
    r"un único color",
    r"una sola tinta",
    r"en un solo color",
    r"doble tinta",
    r"tinta única",
    r"en blanco y negro",
    r"solo en negro",
)

# Paletas que el router usaba para apagar el color vía negative prompt.
_MUTED_NEGATIVES = (
    "pastel",
    "desaturated",
    "muted colors",
    "grayscale",
    "monochrome",
)


def strip_color_impositions(text: str) -> str:
    """Quita frases que imponen paleta del sufijo/negative, conservando el resto."""
    if not text:
        return text
    out = text
    for pat in _MONOCHROME_PATTERNS:
        out = re.sub(pat, "", out, flags=re.IGNORECASE)
    # Limpia comas/espacios que quedaron huérfanos al borrar un segmento.
    out = re.sub(r"\s*,\s*,+", ", ", out)
    out = re.sub(r",\s*,", ", ", out)
    out = re.sub(r"\s{2,}", " ", out)
    # Conectivos que quedaron sin sustantivo: "con y textura", "de , el".
    out = re.sub(r"\b(con|de|para|como|and|with|of|or)\s+(?=[,.;]|$)", "", out, flags=re.IGNORECASE)
    # ...o justo antes de otra conjunción: "con y textura" tras borrar "doble tinta".
    out = re.sub(
        r"\b(con|de|para|and|with|of)\s+(?=(?:y|e|and|or)\b)", "", out, flags=re.IGNORECASE,
    )
    out = re.sub(r"\s+([,.;])", r"\1", out)
    out = re.sub(r"\s{2,}", " ", out)
    return out.strip().strip(",").strip()


def _clean_negative_terms(terms) -> list[str]:
    """Filtra del negative los términos que apagaban el color."""
    if not terms:
        return []
    banned = set(_MUTED_NEGATIVES)
    return [t for t in terms if str(t).strip().lower() not in banned]


# ── API pública de integración ────────────────────────────────────────────

def build_blueprint(analysis: BookAnalysis) -> DesignBlueprint:
    """
    Genera el DesignBlueprint para un BookAnalysis dado.
    Llamar desde CreateDesignUseCase._build_design_and_job().
    """
    return _router.route(analysis)


def blueprint_to_job_field(blueprint: DesignBlueprint) -> str:
    """
    Serializa el blueprint como string JSON para almacenar en GpuJob.blueprint.
    """
    return json.dumps(blueprint.to_dict(), ensure_ascii=False)


def blueprint_from_job_field(raw: Optional[str]) -> Optional[DesignBlueprint]:
    """
    Deserializa el blueprint desde el campo GpuJob.blueprint.
    Retorna None si el campo está vacío o es inválido (compatibilidad hacia atrás).
    """
    if not raw:
        return None
    try:
        return DesignBlueprint.from_dict(json.loads(raw))
    except Exception:
        return None


def enrich_prompt_with_blueprint(
    base_prompt: str,
    blueprint: Optional[DesignBlueprint],
    color_directive: str = "",
) -> str:
    """
    Enriquece el prompt final de Flux con el prefijo y sufijo del blueprint.
    Llamar en gpu_worker.py justo antes de pasar el prompt a ComfyUI.

    Si no hay blueprint (libros procesados antes del v39), devuelve el prompt sin cambios.

    color_directive (FIX grayscale): directiva de color derivada del estilo
    aprendido. Se coloca AL FINAL del prompt porque en Flux los tokens finales
    tienen más peso — así la paleta viva del estilo prevalece sobre cualquier
    directiva de color genérica del bloque literario.
    """
    if not blueprint and not color_directive:
        return base_prompt

    parts = []
    if blueprint and blueprint.prompt_prefix:
        parts.append(strip_color_impositions(blueprint.prompt_prefix))
    parts.append(base_prompt)
    if blueprint and blueprint.prompt_suffix:
        parts.append(strip_color_impositions(blueprint.prompt_suffix))
    if color_directive:
        parts.append(color_directive)

    return " ".join(p.strip().rstrip(",") for p in parts if p.strip())


def enrich_negative_with_blueprint(
    base_negative: str,
    blueprint: Optional[DesignBlueprint],
) -> str:
    """
    Añade los términos negativos específicos del bloque al negative prompt.
    """
    if not blueprint or not blueprint.negative_additions:
        return base_negative
    # FIX grayscale: "pastel"/"desaturated"/etc. apagaban el color; se filtran.
    additions = ", ".join(_clean_negative_terms(blueprint.negative_additions))
    if not additions:
        return base_negative
    return f"{base_negative}, {additions}" if base_negative else additions


def get_blueprint_context_for_refine(blueprint: Optional[DesignBlueprint]) -> str:
    """
    Genera el contexto adicional para inyectar en el system prompt de refine_prompt().
    Llamar en ollama/__init__.py → refine_prompt() antes de construir el prompt LLM.
    """
    if not blueprint:
        return ""
    return blueprint.to_prompt_context()


# ── Parches de código mínimos para archivos existentes ───────────────────

PATCH_ENTITIES = '''
# En GpuJob (core/domain/entities.py), añadir este campo:
#
#   blueprint: Optional[str] = None   # JSON serializado del DesignBlueprint
#
# Ejemplo completo del dataclass con el nuevo campo:
#
# @dataclass
# class GpuJob:
#     id:           str
#     type:         JobType
#     status:       str  = "queued"
#     book_id:      Optional[str] = None
#     design_id:    Optional[str] = None
#     prompt:       Optional[str] = None
#     negative:     Optional[str] = None
#     width:        int = 512
#     height:       int = 512
#     client_brief: Optional[str] = None
#     blueprint:    Optional[str] = None   # ← NUEVO
'''

PATCH_DESIGN_USE_CASES = '''
# En design_use_cases.py → _build_design_and_job(), añadir después de
# construir el prompt y antes de crear el GpuJob:
#
#   from core.use_cases.blueprint_integration import build_blueprint, blueprint_to_job_field
#
#   # Generar blueprint si el libro tiene análisis
#   blueprint_json = None
#   if book.analysis:
#       bp = build_blueprint(book.analysis)
#       blueprint_json = blueprint_to_job_field(bp)
#
# Y en la construcción del GpuJob:
#   job = GpuJob(
#       ...campos existentes...,
#       blueprint = blueprint_json,   # ← NUEVO
#   )
'''

PATCH_GPU_WORKER = '''
# En gpu_worker.py → _handle_generate(), añadir después de cargar design:
#
#   from core.use_cases.blueprint_integration import (
#       blueprint_from_job_field, enrich_prompt_with_blueprint, enrich_negative_with_blueprint
#   )
#
#   blueprint = blueprint_from_job_field(getattr(job, "blueprint", None))
#
# Y justo antes de llamar a ComfyUI:
#   final_prompt   = enrich_prompt_with_blueprint(refined["prompt"], blueprint)
#   final_negative = enrich_negative_with_blueprint(refined["negative_prompt"], blueprint)
#
# (reemplaza los actuales `refined["prompt"]` y `refined["negative_prompt"]`)
'''

PATCH_OLLAMA_REFINE = '''
# En ollama/__init__.py → refine_prompt(), añadir parámetro opcional:
#
#   async def refine_prompt(
#       self, idea: "DesignIdea", garment: str, style: str,
#       learned_style: dict | None = None,
#       blueprint_context: str = "",     # ← NUEVO
#   ) -> dict:
#
# Y en la construcción del prompt, añadir la sección del blueprint
# AL INICIO (antes de la descripción de la idea):
#
#   blueprint_section = (
#       f"DIRECTIVA DE ESTILO LITERARIO (bloque de la Matriz de Géneros):\\n"
#       f"{blueprint_context}\\n\\n"
#   ) if blueprint_context else ""
#
#   prompt = (
#       f"{blueprint_section}"
#       f"Eres un especialista en prompts..."   # resto del prompt existente
#   )
#
# En LlmPort (core/ports/__init__.py), actualizar la firma:
#   async def refine_prompt(
#       self, idea: DesignIdea, garment: str, style: str,
#       learned_style: dict | None = None,
#       blueprint_context: str = "",
#   ) -> dict: ...
'''
