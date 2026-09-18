"""
NarrativeCopyGenerator — Tech Pack output #3.

Genera el copy editorial de venta para cada diseño de BookMerch usando
el LLM local (Ollama) o, como fallback, el template del blueprint.

El Narrative Copy incluye:
    - headline:     Título de campaña corto (≤ 8 palabras)
    - tagline:      Subtítulo de producto (≤ 15 palabras)
    - body_copy:    Descripción editorial (2–3 frases, ~60 palabras)
    - hashtags:     Lista de hashtags para redes (5–8 tags)
    - size_guide:   Nota de guía de tallas (siempre en inglés + español)
    - care_label:   Instrucciones de lavado (ISO 6330 — para etiqueta de prenda)
    - pitch_line:   Frase de 1 línea para ficha de producto en Shopify/Tiendanube

Uso:
    gen = NarrativeCopyGenerator(ollama_url="http://ollama:11434")

    # Con blueprint del GenreRouter (recomendado)
    copy = await gen.generate(
        book_title    = "Dune",
        author        = "Frank Herbert",
        blueprint     = blueprint,      # DesignBlueprint
        color_profile = profile,        # ColorProfile (opcional, enriquece el copy)
        language      = "es",           # "es" | "en"
    )

    # Sin blueprint (fallback a template)
    copy = await gen.generate(book_title="Dune", author="Frank Herbert")

Integración en gpu_worker.py:
    Llamar después de ColorProfileGenerator, antes de update_result().
    El copy se guarda en design_repo.update_result_narrative().
    Si el LLM falla, se usa el template de fallback (no crítico).
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Optional, TYPE_CHECKING

if TYPE_CHECKING:
    from core.use_cases.color_profile import ColorProfile
    from core.domain.design_blueprint import DesignBlueprint


# ── Tipos de resultado ────────────────────────────────────────────────────────

@dataclass
class NarrativeCopy:
    """
    Copy editorial completo de un diseño BookMerch.

    Todos los campos son strings listos para copiar-pegar
    en Shopify, fichas de fábrica o posts de Instagram.
    """
    # Textos de venta
    headline:    str = ""   # "The Architecture of Power"
    tagline:     str = ""   # "Where science meets prophecy."
    body_copy:   str = ""   # 2–3 frases de descripción editorial
    pitch_line:  str = ""   # 1 línea para ficha Shopify

    # Social
    hashtags:    list[str] = field(default_factory=list)

    # Producción (siempre en ambos idiomas)
    size_guide:  str = "XS–3XL / Unisex. Consulta la guía de tallas en la web."
    care_label:  str = (
        "Machine wash cold 30°C · Do not bleach · Tumble dry low · "
        "Warm iron inside out · Do not dry clean\n"
        "Lavar a máquina frío 30°C · No usar blanqueador · Secadora baja temperatura · "
        "Planchar al revés temperatura media · No limpiar en seco"
    )

    # Metadatos
    language:    str = "es"
    generated_by: str = "template"  # "llm" | "template"

    @property
    def shopify_description(self) -> str:
        """Descripción lista para el campo de descripción de Shopify/Tiendanube."""
        return f"{self.body_copy}\n\n{self.size_guide}"

    @property
    def instagram_caption(self) -> str:
        """Caption listo para Instagram."""
        tags = " ".join(self.hashtags)
        return f"{self.headline}\n\n{self.tagline}\n\n{tags}"


# ── Prompts del LLM ───────────────────────────────────────────────────────────

_SYSTEM_ES = """\
Eres copywriter de moda editorial especializado en merchandise literario. 
Tu estilo: conciso, contracultural, evocador. Nunca uses adjetivos vacíos como "increíble" o "maravilloso".
Responde ÚNICAMENTE con un objeto JSON válido, sin texto adicional, sin comillas de código markdown."""

_SYSTEM_EN = """\
You are an editorial fashion copywriter specializing in literary merchandise.
Your style: concise, countercultural, evocative. Never use empty adjectives like "amazing" or "wonderful".
Respond ONLY with a valid JSON object, no additional text, no markdown code fences."""

def _build_prompt(
    book_title: str,
    author: str,
    blueprint: Optional["DesignBlueprint"],
    color_profile: Optional["ColorProfile"],
    language: str,
) -> str:
    """Construye el prompt de usuario para el LLM."""

    # Contexto del blueprint
    bp_context = ""
    if blueprint:
        bp_context = (
            f"\nBloque literario: {blueprint.block_label}"
            f"\nSubgénero: {blueprint.subgenre}"
            f"\nTono visual: {blueprint.visual_tone.value if blueprint.visual_tone else 'unknown'}"
        )
        if hasattr(blueprint, "to_prompt_context"):
            bp_context += f"\n{blueprint.to_prompt_context()}"

    # Contexto de colores
    color_context = ""
    if color_profile and color_profile.primary:
        p = color_profile.primary
        s = color_profile.secondary
        color_context = (
            f"\nColor primario: {p.pantone_code} ({p.hex})"
            + (f"\nColor secundario: {s.pantone_code} ({s.hex})" if s else "")
        )

    if language == "es":
        schema = """{
  "headline": "...",
  "tagline": "...",
  "body_copy": "...",
  "pitch_line": "...",
  "hashtags": ["#tag1", "#tag2", "#tag3", "#tag4", "#tag5"]
}"""
        return f"""Libro: "{book_title}" — {author}{bp_context}{color_context}

Genera el copy editorial en español para una camiseta de este libro.

Requisitos:
- headline: ≤ 8 palabras. Evocador, no literal. Puede ser en inglés si el libro es anglosajón.
- tagline: ≤ 15 palabras. Subtítulo que conecte libro + prenda.
- body_copy: 2–3 frases, ~60 palabras. Tono editorial/cultural, no publicitario.
- pitch_line: 1 frase ≤ 20 palabras para ficha de producto en tienda online.
- hashtags: 5–8 hashtags en español e inglés mezclados, relevantes para moda + literatura.

Responde SOLO con este JSON (sin texto adicional):
{schema}"""
    else:
        schema = """{
  "headline": "...",
  "tagline": "...",
  "body_copy": "...",
  "pitch_line": "...",
  "hashtags": ["#tag1", "#tag2", "#tag3", "#tag4", "#tag5"]
}"""
        return f"""Book: "{book_title}" — {author}{bp_context}{color_context}

Generate editorial copy in English for a t-shirt inspired by this book.

Requirements:
- headline: ≤ 8 words. Evocative, not literal.
- tagline: ≤ 15 words. Subtitle connecting book + garment.
- body_copy: 2–3 sentences, ~60 words. Editorial/cultural tone, not ad-speak.
- pitch_line: 1 sentence ≤ 20 words for an online store product listing.
- hashtags: 5–8 hashtags mixing English and relevant language for fashion + literature.

Respond ONLY with this JSON (no additional text):
{schema}"""


# ── Fallback templates por bloque literario ───────────────────────────────────

_FALLBACK_TEMPLATES = {
    "A": {  # Ciencias / Ensayo
        "es": {
            "headline":   "The Weight of Evidence",
            "tagline":    "Para los que leen el mundo con rigor.",
            "body_copy":  (
                "Algunos libros no se terminan. Se habitan. Esta prenda lleva "
                "la densidad visual de las ideas que cambiaron tu forma de ver. "
                "Algodón pesado. Impresión DTG de alta resolución."
            ),
            "pitch_line": "Camiseta editorial inspirada en la literatura científica y el ensayo.",
            "hashtags":   ["#BookMerch", "#LiteraturaVisual", "#ReadersOfInstagram",
                          "#EnsayoLiterario", "#ScienceBooks", "#MerchandiseLiterario"],
        },
        "en": {
            "headline":   "The Weight of Evidence",
            "tagline":    "For those who read the world with rigor.",
            "body_copy":  (
                "Some books don't end. They stay. This garment carries the visual density "
                "of ideas that changed how you see. Heavy cotton. High-res DTG print."
            ),
            "pitch_line": "Editorial t-shirt inspired by scientific literature and essay writing.",
            "hashtags":   ["#BookMerch", "#LiteraryFashion", "#ReadersOfInstagram",
                          "#ScienceBooks", "#EssayLiterature", "#LitMerch"],
        },
    },
    "B": {  # Filosofía / Política
        "es": {
            "headline":   "Against the Grain",
            "tagline":    "Llevar un argumento encima.",
            "body_copy":  (
                "Las ideas que cuestionan el orden también cuestionan la ropa. "
                "Este diseño es un fragmento visual de esa conversación. "
                "Pecho: 35cm. Tinta: serigrafía de 4 capas."
            ),
            "pitch_line": "Camiseta de filosofía y pensamiento crítico — edición BookMerch.",
            "hashtags":   ["#BookMerch", "#Filosofía", "#PensadorFashion", "#CriticalTheory",
                          "#LiteraturaVisual", "#PhilosophyMerch"],
        },
        "en": {
            "headline":   "Against the Grain",
            "tagline":    "Wearing an argument.",
            "body_copy":  (
                "Ideas that question the order also question the clothes. "
                "This design is a visual fragment of that conversation. "
                "Chest print: 35cm. 4-layer DTG ink."
            ),
            "pitch_line": "Philosophy and critical thought t-shirt — BookMerch edition.",
            "hashtags":   ["#BookMerch", "#PhilosophyMerch", "#CriticalTheory",
                          "#LiteraryFashion", "#ThinkingFashion", "#LitMerch"],
        },
    },
    "C": {  # Ficción / Narrativa
        "es": {
            "headline":   "Carry the Story",
            "tagline":    "Lo que no se puede contar, se lleva puesto.",
            "body_copy":  (
                "Algunos mundos no caben en palabras. Esta prenda intenta capturar "
                "lo que sentiste al cerrar el libro. Diseño monocromático. "
                "Algodón 180g. DTG de alta resolución."
            ),
            "pitch_line": "Camiseta literaria de ficción — diseño inspirado en narrativa y worldbuilding.",
            "hashtags":   ["#BookMerch", "#FicciónLiteraria", "#ReadersOfInstagram",
                          "#LitMerch", "#FictionBooks", "#MerchandiseLiterario"],
        },
        "en": {
            "headline":   "Carry the Story",
            "tagline":    "What can't be told, gets worn.",
            "body_copy":  (
                "Some worlds don't fit into words. This garment tries to capture "
                "what you felt when you closed the book. Monochrome design. "
                "180g cotton. High-res DTG."
            ),
            "pitch_line": "Literary fiction t-shirt — design inspired by narrative and worldbuilding.",
            "hashtags":   ["#BookMerch", "#LiteraryFashion", "#ReadersOfInstagram",
                          "#LitMerch", "#FictionBooks", "#BookwormStyle"],
        },
    },
    "D": {  # Romance / Drama
        "es": {
            "headline":   "Soft Power",
            "tagline":    "La prenda que lleva lo que no dijiste.",
            "body_copy":  (
                "Hay libros que te dejan diferente. Esta camiseta lleva esa diferencia "
                "en forma de textura visual y color apagado. Para los que leen despacio. "
                "Fit unisex. Lavado a 30°C."
            ),
            "pitch_line": "Camiseta de romance literario y drama — edición BookMerch.",
            "hashtags":   ["#BookMerch", "#RomanceLiterario", "#LitMerch",
                          "#SlowReaders", "#LiteraturaVisual", "#DramaBooks"],
        },
        "en": {
            "headline":   "Soft Power",
            "tagline":    "The garment that wears what you didn't say.",
            "body_copy":  (
                "Some books leave you different. This t-shirt carries that difference "
                "as visual texture and muted color. For those who read slowly. "
                "Unisex fit. Wash at 30°C."
            ),
            "pitch_line": "Literary romance and drama t-shirt — BookMerch edition.",
            "hashtags":   ["#BookMerch", "#LiteraryRomance", "#LitMerch",
                          "#SlowReaders", "#LiteraryFashion", "#DramaBooks"],
        },
    },
    "E": {  # Especial / Clásicos
        "es": {
            "headline":   "Printed Heritage",
            "tagline":    "Un clásico que se lleva encima.",
            "body_copy":  (
                "Los libros que sobreviven generaciones merecen más que una reseña. "
                "Diseño editorial de archivo, tintas de alta durabilidad. "
                "Serigrafía de producción. Limitado."
            ),
            "pitch_line": "Camiseta de clásico literario — diseño de archivo, edición limitada BookMerch.",
            "hashtags":   ["#BookMerch", "#ClásicosLiterarios", "#LitMerch",
                          "#ClassicBooks", "#LiteraryHeritage", "#EdiciónLimitada"],
        },
        "en": {
            "headline":   "Printed Heritage",
            "tagline":    "A classic you can wear.",
            "body_copy":  (
                "Books that survive generations deserve more than a review. "
                "Archival editorial design, high-durability inks. "
                "Screen print production. Limited edition."
            ),
            "pitch_line": "Classic literature t-shirt — archival design, limited edition BookMerch.",
            "hashtags":   ["#BookMerch", "#ClassicBooks", "#LitMerch",
                          "#LiteraryHeritage", "#LimitedEdition", "#ClassicLit"],
        },
    },
}

_FALLBACK_DEFAULT_BLOCK = "C"


def _get_fallback(
    book_title: str,
    author: str,
    blueprint: Optional["DesignBlueprint"],
    language: str,
) -> NarrativeCopy:
    """Genera el copy de fallback usando los templates por bloque."""
    block = "C"
    if blueprint:
        block = getattr(blueprint.block, "value", "C")
        if isinstance(block, str) and len(block) > 1:
            block = block[0].upper()

    templates = _FALLBACK_TEMPLATES.get(block, _FALLBACK_TEMPLATES[_FALLBACK_DEFAULT_BLOCK])
    tmpl = templates.get(language, templates.get("es", {}))

    # Personalizar con el título del libro
    headline = tmpl.get("headline", book_title)
    tagline  = tmpl.get("tagline", f"Inspired by {author}.")
    body     = tmpl.get("body_copy", f"A design inspired by \"{book_title}\" by {author}.")
    pitch    = tmpl.get("pitch_line", f"Literary t-shirt inspired by {book_title}.")
    tags     = tmpl.get("hashtags", ["#BookMerch", "#LitMerch"])

    # Añadir hashtag del autor y libro
    safe_author = re.sub(r"[^a-zA-Z0-9]", "", author)
    safe_title  = re.sub(r"[^a-zA-Z0-9]", "", book_title)
    tags = tags[:6] + [f"#{safe_author}", f"#{safe_title}"]

    return NarrativeCopy(
        headline     = headline,
        tagline      = tagline,
        body_copy    = body,
        pitch_line   = pitch,
        hashtags     = tags,
        language     = language,
        generated_by = "template",
    )


# ── NarrativeCopyGenerator ────────────────────────────────────────────────────

class NarrativeCopyGenerator:
    """
    Genera el Narrative Copy del Tech Pack.

    Intenta generarlo con el LLM local (Ollama). Si falla, usa templates.
    Para no bloquear el pipeline, siempre retorna algo.

    Uso en gpu_worker.py:
        # Instanciar una vez al inicio (como LayerCompositor)
        _copy_gen = NarrativeCopyGenerator(ollama_url=OLLAMA_URL)

        # En handle_generate(), después del compositor:
        narrative = await _copy_gen.generate(
            book_title    = design.idea.book_title,
            author        = design.idea.author,
            blueprint     = blueprint,
            color_profile = color_profile,   # del ColorProfileGenerator
            language      = "es",
        )
        c.design_repo.update_result_narrative(design_id, narrative.to_dict())
    """

    def __init__(
        self,
        ollama_url: str = "http://ollama:11434",
        model: str = "llama3.1:8b",
        timeout: float = 45.0,
        use_llm: bool = True,
    ):
        self.ollama_url = ollama_url.rstrip("/")
        self.model      = model
        self.timeout    = timeout
        self.use_llm    = use_llm

    async def generate(
        self,
        book_title:    str,
        author:        str,
        blueprint:     Optional["DesignBlueprint"] = None,
        color_profile: Optional["ColorProfile"]    = None,
        language:      str = "es",
    ) -> NarrativeCopy:
        """
        Genera el Narrative Copy del diseño.

        Nunca lanza excepciones — en caso de error del LLM retorna el fallback.
        """
        if self.use_llm:
            try:
                return await self._generate_with_llm(
                    book_title, author, blueprint, color_profile, language
                )
            except Exception:
                pass

        return _get_fallback(book_title, author, blueprint, language)

    async def _generate_with_llm(
        self,
        book_title:    str,
        author:        str,
        blueprint:     Optional["DesignBlueprint"],
        color_profile: Optional["ColorProfile"],
        language:      str,
    ) -> NarrativeCopy:
        """Llama a Ollama y parsea la respuesta JSON."""
        import httpx

        system = _SYSTEM_ES if language == "es" else _SYSTEM_EN
        user   = _build_prompt(book_title, author, blueprint, color_profile, language)

        payload = {
            "model":  self.model,
            "stream": False,
            "messages": [
                {"role": "system",  "content": system},
                {"role": "user",    "content": user},
            ],
            "options": {
                "temperature": 0.7,
                "top_p":       0.9,
                "num_predict": 400,
            },
        }

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                f"{self.ollama_url}/api/chat",
                json=payload,
            )
            resp.raise_for_status()

        data    = resp.json()
        content = data["message"]["content"].strip()

        # Limpiar posibles markdown fences
        content = re.sub(r"^```(?:json)?\s*", "", content)
        content = re.sub(r"\s*```$",           "", content)
        content = content.strip()

        parsed = json.loads(content)

        return NarrativeCopy(
            headline     = parsed.get("headline",   ""),
            tagline      = parsed.get("tagline",    ""),
            body_copy    = parsed.get("body_copy",  ""),
            pitch_line   = parsed.get("pitch_line", ""),
            hashtags     = parsed.get("hashtags",   []),
            language     = language,
            generated_by = "llm",
        )

    def generate_sync(
        self,
        book_title:    str,
        author:        str,
        blueprint:     Optional["DesignBlueprint"] = None,
        color_profile: Optional["ColorProfile"]    = None,
        language:      str = "es",
    ) -> NarrativeCopy:
        """
        Versión síncrona de generate() para contextos no-async.
        Usa templates directamente (no llama al LLM).
        """
        return _get_fallback(book_title, author, blueprint, language)
