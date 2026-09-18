"""
Web Research Module — MADWAYS
==============================
Enriquece el análisis de un libro con contexto cultural real obtenido de internet
antes de generar ideas de diseño. Sin API key — usa DuckDuckGo Search.

Qué busca:
  1. Análisis y reseñas críticas del libro
  2. Contexto cultural del autor y la época
  3. Arte y merch existente (para NO repetirlo)
  4. Portadas iconicas / ediciones de culto

El research se cachea junto con el BookAnalysis en PostgreSQL, por lo que
solo se ejecuta una vez por libro. Cada llamada posterior sale de caché.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger("web_research")

# ── Constantes ────────────────────────────────────────────────────────────────
MAX_RESULTS_PER_QUERY = 5      # resultados por query — suficientes, no ruidosos
MAX_BODY_CHARS        = 400    # chars de snippet por resultado
SEARCH_TIMEOUT_SECS   = 18     # timeout global para todas las búsquedas en paralelo
DDGS_TIMEOUT_SECS     = 8      # timeout por query individual


@dataclass
class BookResearch:
    """Contexto cultural real del libro, obtenido de internet."""
    titulo:           str
    autor:            str
    critica_cultural:  list[str] = field(default_factory=list)  # reseñas/análisis crítico
    contexto_autor:    list[str] = field(default_factory=list)  # vida, época, influencias
    arte_existente:    list[str] = field(default_factory=list)  # adaptaciones, merch, portadas
    referencias_viz:   list[str] = field(default_factory=list)  # artistas/estilos que lo trabajaron
    tendencias_diseno: list[str] = field(default_factory=list)  # FIX v58: tendencias actuales de diseño aplicadas al género
    errores:           list[str] = field(default_factory=list)  # queries que fallaron (no crítico)

    def to_prompt_section(self) -> str:
        """
        Serializa el research en una sección legible para el prompt de Ollama.
        Solo incluye secciones que tienen contenido.
        """
        lines: list[str] = ["━━━ CONTEXTO CULTURAL REAL (investigado en internet) ━━━"]

        if self.critica_cultural:
            lines.append("\n📚 ANÁLISIS CRÍTICO Y RECEPCIÓN:")
            for item in self.critica_cultural[:4]:
                lines.append(f"  • {item}")

        if self.contexto_autor:
            lines.append("\n🧭 CONTEXTO DEL AUTOR Y ÉPOCA:")
            for item in self.contexto_autor[:4]:
                lines.append(f"  • {item}")

        if self.arte_existente:
            lines.append("\n🎨 ARTE Y ADAPTACIONES EXISTENTES (para diferenciarse):")
            for item in self.arte_existente[:4]:
                lines.append(f"  • {item}")

        if self.referencias_viz:
            lines.append("\n🖼 REFERENCIAS VISUALES Y ESTÉTICAS:")
            for item in self.referencias_viz[:4]:
                lines.append(f"  • {item}")

        # FIX v58: sección de tendencias de diseño actuales
        if self.tendencias_diseno:
            lines.append("\n🔥 TENDENCIAS DE DISEÑO ACTUALES (aplica al artwork):")
            for item in self.tendencias_diseno[:4]:
                lines.append(f"  • {item}")

        if not any([self.critica_cultural, self.contexto_autor,
                    self.arte_existente, self.referencias_viz, self.tendencias_diseno]):
            return ""  # No agregar sección vacía al prompt

        lines.append("\n→ Usa este contexto para que las ideas sean culturalmente precisas "
                     "y visualmente distintas a lo que ya existe.")
        return "\n".join(lines)

    def is_empty(self) -> bool:
        return not any([self.critica_cultural, self.contexto_autor,
                        self.arte_existente, self.referencias_viz,
                        self.tendencias_diseno])  # FIX v58

    def to_dict(self) -> dict:
        return {
            "titulo":            self.titulo,
            "autor":             self.autor,
            "critica_cultural":  self.critica_cultural,
            "contexto_autor":    self.contexto_autor,
            "arte_existente":    self.arte_existente,
            "referencias_viz":   self.referencias_viz,
            "tendencias_diseno": self.tendencias_diseno,   # FIX v58
            "errores":           self.errores,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "BookResearch":
        return cls(
            titulo=d.get("titulo", ""),
            autor=d.get("autor", ""),
            critica_cultural=d.get("critica_cultural", []),
            contexto_autor=d.get("contexto_autor", []),
            arte_existente=d.get("arte_existente", []),
            referencias_viz=d.get("referencias_viz", []),
            tendencias_diseno=d.get("tendencias_diseno", []),  # FIX v58
            errores=d.get("errores", []),
        )


# ── Motor de búsqueda ────────────────────────────────────────────────────────

def _ddgs_search_sync(query: str, max_results: int = MAX_RESULTS_PER_QUERY) -> list[dict]:
    """
    Búsqueda DuckDuckGo síncrona. Se ejecuta en un thread pool para no bloquear
    el event loop del worker.
    """
    try:
        from duckduckgo_search import DDGS
        with DDGS(timeout=DDGS_TIMEOUT_SECS) as ddgs:
            results = list(ddgs.text(query, max_results=max_results))
        return results
    except ImportError:
        logger.error("duckduckgo-search no instalado — añadir al requirements.txt")
        return []
    except Exception as e:
        logger.warning(f"DuckDuckGo search falló para '{query[:60]}': {e}")
        return []


def _extract_snippets(results: list[dict], max_chars: int = MAX_BODY_CHARS) -> list[str]:
    """Extrae snippets limpios de los resultados de DuckDuckGo."""
    snippets = []
    for r in results:
        body = (r.get("body") or r.get("snippet") or "").strip()
        title = (r.get("title") or "").strip()
        if not body and not title:
            continue
        # Combinar título + cuerpo, truncar
        text = f"{title}: {body}" if title and body else (title or body)
        if len(text) > max_chars:
            text = text[:max_chars].rsplit(" ", 1)[0] + "…"
        snippets.append(text)
    return snippets


async def _search_async(query: str, max_results: int = MAX_RESULTS_PER_QUERY) -> list[str]:
    """Wrapper async — corre DuckDuckGo en thread pool para no bloquear."""
    loop = asyncio.get_running_loop()
    results = await loop.run_in_executor(
        None, _ddgs_search_sync, query, max_results
    )
    return _extract_snippets(results)


# ── API pública ───────────────────────────────────────────────────────────────

async def research_book(titulo: str, autor: str,
                         genero: str = "", epoca: str = "") -> BookResearch:
    """
    Ejecuta 4 búsquedas en paralelo sobre el libro y retorna un BookResearch.

    Se usa `asyncio.gather` con `return_exceptions=True` para que el fallo de
    una búsqueda no cancele las demás — el research es best-effort.

    Args:
        titulo:  Título del libro (del BookAnalysis)
        autor:   Autor del libro
        genero:  Género literario (opcional, mejora precisión)
        epoca:   Época/período (opcional)

    Returns:
        BookResearch con snippets de internet, o BookResearch vacío si todo falla.
    """
    research = BookResearch(titulo=titulo, autor=autor)

    # Construir queries contextualizadas
    book_ref    = f'"{titulo}" {autor}' if autor else f'"{titulo}"'
    context_ref = f"{genero} {epoca}".strip()

    queries = {
        "critica_cultural": (
            f"{book_ref} análisis literario significado cultural temas",
            f"{book_ref} literary analysis themes symbolism",
        ),
        "contexto_autor": (
            f"{autor} author biography influences philosophy style",
            f'{autor} "{titulo}" context historical period',
        ),
        "arte_existente": (
            f"{book_ref} book cover art illustration design editions",
            f"{book_ref} fan art merchandise apparel poster",
        ),
        "referencias_viz": (
            f"{book_ref} visual art aesthetic graphic design inspired",
            f"{titulo} {context_ref} illustration style references artists".strip(),
        ),
        # FIX v58: búsquedas de tendencias de diseño actuales aplicadas al género
        # Estas queries enriquecen el creative brief con tendencias visuales reales
        # que el LLM puede aplicar al generar ideas para este libro específico.
        "tendencias_diseno": (
            f"{context_ref} graphic design trends apparel 2025 2026 streetwear aesthetic".strip(),
            f"{genero} book inspired t-shirt graphic design illustration style trending",
        ),
    }

    # Ejecutar todas las queries en paralelo con timeout global
    all_tasks = []
    task_map  = []  # (campo, query_index) para reconstituir

    for campo, qs in queries.items():
        for q in qs:
            all_tasks.append(_search_async(q))
            task_map.append(campo)

    logger.info(f"Web research: {len(all_tasks)} búsquedas en paralelo para '{titulo}'")
    t0 = time.monotonic()

    try:
        raw_results = await asyncio.wait_for(
            asyncio.gather(*all_tasks, return_exceptions=True),
            timeout=SEARCH_TIMEOUT_SECS,
        )
    except asyncio.TimeoutError:
        logger.warning(f"Web research timeout ({SEARCH_TIMEOUT_SECS}s) — usando resultados parciales")
        raw_results = [[] for _ in all_tasks]

    elapsed = time.monotonic() - t0
    total_snippets = 0

    # Asignar resultados al campo correcto — deduplicar por contenido
    seen: set[str] = set()
    field_accum: dict[str, list[str]] = {k: [] for k in queries}

    for i, result in enumerate(raw_results):
        campo = task_map[i]
        if isinstance(result, Exception):
            research.errores.append(f"{campo}: {str(result)[:80]}")
            continue
        if not isinstance(result, list):
            continue
        for snippet in result:
            key = snippet[:80]  # dedup por inicio del snippet
            if key not in seen:
                seen.add(key)
                field_accum[campo].append(snippet)
                total_snippets += 1

    # Tomar los mejores N por campo (las búsquedas están ordenadas por relevancia)
    research.critica_cultural  = field_accum["critica_cultural"][:5]
    research.contexto_autor    = field_accum["contexto_autor"][:5]
    research.arte_existente    = field_accum["arte_existente"][:5]
    research.referencias_viz   = field_accum["referencias_viz"][:5]
    research.tendencias_diseno = field_accum.get("tendencias_diseno", [])[:5]  # FIX v58

    logger.info(
        f"Web research completado en {elapsed:.1f}s — "
        f"{total_snippets} snippets únicos  "
        f"critica={len(research.critica_cultural)}  "
        f"autor={len(research.contexto_autor)}  "
        f"arte={len(research.arte_existente)}  "
        f"viz={len(research.referencias_viz)}"
    )
    if research.errores:
        logger.warning(f"  Errores no críticos: {research.errores}")

    return research


# ── Research de tendencias de diseño en tiempo real ──────────────────────────

async def research_design_trends(genero: str, temas: list[str], mood: str = "") -> dict:
    """
    FIX v58: Busca tendencias actuales de diseño gráfico y composición
    aplicables al tipo de libro analizado. Se llama después de research_book
    para enriquecer el creative brief con tendencias visuales reales de 2025-2026.

    Retorna un dict con secciones listas para inyectar en el prompt del LLM.

    Args:
        genero: género literario del libro
        temas:  lista de temas principales
        mood:   mood del libro (oscuro, romántico, filosófico, etc.)

    Returns:
        dict con keys: estilos_graficos, composicion_tendencias, paletas_tendencia, raw_snippets
    """
    def _s2(v) -> str:
        if isinstance(v, dict):
            return str(v.get("nombre") or v.get("name") or next(iter(v.values()), ""))
        return str(v) if v is not None else ""
    temas_safe2 = [_s2(t) for t in (temas or [])]
    temas_str  = ", ".join(temas_safe2[:4]) if temas_safe2 else ""
    mood_lower = mood.lower()
    gen_lower  = genero.lower()

    # Determinar estética dominante para queries más precisas
    estetica = "editorial dark"
    if any(w in gen_lower + mood_lower for w in ["romance", "coquette", "soft"]):
        estetica = "coquette ethereal romantic"
    elif any(w in gen_lower + mood_lower for w in ["sci-fi", "cyberpunk", "tech", "futur"]):
        estetica = "cyberpunk techwear futuristic"
    elif any(w in gen_lower + mood_lower for w in ["horror", "gore", "dark", "oscuro", "terror"]):
        estetica = "dark academia gothic occult"
    elif any(w in gen_lower + mood_lower for w in ["filosof", "ensayo", "política", "poder"]):
        estetica = "brutalist editorial conceptual"
    elif any(w in gen_lower + mood_lower for w in ["clásic", "históric", "vintage", "siglo"]):
        estetica = "vintage engraving classical editorial"
    elif any(w in gen_lower + mood_lower for w in ["aventura", "fantasia", "magia", "mito"]):
        estetica = "fantasy illustration epic"

    queries = [
        f"{estetica} t-shirt graphic design trends 2025 2026 streetwear apparel",
        f"{genero} inspired graphic tee illustration style composition 2025",
        f"book merch literary apparel design best selling illustration techniques 2025",
        f"t-shirt composition rules visual hierarchy placement golden ratio graphic design",
        f"{estetica} color palette apparel design 2026 trending",
    ]

    logger.info(f"research_design_trends: {len(queries)} queries — estética='{estetica}'")
    t0 = time.monotonic()

    tasks = [_search_async(q, max_results=4) for q in queries]
    try:
        results = await asyncio.wait_for(
            asyncio.gather(*tasks, return_exceptions=True),
            timeout=SEARCH_TIMEOUT_SECS,
        )
    except asyncio.TimeoutError:
        logger.warning("research_design_trends: timeout — usando resultados parciales")
        results = [[] for _ in tasks]

    all_snippets = []
    seen: set[str] = set()
    for result in results:
        if isinstance(result, list):
            for s in result:
                key = s[:80]
                if key not in seen:
                    seen.add(key)
                    all_snippets.append(s)

    elapsed = time.monotonic() - t0
    logger.info(f"research_design_trends: {len(all_snippets)} snippets en {elapsed:.1f}s")

    # Clasificar snippets por categoría
    estilos:     list[str] = []
    composicion: list[str] = []
    paletas:     list[str] = []
    otros:       list[str] = []

    composition_kw = ["composition", "placement", "hierarchy", "golden ratio", "rule of thirds",
                      "visual weight", "proportion", "layout", "positioning", "balance"]
    palette_kw     = ["color", "palette", "tone", "hue", "earthy", "neon", "monochromatic",
                      "neutral", "bold", "pastel", "metallic"]
    style_kw       = ["illustration", "engraving", "woodcut", "risograph", "vintage", "minimal",
                      "brutalist", "gothic", "etching", "linocut", "screen print", "halftone",
                      "stippling", "ink wash", "vector", "distressed"]

    for s in all_snippets:
        s_lower = s.lower()
        if any(k in s_lower for k in composition_kw):
            composicion.append(s)
        elif any(k in s_lower for k in palette_kw):
            paletas.append(s)
        elif any(k in s_lower for k in style_kw):
            estilos.append(s)
        else:
            otros.append(s)

    return {
        "estetica_detectada": estetica,
        "estilos_graficos":   estilos[:4],
        "composicion":        composicion[:4],
        "paletas":            paletas[:3],
        "otros":              otros[:3],
        "raw_snippets":       all_snippets[:12],
        "to_prompt": _format_trends_for_prompt(estetica, estilos, composicion, paletas),
    }


def _format_trends_for_prompt(estetica: str, estilos: list, composicion: list, paletas: list) -> str:
    """
    Formatea los resultados de tendencias en una sección legible para el prompt del LLM.
    FIX v58: sección concisa — evita saturar el contexto del LLM.
    """
    if not any([estilos, composicion, paletas]):
        return ""

    lines = [f"━━━ TENDENCIAS DE DISEÑO ACTUALES 2025-2026 (aplica al artwork) ━━━"]
    lines.append(f"Estética detectada para este libro: {estetica}")

    if estilos:
        lines.append("\n🎨 ESTILOS DE ILUSTRACIÓN EN TENDENCIA:")
        for s in estilos[:3]:
            lines.append(f"  • {s[:200]}")

    if composicion:
        lines.append("\n📐 PRINCIPIOS DE COMPOSICIÓN ACTUALES:")
        for s in composicion[:3]:
            lines.append(f"  • {s[:200]}")

    if paletas:
        lines.append("\n🎨 PALETAS EN TENDENCIA:")
        for s in paletas[:2]:
            lines.append(f"  • {s[:150]}")

    lines.append("\n→ Aplica estas tendencias al artwork SOLO si son coherentes con el tono del libro.")
    return "\n".join(lines)


# ── Research en tiempo real para generate_ideas ──────────────────────────────

async def research_visual_references(
    titulo: str,
    autor: str,
    temas: list[str],
    genero: str,
    mood: str,
    simbolos: list[str],
) -> str:
    """
    v58: Búsqueda en internet justo antes de generate_ideas.
    Encuentra referencias visuales CONCRETAS — artistas, movimientos, técnicas —
    que el LLM puede usar para anclar las ideas en estéticas reales en lugar de
    genéricos visuales.

    Retorna una sección de texto lista para inyectar en el prompt de Ollama.
    Se llama en el worker justo antes de c.llm.generate_ideas().
    """
    # v58.8 FIX: temas/simbolos pueden ser dicts — conversión defensiva
    def _sv(v) -> str:
        if isinstance(v, dict):
            return str(v.get("nombre") or v.get("name") or next(iter(v.values()), ""))
        return str(v) if v is not None else ""
    temas_safe3   = [_sv(t) for t in (temas or [])]
    simbolos_safe3 = [_sv(s) for s in (simbolos or [])]
    temas_str     = ", ".join(temas_safe3[:4]) if temas_safe3 else ""
    simbolos_str  = ", ".join(simbolos_safe3[:3]) if simbolos_safe3 else ""
    mood_lower    = mood.lower()
    gen_lower     = genero.lower()

    # Queries orientadas a encontrar referencias visuales concretas y útiles
    queries = [
        # Artistas e ilustradores que trabajaron temas similares
        f"{genero} {temas_str} illustration artists graphic design references",
        # Movimientos artísticos relacionados con el mood del libro
        f"{mood} literary aesthetic art movement graphic style apparel",
        # Referencias específicas del libro/autor (portadas icónicas, adaptaciones)
        f'"{titulo}" "{autor}" visual art graphic design illustration',
        # Técnicas de ilustración en tendencia para ese género
        f"{genero} book graphic tshirt best illustration technique 2025",
    ]
    if simbolos_str:
        queries.append(f"{simbolos_str} symbol illustration graphic art style")

    logger.info(f"research_visual_references: {len(queries)} queries para '{titulo}'")
    t0 = time.monotonic()

    tasks = [_search_async(q, max_results=3) for q in queries]
    try:
        results = await asyncio.wait_for(
            asyncio.gather(*tasks, return_exceptions=True),
            timeout=15,
        )
    except asyncio.TimeoutError:
        logger.warning("research_visual_references: timeout — continuando sin referencias")
        return ""

    snippets = []
    seen: set[str] = set()
    for r in results:
        if isinstance(r, list):
            for s in r:
                k = s[:60]
                if k not in seen:
                    seen.add(k)
                    snippets.append(s)

    elapsed = time.monotonic() - t0
    logger.info(f"research_visual_references: {len(snippets)} snippets en {elapsed:.1f}s")

    if not snippets:
        return ""

    # v58.3 — Gemini Teacher: evaluar si estos snippets son útiles o ruido SEO.
    # Background, non-blocking — no retrasa el research actual, mejora el siguiente.
    try:
        from infrastructure.gemini import get_teacher as _get_gt_research
        _gt_research = _get_gt_research()
        if _gt_research:
            asyncio.create_task(_gt_research.evaluate_and_teach_research(
                research_type = "visual_references",
                snippets      = snippets,
                genero        = genero,
                queries_used  = queries,
            ))
    except Exception as _gtr_err:
        logger.debug(f"GeminiTeacher research evaluation setup falló (no crítico): {_gtr_err}")

    lines = ["━━━ REFERENCIAS VISUALES REALES (investigadas ahora en internet) ━━━",
             "Usa estas referencias como ANCLAS ESTÉTICAS — no como descripción literal.",
             "Extrae técnicas de ilustración, artistas, movimientos y aplícalos a este libro:"]
    for s in snippets[:8]:
        lines.append(f"  • {s[:220]}")
    lines.append("→ Cita artistas o movimientos específicos en las ideas cuando sean relevantes.")

    # v58.3: inyectar criterios de research aprendidos de Gemini, si existen
    try:
        from infrastructure.gemini import get_teacher as _get_gt_rf
        _gt_rf = _get_gt_rf()
        _research_shots = _gt_rf.get_research_few_shots("visual_references", genero) if _gt_rf else ""
        if _research_shots:
            lines.append(_research_shots)
    except Exception:
        pass

    return "\n".join(lines)


# ── Research en tiempo real para refine_prompt ───────────────────────────────

async def research_flux_techniques(
    idea_nombre: str,
    idea_tipo: str,
    idea_descripcion: str,
    estilo: str,
    genero: str,
) -> str:
    """
    v58: Búsqueda en internet justo antes de refine_prompt.
    Encuentra técnicas concretas de prompting para Flux específicas para
    el tipo de artwork detectado. El LLM recibe instrucciones de prompting
    reales en lugar de depender solo de su entrenamiento.

    Retorna una sección de texto lista para inyectar en el prompt de refine_prompt.
    Se llama en el worker justo antes de c.llm.refine_prompt().
    """
    tipo_lower = idea_tipo.lower()

    # Determinar técnica de ilustración más adecuada para buscar
    tecnica = "graphic illustration"
    if any(w in tipo_lower for w in ["grabado", "engraving", "linocut", "woodcut", "xilograf"]):
        tecnica = "woodcut engraving linocut illustration"
    elif any(w in tipo_lower for w in ["retrato", "portrait", "personaje", "character"]):
        tecnica = "portrait illustration etching stippling"
    elif any(w in tipo_lower for w in ["símbolo", "symbol", "icon", "minimal"]):
        tecnica = "minimalist symbol icon screen print"
    elif any(w in tipo_lower for w in ["tipograf", "typography", "text", "letra"]):
        tecnica = "brutalist editorial typography graphic"
    elif any(w in tipo_lower for w in ["anatom", "medical", "diagram", "scientific"]):
        tecnica = "medical illustration anatomy vintage lithograph"
    elif any(w in tipo_lower for w in ["collage", "mixed", "cutout"]):
        tecnica = "risograph collage mixed media print"
    elif any(w in tipo_lower for w in ["oscuro", "dark", "horror", "gótico", "gothic"]):
        tecnica = "dark gothic illustration woodcut horror"
    elif any(w in tipo_lower for w in ["abstract", "geometric", "pattern"]):
        tecnica = "geometric abstract screen print halftone"

    queries = [
        # Técnica específica de ilustración para este tipo
        f"flux image generation prompt {tecnica} t-shirt apparel graphic best results",
        # Cómo escribir prompts de Flux para este estilo
        f"flux ai {estilo} illustration prompt tips high quality apparel graphic",
        # Artistas de referencia para anclar el estilo
        f"{tecnica} apparel graphic design artists references 2024 2025",
        # Composición específica para el tipo de gráfico
        f"{idea_tipo} graphic tshirt composition hierarchy visual design best practices",
    ]

    logger.info(f"research_flux_techniques: {len(queries)} queries — tipo='{idea_tipo}' técnica='{tecnica}'")
    t0 = time.monotonic()

    tasks = [_search_async(q, max_results=3) for q in queries]
    try:
        results = await asyncio.wait_for(
            asyncio.gather(*tasks, return_exceptions=True),
            timeout=15,
        )
    except asyncio.TimeoutError:
        logger.warning("research_flux_techniques: timeout — continuando sin técnicas")
        return ""

    snippets = []
    seen: set[str] = set()
    for r in results:
        if isinstance(r, list):
            for s in r:
                k = s[:60]
                if k not in seen:
                    seen.add(k)
                    snippets.append(s)

    elapsed = time.monotonic() - t0
    logger.info(f"research_flux_techniques: {len(snippets)} snippets en {elapsed:.1f}s")

    if not snippets:
        return ""

    # v58.3 — Gemini Teacher: evaluar utilidad de los snippets, background non-blocking
    try:
        from infrastructure.gemini import get_teacher as _get_gt_ft
        _gt_ft = _get_gt_ft()
        if _gt_ft:
            asyncio.create_task(_gt_ft.evaluate_and_teach_research(
                research_type = "flux_techniques",
                snippets      = snippets,
                genero        = idea_tipo,  # se indexa por tipo de gráfico aquí
                queries_used  = queries,
            ))
    except Exception as _gtft_err:
        logger.debug(f"GeminiTeacher research evaluation setup falló (no crítico): {_gtft_err}")

    lines = [
        f"━━━ TÉCNICAS DE ILUSTRACIÓN Y PROMPTING PARA FLUX (investigadas ahora) ━━━",
        f"Tipo de gráfico: {idea_tipo} | Técnica base: {tecnica}",
        f"Idea: {idea_nombre} — {idea_descripcion[:100]}",
        "Aplica lo siguiente al construir el prompt de Flux:",
    ]
    for s in snippets[:6]:
        lines.append(f"  • {s[:220]}")
    lines.append("→ Usa técnicas concretas (etching, risograph, linocut...) nunca 'illustration style' genérico.")

    # v58.3: criterios de research aprendidos previamente, si existen
    try:
        from infrastructure.gemini import get_teacher as _get_gt_ft2
        _gt_ft2 = _get_gt_ft2()
        _rf_shots = _gt_ft2.get_research_few_shots("flux_techniques", idea_tipo) if _gt_ft2 else ""
        if _rf_shots:
            lines.append(_rf_shots)
    except Exception:
        pass

    return "\n".join(lines)
