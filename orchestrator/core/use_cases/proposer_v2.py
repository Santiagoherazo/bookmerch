"""proposer_v2.py — FASE 2 brain/diseño: proposer v2 (brain-v2 §3.2 + §3.1c).

Motor puro (sin I/O, sin LLM) del "golpe creativo": el ángulo pasa de ser
una salida opcional del LLM a una exigencia validada y re-muestreada.

Todo lo que decide el proposer v2 vive acá para poder testearse en frío y
para mantener espejados backend ↔ orchestrator (mismo archivo en ambas
raíces; la única fuente de verdad de etiquetas se importa de `idea_score`,
que cada árbol resuelve contra SU propio ANGULOS_BRAIN_V2).

Algoritmo (por slot del lote):
  1. parse_candidate(raw)        → DesignIdea con angulo/tension/angulo_detail.
  2. canonical_angulo(raw)       → etiqueta canónica o "" (invalido).
  3. es_parrot(idea, corpus)     → parroting >= UMBRAL_PARROTING (idea_score.py).
  4. refine_slot(candidates...)  → best-of-K con diversidad ×0.85; si ningún
     candidato pasa, FALLBACK: el mejor candidato débil con angulo="SIN_ANGULO"
     (NUNCA falla el job — el puntaje F1 ya castiga la ausencia de giro).

Constantes de negocio:
  - SIN_ANGULO            : etiqueta especial de fallback (no canónica).
  - PENALIZACION_DIVERSIDAD: ángulo ya usado en el lote → factor ×0.85 (brain-v2 E4).
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Optional, Sequence

from core.domain.entities import DesignIdea
from core.use_cases.idea_score import (
    ANGULOS_BRAIN_V2,
    UMBRAL_PARROTING,
    idea_score,
    parroting_score,
)

# ── Constantes de negocio ─────────────────────────────────────────────────────

SIN_ANGULO = "SIN_ANGULO"                 # fallback explícito, no es etiqueta canónica
PENALIZACION_DIVERSIDAD = 0.85            # brain-v2 E4: ángulos repetidos en el lote

# Normalización: espacios/puntos → guión bajo, tolera minúsculas y acentos perdidos.
_NORM_SPACE_RE = re.compile(r"[\s\-—.:]+")
_ARROW_RE      = re.compile(r"\s*→\s*")

# F2.1: normalización DIFUSA de etiquetas (qwen expresa el giro en lenguaje
# natural). (clave-única-palabra, etiqueta canónica) — matcheo por token con
# pliegue de acentos y plurales; evalúa en orden (las específicas primero).
_ACC     = str.maketrans("ÁÉÍÓÚÑÜ", "AEIOUNU")
_fold_angulo = lambda s: " ".join(s.upper().replace("_", " ").replace("→", " ").translate(_ACC).split())
_ANGULO_PALABRAS = [
    ("RETARDO",               "BIFURCACION_TEMPORAL"),
    ("ANACRONIS",             "ANACRONISMO"),
    ("VICTORIAN",             "ANACRONISMO"),
    ("SIGLO",                 "ANACRONISMO"),
    ("ANTIGUO",               "ANACRONISMO"),
    ("COTIDIAN",              "OBJETO_COTIDIANO→EMBLEMA"),
    ("EMBLEMA",               "OBJETO_COTIDIANO→EMBLEMA"),
    ("OBJET",                 "OBJETO_COTIDIANO→EMBLEMA"),
    ("HERRAMIENTA",          "OBJETO_COTIDIANO→EMBLEMA"),
    ("METAFOR",               "METAFORA_MATERIAL"),
    ("MATERIALIZ",            "METAFORA_MATERIAL"),
    ("SIMBOL",                "METAFORA_MATERIAL"),
    ("ESCALA",                "CONTRASTE_ESCALA"),
    ("GIGANT",                "CONTRASTE_ESCALA"),
    ("DIMENSION",             "CONTRASTE_ESCALA"),
    ("SUBVERS",               "SUBVERSION_CLICHE"),
    ("CLICHE",                "SUBVERSION_CLICHE"),
    ("CONTRADICE",           "SUBVERSION_CLICHE"),
    ("DESACUERDO",            "SUBVERSION_CLICHE"),
    ("TRANSGRES",             "SUBVERSION_CLICHE"),
    ("DISIDENT",              "SUBVERSION_CLICHE"),
    ("OCULT",                 "FIGURA_OCULTA"),
    ("SILUETA",               "FIGURA_OCULTA"),
    ("ESCONDID",              "FIGURA_OCULTA"),
    ("BIFURCA",               "BIFURCACION_TEMPORAL"),
    ("TEMPORAL",              "BIFURCACION_TEMPORAL"),
    ("RECUERDO",              "BIFURCACION_TEMPORAL"),
    ("PASADO",                "BIFURCACION_TEMPORAL"),
    ("DOBLE",                 "BIFURCACION_TEMPORAL"),
    ("INSIGNIFICANT",         "MICRO_EXTRAÑO"),
    ("MICRO",                 "MICRO_EXTRAÑO"),
    ("DETALLE",               "MICRO_EXTRAÑO"),
    ("PEQUENO",               "MICRO_EXTRAÑO"),
    ("TENSION",               "MICRO_EXTRAÑO"),
    ("PERSPECTIV",            "MICRO_EXTRAÑO"),
    ("ALIEN",                 "MICRO_EXTRAÑO"),
]

# Máximo de intentos por slot antes del fallback (límite dureza, no objetivo).
MAX_SLOT_RETRIES = 8
BEST_OF_K_ATTEMPTS = 3  # cuántos candidatos válidos se evalúan antes de elegir


# ── Parseo de la respuesta del LLM ────────────────────────────────────────────

def parse_candidate(raw: dict) -> DesignIdea:
    """Convierte un objeto JSON de idea en DesignIdea (espejo del parse del adaptador).

    Los 3 campos de giro creativo son opcionales al parsear: angulo_detail
    queda en "" cuando el modelo no lo emitió (el re-muestreo lo exige después).
    """
    return DesignIdea(
        nombre           = str(raw.get("nombre", "") or ""),
        tipo             = str(raw.get("tipo", "") or ""),
        descripcion      = str(raw.get("descripcion", "") or ""),
        elemento_central = str(raw.get("elemento_central", "") or ""),
        paleta           = [str(c) for c in (raw.get("paleta") or [])],
        prompt_en        = _a_str(raw.get("prompt_en")),
        negative_prompt  = _a_str(raw.get("negative_prompt")),
        fuente_narrativa = str(raw.get("fuente_narrativa", "") or ""),
        composicion      = str(raw.get("composicion", "") or ""),
        angulo           = str(raw.get("angulo", "") or ""),
        tension          = str(raw.get("tension", "") or ""),
        angulo_detail    = str(raw.get("angulo_detail", "") or ""),
    )


def _a_str(v) -> str:
    """El LLM a veces emite prompt_en/negative_prompt como lista → aplanar a str."""
    if isinstance(v, list):
        return " ".join(str(x) for x in v)
    return str(v or "")


# ── Normalización de etiquetas de ángulo ──────────────────────────────────────

def canonical_angulo(raw: str) -> str:
    """Devuelve la etiqueta canónica de la lista cerrada o "" si no es válida.

    Tolerante: minúsculas, espacios/guiones en vez de guiones bajos, espacios
    alrededor de la flecha "→". "OBJETO COTIDIANO → EMBLEMA" == "OBJETO_COTIDIANO→EMBLEMA".
    """
    texto = (raw or "").strip()
    if not texto:
        return ""
    plano = _ARROW_RE.sub("→", texto).upper().replace(" ", "_")
    plano = _NORM_SPACE_RE.sub("_", plano).strip("_")
    if plano in ANGULOS_BRAIN_V2:
        return plano
    # Acepta también la etiqueta SIN la flecha (ej. "OBJETO_COTIDIANO") y el sufijo
    # con/sin flecha separada por guión — siempre que sea única.
    prefijos = [a.split("→")[0] for a in ANGULOS_BRAIN_V2]
    if plano in prefijos:
        return ANGULOS_BRAIN_V2[prefijos.index(plano)]

    # F2.1 — normalización DIFUSA: qwen expresa el ángulo en lenguaje natural
    # ("objetos cargados de significado narrativo", "TENSIÓN", "perspectiva
    # alterada"...). Matcheo por token con pliegue de acentos y plurales.
    texto_f = _fold_angulo(texto)
    tokens = {t.rstrip("S") for t in texto_f.split()}
    for clave, etiqueta in _ANGULO_PALABRAS:
        if any(_fold_angulo(clave) in t for t in tokens):
            return etiqueta
    return ""


def rotacion_angulos(n: int, allowed: Optional[Sequence[str]] = None) -> list[str]:
    """Asigna una etiqueta canónica distinta a cada slot del lote (rotación.

    Sin `allowed` (None o lista vacía → sin restricción) usa las 8 de brain-v2
    en orden; con `allowed` (subset del brief) cicla entre las permitidas —
    cf. `consigna_angulo` de brain-v2 §3.1c. Etiquetas fuera de la lista se ignoran.
    """
    if allowed:
        pool = [a for a in ANGULOS_BRAIN_V2 if a in set(allowed)]
    else:
        pool = list(ANGULOS_BRAIN_V2)
    if not pool:
        return []
    return [pool[i % len(pool)] for i in range(n)]


# ── Validación de candidatos ──────────────────────────────────────────────────

def es_parrot(idea, corpus) -> bool:
    """True si la idea es copia de un few-shot curado (parroting >= 0.55)."""
    return parroting_score(idea, corpus) >= UMBRAL_PARROTING


def diversidad(angulo: str, batch_angulos: Sequence[str], penalizacion: float = PENALIZACION_DIVERSIDAD) -> float:
    """Factor de diversidad: 0.85 si el ángulo ya aparece en el lote, 1.0 si no."""
    if not angulo or not batch_angulos:
        return 1.0
    return penalizacion if angulo in batch_angulos else 1.0


def best_of_k_score(idea, corpus, batch_angulos: Sequence[str], penalizacion: float = PENALIZACION_DIVERSIDAD) -> float:
    """idea_score × factor de diversidad — lo que el proposer v2 maximiza."""
    return idea_score(idea) * diversidad(idea.angulo, batch_angulos, penalizacion)


# ── Selección por slot (best-of-K con fallback) ───────────────────────────────

def refine_slot(
    candidates: Sequence[DesignIdea],
    corpus: Sequence[dict],
    batch_angulos: Sequence[str],
    allowed_angulos: Optional[Sequence[str]] = None,
    penalizacion: float = PENALIZACION_DIVERSIDAD,
) -> Optional[DesignIdea]:
    """Elige el mejor candidato de un slot o devuelve el fallback SIN_ANGULO.

    - Solo cuentan candidatos VÁLIDOS: ángulo canónico (+ dentro de `allowed`
      si el brief restringe) y que no sea parrot del corpus.
    - Entre los válidos gana el que maximiza idea_score × diversidad.
    - Si NINGUNO valida: FALLBACK → el candidato con mejor idea_score crudo,
      forzado a angulo="SIN_ANGULO". Nunca lanza, nunca devuelve None si hay
      al menos un candidato (el job nunca muere por agotar reintentos).
    """
    validos: list[tuple[float, DesignIdea]] = []
    permitidos = set(allowed_angulos) if allowed_angulos else None

    for cand in candidates:
        canon = canonical_angulo(cand.angulo)
        if not canon or (permitidos is not None and canon not in permitidos):
            continue
        if es_parrot(cand, corpus):
            continue
        s = best_of_k_score(cand, corpus, batch_angulos, penalizacion)
        validos.append((s, cand))

    if validos:
        validos.sort(key=lambda x: x[0], reverse=True)
        return validos[0][1]

    # FALLBACK: mejor candidato débil, marcado SIN_ANGULO (el score F1 lo castiga).
    if candidates:
        mejor = max(candidates, key=lambda c: idea_score(c))
        return replace(mejor, angulo=SIN_ANGULO)
    return None


# ── Métrica expuesta (F2) ─────────────────────────────────────────────────────

def estadisticas_angulos(ideas: Sequence[DesignIdea]) -> dict:
    """Bloque `estadisticas` para GET /api/v2/ideas/criterio (%SIN_ANGULO).

    Idea sin ángulo = angulo vacío o literal "SIN_ANGULO" (el marcador del
    FALLBACK del proposer v2): ninguna de las dos logró un giro canónico.
    """
    total = len(ideas)

    def _sin(a: str) -> bool:
        return not a.strip() or a.strip().upper() == SIN_ANGULO

    sin = sum(1 for i in ideas if _sin(i.angulo))
    return {
        "total": total,
        "sin_angulo": sin,
        "pct_sin_angulo": round(100.0 * sin / total, 2) if total else 0.0,
        "angulos_por_idea": {
            str(idx): (canonical_angulo(i.angulo) or "SIN_ANGULO")
            for idx, i in enumerate(ideas)
        },
    }