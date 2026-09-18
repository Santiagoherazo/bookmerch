"""
NarrativeMatrix — Motor de extracción profunda y permutación narrativa
=======================================================================
Transforma un BookAnalysis plano en una matriz estructurada de combinaciones
cruzadas que sirven como semillas creativas para generate_ideas().

Problema que resuelve:
  Sin este módulo, el LLM recibe una lista de ingredientes y hace lo más
  predecible: personaje → retrato, símbolo → icono flotante. El LLM no
  tiene incentivo para cruzar elementos que "no deberían" juntarse.

Solución:
  1. DeepExtractor — enriquece el análisis con capas que el analyze_book()
     no extrae: arcos emocionales, tensiones temáticas, contrastes narrativos,
     objetos con carga simbólica, momentos de quiebre.

  2. PermutationEngine — cruza sistemáticamente los elementos en 6 ejes:
     - Personaje × Objeto_cargado  (lo que un personaje hace con algo físico)
     - Escenario × Tensión          (dónde ocurre lo que no debería)
     - Frase × Imagen_icónica       (la cita más perturbadora + imagen más fuerte)
     - Acción × Técnica_visual      (el verbo del libro + cómo se pintaría)
     - Contraste_temático × Mood    (la paradoja central del libro)
     - Símbolo × Web_trend          (el símbolo del libro + tendencia visual actual)

  3. NarrativeSeed — dataclass resultante. Cada seed es una combinación lista
     para inyectarse como directiva en el prompt de generate_ideas().

Uso en gpu_worker.py:
    matrix = NarrativeMatrix(analysis)
    seeds  = matrix.build()           # → list[NarrativeSeed]
    # seeds se pasan a generate_ideas() como semillas forzadas
"""
from __future__ import annotations

import itertools
import random
from dataclasses import dataclass, field
from typing import Optional
import logging

logger = logging.getLogger("narrative_matrix")


# ── v59: técnicas visuales y tensiones por TONO del libro ────────────────────
# Antes había un solo pool de 12 técnicas — todas de registro "gráfico
# oscuro/analógico" (grabado, risografía, linocut, constructivista, zine
# punk, brutalista) — que se aplicaba a CUALQUIER libro sin importar su tono.
# Un libro infantil terminaba con "grabado médico anatómico" con la misma
# probabilidad que un thriller. Ahora cada tono tiene su propio pool,
# seleccionado según analysis.tono_dominante (calculado en analyze_book a
# partir de la lectura completa del libro, no de una sola opinión subjetiva).

_TECHNIQUES_BY_TONE: dict[str, list[str]] = {
    "oscuro": [
        "woodcut engraving, high contrast black and white, bold cut lines",
        "medical illustration ink, anatomical diagram style, precise linework",
        "risograph print grain, limited color duotone, textured halftone dots",
        "linocut relief print, gestural cuts, raw texture, stark contrast",
        "Victorian scientific illustration, fine cross-hatching, formal composition",
        "punk zine collage, cut-paste photocopied texture, rough edges",
        "etching aquatint, fine tonal gradients, atmospheric acid-bite texture",
        "stippling pointillism, dot density encodes shadow, obsessive detail",
    ],
    "filosofico": [
        "copper etching, scientific diagram linework, precise cross-hatching",
        "medical illustration ink, anatomical diagram style, technical precision",
        "Victorian scientific illustration, formal composition, fine detail",
        "risograph print grain, limited color duotone",
        "woodcut engraving, high contrast, bold conceptual cut lines",
        "technical blueprint linework, diagrammatic precision",
    ],
    "romantico": [
        "fine line etching, warm sepia ink wash, delicate crosshatch",
        "vintage fashion illustration line, sensual gestural linework",
        "soft risograph duotone, warm terracotta and wine palette",
        "botanical fine linework with organic curves",
        "watercolor wash with bleeding warm pigment",
        "art nouveau linework, flowing organic contour",
    ],
    "humor": [
        "bold flat vector, pop-art halftone dots, saturated color-block",
        "satirical editorial illustration, exaggerated gestural line",
        "screen print poster color-block, playful registration offset",
        "playful linocut, graphic collage disruption",
        "naive art flat shapes, bright color-block composition",
        "cartoon-adjacent bold outline with sophisticated color palette",
    ],
    "aventura": [
        "vintage expedition poster linework, engraved cartography style",
        "bold woodcut relief, dynamic diagonal composition",
        "engraved cartography style, ink wash with atmospheric depth",
        "Soviet constructivist poster, geometric flat shapes, dynamic diagonal",
        "risograph print with earth-tone duotone",
        "screen print, flat color separations, bold graphic silhouette",
    ],
    "melancolico": [
        "faded watercolor wash, worn analog photograph grain",
        "soft graphite shading, muted tonal gradient",
        "risograph print in muted grey/sepia/faded blue duotone",
        "etching aquatint, fine tonal gradients, atmospheric fade",
        "stippling pointillism, delicate dot density",
        "torn paper collage texture, worn edges",
    ],
    "luminoso": [
        "gouache painting texture, warm saturated color blocking",
        "watercolor wash, botanical fine linework, organic bleed",
        "papercut collage, layered flat color shapes",
        "flat vector illustration, warm palette, clean geometric shapes",
        "pastel risograph duotone, soft grain texture",
        "linocut relief print with warm color block ink",
    ],
    "neutral": [
        "screen print, flat color separations, registration mark aesthetic",
        "risograph print grain, limited color duotone",
        "clean vector linework, technical diagram precision",
        "Japanese woodblock print, bold outline, flat color areas",
        "brutalist graphic design, heavy geometric forms treated as shape",
        "Soviet constructivist poster, geometric flat shapes, dynamic diagonal",
    ],
}

_TENSIONS_BY_TONE: dict[str, list[str]] = {
    "oscuro": [
        "domesticidad vs violencia", "orden vs caos", "amor vs posesión",
        "cuerpo vs mente", "silencio vs grito", "visibilidad vs ocultamiento",
    ],
    "filosofico": [
        "conocimiento vs ignorancia", "libertad vs control", "individuo vs sistema",
        "pasado vs presente", "orden vs caos", "silencio vs grito",
    ],
    "romantico": [
        "deseo vs contención", "cercanía vs distancia", "entrega vs autonomía",
        "memoria vs presente", "palabra vs silencio",
    ],
    "humor": [
        "seriedad vs absurdo", "orden vs caos cotidiano", "expectativa vs realidad",
        "pequeñez vs grandilocuencia", "torpeza vs elegancia",
    ],
    "aventura": [
        "individuo vs naturaleza", "riesgo vs seguridad", "lo desconocido vs lo familiar",
        "libertad vs control", "movimiento vs quietud",
    ],
    "melancolico": [
        "memoria vs olvido", "presencia vs ausencia", "pasado vs presente",
        "lo dicho vs lo callado", "permanencia vs pérdida",
    ],
    "luminoso": [
        "curiosidad vs miedo", "individualidad vs pertenencia", "juego vs disciplina",
        "pequeñez vs mundo grande", "torpeza vs crecimiento",
    ],
    "neutral": [
        "individuo vs sistema", "pasado vs presente", "orden vs caos",
        "conocimiento vs ignorancia",
    ],
}


# ── Técnicas visuales base (sin texto, para Flux) — fallback si no hay tono ──

_VISUAL_TECHNIQUES = _TECHNIQUES_BY_TONE["neutral"]

_TENSION_ARCHETYPES = _TENSIONS_BY_TONE["neutral"]

_COMPOSITION_TEMPLATES = [
    "objeto solitario flotando en espacio vacío inmenso, 90% espacio negativo",
    "dos elementos en tensión visual directa, uno dominante, uno resistiendo",
    "figura fragmentada o incompleta, partes dispersas en el canvas",
    "objeto familiar con un detalle que no cuadra, casi imperceptible",
    "superposición de dos imágenes incompatibles, transparencia al 50%",
    "sección transversal o diagrama anatómico de algo que no debería diseccionarse",
    "objeto repetido en grid, uno diferente, rompiendo el patrón",
    "escala distorsionada, lo pequeño enorme, lo enorme diminuto",
    "perspectiva imposible, múltiples puntos de fuga contradictorios",
    "silueta reconocible rellena con textura de algo conceptualmente opuesto",
]


# ── Dataclasses ───────────────────────────────────────────────────────────────

@dataclass
class NarrativeSeed:
    """
    Combinación cruzada de elementos narrativos lista para alimentar generate_ideas().

    Cada seed representa una dirección creativa forzada — no una idea completa,
    sino el punto de partida que el LLM debe desarrollar artisticamente.
    """
    eje:               str          # tipo de cruce: "personaje×objeto", "frase×imagen", etc.
    elemento_a:        str          # primer elemento del cruce
    elemento_b:        str          # segundo elemento del cruce
    elemento_c:        str = ""     # tercer elemento opcional (tensión, técnica, etc.)
    tension:           str = ""     # conflicto o paradoja central
    tecnica_visual:    str = ""     # técnica de ilustración sugerida
    composicion:       str = ""     # template de composición espacial
    rareza_score:      float = 0.5  # 0=predecible, 1=inesperado
    visual_score:      float = 0.5  # 0=abstracto, 1=muy concreto/pintable
    fuente:            str = ""     # qué del análisis originó esto

    @property
    def score_total(self) -> float:
        """Puntuación combinada — prioriza lo raro y visualmente concreto."""
        return (self.rareza_score * 0.6) + (self.visual_score * 0.4)

    def to_directive(self) -> str:
        """
        Serializa la seed como directiva de diseño para el prompt del LLM.
        Formato compacto y orientado a imágenes — sin metáforas abstractas.
        """
        parts = [f"SEMILLA [{self.eje.upper()}]:"]
        parts.append(f"  Elemento A: {self.elemento_a}")
        parts.append(f"  Elemento B: {self.elemento_b}")
        if self.elemento_c:
            parts.append(f"  Elemento C: {self.elemento_c}")
        if self.tension:
            parts.append(f"  Tensión a explotar: {self.tension}")
        if self.tecnica_visual:
            parts.append(f"  Técnica visual: {self.tecnica_visual}")
        if self.composicion:
            parts.append(f"  Composición: {self.composicion}")
        parts.append(
            "  → Crea una idea de diseño que fusione estos elementos de forma inesperada. "
            "No ilustres el libro — usa estos elementos como material crudo para algo que "
            "nadie esperaría ver en una camiseta pero que no puede dejar de mirar."
        )
        return "\n".join(parts)


@dataclass
class NarrativeMatrix:
    """
    Construye la matriz completa de permutaciones narrativas de un BookAnalysis.

    Extrae elementos enriquecidos y genera combinaciones por 6 ejes distintos.
    Cada eje produce un tipo diferente de idea visual.
    """
    analysis: object  # BookAnalysis — evitamos import circular con type hint genérico

    # Elementos enriquecidos (se pueblan en build())
    _personajes:      list[dict]  = field(default_factory=list, init=False)
    _escenarios:      list[dict]  = field(default_factory=list, init=False)
    _objetos:         list[str]   = field(default_factory=list, init=False)
    _frases:          list[str]   = field(default_factory=list, init=False)
    _imagenes:        list[str]   = field(default_factory=list, init=False)
    _acciones:        list[str]   = field(default_factory=list, init=False)
    _simbolos:        list[str]   = field(default_factory=list, init=False)
    _tensiones:       list[str]   = field(default_factory=list, init=False)
    _temas:           list[str]   = field(default_factory=list, init=False)
    _mood:            str         = field(default="", init=False)
    _genero:          str         = field(default="", init=False)
    _web_trends:      list[str]   = field(default_factory=list, init=False)
    _tono:            str         = field(default="neutral", init=False)
    _techniques:      list[str]   = field(default_factory=list, init=False)
    _tension_pool:    list[str]   = field(default_factory=list, init=False)

    def _extract_elements(self) -> None:
        """Extrae y normaliza todos los elementos del BookAnalysis."""
        a = self.analysis

        self._personajes  = getattr(a, "personajes",       []) or []
        self._escenarios  = getattr(a, "escenarios",       []) or []
        self._frases      = getattr(a, "frases_iconicas",  []) or []
        self._imagenes    = getattr(a, "imagenes_iconicas", []) or []
        self._acciones    = getattr(a, "acciones",         []) or []
        self._simbolos    = getattr(a, "simbolos",         []) or []
        self._temas       = getattr(a, "temas",            []) or []
        self._mood        = getattr(a, "mood",             "") or ""
        self._genero      = getattr(a, "genero",           "") or ""

        # v59: pools de técnica visual y tensión según el tono REAL del libro
        # (calculado en analyze_book leyendo el libro completo) — antes se usaba
        # siempre el mismo pool oscuro/analógico sin importar el contenido.
        self._tono        = getattr(a, "tono_dominante", "") or "neutral"
        self._techniques  = _TECHNIQUES_BY_TONE.get(self._tono, _TECHNIQUES_BY_TONE["neutral"])
        self._tension_pool = _TENSIONS_BY_TONE.get(self._tono, _TENSIONS_BY_TONE["neutral"])

        # Extraer objetos físicos mencionados en personajes y situaciones
        self._objetos = self._mine_objects()

        # Tensiones derivadas de temas y mood
        self._tensiones = self._derive_tensions()

        # Tendencias de web_research si existen
        self._web_trends = self._extract_web_trends()

        logger.info(
            f"NarrativeMatrix extracción: "
            f"personajes={len(self._personajes)} escenarios={len(self._escenarios)} "
            f"frases={len(self._frases)} imagenes={len(self._imagenes)} "
            f"acciones={len(self._acciones)} simbolos={len(self._simbolos)} "
            f"objetos={len(self._objetos)} tensiones={len(self._tensiones)}"
        )

    def _mine_objects(self) -> list[str]:
        """
        Extrae objetos físicos concretos de personajes, situaciones y símbolos.
        Prioriza objetos con carga simbólica — no genéricos.
        """
        objects: list[str] = []

        # Objetos explícitos en símbolos
        for s in self._simbolos:
            if isinstance(s, str) and s.strip():
                objects.append(s.strip())

        # Extraer objetos mencionados en descripciones de personajes
        for p in self._personajes:
            if isinstance(p, dict):
                visual = p.get("visual", "") or ""
                desc   = p.get("descripcion", "") or ""
                # Buscar menciones de objetos físicos (heurística simple)
                for campo in [visual, desc]:
                    for fragment in campo.split(","):
                        fragment = fragment.strip()
                        if len(fragment) > 3 and len(fragment) < 60:
                            objects.append(fragment)

        # Deduplicar y limitar
        seen = set()
        result = []
        for obj in objects:
            key = obj[:30].lower()
            if key not in seen:
                seen.add(key)
                result.append(obj)

        return result[:12]

    def _derive_tensions(self) -> list[str]:
        """
        Deriva tensiones narrativas de los temas del análisis.
        Combina tensiones explícitas del análisis con arquetipos universales.
        """
        tensions: list[str] = []

        # Tensiones derivadas de pares de temas opuestos
        if len(self._temas) >= 2:
            for i, j in itertools.combinations(range(min(6, len(self._temas))), 2):
                tensions.append(f"{self._temas[i]} vs {self._temas[j]}")

        # Añadir arquetipos universales que no estén ya representados
        mood_lower  = self._mood.lower()
        genero_lower = self._genero.lower()

        for arch in self._tension_pool:
            # Solo añadir si es temáticamente relevante
            arch_words = arch.replace(" vs ", " ").split()
            if any(w in mood_lower + genero_lower + " ".join(self._temas).lower()
                   for w in arch_words[:2]):
                tensions.append(arch)

        # Siempre incluir al menos 3 tensiones base
        if len(tensions) < 3:
            tensions.extend(self._tension_pool[:3])

        # Deduplicar
        seen = set()
        result = []
        for t in tensions:
            key = t[:40].lower()
            if key not in seen:
                seen.add(key)
                result.append(t)

        return result[:10]

    def _extract_web_trends(self) -> list[str]:
        """Extrae tendencias visuales del web_research si está disponible."""
        web_research = getattr(self.analysis, "web_research", None)
        if not web_research or not isinstance(web_research, dict):
            return []

        trends: list[str] = []

        # referencias_viz tiene las más útiles para tendencias visuales
        for item in web_research.get("referencias_viz", [])[:4]:
            if isinstance(item, str) and item.strip():
                trends.append(item.strip()[:200])

        for item in web_research.get("arte_existente", [])[:3]:
            if isinstance(item, str) and item.strip():
                trends.append(item.strip()[:200])

        return trends[:6]

    # ── Generadores de semillas por eje ──────────────────────────────────────

    def _seeds_personaje_x_objeto(self) -> list[NarrativeSeed]:
        """
        Eje 1: Personaje × Objeto con carga simbólica
        El personaje NO está en el diseño — el objeto lleva su energía.
        La rareza sube cuando el objeto es inesperado para el personaje.
        """
        seeds = []
        tecnicas = self._techniques[:6]

        for p in self._personajes[:5]:
            nombre = p.get("nombre", "") if isinstance(p, dict) else str(p)
            visual = p.get("visual",  "") if isinstance(p, dict) else ""
            desc   = p.get("descripcion", "") if isinstance(p, dict) else ""

            for obj in self._objetos[:6]:
                if not nombre or not obj:
                    continue

                # Rareza: alta si el objeto no está relacionado con el personaje
                obj_in_desc = obj.lower()[:20] in (desc + visual).lower()
                rareza = 0.3 if obj_in_desc else 0.85

                tecnica = random.choice(tecnicas)
                comp    = random.choice(_COMPOSITION_TEMPLATES[:6])

                seeds.append(NarrativeSeed(
                    eje            = "personaje×objeto",
                    elemento_a     = f"{nombre}: {visual[:120]}" if visual else nombre,
                    elemento_b     = obj,
                    tension        = (self._tensiones[0] if self._tensiones else ""),
                    tecnica_visual = tecnica,
                    composicion    = comp,
                    rareza_score   = rareza,
                    visual_score   = 0.9,  # objetos físicos = muy pintable
                    fuente         = f"personaje '{nombre}' + símbolo '{obj[:40]}'",
                ))

        return seeds

    def _seeds_frase_x_imagen(self) -> list[NarrativeSeed]:
        """
        Eje 2: Frase icónica × Imagen icónica
        La frase NO aparece en el diseño como texto.
        El diseño es la visualización física de lo que la frase implica.
        """
        seeds = []

        for frase in self._frases[:5]:
            for imagen in self._imagenes[:4]:
                if not frase or not imagen:
                    continue

                tecnica = random.choice(self._techniques[3:9])
                comp    = random.choice(_COMPOSITION_TEMPLATES[3:])

                seeds.append(NarrativeSeed(
                    eje            = "frase×imagen",
                    elemento_a     = f"FRASE (no usar como texto, visualizar): «{frase[:200]}»",
                    elemento_b     = f"IMAGEN: {imagen[:200]}",
                    tension        = (random.choice(self._tensiones)
                                     if self._tensiones else ""),
                    tecnica_visual = tecnica,
                    composicion    = comp,
                    rareza_score   = 0.80,
                    visual_score   = 0.75,
                    fuente         = f"frase '{frase[:60]}' + imagen '{imagen[:60]}'",
                ))

        return seeds

    def _seeds_escenario_x_tension(self) -> list[NarrativeSeed]:
        """
        Eje 3: Escenario × Tensión narrativa
        El escenario es el contexto físico, la tensión es lo que ocurre en él
        que no debería ocurrir.
        """
        seeds = []

        for esc in self._escenarios[:4]:
            nombre_esc   = esc.get("nombre",    "") if isinstance(esc, dict) else str(esc)
            atmosfera    = esc.get("atmosfera", "") if isinstance(esc, dict) else ""

            for tension in self._tensiones[:5]:
                if not nombre_esc or not tension:
                    continue

                tecnica = random.choice(self._techniques[1:7])
                comp    = random.choice(_COMPOSITION_TEMPLATES[:5])

                seeds.append(NarrativeSeed(
                    eje            = "escenario×tensión",
                    elemento_a     = f"{nombre_esc}: {atmosfera[:150]}" if atmosfera else nombre_esc,
                    elemento_b     = tension,
                    tecnica_visual = tecnica,
                    composicion    = comp,
                    rareza_score   = 0.70,
                    visual_score   = 0.80,
                    fuente         = f"escenario '{nombre_esc[:40]}' × tensión '{tension[:40]}'",
                ))

        return seeds

    def _seeds_accion_x_tecnica(self) -> list[NarrativeSeed]:
        """
        Eje 4: Acción icónica del libro × Técnica visual específica
        El verbo se convierte en composición.
        """
        seeds = []

        for accion in self._acciones[:6]:
            if not accion:
                continue

            for tecnica in random.sample(self._techniques, min(3, len(self._techniques))):
                comp = random.choice(_COMPOSITION_TEMPLATES)

                seeds.append(NarrativeSeed(
                    eje            = "acción×técnica",
                    elemento_a     = f"Acción: {accion}",
                    elemento_b     = f"Objeto o cuerpo ejecutando esta acción",
                    elemento_c     = tecnica,
                    tecnica_visual = tecnica,
                    composicion    = comp,
                    rareza_score   = 0.65,
                    visual_score   = 0.85,
                    fuente         = f"acción '{accion[:60]}'",
                ))

        return seeds

    def _seeds_contraste_tematico(self) -> list[NarrativeSeed]:
        """
        Eje 5: Contraste temático central
        La paradoja del libro hecha objeto visual.
        Usa los temas más extremos del análisis.
        """
        seeds = []

        if len(self._temas) < 2:
            return seeds

        # Pares más extremos (primero y último)
        tema_a = self._temas[0]
        tema_b = self._temas[-1]

        for comp_template in _COMPOSITION_TEMPLATES[4:8]:
            for tecnica in random.sample(self._techniques, 2):
                seeds.append(NarrativeSeed(
                    eje            = "contraste_temático",
                    elemento_a     = tema_a,
                    elemento_b     = tema_b,
                    elemento_c     = self._mood[:200] if self._mood else "",
                    tension        = f"{tema_a} vs {tema_b}",
                    tecnica_visual = tecnica,
                    composicion    = comp_template,
                    rareza_score   = 0.75,
                    visual_score   = 0.60,
                    fuente         = f"contraste '{tema_a[:40]}' vs '{tema_b[:40]}'",
                ))

        return seeds

    def _seeds_simbolo_x_trend(self) -> list[NarrativeSeed]:
        """
        Eje 6: Símbolo del libro × Tendencia visual actual (de web_research)
        Conecta el universo del libro con lo que está pegando visualmente hoy.
        Si no hay web trends, usa técnicas visuales como segundo eje.
        """
        seeds = []
        segundo_eje = self._web_trends if self._web_trends else self._techniques[:4]

        for simbolo in self._simbolos[:5]:
            for trend in segundo_eje[:4]:
                if not simbolo or not trend:
                    continue

                comp = random.choice(_COMPOSITION_TEMPLATES)

                seeds.append(NarrativeSeed(
                    eje            = "símbolo×tendencia",
                    elemento_a     = f"Símbolo: {simbolo}",
                    elemento_b     = f"Estética visual de referencia: {trend[:200]}",
                    tecnica_visual = random.choice(self._techniques),
                    composicion    = comp,
                    rareza_score   = 0.90 if self._web_trends else 0.60,
                    visual_score   = 0.70,
                    fuente         = f"símbolo '{str(simbolo)[:40]}' × tendencia",
                ))

        return seeds

    # ── API pública ───────────────────────────────────────────────────────────

    def build(self, max_seeds: int = 20, seed: Optional[int] = None) -> list[NarrativeSeed]:
        """
        Construye y retorna las mejores N semillas de permutación.

        Args:
            max_seeds: Número máximo de semillas a retornar (default 20).
                       generate_ideas() usa ~15, así que 20 da margen.
            seed:      Semilla aleatoria para reproducibilidad (tests).

        Returns:
            Lista de NarrativeSeed ordenada por score_total descendente.
        """
        if seed is not None:
            random.seed(seed)

        self._extract_elements()

        all_seeds: list[NarrativeSeed] = []

        # Generar seeds por eje — cada eje aporta un tipo distinto de idea
        generators = [
            ("personaje×objeto",    self._seeds_personaje_x_objeto),
            ("frase×imagen",        self._seeds_frase_x_imagen),
            ("escenario×tensión",   self._seeds_escenario_x_tension),
            ("acción×técnica",      self._seeds_accion_x_tecnica),
            ("contraste_temático",  self._seeds_contraste_tematico),
            ("símbolo×tendencia",   self._seeds_simbolo_x_trend),
        ]

        for eje_name, generator in generators:
            try:
                eje_seeds = generator()
                all_seeds.extend(eje_seeds)
                logger.debug(f"  eje '{eje_name}': {len(eje_seeds)} semillas")
            except Exception as e:
                logger.warning(f"  eje '{eje_name}' falló (no crítico): {e}")

        if not all_seeds:
            logger.warning("NarrativeMatrix: sin semillas generadas — análisis insuficiente")
            return []

        # Ordenar por score_total descendente
        all_seeds.sort(key=lambda s: s.score_total, reverse=True)

        # Diversidad de ejes: asegurar que los primeros max_seeds cubran todos los ejes
        selected: list[NarrativeSeed] = []
        ejes_cubiertos: set[str] = set()
        restantes: list[NarrativeSeed] = []

        # Primera pasada: un representante de cada eje (el mejor de cada uno)
        for seed_item in all_seeds:
            if seed_item.eje not in ejes_cubiertos:
                selected.append(seed_item)
                ejes_cubiertos.add(seed_item.eje)
            else:
                restantes.append(seed_item)

        # Completar hasta max_seeds con los de mayor score
        for seed_item in restantes:
            if len(selected) >= max_seeds:
                break
            selected.append(seed_item)

        # Shuffle ligero para que no lleguen todos los del mismo eje seguidos
        # (preserva los top pero mezcla los de rango medio)
        top_n    = min(6, len(selected))
        top_part = selected[:top_n]
        rest_part = selected[top_n:]
        random.shuffle(rest_part)
        final = top_part + rest_part

        logger.info(
            f"NarrativeMatrix.build() → {len(final)} semillas "
            f"(de {len(all_seeds)} candidatas) "
            f"ejes={list(ejes_cubiertos)}"
        )

        return final[:max_seeds]

    def build_prompt_section(self, max_seeds: int = 15) -> str:
        """
        Construye la sección de semillas lista para inyectarse en el prompt
        de generate_ideas(). Cada semilla es una directiva de diseño.

        Returns:
            String formateado con las semillas, listo para concatenar al prompt.
            Vacío si no hay semillas suficientes.
        """
        seeds = self.build(max_seeds=max_seeds)

        if not seeds:
            return ""

        lines = [
            "━━━ SEMILLAS DE PERMUTACIÓN NARRATIVA (úsalas como punto de partida FORZADO) ━━━",
            "Cada semilla es una combinación cruzada de elementos del libro.",
            "NO ilustres la semilla literalmente — úsala como energía creativa para algo",
            "que nadie esperaría pero que tiene sentido una vez que lo ves.",
            "",
        ]

        for i, seed_item in enumerate(seeds, 1):
            lines.append(f"── Semilla {i} ──")
            lines.append(seed_item.to_directive())
            lines.append("")

        lines.append(
            "→ Cada idea generada debe anclar en al menos UNA semilla, aunque la transforme "
            "radicalmente. La semilla es el punto de partida, no la llegada."
        )

        return "\n".join(lines)
