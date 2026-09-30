"""
GenreRouter — Capa Traductora de la Matriz Dinámica de Géneros.

Toma un BookAnalysis (salida del LLM parser) y lo mapea a un DesignBlueprint
completo: bloque literario A–E, tono visual, filtros de producción, tags de
estilos/trends/assets, prefijos de prompt, y el sello tipográfico (DataBlock).

Diseño:
  - Sin dependencias de infraestructura (puro dominio).
  - Clasificación basada en reglas deterministas + scoring de keywords.
  - Retorna siempre un DesignBlueprint válido, incluso ante inputs vacíos
    (fallback seguro al bloque C / Ficción).
  - Confianza 0.0–1.0: refleja cuántas señales concordaron con el bloque elegido.

Bloques:
  A — Ciencias / Ensayo / Divulgación
  B — Filosofía / Pensamiento / Política / Sociedad
  C — Ficción / Narrativa / Terror / Sci-Fi / Fantasía
  D — Romance / Lírica / Poesía / Drama
  E — Formatos Especiales (Clásicos, Cómic, Ilustrado, Infantil/YA)

Uso:
    router = GenreRouter()
    blueprint = router.route(book_analysis)
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from core.domain.design_blueprint import (
    DesignBlueprint,
    LiteraryBlock,
    VisualTone,
    CompositionMode,
    ProductionFilters,
    DataBlock,
    # v57
    PRINT_ZONES,
    NarrativeDiptych,
    GarmentColorContext,
    GarmentColor,
    TYPOGRAPHY_BY_MODE,
    NEGATIVE_SPACE_BY_MODE,
    BLOCK_ANCHOR_REFERENCES,
)

if TYPE_CHECKING:
    from core.domain.entities import BookAnalysis


# ── Tablas de scoring de géneros/temas ────────────────────────────────────────
#
# Cada entrada: (keyword_lower, bloque, puntos)
# Los keywords se comparan contra: genero, temas, mood, imagenes_iconicas, epoca

_GENRE_KEYWORDS: list[tuple[str, LiteraryBlock, float]] = [
    # ── Bloque A: Ciencias / Ensayo ──────────────────────────────────────────
    ("ciencia",           LiteraryBlock.A_SCIENCES, 3.0),
    ("science",           LiteraryBlock.A_SCIENCES, 3.0),
    ("física",            LiteraryBlock.A_SCIENCES, 3.0),
    ("física",            LiteraryBlock.A_SCIENCES, 3.0),
    ("biología",          LiteraryBlock.A_SCIENCES, 3.0),
    ("química",           LiteraryBlock.A_SCIENCES, 3.0),
    ("matemáticas",       LiteraryBlock.A_SCIENCES, 3.0),
    ("astronomy",         LiteraryBlock.A_SCIENCES, 3.0),
    ("astronomía",        LiteraryBlock.A_SCIENCES, 3.0),
    ("cosmología",        LiteraryBlock.A_SCIENCES, 3.0),
    ("tecnología",        LiteraryBlock.A_SCIENCES, 2.0),
    ("technology",        LiteraryBlock.A_SCIENCES, 2.0),
    ("ensayo",            LiteraryBlock.A_SCIENCES, 2.5),
    ("essay",             LiteraryBlock.A_SCIENCES, 2.5),
    ("divulgación",       LiteraryBlock.A_SCIENCES, 2.5),
    ("popular science",   LiteraryBlock.A_SCIENCES, 3.0),
    ("non-fiction",       LiteraryBlock.A_SCIENCES, 1.5),
    ("no ficción",        LiteraryBlock.A_SCIENCES, 1.5),
    ("investigación",     LiteraryBlock.A_SCIENCES, 1.5),
    ("experimento",       LiteraryBlock.A_SCIENCES, 2.0),
    ("evolución",         LiteraryBlock.A_SCIENCES, 2.5),
    ("evolution",         LiteraryBlock.A_SCIENCES, 2.5),
    ("naturaleza",        LiteraryBlock.A_SCIENCES, 1.5),
    ("nature",            LiteraryBlock.A_SCIENCES, 1.5),
    ("medicina",          LiteraryBlock.A_SCIENCES, 2.0),
    ("medicine",          LiteraryBlock.A_SCIENCES, 2.0),
    ("architecture",      LiteraryBlock.A_SCIENCES, 1.5),
    ("arquitectura",      LiteraryBlock.A_SCIENCES, 1.5),

    # ── Bloque B: Filosofía / Política / Sociedad ────────────────────────────
    ("filosofía",         LiteraryBlock.B_PHILOSOPHY, 3.0),
    ("philosophy",        LiteraryBlock.B_PHILOSOPHY, 3.0),
    ("política",          LiteraryBlock.B_PHILOSOPHY, 3.0),
    ("politics",          LiteraryBlock.B_PHILOSOPHY, 3.0),
    ("sociología",        LiteraryBlock.B_PHILOSOPHY, 3.0),
    ("sociology",         LiteraryBlock.B_PHILOSOPHY, 3.0),
    ("pensamiento",       LiteraryBlock.B_PHILOSOPHY, 2.0),
    ("thought",           LiteraryBlock.B_PHILOSOPHY, 1.5),
    ("marxismo",          LiteraryBlock.B_PHILOSOPHY, 3.0),
    ("marxism",           LiteraryBlock.B_PHILOSOPHY, 3.0),
    ("anarquismo",        LiteraryBlock.B_PHILOSOPHY, 2.5),
    ("anarchism",         LiteraryBlock.B_PHILOSOPHY, 2.5),
    ("revolución",        LiteraryBlock.B_PHILOSOPHY, 2.0),
    ("revolution",        LiteraryBlock.B_PHILOSOPHY, 2.0),
    ("poder",             LiteraryBlock.B_PHILOSOPHY, 1.5),
    ("power",             LiteraryBlock.B_PHILOSOPHY, 1.5),
    ("ideología",         LiteraryBlock.B_PHILOSOPHY, 2.5),
    ("ideology",          LiteraryBlock.B_PHILOSOPHY, 2.5),
    ("existencialismo",   LiteraryBlock.B_PHILOSOPHY, 3.0),
    ("existentialism",    LiteraryBlock.B_PHILOSOPHY, 3.0),
    ("crítica",           LiteraryBlock.B_PHILOSOPHY, 1.5),
    ("critique",          LiteraryBlock.B_PHILOSOPHY, 1.5),
    ("psicología",        LiteraryBlock.B_PHILOSOPHY, 2.0),
    ("psychology",        LiteraryBlock.B_PHILOSOPHY, 2.0),
    ("economía",          LiteraryBlock.B_PHILOSOPHY, 2.0),
    ("economics",         LiteraryBlock.B_PHILOSOPHY, 2.0),
    ("historia",          LiteraryBlock.B_PHILOSOPHY, 1.5),
    ("history",           LiteraryBlock.B_PHILOSOPHY, 1.5),
    ("autobiografía",     LiteraryBlock.B_PHILOSOPHY, 1.5),
    ("autobiography",     LiteraryBlock.B_PHILOSOPHY, 1.5),
    ("ensayo político",   LiteraryBlock.B_PHILOSOPHY, 3.0),

    # ── Bloque C: Ficción / Narrativa ────────────────────────────────────────
    ("terror",            LiteraryBlock.C_FICTION, 3.0),
    ("horror",            LiteraryBlock.C_FICTION, 3.0),
    ("ficción",           LiteraryBlock.C_FICTION, 2.5),
    ("fiction",           LiteraryBlock.C_FICTION, 2.5),
    ("ciencia ficción",   LiteraryBlock.C_FICTION, 3.0),
    ("science fiction",   LiteraryBlock.C_FICTION, 3.0),
    ("sci-fi",            LiteraryBlock.C_FICTION, 3.0),
    ("fantasía",          LiteraryBlock.C_FICTION, 3.0),
    ("fantasy",           LiteraryBlock.C_FICTION, 3.0),
    ("novela",            LiteraryBlock.C_FICTION, 2.0),
    ("novel",             LiteraryBlock.C_FICTION, 2.0),
    ("thriller",          LiteraryBlock.C_FICTION, 2.5),
    ("misterio",          LiteraryBlock.C_FICTION, 2.5),
    ("mystery",           LiteraryBlock.C_FICTION, 2.5),
    ("aventura",          LiteraryBlock.C_FICTION, 2.0),
    ("adventure",         LiteraryBlock.C_FICTION, 2.0),
    ("distopía",          LiteraryBlock.C_FICTION, 3.0),
    ("dystopia",          LiteraryBlock.C_FICTION, 3.0),
    ("utopía",            LiteraryBlock.C_FICTION, 2.0),
    ("utopia",            LiteraryBlock.C_FICTION, 2.0),
    ("gótico",            LiteraryBlock.C_FICTION, 2.5),
    ("gothic",            LiteraryBlock.C_FICTION, 2.5),
    ("supernatural",      LiteraryBlock.C_FICTION, 2.5),
    ("sobrenatural",      LiteraryBlock.C_FICTION, 2.5),
    ("noir",              LiteraryBlock.C_FICTION, 2.5),
    ("crimen",            LiteraryBlock.C_FICTION, 2.0),
    ("crime",             LiteraryBlock.C_FICTION, 2.0),
    ("cyberpunk",         LiteraryBlock.C_FICTION, 3.0),
    ("steampunk",         LiteraryBlock.C_FICTION, 3.0),

    # ── Bloque D: Romance / Lírica / Drama ───────────────────────────────────
    ("romance",           LiteraryBlock.D_ROMANCE, 3.0),
    ("amor",              LiteraryBlock.D_ROMANCE, 2.5),
    ("love",              LiteraryBlock.D_ROMANCE, 2.5),
    ("poesía",            LiteraryBlock.D_ROMANCE, 3.0),
    ("poetry",            LiteraryBlock.D_ROMANCE, 3.0),
    ("lírica",            LiteraryBlock.D_ROMANCE, 3.0),
    ("lyric",             LiteraryBlock.D_ROMANCE, 2.5),
    ("drama",             LiteraryBlock.D_ROMANCE, 2.5),
    ("theatrical",        LiteraryBlock.D_ROMANCE, 2.5),
    ("teatro",            LiteraryBlock.D_ROMANCE, 2.5),
    ("sentimiento",       LiteraryBlock.D_ROMANCE, 1.5),
    ("melancólico",       LiteraryBlock.D_ROMANCE, 2.0),
    ("melancholy",        LiteraryBlock.D_ROMANCE, 2.0),
    ("emotivo",           LiteraryBlock.D_ROMANCE, 1.5),
    ("emotional",         LiteraryBlock.D_ROMANCE, 1.5),
    ("pasión",            LiteraryBlock.D_ROMANCE, 2.0),
    ("passion",           LiteraryBlock.D_ROMANCE, 2.0),
    ("romanticismo",      LiteraryBlock.D_ROMANCE, 3.0),
    ("romanticism",       LiteraryBlock.D_ROMANCE, 3.0),
    ("verso",             LiteraryBlock.D_ROMANCE, 2.5),
    ("verse",             LiteraryBlock.D_ROMANCE, 2.5),
    ("haiku",             LiteraryBlock.D_ROMANCE, 3.0),
    ("soneto",            LiteraryBlock.D_ROMANCE, 3.0),
    ("sonnet",            LiteraryBlock.D_ROMANCE, 3.0),
    ("oda",               LiteraryBlock.D_ROMANCE, 2.5),
    ("ode",               LiteraryBlock.D_ROMANCE, 2.5),
    ("elegía",            LiteraryBlock.D_ROMANCE, 3.0),
    ("elegy",             LiteraryBlock.D_ROMANCE, 3.0),

    # ── Bloque E: Formatos Especiales ────────────────────────────────────────
    ("clásico",           LiteraryBlock.E_SPECIAL, 2.5),
    ("classic",           LiteraryBlock.E_SPECIAL, 2.5),
    ("cómic",             LiteraryBlock.E_SPECIAL, 3.0),
    ("comic",             LiteraryBlock.E_SPECIAL, 3.0),
    ("manga",             LiteraryBlock.E_SPECIAL, 3.0),
    ("ilustrado",         LiteraryBlock.E_SPECIAL, 2.5),
    ("illustrated",       LiteraryBlock.E_SPECIAL, 2.5),
    ("infantil",          LiteraryBlock.E_SPECIAL, 3.0),
    ("children",          LiteraryBlock.E_SPECIAL, 3.0),
    ("young adult",       LiteraryBlock.E_SPECIAL, 2.5),
    ("ya",                LiteraryBlock.E_SPECIAL, 1.5),
    ("fábula",            LiteraryBlock.E_SPECIAL, 2.5),
    ("fable",             LiteraryBlock.E_SPECIAL, 2.5),
    ("mitología",         LiteraryBlock.E_SPECIAL, 2.5),
    ("mythology",         LiteraryBlock.E_SPECIAL, 2.5),
    ("cuentos",           LiteraryBlock.E_SPECIAL, 2.0),
    ("tales",             LiteraryBlock.E_SPECIAL, 1.5),
    ("antología",         LiteraryBlock.E_SPECIAL, 2.0),
    ("anthology",         LiteraryBlock.E_SPECIAL, 2.0),
    ("épico",             LiteraryBlock.E_SPECIAL, 2.0),
    ("epic",              LiteraryBlock.E_SPECIAL, 2.0),
    ("siglo xix",         LiteraryBlock.E_SPECIAL, 2.0),
    ("siglo xviii",       LiteraryBlock.E_SPECIAL, 2.0),
    ("victoriano",        LiteraryBlock.E_SPECIAL, 2.5),
    ("victorian",         LiteraryBlock.E_SPECIAL, 2.5),
    ("renacimiento",      LiteraryBlock.E_SPECIAL, 2.5),
    ("renaissance",       LiteraryBlock.E_SPECIAL, 2.5),
    ("medieval",          LiteraryBlock.E_SPECIAL, 2.5),
    ("antigüedad",        LiteraryBlock.E_SPECIAL, 2.0),
    ("antiquity",         LiteraryBlock.E_SPECIAL, 2.0),
    ("griego",            LiteraryBlock.E_SPECIAL, 1.5),
    ("greek",             LiteraryBlock.E_SPECIAL, 1.5),
    ("romano",            LiteraryBlock.E_SPECIAL, 1.5),
    ("roman",             LiteraryBlock.E_SPECIAL, 1.5),
]


# ── Configuración de Visual Tone por bloque ───────────────────────────────────

_BLOCK_DEFAULT_TONE: dict[LiteraryBlock, VisualTone] = {
    LiteraryBlock.A_SCIENCES:   VisualTone.TECHNICAL,
    LiteraryBlock.B_PHILOSOPHY: VisualTone.PROPAGANDIST,
    LiteraryBlock.C_FICTION:    VisualTone.DARK_HEAVY,
    LiteraryBlock.D_ROMANCE:    VisualTone.ROMANTIC,
    LiteraryBlock.E_SPECIAL:    VisualTone.ARCHIVAL,
}

_SUBGENRE_TONE_OVERRIDES: list[tuple[str, VisualTone]] = [
    # Ciencias
    ("cósmico",       VisualTone.EPIC),
    ("cosmic",        VisualTone.EPIC),
    ("quantum",       VisualTone.TECHNICAL),
    ("cuántico",      VisualTone.TECHNICAL),
    # Filosofía
    ("anarquismo",    VisualTone.CHAOTIC),
    ("anarchism",     VisualTone.CHAOTIC),
    ("distopía",      VisualTone.CHAOTIC),
    ("dystopia",      VisualTone.CHAOTIC),
    # Ficción
    ("lovecraft",     VisualTone.DARK_HEAVY),
    ("cyberpunk",     VisualTone.CHAOTIC),
    ("épico",         VisualTone.EPIC),
    ("epic",          VisualTone.EPIC),
    ("fantasía épica",VisualTone.EPIC),
    ("epic fantasy",  VisualTone.EPIC),
    # Romance
    ("drama",         VisualTone.LYRICAL),
    ("poesía",        VisualTone.LYRICAL),
    ("poetry",        VisualTone.LYRICAL),
    # Especiales
    ("infantil",      VisualTone.PLAYFUL),
    ("children",      VisualTone.PLAYFUL),
    ("manga",         VisualTone.PLAYFUL),
    ("cómic",         VisualTone.PLAYFUL),
]


# ── Configuración de Filtros de Producción por bloque ────────────────────────

_BLOCK_DEFAULT_FILTERS: dict[LiteraryBlock, ProductionFilters] = {
    LiteraryBlock.A_SCIENCES:   ProductionFilters(
        chiaroscuro=False, halftone_overlay=True, noise_gradient=False,
        distressed_cloth=False, min_text_size_mm=6.0,
    ),
    LiteraryBlock.B_PHILOSOPHY: ProductionFilters(
        chiaroscuro=True, halftone_overlay=True, noise_gradient=False,
        distressed_cloth=True, min_text_size_mm=6.0,
    ),
    LiteraryBlock.C_FICTION:    ProductionFilters(
        chiaroscuro=True, halftone_overlay=False, noise_gradient=True,
        distressed_cloth=True, min_text_size_mm=6.0,
    ),
    LiteraryBlock.D_ROMANCE:    ProductionFilters(
        chiaroscuro=False, halftone_overlay=False, noise_gradient=True,
        distressed_cloth=False, min_text_size_mm=6.0,
    ),
    LiteraryBlock.E_SPECIAL:    ProductionFilters(
        chiaroscuro=False, halftone_overlay=True, noise_gradient=False,
        distressed_cloth=True, min_text_size_mm=7.0,
    ),
}


# ── Configuración de Prompt Prefix/Suffix por bloque ─────────────────────────
#
# FIX grayscale: estos prefix/suffix fijan TÉCNICA y COMPOSICIÓN, nunca un
# esquema de color. Antes cada bloque imponía una paleta (A: "high contrast
# black and white", B: "2-color visual", C: "dark atmospheric", D: "muted
# tones", E: "limited color") y esa imposingPhrase viajaba al final del
# prompt, pisando la paleta del estilo aprendido: todas las imágenes salían
# grises. El color ahora lo decide el estilo aprendido (ver
# style_matcher.build_color_directive) y, sin estilo, la idea.

_BLOCK_PROMPT_CONFIG: dict[LiteraryBlock, dict] = {
    LiteraryBlock.A_SCIENCES: {
        "prefix": "precise technical illustration, clean diagram composition, scientific blueprint,",
        "suffix": "centered single subject, sharp focal contrast, minimal background, screen print ready, bold clear linework, no text,",
        "negative": ["photorealistic", "3d render", "blurry", "watercolor", "busy background", "multiple subjects"],
    },
    LiteraryBlock.B_PHILOSOPHY: {
        "prefix": "bold propaganda poster composition, single iconic central figure, constructivist art, powerful silhouette,",
        "suffix": "stark high contrast, strong focal point, centered composition, DTG ready, no text,",
        "negative": ["cute", "cartoonish", "watercolor", "photorealistic", "multiple elements", "busy"],
    },
    LiteraryBlock.C_FICTION: {
        "prefix": "dramatic etching, single dominant subject centered, woodblock print aesthetic, chiaroscuro lighting,",
        "suffix": "bold ink illustration, atmospheric depth, clear subject silhouette, background compatible, DTG ready, no text,",
        "negative": ["watercolor", "cute", "children illustration", "3d render", "multiple subjects scattered"],
    },
    LiteraryBlock.D_ROMANCE: {
        "prefix": "elegant lyrical illustration, single delicate centered motif, fine linework, botanical style,",
        "suffix": "soft refined composition, clean minimal background, centered subject, print-on-demand ready, no text,",
        "negative": ["gore", "violent", "photorealistic", "mechanical", "busy", "multiple subjects"],
    },
    LiteraryBlock.E_SPECIAL: {
        "prefix": "archival editorial illustration, single classic centered figure or symbol, vintage engraving style,",
        "suffix": "aged refined composition, clean isolated subject, classic typography feel, DTG ready, no text,",
        "negative": ["modern", "photorealistic", "cluttered"],
    },
}


# ── Configuración de Style/Trend/Asset tags por bloque ───────────────────────

_BLOCK_TAGS: dict[LiteraryBlock, dict] = {
    LiteraryBlock.A_SCIENCES: {
        "style":  ["lineart", "minimal", "brutalist"],
        "trend":  ["blueprint", "infographic", "scientific"],
        "assets": ["molecular", "equation", "diagram", "constellation", "periodic table"],
    },
    LiteraryBlock.B_PHILOSOPHY: {
        "style":  ["vintage", "brutalist", "gothic"],
        "trend":  ["protest art", "Y2K", "zine culture"],
        "assets": ["fist", "torch", "printing press", "eye", "manifesto text"],
    },
    LiteraryBlock.C_FICTION: {
        "style":  ["gothic", "lineart", "psychedelic"],
        "trend":  ["dark academia", "gorpcore", "weird fiction"],
        "assets": ["skull", "tentacle", "spaceship", "rune", "forest", "castle"],
    },
    LiteraryBlock.D_ROMANCE: {
        "style":  ["botanical", "vintage", "minimal"],
        "trend":  ["cottagecore", "soft academia", "aesthetic"],
        "assets": ["rose", "moon", "letter", "feather quill", "silhouette", "heart"],
    },
    LiteraryBlock.E_SPECIAL: {
        "style":  ["vintage", "lineart", "minimal"],
        "trend":  ["heritage", "archival", "classic"],
        "assets": ["book", "quill", "scroll", "column", "mask", "laurel"],
    },
}


# ── Configuración de block_label por bloque ───────────────────────────────────

_BLOCK_LABELS: dict[LiteraryBlock, str] = {
    LiteraryBlock.A_SCIENCES:   "Ciencias y Ensayo",
    LiteraryBlock.B_PHILOSOPHY: "Filosofía y Pensamiento",
    LiteraryBlock.C_FICTION:    "Ficción y Narrativa",
    LiteraryBlock.D_ROMANCE:    "Romance y Lírica",
    LiteraryBlock.E_SPECIAL:    "Formatos Especiales",
}


# ── Asignación de CompositionMode por VisualTone ─────────────────────────────
#
# Mapea cada VisualTone al CompositionMode más adecuado para MADWAYS.
# Prioriza modos dinámicos sobre el CENTERED_ICON genérico.
# El GenreRouter puede sobrescribir esto con señales del corpus.

_TONE_COMPOSITION_MAP: dict[VisualTone, CompositionMode] = {
    VisualTone.TECHNICAL:    CompositionMode.EDITORIAL_STAMP,   # Científico = limpio y tipográfico
    VisualTone.PROPAGANDIST: CompositionMode.TEXT_OVER_ART,     # Propaganda = texto enorme sobre imagen
    VisualTone.DARK_HEAVY:   CompositionMode.ART_BLEEDS_TEXT,   # Oscuro = arte que rompe límites
    VisualTone.CHAOTIC:      CompositionMode.FULL_BLEED,        # Caótico = todo el canvas
    VisualTone.EPIC:         CompositionMode.FULL_BLEED,        # Épico = full bleed cinematic
    VisualTone.ROMANTIC:     CompositionMode.CENTERED_ICON,     # Romántico = icono centrado elegante
    VisualTone.LYRICAL:      CompositionMode.EDITORIAL_STAMP,   # Lírico = tipografía editorial
    VisualTone.ARCHIVAL:     CompositionMode.SPLIT_DIPTYCH,     # Archivo = dualidad/contraste
    VisualTone.PLAYFUL:      CompositionMode.CENTERED_ICON,     # Juvenil = icono centrado
}

# Sobrescrituras por keywords del corpus — señales más específicas
_CORPUS_COMPOSITION_OVERRIDES: list[tuple[str, CompositionMode]] = [
    # Señales de tipografía dominante
    ("manifiesto",    CompositionMode.TEXT_OVER_ART),
    ("manifesto",     CompositionMode.TEXT_OVER_ART),
    ("propaganda",    CompositionMode.TEXT_OVER_ART),
    ("revolución",    CompositionMode.TEXT_OVER_ART),
    ("revolution",    CompositionMode.TEXT_OVER_ART),
    ("grito",         CompositionMode.TEXT_OVER_ART),
    # Señales de arte que rompe
    ("horror",        CompositionMode.ART_BLEEDS_TEXT),
    ("terror",        CompositionMode.ART_BLEEDS_TEXT),
    ("monstruo",      CompositionMode.ART_BLEEDS_TEXT),
    ("monster",       CompositionMode.ART_BLEEDS_TEXT),
    ("pesadilla",     CompositionMode.ART_BLEEDS_TEXT),
    ("nightmare",     CompositionMode.ART_BLEEDS_TEXT),
    # Señales de full bleed
    ("épico",         CompositionMode.FULL_BLEED),
    ("epic",          CompositionMode.FULL_BLEED),
    ("guerra",        CompositionMode.FULL_BLEED),
    ("war",           CompositionMode.FULL_BLEED),
    ("vikingo",       CompositionMode.FULL_BLEED),
    ("viking",        CompositionMode.FULL_BLEED),
    ("mitología",     CompositionMode.FULL_BLEED),
    ("mythology",     CompositionMode.FULL_BLEED),
    ("cyberpunk",     CompositionMode.FULL_BLEED),
    ("distopía",      CompositionMode.FULL_BLEED),
    ("dystopia",      CompositionMode.FULL_BLEED),
    # Señales de díptico
    ("dualidad",      CompositionMode.SPLIT_DIPTYCH),
    ("duality",       CompositionMode.SPLIT_DIPTYCH),
    ("opuestos",      CompositionMode.SPLIT_DIPTYCH),
    ("contraste",     CompositionMode.SPLIT_DIPTYCH),
    ("contrast",      CompositionMode.SPLIT_DIPTYCH),
    ("bien y mal",    CompositionMode.SPLIT_DIPTYCH),
    ("good and evil", CompositionMode.SPLIT_DIPTYCH),
    # Señales de editorial stamp
    ("filosof",       CompositionMode.EDITORIAL_STAMP),
    ("ensayo",        CompositionMode.EDITORIAL_STAMP),
    ("essay",         CompositionMode.EDITORIAL_STAMP),
    ("teoría",        CompositionMode.EDITORIAL_STAMP),
    ("theory",        CompositionMode.EDITORIAL_STAMP),
    ("clásico",       CompositionMode.EDITORIAL_STAMP),
    ("classic",       CompositionMode.EDITORIAL_STAMP),
]

class GenreRouter:
    """
    Mapea un BookAnalysis a un DesignBlueprint usando scoring de keywords.

    Lógica de clasificación:
      1. Construye un corpus de texto desde los campos del BookAnalysis.
      2. Puntúa cada bloque literario (A–E) según las keywords que aparecen.
      3. Usa el campo `genero` del análisis como señal adicional (peso doble).
      4. Elige el bloque con mayor puntuación; calcula confianza relativa.
      5. Configura el DesignBlueprint completo con filtros, tags y DataBlock.
    """

    def route(self, analysis: "BookAnalysis") -> DesignBlueprint:
        """
        Clasifica el BookAnalysis y retorna el DesignBlueprint correspondiente.

        Nunca lanza excepciones — retorna un blueprint válido siempre.
        En caso de análisis vacío, usa el bloque C (Ficción) como fallback.
        """
        try:
            return self._route(analysis)
        except Exception:
            return self._fallback_blueprint(analysis)

    def _route(self, analysis: "BookAnalysis") -> DesignBlueprint:
        # ── 1. Construir corpus de texto ──────────────────────────────────
        corpus_parts = []

        # Campo genero: peso doble (se añade dos veces)
        genero = getattr(analysis, "genero", "") or ""
        if genero:
            corpus_parts.append(genero.lower())
            corpus_parts.append(genero.lower())  # peso doble

        # Demás campos
        for field_name in ("temas", "mood", "imagenes_iconicas",
                           "situaciones", "simbolos"):
            val = getattr(analysis, field_name, None)
            if isinstance(val, list):
                corpus_parts.extend(str(v).lower() for v in val)
            elif isinstance(val, str) and val:
                corpus_parts.append(val.lower())

        # Época como señal para bloque E
        epoca = getattr(analysis, "epoca", "") or ""
        if epoca:
            corpus_parts.append(epoca.lower())

        corpus = " ".join(corpus_parts)

        # ── 2. Puntuar cada bloque ────────────────────────────────────────
        scores: dict[LiteraryBlock, float] = {b: 0.0 for b in LiteraryBlock}

        for keyword, block, points in _GENRE_KEYWORDS:
            if keyword in corpus:
                scores[block] += points

        # ── 3. Elegir el bloque ganador ────────────────────────────────────
        best_block = max(scores, key=lambda b: scores[b])
        best_score = scores[best_block]

        # Si no hay señal alguna → fallback C
        if best_score == 0.0:
            best_block = LiteraryBlock.C_FICTION
            confidence = 0.3
        else:
            total_score = sum(scores.values())
            confidence  = min(1.0, best_score / max(total_score, 1.0) * 1.5)

        # ── 4. Determinar subgénero ────────────────────────────────────────
        subgenre = self._extract_subgenre(genero, corpus, best_block)

        # ── 5. Determinar tono visual ──────────────────────────────────────
        visual_tone = _BLOCK_DEFAULT_TONE[best_block]
        for kw, tone in _SUBGENRE_TONE_OVERRIDES:
            if kw in corpus:
                visual_tone = tone
                break

        # ── 5b. Determinar modo de composición ────────────────────────────
        # Parte del tono base, luego sobrescribe con señales del corpus
        composition_mode = _TONE_COMPOSITION_MAP.get(visual_tone, CompositionMode.CENTERED_ICON)
        for kw, mode in _CORPUS_COMPOSITION_OVERRIDES:
            if kw in corpus:
                composition_mode = mode
                break

        # ── 6. Configurar componentes del blueprint ────────────────────────
        filters     = _BLOCK_DEFAULT_FILTERS[best_block]
        prompt_conf = _BLOCK_PROMPT_CONFIG[best_block]
        tags        = _BLOCK_TAGS[best_block]
        block_label = _BLOCK_LABELS[best_block]

        # ── 7. Construir DataBlock Editorial ──────────────────────────────
        titulo = getattr(analysis, "titulo", "") or ""
        autor  = getattr(analysis, "autor",  "") or ""
        data_block = DataBlock(
            line1    = titulo[:40] if titulo else "BookMerch",
            line2    = autor[:30]  if autor  else "",
            line3    = subgenre[:30] if subgenre else block_label,
            position = "back_bottom",
            font_style = "serif" if best_block == LiteraryBlock.E_SPECIAL else "monospace",
        )

        return DesignBlueprint(
            block            = best_block,
            block_label      = block_label,
            subgenre         = subgenre,
            visual_tone      = visual_tone,
            confidence       = round(confidence, 2),
            composition_mode = composition_mode,
            prompt_prefix    = prompt_conf["prefix"],
            prompt_suffix    = prompt_conf["suffix"],
            negative_additions = prompt_conf["negative"],
            filters          = filters,
            data_block       = data_block,
            include_data_block = True,
            palette_hint     = [],
            style_tags       = tags["style"],
            trend_tags       = tags["trend"],
            asset_tags       = tags["assets"],
            # ── v57: nuevos campos ───────────────────────────────────────────
            print_zone         = self._select_print_zone(composition_mode),
            narrative_diptych  = self._build_narrative_diptych(
                                     best_block, visual_tone, subgenre, corpus),
            garment_color_ctx  = GarmentColorContext(GarmentColor.BLACK),
            typography         = TYPOGRAPHY_BY_MODE[composition_mode],
            negative_space     = NEGATIVE_SPACE_BY_MODE[composition_mode],
            anchor_references  = BLOCK_ANCHOR_REFERENCES.get(best_block, {}),
        )

    def _extract_subgenre(
        self,
        genero: str,
        corpus: str,
        block: LiteraryBlock,
    ) -> str:
        """
        Extrae o infiere el subgénero específico dentro del bloque.
        """
        # Usar el campo genero si está disponible y es específico
        if genero and len(genero) > 3:
            return genero.strip().title()

        # Inferir desde el corpus según el bloque
        _SUBGENRE_INFERENCES: dict[LiteraryBlock, list[tuple[str, str]]] = {
            LiteraryBlock.A_SCIENCES: [
                ("astronomía", "Astronomía y Cosmología"),
                ("astronomy",  "Astronomy & Cosmology"),
                ("evolución",  "Biología Evolutiva"),
                ("evolution",  "Evolutionary Biology"),
                ("física",     "Física Teórica"),
                ("physics",    "Theoretical Physics"),
                ("medicina",   "Medicina y Neurociencia"),
                ("medicine",   "Medicine & Neuroscience"),
            ],
            LiteraryBlock.B_PHILOSOPHY: [
                ("marxismo",    "Pensamiento Marxista"),
                ("marxism",     "Marxist Thought"),
                ("existencial", "Existencialismo"),
                ("existential", "Existentialism"),
                ("anarquismo",  "Filosofía Anarquista"),
                ("anarchism",   "Anarchist Philosophy"),
                ("poder",       "Teoría del Poder"),
                ("power",       "Theory of Power"),
            ],
            LiteraryBlock.C_FICTION: [
                ("lovecraft",   "Weird Fiction"),
                ("cyberpunk",   "Cyberpunk"),
                ("fantasía",    "Fantasía Épica"),
                ("fantasy",     "Epic Fantasy"),
                ("terror",      "Terror Literario"),
                ("horror",      "Literary Horror"),
                ("sci-fi",      "Ciencia Ficción"),
                ("distopía",    "Distopía"),
                ("dystopia",    "Dystopian Fiction"),
            ],
            LiteraryBlock.D_ROMANCE: [
                ("poesía",    "Poesía Lírica"),
                ("poetry",    "Lyric Poetry"),
                ("soneto",    "Soneto Clásico"),
                ("sonnet",    "Classic Sonnet"),
                ("drama",     "Drama Literario"),
                ("teatro",    "Teatro"),
                ("romance",   "Romance"),
            ],
            LiteraryBlock.E_SPECIAL: [
                ("cómic",     "Novela Gráfica"),
                ("comic",     "Graphic Novel"),
                ("manga",     "Manga"),
                ("infantil",  "Literatura Infantil"),
                ("children",  "Children's Literature"),
                ("clásico",   "Literatura Clásica"),
                ("classic",   "Classic Literature"),
                ("victorian", "Literatura Victoriana"),
                ("medieval",  "Literatura Medieval"),
                ("mitología", "Mitología"),
                ("mythology", "Mythology"),
            ],
        }

        inferences = _SUBGENRE_INFERENCES.get(block, [])
        for keyword, subgenre_label in inferences:
            if keyword in corpus:
                return subgenre_label

        return _BLOCK_LABELS.get(block, "")

    def _select_print_zone(self, mode: CompositionMode) -> "PrintZone":
        """
        v57: Selecciona la zona de impresión principal según el modo de composición.
        FULL_BLEED y EPIC usan frente completo.
        EDITORIAL_STAMP prefiere pecho central con aire.
        El resto usa pecho central (zona hero estándar).
        """
        if mode == CompositionMode.FULL_BLEED:
            return PRINT_ZONES["full_front"]
        # Para los demás modos: pecho central es el hero
        return PRINT_ZONES["chest_center"]

    def _build_narrative_diptych(
        self,
        block: LiteraryBlock,
        tone: VisualTone,
        subgenre: str,
        corpus: str,
    ) -> "NarrativeDiptych":
        """
        v57: Construye el sistema narrativo frente+espalda según el bloque y tono.

        Lógica:
        - Bloque B (Filosofía/Propaganda): SYMBOL_MANIFESTO — símbolo al frente, manifiesto atrás
        - Bloque C oscuro/terror: TENSION_RESOLUTION — el horror al frente, la revelación atrás
        - Bloque C épico: OUTSIDE_INSIDE — el mundo épico al frente, el mapa interior atrás
        - Bloque D (Romance/Lírica): QUOTE_IMAGE — imagen al frente, cita atrás
        - Bloque A (Ciencias): ICON_CONTEXT — diagrama al frente, explicación atrás
        - Bloque E (Clásicos): SYMBOL_MANIFESTO — símbolo clásico al frente, texto atrás
        - Fallback: SINGLE_FACE — solo frente
        """
        _subgenre_low = subgenre.lower()

        if block == LiteraryBlock.B_PHILOSOPHY:
            return NarrativeDiptych(
                pattern        = "SYMBOL_MANIFESTO",
                front_concept  = "Símbolo o figura icónica del pensamiento — sin texto, sin contexto. El símbolo solo.",
                back_concept   = "El manifiesto, la tesis, la frase más poderosa del libro. Tipografía como arquitectura.",
                narrative_link = "El frente provoca la pregunta — la espalda es la respuesta filosófica.",
                active         = True,
            )

        if block == LiteraryBlock.C_FICTION and tone in (VisualTone.DARK_HEAVY, VisualTone.CHAOTIC):
            return NarrativeDiptych(
                pattern        = "TENSION_RESOLUTION",
                front_concept  = "El elemento más perturbador o amenazante del libro — la tensión en su forma más pura.",
                back_concept   = "La resolución, el reverso, lo que el protagonista no puede ver — o lo que el lector sabe y el personaje no.",
                narrative_link = "El frente muestra la amenaza — la espalda revela su naturaleza real.",
                active         = True,
            )

        if block == LiteraryBlock.C_FICTION and tone == VisualTone.EPIC:
            return NarrativeDiptych(
                pattern        = "OUTSIDE_INSIDE",
                front_concept  = "El mundo exterior del libro — la epopeya, el paisaje, la batalla.",
                back_concept   = "El mundo interior — el mapa, el lore, los nombres, la arquitectura del universo ficticio.",
                narrative_link = "El frente es la aventura — la espalda es el universo que la hace posible.",
                active         = True,
            )

        if block == LiteraryBlock.D_ROMANCE:
            return NarrativeDiptych(
                pattern        = "QUOTE_IMAGE",
                front_concept  = "La imagen lírica más potente del libro — sin texto, puramente visual.",
                back_concept   = "La cita o verso que corresponde a esa imagen. Tipografía delicada, centrada, con aire.",
                narrative_link = "El frente es la emoción — la espalda es la palabra que la nombra.",
                active         = True,
            )

        if block == LiteraryBlock.A_SCIENCES:
            return NarrativeDiptych(
                pattern        = "ICON_CONTEXT",
                front_concept  = "El diagrama, símbolo o figura técnica más icónica del libro — limpio, solo.",
                back_concept   = "El contexto: la ecuación, el texto que lo explica, el dato que lo hace asombroso.",
                narrative_link = "El frente es el ícono — la espalda es lo que lo hace fascinante para quien sabe.",
                active         = True,
            )

        if block == LiteraryBlock.E_SPECIAL:
            return NarrativeDiptych(
                pattern        = "SYMBOL_MANIFESTO",
                front_concept  = "El símbolo o ilustración clásica más reconocible — la firma visual de la obra.",
                back_concept   = "El texto que define la obra: cita, prólogo, el primer párrafo, o el año de publicación como elemento tipográfico.",
                narrative_link = "El frente es la imagen que define una era — la espalda es la voz que la creó.",
                active         = True,
            )

        # Fallback: diseño de una sola cara
        return NarrativeDiptych(
            pattern="SINGLE_FACE", front_concept="", back_concept="",
            narrative_link="", active=False,
        )

    def _fallback_blueprint(self, analysis: "BookAnalysis") -> DesignBlueprint:
        """Blueprint mínimo de fallback cuando la clasificación falla."""
        titulo = getattr(analysis, "titulo", "") or "BookMerch"
        autor  = getattr(analysis, "autor",  "") or ""

        return DesignBlueprint(
            block            = LiteraryBlock.C_FICTION,
            block_label      = _BLOCK_LABELS[LiteraryBlock.C_FICTION],
            subgenre         = "Ficción Literaria",
            visual_tone      = VisualTone.DARK_HEAVY,
            confidence       = 0.2,
            prompt_prefix    = _BLOCK_PROMPT_CONFIG[LiteraryBlock.C_FICTION]["prefix"],
            prompt_suffix    = _BLOCK_PROMPT_CONFIG[LiteraryBlock.C_FICTION]["suffix"],
            negative_additions = _BLOCK_PROMPT_CONFIG[LiteraryBlock.C_FICTION]["negative"],
            filters          = _BLOCK_DEFAULT_FILTERS[LiteraryBlock.C_FICTION],
            data_block       = DataBlock(
                line1    = titulo[:40],
                line2    = autor[:30],
                line3    = "BookMerch",
                position = "back_bottom",
            ),
            include_data_block = True,
            style_tags       = _BLOCK_TAGS[LiteraryBlock.C_FICTION]["style"],
            trend_tags       = _BLOCK_TAGS[LiteraryBlock.C_FICTION]["trend"],
            asset_tags       = _BLOCK_TAGS[LiteraryBlock.C_FICTION]["assets"],
            # v57 defaults
            print_zone         = PRINT_ZONES["chest_center"],
            narrative_diptych  = NarrativeDiptych(
                pattern="SINGLE_FACE", front_concept="", back_concept="",
                narrative_link="", active=False,
            ),
            garment_color_ctx  = GarmentColorContext(GarmentColor.BLACK),
            typography         = TYPOGRAPHY_BY_MODE[CompositionMode.CENTERED_ICON],
            negative_space     = NEGATIVE_SPACE_BY_MODE[CompositionMode.CENTERED_ICON],
            anchor_references  = BLOCK_ANCHOR_REFERENCES.get(LiteraryBlock.C_FICTION, {}),
        )
