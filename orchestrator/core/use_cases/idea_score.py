"""idea_score.py — motor de CRITERIO OFFLINE (brain-v2 §2 / §3.1 Capa A).

Puro, sin I/O: recibe objetos `DesignIdea` (y opcionalmente un corpus de
referencias) y devuelve puntajes deterministas sin llamar a ningún LLM.

ESPEJO de backend/core/use_cases/idea_score.py (regla de mirrors FASE 2).
Única divergencia permitida: ANGULOS_BRAIN_V2 se define local (el orquestador
no tiene `api.schemas.brief`); la lista es idéntica a la canónica del backend.

- cumplimiento/reglas  : 8 reglas del detector EJ-7 (calidad-ej7.md R1..R8,
                         re-ordenadas y ajustadas al contrato de la fase).
- creatividad           : componente de ÁNGULO (brain-v2 §2.1).
- idea_score            : creatividad × cumplimiento (0–1).
- parroting_score/_sim  : similitud contra el corpus de few-shots curados
                         (§3.1a) — n-gramas 3 + jaccard, UMBRAL 0.55.
- _LOCALES_DEBILES      : única fuente de los nombres de categoría débil
                         (el prune EJ-7 del worker importa de acá).

La fuente del corpus la provee el llamador (router → GeminiExamplesDB),
respetando la única fuente del runtime (gemini_examples.json).
"""

from __future__ import annotations

import re
from typing import Optional

# Las 8 etiquetas cerradas de ángulo creativo (brain-v2 §2.1).
# begin-constlist
ANGULOS_BRAIN_V2 = [
    "OBJETO_COTIDIANO→EMBLEMA",
    "ANACRONISMO",
    "METAFORA_MATERIAL",
    "CONTRASTE_ESCALA",
    "SUBVERSION_CLICHE",
    "FIGURA_OCULTA",
    "BIFURCACION_TEMPORAL",
    "MICRO_EXTRAÑO",
]
# end-constlist

# ── Constantes ─────────────────────────────────────────────────────────────

# Nombres de categoría débil = ideas nombradas como su propio género/categoría.
# Única fuente: el prune EJ-7 (gpu_worker) la importa de acá para no divergir.
_LOCALES_DEBILES = frozenset({
    "botánica narrativa", "gráfico de tensión", "retrato entrañable",
    "estampa editorial", "minimalismo geométrico", "botánica secreta",
})

# Técnicas de ilustración aceptadas (R6) — match por substring (case-insensitive).
_TECNICAS_WHITELIST = (
    "linocut", "crosshatch", "risograph", "woodcut", "stippling",
    "medical ink", "ink wash", "screen-print halftone", "lineart", "engraving",
)

# Umbral de parroting (brain-v2 §3.1a, calibrado en el prototipo).
UMBRAL_PARROTING = 0.55

_STOP_PALABRAS = {
    "una", "un", "unos", "unas", "el", "la", "los", "las", "de", "del", "con",
    "y", "e", "o", "u", "a", "al", "por", "para", "en", "que", "como", "sobre",
    "su", "sus", "es", "muy", "mas", "the", "an", "of", "and", "in", "on",
    "with", "to", "from", "this", "that", "una", "un", "un", "sobre",
}

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?$")

# Negaciones explícitas que NO cuentan como texto dentro del arte (R8): el
# prompt dice "no text" / "sin texto" como restricción de impresión, no como
# elemento del diseño.
_NEGACION_TEXT_RE = re.compile(
    r"\b(?:sin|no|without|devoid\s+of|exento\s+de)\b\s+"
    r"(?:texto|text|letters|lettering|typography)\b",
    re.IGNORECASE,
)
_TEXT_FREE_RE = re.compile(
    r"\b(?:text|lettering|typography|texto|letras)\s*-?\s*free\b",
    re.IGNORECASE,
)
_TEXTO_RESIDUAL_RE = re.compile(
    r"\b(?:text|texto|letters|letras|lettering|typography)\b",
    re.IGNORECASE,
)


# ── Helpers léxicos (brazo de la Capa A, sin LLM) ───────────────────────────

def _palabras(s: str) -> list[str]:
    return re.findall(r"[a-z0-9áéíóúñü]+", (s or "").lower())


def _jaccard(a: str, b: str) -> float:
    ta, tb = set(_palabras(a)), set(_palabras(b))
    if not ta or not tb:
        return 0.0
    inter = len(ta & tb)
    union = len(ta | tb)
    return inter / union if union else 0.0


def _ngramas(s: str, n: int = 3) -> set:
    toks = _palabras(s)
    if len(toks) < n:
        return {tuple(toks)} if toks else set()
    return {tuple(toks[i:i + n]) for i in range(len(toks) - n + 1)}


def _overlap(a: set, b: set) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


# ── Nombres genéricos (R1/creatividad) ─────────────────────────────────────

def nombre_generico(idea) -> bool:
    """nombre == su propia categoría/tipo o una categoría débil conocida."""
    nombre = " ".join(_palabras(getattr(idea, "nombre", "")))
    if not nombre:
        return True
    for debil in _LOCALES_DEBILES:
        if nombre.startswith(debil) or debil in nombre:
            return True
    tipo = (getattr(idea, "tipo", "") or "").strip().lower()
    if tipo and nombre.startswith(" ".join(tipo.split())):
        return True
    return False


def _word_count(s: str) -> int:
    return len((s or "").split())


def _contiene_hex(lista) -> bool:
    return all(isinstance(c, str) and _HEX_RE.match(c) for c in (lista or []))


def _elemento_concreto(elem: str) -> bool:
    """R7: ≥3 palabras y el sujeto no es un 'figura/símbolo' vago suelto."""
    words = _palabras(elem)
    if len(words) < 3:
        return False
    base = set(words) - _STOP_PALABRAS
    if {"figura", "símbolo", "simbolo"} & base and len(base) <= 2:
        return False
    return True


def _prompt_sin_texto(idea) -> bool:
    """R8: el arte no incluye texto/letras como elemento (sin negaciones)."""
    p = idea.prompt_en or ""
    p = _NEGACION_TEXT_RE.sub(" ", p)
    p = _TEXT_FREE_RE.sub(" ", p)
    return not _TEXTO_RESIDUAL_RE.search(p)


# ── Reglas 1..8 (detector EJ-7) ────────────────────────────────────────────

def reglas(idea) -> dict[int, int]:
    """{1..8: 0/1} — cada regla es binaria y determinista (0 si no aplica)."""
    nombre = (getattr(idea, "nombre", "") or "").split()
    tipo = (getattr(idea, "tipo", "") or "").strip().lower()
    prompt = (idea.prompt_en or "").lower()
    composicion = (getattr(idea, "composicion", "") or "").lower()
    elem = (getattr(idea, "elemento_central", "") or "").strip()

    def _r1():
        # 1..4 palabras y no == su propio tipo (anti-genérico).
        if not (1 <= len(nombre) <= 4):
            return 0
        if tipo and nombre and " ".join(nombre) == tipo:
            return 0
        return 1

    def _r2():
        return 1 if _word_count(idea.prompt_en) >= 60 else 0

    def _r3():
        # Fondo blanco (o "fondo blanco" en español) + DTG.
        if not ("white background" in prompt or "fondo blanco" in prompt):
            return 0
        return 1 if "dtg" in prompt else 0

    def _r4():
        # Composición espacial con porcentaje explícito.
        return 1 if "%" in composicion and any(c.isdigit() for c in composicion) else 0

    def _r5():
        # Paleta controlada: 2..4 colores hex.
        return 1 if (2 <= len(idea.paleta or []) <= 4 and _contiene_hex(idea.paleta)) else 0

    def _r6():
        # Técnica en whitelist.
        return 1 if any(t in prompt for t in _TECNICAS_WHITELIST) else 0

    def _r7():
        # elemento_central específico (≥3 palabras, sin figura/símbolo sueltos).
        return 1 if _elemento_concreto(elem) else 0

    def _r8():
        # Sin texto/letras como elemento del arte.
        return 1 if _prompt_sin_texto(idea) else 0

    return {1: _r1(), 2: _r2(), 3: _r3(), 4: _r4(), 5: _r5(), 6: _r6(), 7: _r7(), 8: _r8()}


# ── Puntajes ───────────────────────────────────────────────────────────────

def cumplimiento(idea) -> float:
    """Fracción de reglas 1..8 cumplidas (0–1)."""
    r = reglas(idea)
    return sum(r.values()) / len(r)


def creatividad(idea) -> float:
    """Componente de ÁNGULO/PERSPECTIVA (brain-v2 §2.1).

    - ángulo en las 8 etiquetas   → 1.0 (giro explícito canónico)
    - tensión explícita sin ángulo → 0.35
    - sin giro                     → 0.2 (línea base honesta)
    - nombre genérico              → penaliza -0.3 (piso 0).
    """
    s = 0.2
    angulo = (getattr(idea, "angulo", "") or "").strip()
    tension = (getattr(idea, "tension", "") or "").strip()
    if angulo in ANGULOS_BRAIN_V2:
        s = 1.0
    elif tension:
        s = 0.35
    if nombre_generico(idea):
        s -= 0.3
    return max(0.0, min(1.0, s))


def idea_score(idea) -> float:
    """Score único 0–1 = creatividad × cumplimiento (redondeado a 3 decimales)."""
    return round(creatividad(idea) * cumplimiento(idea), 3)


# ── Parroting contra el corpus (brain-v2 §3.1a) ────────────────────────────

def _sim(idea, ref: dict) -> float:
    """0.45*jaccard(nombre) + 0.35*jaccard(elemento) + 0.20*overlap(ng3 prompt)."""
    n = _jaccard(idea.nombre, ref.get("nombre", ""))
    e = _jaccard(idea.elemento_central, ref.get("elemento", ""))
    p = _overlap(_ngramas(idea.prompt_en, 3), _ngramas(ref.get("prompt", ""), 3))
    return 0.45 * n + 0.35 * e + 0.20 * p


def parroting_score(idea, corpus) -> float:
    """0–1 de similitud vs el MEJOR ejemplo del corpus (0 si corpus vacío)."""
    if not corpus:
        return 0.0
    mejor = max(corpus, key=lambda ref: _sim(idea, ref))
    return round(_sim(idea, mejor), 4)


def parroting_bloqueado(idea, corpus, umbral: float = UMBRAL_PARROTING) -> bool:
    """READ-ONLY: marca la idea como copia de un few-shot curado. No borra nada."""
    return parroting_score(idea, corpus) >= umbral