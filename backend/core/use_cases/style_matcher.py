"""style_matcher.py — selección automática del mejor estilo aprendido (Fase 1).

Puro, sin I/O: recibe una `DesignIdea`, un `BookAnalysis` opcional y la lista
de estilos aprendidos (dicts del StyleLearnerDB) y puntúa cada estilo con un
scoring determinista de solapamiento léxico. No llama a ningún LLM.

Objetivo: cuando el usuario NO elige un estilo aprendido (learned_style_id
vacío — que es el flujo real del Studio hoy), el pipeline elige el estilo
cuya técnica/composición mejor encaja con la idea y el libro.

Criterios (ponderados):
  1. Solapamiento de tokens significativos entre el perfil de la idea+libro
     y el estilo (nombre, descripción, prompt_modifier, composition_layout,
     text_treatment, spatial_proportions).
  2. Coincidencia de toma de prenda (garment_type del estilo vs prenda del
     diseño) — peso alto: un estilo aprendido en totebag rara vez sirve para
     una camiseta.
  3. Coincidencia de paleta (key_colors) — peso bajo: refuerza, no decide.
  4. Recompensa por densidad de términos técnicos de la idea en el estilo.

Retorna el `dict` del estilo ganador (o None si ningún estilo supera el
umbral). `select_best_style()` es la entrada pública; `score_style()` queda
expuesta para tests.

Umbral calibrado para rutas default del Studio: con pocos estilos y temas
solapados típicos, un match real supera 2.0 con holgura; 0.9 evita falsos
positivos por ruido de stopwords.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Optional


# ── Directiva de color (FIX grayscale) ──────────────────────────────────────
# Los sufijos de genre_router imponían paletas monocromas ("high contrast black
# and white", "muted tones", "limited color"), que anulaban la paleta del
# estilo aprendido y hacían que TODO saliera gris. Estas funciones derivan del
# estilo una directiva de color explícita y la colocan al final del prompt
# (en Flux los tokens finales pesan más).

_SAT_MIN_VIVOS = 0.45   # saturación mínima para nombrar un color como "vivo"
                          # (0.45 separa verdes/verdes salvia apagados ~0.30 de
                          #  verdes esmeralda reales ~0.66)

_COLOR_WORDS: tuple[tuple[float, str], ...] = (
    (0.000, "rojo vivo"),
    (0.030, "rojo carmesí"),
    (0.055, "rojo intenso"),
    (0.085, "naranja cálido"),
    (0.110, "naranja mandarina"),
    (0.140, "dorado cálido"),
    (0.170, "amarillo cálido"),
    (0.200, "amarillo vivo"),
    (0.260, "verde lima"),
    (0.330, "verde vivo"),
    (0.400, "verde esmeralda"),
    (0.470, "verde bosque"),
    (0.530, "verde petróleo"),
    (0.570, "cian eléctrico"),
    (0.610, "azul cobalto"),
    (0.660, "azul profundo"),
    (0.720, "azul noche"),
    (0.780, "índigo eléctrico"),
    (0.850, "violeta profundo"),
    (0.900, "magenta eléctrico"),
    (0.945, "fucsia eléctrico"),
    (0.980, "magenta vivo"),
    (0.995, "rosa intenso"),
)


def _hex_to_rgb(color: str) -> Optional[tuple[int, int, int]]:
    c = str(color or "").strip().lstrip("#")
    if len(c) == 3:
        c = "".join(ch * 2 for ch in c)
    if len(c) != 6 or not re.fullmatch(r"[0-9a-fA-F]{6}", c):
        return None
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _saturation(rgb: tuple[int, int, int]) -> float:
    import colorsys

    r, g, b = (v / 255.0 for v in rgb)
    return colorsys.rgb_to_hsv(r, g, b)[1]


def _color_word(rgb: tuple[int, int, int]) -> str:
    import colorsys

    h, _s, _v = colorsys.rgb_to_hsv(*(v / 255.0 for v in rgb))
    return min(_COLOR_WORDS, key=lambda pair: abs(pair[0] - h))[1]


def build_color_directive(learned_style: Optional[dict]) -> str:
    """Devuelve la directiva de color para el prompt final, o "" si el estilo
    no trae una paleta con color real.

    Si la paleta es monocroma (gris, beige, negro) NO se emite directiva: el
    diseño queda monocromo a propósito, no forzado por el bloque literario.
    """
    if not learned_style:
        return ""

    raw_colors = [c for c in (learned_style.get("key_colors") or []) if str(c).strip()]
    rgbs = [rgb for rgb in (_hex_to_rgb(c) for c in raw_colors) if rgb]
    if not rgbs:
        return ""

    # vivos = saturación suficiente para nombrarla; si no hay ninguno, la paleta
    # es monocroma a propósito y la directiva solo exige color sobre el tono.
    vivos = [rgb for rgb in rgbs if _saturation(rgb) >= _SAT_MIN_VIVOS]
    base_vivos = sorted(vivos, key=_saturation, reverse=True)[:3]
    hexes = ", ".join(f"#{r:02X}{g:02X}{b:02X}" for r, g, b in base_vivos)

    if not base_vivos:
        # Paleta sin ningún color saturado. Elegimos el tono MÁS cercano al
        # color (mayor saturación), no el más claro: con el brillo se elegía
        # #FFFFFF de un estilo acromático y la directiva quedaba inservible.
        r, g, b = max(rgbs, key=_saturation)
        hx = f"#{r:02X}{g:02X}{b:02X}"
        if _saturation((r, g, b)) < 0.08:
            # Estilo realmente acromático (negro/blanco/gris). No hay color que
            # defender: emitir una directiva de color aquí solo pelea contra el
            # estilo y produce mezclas incoherentes. Se devuelve vacío.
            return ""
        return (
            f"COLOR OBLIGATORIO: aunque la referencia sea casi monocroma, usa ese tono "
            f"({hx}) como base pero rendéalo con COLOR real y saturado, no en escala "
            f"de grises. Mantén el contraste sobre la tela sin perder los colores."
        )

    nombres: list[str] = []
    vistos: set[str] = set()
    for rgb in base_vivos:
        word = _color_word(rgb)
        if word not in vistos:
            vistos.add(word)
            nombres.append(word)

    paleta = " y ".join(nombres) if nombres else "vibrante"
    return (
        f"COLOR OBLIGATORIO: usa una paleta rica y viva basada en {paleta} ({hexes}). "
        f"El diseño debe tener color real y saturado, no monocromo ni escala de grises. "
        f"Mantén el contraste sobre la tela sin perder los colores."
    )


# Stopwords ES/EN — misma familia que idea_score.py, ampliada para prompt técnico.
_STOP = frozenset({
    "una", "un", "unos", "unas", "el", "la", "los", "las", "de", "del", "con",
    "y", "e", "o", "u", "a", "al", "por", "para", "en", "que", "como", "sobre",
    "su", "sus", "es", "muy", "mas", "the", "an", "of", "and", "in", "on",
    "with", "to", "from", "this", "that", "estilo", "design", "print", "graphic",
    "artwork", "usar", "usa", "hacer", "parte", "tambien", "puede", "debe",
    "colores", "color", "negro", "blanco", "fondo", "imagen", "camiseta",
})

_TOKEN_RE = re.compile(r"[a-z0-9áéíóúñü]{2,}")

# Prenda asumida neutral: si el estilo no fijó prenda explícita (default del
# save_style es "tshirt"), una referencia genérica debería poder aplicarse a
# cualquier prenda sin penalizar.
_TAKEN_NEUTRAL = {"", "tshirt", "generic", "camiseta"}

# Umbral mínimo para considerar un match real (score acumulado).
UMBRAL_MIN = 0.9


def _tokens(text: str) -> frozenset[str]:
    """Normaliza y tokeniza. Minúsculas, sin acentos a efectos de match? No:
    conservamos acentos (ES distingue). Filtramos stopwords y token ≤1 char."""
    if not text:
        return frozenset()
    words = _TOKEN_RE.findall((text or "").lower())
    return frozenset(w for w in words if w not in _STOP and len(w) > 1)


def _garment_bonus(style_garment: str, target_garment: str) -> float:
    if not style_garment or style_garment.lower() in _TAKEN_NEUTRAL:
        return 0.5  # neutra: aplica casi siempre
    if style_garment.lower() == (target_garment or "").lower():
        return 1.5
    return 0.0


def _overlap_ratio(a: frozenset, b: frozenset) -> float:
    if not a or not b:
        return 0.0
    return len(a & b) / len(a)


def _heur_sequence(text_a: str, text_b: str) -> float:
    """Similaridad de subsecuencia (para frases técnicas cortas tipo
    'linocut', 'vintage engraving'). 1.0 si una es substring de la otra."""
    if not text_a or not text_b:
        return 0.0
    a, b = text_a.lower().strip(), text_b.lower().strip()
    if a in b or b in a:
        return 1.0
    return SequenceMatcher(None, a, b, autojunk=False).ratio()


def score_style(style: dict, idea: dict, analysis: dict | None = None,
                garment: str = "") -> float:
    """Puntúa UN estilo aprendido contra la idea (+ análisis opcional).
    Mayor = mejor match. Componentes:

    - tokens_idea  : set de tokens significativos de la idea
    - tokens_book  : set de tokens significativos del análisis del libro
    - tokens_style : set del estilo aprendido

    score =
      garment_bonus
      + overlap(idea_tokens ∩ style_tokens) * 2.0     (qué describe la idea)
      + overlap(book_tokens ∩ style_tokens) * 1.2     (contexto del libro)
      + overlap(description/name) * 1.0               (nombre y descripción)
      + color_match * 0.3                             (paleta)
      + subseq(idea_composicion, style_composition) * 1.0
    """
    name         = str(style.get("name", "") or "")
    description  = str(style.get("description", "") or "")
    prompt_mod   = str(style.get("prompt_modifier", "") or "")
    composition  = str(style.get("composition_layout", "") or "")
    text_treat   = str(style.get("text_treatment", "") or "")
    style_garment = str(style.get("garment_type", "") or "")
    style_colors  = [str(c).lower() for c in (style.get("key_colors") or [])]

    # Perfil de la idea
    idea_name    = str(idea.get("nombre", "") or "")
    idea_desc    = str(idea.get("descripcion", "") or "")
    idea_element = str(idea.get("elemento_central", "") or "")
    idea_prompt  = str(idea.get("prompt_en", "") or "")
    idea_comp    = str(idea.get("composicion", "") or "")

    idea_text  = f"{idea_name} {idea_desc} {idea_element} {idea_prompt}"
    idea_tok   = _tokens(idea_text)

    # Perfil del libro
    book_text = ""
    if analysis:
        book_text = " ".join([
            str(analysis.get("genero", "") or ""),
            str(analysis.get("mood", "") or ""),
            str(analysis.get("tono_dominante", "") or ""),
            " ".join(str(t) for t in (analysis.get("temas") or [])),
            " ".join(str(s) for s in (analysis.get("simbolos") or [])),
            " ".join(str(i) for i in (analysis.get("imagenes_iconicas") or [])),
            " ".join(str(p) for p in (analysis.get("personajes") or [])),
        ])
    book_tok = _tokens(book_text)

    # Perfil del estilo
    style_text = f"{name} {description} {prompt_mod} {composition} {text_treat}"
    style_tok  = _tokens(style_text)

    score = 0.0
    score += _garment_bonus(style_garment, garment)

    # QUIÉN describe la idea (la mezcla de tokens de la idea en el estilo)
    if idea_tok:
        score += _overlap_ratio(idea_tok, style_tok) * 2.0
    # Contexto del libro (género/mood/temas) — refuerza sin mandar
    if book_tok:
        score += _overlap_ratio(book_tok, style_tok) * 1.2
    # Densidad léxica de la descripción del estilo (más detallado = más específico)
    if description:
        score += min(1.0, len(_tokens(description)) / 14.0) * 0.5
    # Paleta: al menos un color coincidente entre la paleta del estilo y la
    # paleta sugerida del libro/idea
    idea_palette = [str(c).lower() for c in (idea.get("paleta") or [])]
    if analysis:
        idea_palette += [str(c) for c in (analysis.get("paleta_sugerida") or [])]
    if style_colors and idea_palette:
        if len(set(style_colors) & set(idea_palette)) > 0:
            score += 0.3
    # Composición: si la idea pide una estructura y el estilo la tiene, +1
    if idea_comp and composition:
        score += _heur_sequence(idea_comp, composition) * 1.0

    return round(score, 3)


def select_best_style(styles: list[dict], idea: dict,
                      analysis: dict | None = None,
                      garment: str = "") -> Optional[dict]:
    """Devuelve el estilo aprendido con mayor puntaje si supera UMBRAL_MIN.
    Devuelve None si la lista está vacía o ningún estilo supera el umbral."""
    if not styles:
        return None

    best: Optional[dict] = None
    best_score = 0.0
    for style in styles:
        s = score_style(style, idea, analysis=analysis, garment=garment)
        if s > best_score:
            best_score = s
            best = style

    if best is None or best_score < UMBRAL_MIN:
        return None
    return best