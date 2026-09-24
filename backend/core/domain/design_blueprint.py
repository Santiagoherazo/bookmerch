"""
DesignBlueprint — Entidad de dominio central de la Matriz Dinámica de Géneros.

v57: Mejoras de composición y producción:
  - PrintZone: tabla de zonas anatómicas reales de la prenda con dimensiones en cm.
  - NarrativeDiptych: doctrina front+back como sistema narrativo coherente.
  - GarmentColorContext: color de tela como variable que ajusta la paleta.
  - TypographyDirective: sistema tipográfico por CompositionMode.
  - NegativeSpaceRatio: ratio de espacio negativo recomendado por modo.
  - Referentes de marca por bloque literario (anchor_references).

Flujo:
  BookAnalysis → GenreRouter → DesignBlueprint → {refine_prompt, LayerCompositor, TechPack}

Bloques literarios (A–E):
  A — Ciencias / Ensayo / Divulgación
  B — Filosofía / Pensamiento / Política / Sociedad
  C — Ficción / Narrativa (incluyendo Terror, Sci-Fi, Fantasía)
  D — Romance / Lírica / Drama / Poesía
  E — Formatos Especiales (Clásicos, Cómics, Ilustrados, Infantil/YA)
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


# ── Enums ─────────────────────────────────────────────────────────────────────

class LiteraryBlock(str, Enum):
    """Los 5 bloques de la Matriz Dinámica de Géneros."""
    A_SCIENCES   = "A"   # Ciencias, ensayo, divulgación
    B_PHILOSOPHY = "B"   # Filosofía, política, sociedad
    C_FICTION    = "C"   # Ficción, terror, sci-fi, fantasía
    D_ROMANCE    = "D"   # Romance, lírica, poesía, drama
    E_SPECIAL    = "E"   # Clásicos, infantil, cómic, formato especial


class VisualTone(str, Enum):
    """Tono visual del diseño según el bloque y subgénero."""
    TECHNICAL    = "technical"    # Diagramático, preciso, blueprint
    PROPAGANDIST = "propagandist" # Serigrafía de protesta, offset político
    DARK_HEAVY   = "dark_heavy"   # Oscuro, denso, grabado renacent. / noir
    CHAOTIC      = "chaotic"      # Fragmentado, collage, distópico
    EPIC         = "epic"         # Cinemático, heroico, épico
    ROMANTIC     = "romantic"     # Difuminado, acuarela, soft grain
    LYRICAL      = "lyrical"      # Tipográfico, minimalista, elegante
    ARCHIVAL     = "archival"     # Papel envejecido, archivo editorial
    PLAYFUL      = "playful"      # Colorido, ilustración, juvenil


class CompositionMode(str, Enum):
    """
    Modo de composición del diseño — define la arquitectura visual de la pieza.

    CENTERED_ICON   : Gráfico único centrado, fondo limpio. Clásico.
    TEXT_OVER_ART   : Tipografía grande encima/detrás del gráfico. (Ej: DRIFTING)
    ART_BLEEDS_TEXT : El arte emerge/rompe desde dentro del texto. (Ej: ángel entre letras)
    FULL_BLEED      : La ilustración cubre toda la prenda sin márgenes. (Ej: vikingo)
    SPLIT_DIPTYCH   : Dos elementos en tensión visual, divididos espacialmente.
    EDITORIAL_STAMP : Tipografía editorial dominante, arte como elemento secundario.
    """
    CENTERED_ICON   = "centered_icon"
    TEXT_OVER_ART   = "text_over_art"
    ART_BLEEDS_TEXT = "art_bleeds_text"
    FULL_BLEED      = "full_bleed"
    SPLIT_DIPTYCH   = "split_diptych"
    EDITORIAL_STAMP = "editorial_stamp"


class GarmentColor(str, Enum):
    """
    Color base de la prenda — afecta decisiones de paleta y contraste.
    El sistema ajusta palette_hint según este valor.
    """
    BLACK       = "black"       # Tela negra — blanco como color más poderoso
    WHITE       = "white"       # Tela blanca — máxima libertad de paleta
    DARK_NAVY   = "dark_navy"   # Azul oscuro — paletas frías funcionan mejor
    GRAY        = "gray"        # Gris — contraste neutro, paletas monocromáticas
    NATURAL     = "natural"     # Crudo/beige — paletas tierra y sepia
    CUSTOM      = "custom"      # Color personalizado — palette_hint definida manualmente


# ── PrintZone ─────────────────────────────────────────────────────────────────

@dataclass
class PrintZone:
    """
    Zona anatómica de impresión en la prenda.

    Codifica la posición real del arte sobre la prenda con:
    - Dimensiones reales en cm (ancho x alto)
    - Referencia anatómica (distancia desde cuello/hombro)
    - Peso visual percibido (0.0–1.0) — cuánto impacto tiene esta zona
    - Uso recomendado por tipo de contenido

    Zonas disponibles:
      chest_center      : Pecho central — zona hero principal
      chest_left_pocket : Pecho alto izquierdo — logo/símbolo pequeño
      full_back         : Espalda completa — narrativa, texto, arte grande
      back_upper        : Espalda alta (entre hombros) — secundario
      sleeve_left       : Manga izquierda — detalle insider
      collar_back       : Debajo del cuello espalda — sello editorial (DataBlock)
      full_front        : Frente completo — arte full bleed
    """
    zone_id:           str    # identificador único
    label:             str    # nombre legible
    width_cm:          float  # ancho del área imprimible
    height_cm:         float  # alto del área imprimible
    ref_from_neck_cm:  float  # distancia desde la base del cuello
    visual_weight:     float  # 0.0–1.0 — impacto visual percibido
    recommended_for:   str    # qué tipo de contenido va aquí
    composition_notes: str    # instrucciones específicas de composición para esta zona

    def area_cm2(self) -> float:
        return self.width_cm * self.height_cm

    def to_prompt_directive(self) -> str:
        """Genera directiva de posición para el prompt de Flux/LLM."""
        return (
            f"Zona de impresión: {self.label} ({self.width_cm}×{self.height_cm} cm). "
            f"{self.composition_notes}"
        )

    def to_dict(self) -> dict:
        return {
            "zone_id":           self.zone_id,
            "label":             self.label,
            "width_cm":          self.width_cm,
            "height_cm":         self.height_cm,
            "ref_from_neck_cm":  self.ref_from_neck_cm,
            "visual_weight":     self.visual_weight,
            "recommended_for":   self.recommended_for,
            "composition_notes": self.composition_notes,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "PrintZone":
        return cls(**d)


# ── Tabla de zonas reales ──────────────────────────────────────────────────────

PRINT_ZONES: dict[str, PrintZone] = {
    "chest_center": PrintZone(
        zone_id="chest_center",
        label="Pecho central",
        width_cm=30.0, height_cm=30.0,
        ref_from_neck_cm=8.0,
        visual_weight=1.0,
        recommended_for="Gráfico hero, símbolo central, composición dominante",
        composition_notes=(
            "El sujeto debe ocupar 60–75% del área. Dejar al menos 15% de margen "
            "en todos los bordes. En talla S el área percibida se reduce ~20% — "
            "diseñar para que el gráfico sea legible desde 3m de distancia. "
            "La línea de hombros crea un límite visual natural en la parte superior."
        ),
    ),
    "chest_left_pocket": PrintZone(
        zone_id="chest_left_pocket",
        label="Pecho alto izquierdo (pocket)",
        width_cm=8.0, height_cm=8.0,
        ref_from_neck_cm=6.0,
        visual_weight=0.4,
        recommended_for="Logo, símbolo pequeño, sello editorial, fecha/número de edición",
        composition_notes=(
            "Zona de máximo 8×8 cm — solo formas simples, sin texto menor a 7mm. "
            "Funciona mejor con una sola forma geométrica o un logotipo limpio. "
            "Frecuentemente acompañada de arte grande en espalda (sistema díptico)."
        ),
    ),
    "full_back": PrintZone(
        zone_id="full_back",
        label="Espalda completa",
        width_cm=35.0, height_cm=45.0,
        ref_from_neck_cm=5.0,
        visual_weight=0.9,
        recommended_for="Narrativa extensa, texto como arte, ilustración épica, manifesto",
        composition_notes=(
            "La zona más generosa. Permite tipografía grande, bloques de texto, "
            "composiciones complejas. El espectador la ve desde atrás — diseñar para "
            "impacto a distancia media (1.5–2m). La columna vertebral divide visualmente "
            "el espacio en dos mitades — usarla como eje de simetría o romperla deliberadamente."
        ),
    ),
    "back_upper": PrintZone(
        zone_id="back_upper",
        label="Espalda alta (entre hombros)",
        width_cm=25.0, height_cm=12.0,
        ref_from_neck_cm=4.0,
        visual_weight=0.5,
        recommended_for="Texto secundario, nombre de colección, subtítulo, año",
        composition_notes=(
            "Zona horizontal estrecha. Ideal para texto en una línea o dos. "
            "Lettering con tracking amplio lee bien aquí. "
            "Combinada con arte en pecho crea un sistema frente/espalda equilibrado."
        ),
    ),
    "sleeve_left": PrintZone(
        zone_id="sleeve_left",
        label="Manga izquierda",
        width_cm=6.0, height_cm=18.0,
        ref_from_neck_cm=0.0,
        visual_weight=0.3,
        recommended_for="Texto vertical, número de edición, símbolo insider, código",
        composition_notes=(
            "Zona vertical estrecha — solo texto rotado 90° o símbolo muy simple. "
            "Máximo 3–4 palabras en vertical. El detalle que solo ves al estrechar la mano "
            "— alto valor para coleccionistas y fans del libro."
        ),
    ),
    "collar_back": PrintZone(
        zone_id="collar_back",
        label="Debajo del cuello (espalda)",
        width_cm=10.0, height_cm=4.0,
        ref_from_neck_cm=1.5,
        visual_weight=0.2,
        recommended_for="DataBlock editorial: título, autor, año, colección",
        composition_notes=(
            "Zona para el sello editorial discreto. Texto mínimo, fuente monospace o serif. "
            "El equivalente al pie de imprenta de un libro. "
            "Siempre presente en prendas MADWAYS como firma de colección."
        ),
    ),
    "full_front": PrintZone(
        zone_id="full_front",
        label="Frente completo (full bleed)",
        width_cm=35.0, height_cm=50.0,
        ref_from_neck_cm=3.0,
        visual_weight=1.0,
        recommended_for="Arte full bleed, ilustración épica que cubre toda la prenda",
        composition_notes=(
            "Sin márgenes neutros — el arte es la prenda. "
            "La costura lateral y la costura del hombro son bordes del canvas. "
            "Diseñar a 300 DPI mínimo. El cuello crea una interrupción visual en la parte superior — "
            "los elementos narrativos más importantes deben estar entre el cuello y el ombligo."
        ),
    ),
    # FASE 3: banda baja sobre el dobladillo del frente. Landmark desde la base
    # del cuello hacia abajo (NUNCA desde el dobladillo — varía con la talla).
    "hem_bottom": PrintZone(
        zone_id="hem_bottom",
        label="Bajo (hem, frente)",
        width_cm=32.0, height_cm=10.0,
        ref_from_neck_cm=42.0,
        visual_weight=0.4,
        recommended_for="Frase de borde, código de edición, línea de colección",
        composition_notes=(
            "Banda horizontal próxima al dobladillo inferior del frente. "
            "Referencia desde la base del cuello (42 cm) con margen de costura 2 cm "
            "sobre el hem. Texto o motivo en una sola línea de gran tamaño; "
            "equivale al pie de página de un libro."
        ),
    ),
}


# ── NarrativeDiptych ──────────────────────────────────────────────────────────

@dataclass
class NarrativeDiptych:
    """
    Doctrina de diseño front+back como sistema narrativo coherente.

    Define cómo las dos caras de la prenda cuentan una historia unificada.
    Patterns probados de merch de alto impacto:

      TENSION_RESOLUTION : Frente = tensión/pregunta, Espalda = resolución/respuesta
      SYMBOL_MANIFESTO   : Frente = símbolo solo, Espalda = texto/manifesto completo
      ICON_CONTEXT       : Frente = icono misterioso, Espalda = contexto literario
      OUTSIDE_INSIDE     : Frente = exterior del mundo del libro, Espalda = interior
      QUOTE_IMAGE        : Frente = imagen, Espalda = la cita que la explica
      SINGLE_FACE        : Solo una cara — no hay narrativa díptica (diseño simple)
    """
    pattern:        str   # uno de los patterns arriba
    front_concept:  str   # descripción del concepto del frente
    back_concept:   str   # descripción del concepto de la espalda
    narrative_link: str   # cómo se conectan narrativamente ambas caras
    active:         bool  = True  # si usar el sistema díptico o solo una cara

    def to_prompt_directive(self) -> str:
        if not self.active or self.pattern == "SINGLE_FACE":
            return ""
        return (
            f"\n\nSISTEMA NARRATIVO FRENTE+ESPALDA ({self.pattern}):\n"
            f"FRENTE: {self.front_concept}\n"
            f"ESPALDA: {self.back_concept}\n"
            f"Conexión narrativa: {self.narrative_link}\n"
            f"Ambas caras son una sola pieza — el diseño no está completo sin leer las dos."
        )

    def to_dict(self) -> dict:
        return {
            "pattern":        self.pattern,
            "front_concept":  self.front_concept,
            "back_concept":   self.back_concept,
            "narrative_link": self.narrative_link,
            "active":         self.active,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "NarrativeDiptych":
        return cls(
            pattern        = d.get("pattern",        "SINGLE_FACE"),
            front_concept  = d.get("front_concept",  ""),
            back_concept   = d.get("back_concept",   ""),
            narrative_link = d.get("narrative_link", ""),
            active         = d.get("active",         True),
        )


# ── TypographyDirective ───────────────────────────────────────────────────────

@dataclass
class TypographyDirective:
    """
    Sistema tipográfico específico por CompositionMode.

    Encapsula las decisiones tipográficas óptimas para cada arquitectura visual:
    - weight: condensed heavy / extended light / distressed brush / monospace
    - tracking: tight (-0.05em) / normal (0) / wide (+0.15em) / very wide (+0.3em)
    - size_ratio: relación tamaño tipografía vs ilustración (0.0–1.0)
    - placement: dónde va el texto en la composición
    - avoid: qué evitar en tipografía para este modo
    """
    weight:      str    # peso/estilo tipográfico
    tracking:    str    # interletraje
    size_ratio:  float  # proporción texto vs gráfico (0.0 = sin texto, 1.0 = solo texto)
    placement:   str    # posición del texto en la composición
    avoid:       str    # lo que destruye esta composición tipográficamente
    example_ref: str    # referencia de marca/artista que lo hace bien

    def to_prompt_directive(self) -> str:
        if self.size_ratio == 0.0:
            return "Sin tipografía en esta composición — arte puro."
        return (
            f"Tipografía: {self.weight}, tracking {self.tracking}, "
            f"ocupa ~{int(self.size_ratio * 100)}% del área visual. "
            f"Posición: {self.placement}. "
            f"Evitar: {self.avoid}."
        )

    def to_dict(self) -> dict:
        return {
            "weight":      self.weight,
            "tracking":    self.tracking,
            "size_ratio":  self.size_ratio,
            "placement":   self.placement,
            "avoid":       self.avoid,
            "example_ref": self.example_ref,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "TypographyDirective":
        return cls(
            weight      = d.get("weight",      "condensed heavy"),
            tracking    = d.get("tracking",    "normal"),
            size_ratio  = float(d.get("size_ratio", 0.0)),
            placement   = d.get("placement",   "centrado"),
            avoid       = d.get("avoid",       ""),
            example_ref = d.get("example_ref", ""),
        )


# ── Tablas de tipografía por CompositionMode ──────────────────────────────────

TYPOGRAPHY_BY_MODE: dict[CompositionMode, TypographyDirective] = {
    CompositionMode.CENTERED_ICON: TypographyDirective(
        weight      = "sin tipografía o mínima auxiliar",
        tracking    = "wide (+0.15em)",
        size_ratio  = 0.1,
        placement   = "debajo del gráfico, centrada, texto muy pequeño",
        avoid       = "texto grande que compita con el ícono central",
        example_ref = "Supreme Box Logo — el gráfico es el 100%, el texto es el sello",
    ),
    CompositionMode.TEXT_OVER_ART: TypographyDirective(
        weight      = "condensed heavy o ultra-bold, peso extremo",
        tracking    = "tight (-0.02em a 0)",
        size_ratio  = 0.65,
        placement   = "ocupa 60-70% del canvas, el gráfico se integra DENTRO del texto",
        avoid       = "fuentes ligeras o con serif clásico — se pierden sobre el arte",
        example_ref = "Stüssy World Tour, Vetements logotype tees",
    ),
    CompositionMode.ART_BLEEDS_TEXT: TypographyDirective(
        weight      = "distressed, brush stroke, o fuente con textura degradada",
        tracking    = "normal a wide",
        size_ratio  = 0.4,
        placement   = "texto como base estructural — el arte rompe y sangra SOBRE él",
        avoid       = "fuentes limpias sin textura — el efecto dripping/crack necesita textura",
        example_ref = "Affliction, Killstar, Alexander McQueen memorial tees",
    ),
    CompositionMode.FULL_BLEED: TypographyDirective(
        weight      = "sin tipografía o integrada como elemento del arte",
        tracking    = "very wide (+0.3em) si hay texto",
        size_ratio  = 0.0,
        placement   = "si hay texto, flotando en zona de aire del arte (esquina o borde)",
        avoid       = "texto centrado que compita con la ilustración épica",
        example_ref = "Rick Owens graphic tees, Undercover AW collections",
    ),
    CompositionMode.SPLIT_DIPTYCH: TypographyDirective(
        weight      = "cada mitad con su propia tipografía — contraste deliberado",
        tracking    = "normal en una mitad, wide en la otra",
        size_ratio  = 0.35,
        placement   = "texto en una mitad, arte en la otra — división clara de espacio",
        avoid       = "mismo tratamiento tipográfico en ambas mitades — elimina la tensión",
        example_ref = "Raf Simons spring collections, Peter Saville para New Order",
    ),
    CompositionMode.EDITORIAL_STAMP: TypographyDirective(
        weight      = "light o regular con tracking muy amplio — sofisticado, aireado",
        tracking    = "very wide (+0.25em a +0.4em)",
        size_ratio  = 0.7,
        placement   = "tipografía dominante en 60-70% del canvas, arte como elemento discreto abajo",
        avoid       = "fuentes condensed o distressed — rompen la elegancia editorial",
        example_ref = "Paloma Wool, COS collaborations, Comme des Garçons SHIRT",
    ),
}


# ── Negative Space Ratios por CompositionMode ─────────────────────────────────

NEGATIVE_SPACE_BY_MODE: dict[CompositionMode, dict] = {
    CompositionMode.CENTERED_ICON:   {"min": 0.30, "ideal": 0.40, "max": 0.60,
                                       "note": "El aire alrededor del ícono es parte del diseño — no llenarlo."},
    CompositionMode.TEXT_OVER_ART:   {"min": 0.10, "ideal": 0.20, "max": 0.30,
                                       "note": "Composición densa por definición — el texto y el arte llenan el espacio."},
    CompositionMode.ART_BLEEDS_TEXT: {"min": 0.15, "ideal": 0.25, "max": 0.35,
                                       "note": "Algo de tensión requiere espacio para respirar entre los elementos."},
    CompositionMode.FULL_BLEED:      {"min": 0.00, "ideal": 0.05, "max": 0.15,
                                       "note": "El arte ES la prenda — cero margen neutro."},
    CompositionMode.SPLIT_DIPTYCH:   {"min": 0.15, "ideal": 0.25, "max": 0.40,
                                       "note": "La división visual necesita espacio — la línea de tensión debe ser visible."},
    CompositionMode.EDITORIAL_STAMP: {"min": 0.35, "ideal": 0.50, "max": 0.65,
                                       "note": "El espacio negativo ES el lujo en este modo — es lo que lo diferencia del merch barato."},
}


# ── Referentes de marca por bloque literario ──────────────────────────────────

BLOCK_ANCHOR_REFERENCES: dict[LiteraryBlock, dict] = {
    LiteraryBlock.A_SCIENCES: {
        "brands":  ["Braindead", "Brain Dead x Carhartt", "Periodic Elements"],
        "artists": ["Edward Tufte (infografía como arte)", "scientific illustration siglo XIX"],
        "prompt_anchor": "like a page from a Victorian scientific journal reprinted as streetwear",
    },
    LiteraryBlock.B_PHILOSOPHY: {
        "brands":  ["Obey/Shepard Fairey", "Anti-Flag merch", "Cali Thornhill DeWitt"],
        "artists": ["Rodchenko", "El Lissitzky", "Barbara Kruger"],
        "prompt_anchor": "like a protest poster designed by a philosophy professor who studied at the Bauhaus",
    },
    LiteraryBlock.C_FICTION: {
        "brands":  ["Killstar", "Alexander McQueen gothic", "Undercover Scab"],
        "artists": ["Harry Clarke illustrations", "Gustave Doré engravings", "Virgil Finlay"],
        "prompt_anchor": "like a woodblock print from a forbidden 18th century chapbook",
    },
    LiteraryBlock.D_ROMANCE: {
        "brands":  ["Paloma Wool", "Reformation graphic", "Baserange"],
        "artists": ["Aubrey Beardsley line art", "Klimt pattern distilled", "botanical illustration"],
        "prompt_anchor": "like an art nouveau illustration that belongs in a private poetry collection",
    },
    LiteraryBlock.E_SPECIAL: {
        "brands":  ["Dover Publications merch", "Penguin Books editorial", "Taschen tees"],
        "artists": ["Gustave Doré", "John Tenniel (Alice)", "Walter Crane"],
        "prompt_anchor": "like a page from a rare illustrated edition reprinted with contemporary restraint",
    },
}


# ── GarmentColorContext ───────────────────────────────────────────────────────

@dataclass
class GarmentColorContext:
    """
    Color de tela como variable activa en las decisiones de paleta y contraste.

    El color de la tela no es neutro — afecta profundamente cómo se percibe el diseño:
    - Tela negra: el blanco pasa a ser el color más poderoso y raro de la paleta
    - Tela blanca: libertad total pero el negro es el único contraste puro
    - Tela natural/beige: las paletas tierra y sepia son naturales, los colores vivos chocan
    """
    garment_color: GarmentColor = GarmentColor.BLACK
    custom_hex:    str          = ""   # solo si garment_color == CUSTOM

    def get_palette_rules(self) -> str:
        """Genera reglas de paleta según el color de tela."""
        rules = {
            GarmentColor.BLACK: (
                "Tela NEGRA. El blanco es el color más poderoso — úsalo con sparingly (máximo 30% del diseño). "
                "Evitar colores oscuros que se pierdan en la tela. "
                "Regla de contraste: mínimo 60% de diferencia de luminosidad entre tela y diseño. "
                "Paleta recomendada: blanco + un acento (rojo, dorado, cyan) + tela negra como tercer color."
            ),
            GarmentColor.WHITE: (
                "Tela BLANCA. El negro da el contraste máximo — ancla de la composición. "
                "Los colores pasteles se pierden sobre blanco — usar saturación al menos 60%. "
                "Regla: el diseño necesita al menos un elemento muy oscuro para que la composición no flote. "
                "Paleta recomendada: negro + uno o dos acentos saturados."
            ),
            GarmentColor.DARK_NAVY: (
                "Tela AZUL OSCURO. Paletas frías (cyan, blanco, plata) funcionan naturalmente. "
                "Los rojos y amarillos generan contraste fuerte y llamativo. "
                "El negro casi desaparece — evitar negros sólidos en el diseño. "
                "Regla: tratar el navy como si fuera negro pero con libertad de usar azules medios."
            ),
            GarmentColor.GRAY: (
                "Tela GRIS. Contraste neutro — las paletas monocromáticas funcionan perfectamente. "
                "El negro y el blanco tienen el mismo peso visual sobre gris. "
                "Los colores saturados destacan más sobre gris que sobre negro o blanco. "
                "Regla: evitar grises en el diseño que se fundan con la tela."
            ),
            GarmentColor.NATURAL: (
                "Tela NATURAL/CRUDO. Las paletas tierra, sepia y oxidados son nativas a este fondo. "
                "El negro sobre natural tiene un look vintage/artesanal muy específico. "
                "Los colores vivos (rojo, azul eléctrico) chocan — evitar a menos que sea intencional. "
                "Regla: pensar en el estampado como si fuera tinta de imprenta sobre papel envejecido."
            ),
            GarmentColor.CUSTOM: (
                f"Tela color personalizado ({self.custom_hex}). "
                "Asegurarse de que el diseño tenga mínimo 50% de diferencia de luminosidad con la tela. "
                "Evitar colores adyacentes en el círculo cromático — usan contraste complementario o triádico."
            ),
        }
        return rules.get(self.garment_color, rules[GarmentColor.BLACK])

    def to_dict(self) -> dict:
        return {
            "garment_color": self.garment_color.value,
            "custom_hex":    self.custom_hex,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "GarmentColorContext":
        try:
            gc = GarmentColor(d.get("garment_color", "black"))
        except ValueError:
            gc = GarmentColor.BLACK
        return cls(garment_color=gc, custom_hex=d.get("custom_hex", ""))


# ── ProductionFilters ─────────────────────────────────────────────────────────

@dataclass
class ProductionFilters:
    """
    Filtros de producción que el LayerCompositor aplica post-Flux.
    """
    chiaroscuro:      bool  = False
    halftone_overlay: bool  = False
    noise_gradient:   bool  = False
    distressed_cloth: bool  = False
    min_text_size_mm: float = 6.0

    def to_dict(self) -> dict:
        return {
            "chiaroscuro":      self.chiaroscuro,
            "halftone_overlay": self.halftone_overlay,
            "noise_gradient":   self.noise_gradient,
            "distressed_cloth": self.distressed_cloth,
            "min_text_size_mm": self.min_text_size_mm,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "ProductionFilters":
        return cls(
            chiaroscuro      = d.get("chiaroscuro",      False),
            halftone_overlay = d.get("halftone_overlay", False),
            noise_gradient   = d.get("noise_gradient",   False),
            distressed_cloth = d.get("distressed_cloth", False),
            min_text_size_mm = d.get("min_text_size_mm", 6.0),
        )


# ── DataBlock ─────────────────────────────────────────────────────────────────

@dataclass
class DataBlock:
    """Sello tipográfico editorial que el LayerCompositor renderiza en la capa 3."""
    line1:    str  = ""
    line2:    str  = ""
    line3:    str  = ""
    position: str  = "back_bottom"
    font_style: str = "monospace"

    def render_text(self) -> str:
        return "\n".join(l for l in [self.line1, self.line2, self.line3] if l.strip())

    def to_dict(self) -> dict:
        return {
            "line1":      self.line1,
            "line2":      self.line2,
            "line3":      self.line3,
            "position":   self.position,
            "font_style": self.font_style,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "DataBlock":
        return cls(
            line1      = d.get("line1",      ""),
            line2      = d.get("line2",      ""),
            line3      = d.get("line3",      ""),
            position   = d.get("position",   "back_bottom"),
            font_style = d.get("font_style", "monospace"),
        )


# ── DesignBlueprint ───────────────────────────────────────────────────────────

@dataclass
class DesignBlueprint:
    """
    Blueprint completo de diseño generado por el GenreRouter.

    v57: Ahora incluye:
      - print_zone          : zona anatómica principal de la prenda
      - narrative_diptych   : doctrina front+back como sistema narrativo
      - garment_color_ctx   : color de tela como variable activa de paleta
      - typography          : sistema tipográfico por CompositionMode
      - negative_space      : ratio de espacio negativo recomendado
      - anchor_references   : referentes de marca/artista por bloque
    """

    # Identidad literaria
    block:       LiteraryBlock
    block_label: str
    subgenre:    str        = ""
    visual_tone: VisualTone = VisualTone.DARK_HEAVY
    confidence:  float      = 1.0

    # Modo de composición
    composition_mode: CompositionMode = CompositionMode.CENTERED_ICON

    # Pipeline de generación
    prompt_prefix:      str       = ""
    prompt_suffix:      str       = ""
    negative_additions: list[str] = field(default_factory=list)

    # Tech Pack (existentes)
    filters:            ProductionFilters = field(default_factory=ProductionFilters)
    data_block:         DataBlock         = field(default_factory=DataBlock)
    include_data_block: bool              = True
    palette_hint:       list[str]         = field(default_factory=list)

    # Tags de referencia
    style_tags: list[str] = field(default_factory=list)
    trend_tags: list[str] = field(default_factory=list)
    asset_tags: list[str] = field(default_factory=list)

    # ── Nuevos campos v57 ────────────────────────────────────────────────────

    # Zona de impresión principal
    print_zone: PrintZone = field(
        default_factory=lambda: PRINT_ZONES["chest_center"]
    )

    # Sistema narrativo frente+espalda
    narrative_diptych: NarrativeDiptych = field(
        default_factory=lambda: NarrativeDiptych(
            pattern="SINGLE_FACE", front_concept="", back_concept="",
            narrative_link="", active=False,
        )
    )

    # Color de tela como contexto activo
    garment_color_ctx: GarmentColorContext = field(
        default_factory=GarmentColorContext
    )

    # Directiva tipográfica por modo
    typography: TypographyDirective = field(
        default_factory=lambda: TYPOGRAPHY_BY_MODE[CompositionMode.CENTERED_ICON]
    )

    # Espacio negativo recomendado
    negative_space: dict = field(
        default_factory=lambda: NEGATIVE_SPACE_BY_MODE[CompositionMode.CENTERED_ICON]
    )

    # Referentes de marca/artista para anclaje visual
    anchor_references: dict = field(default_factory=dict)

    # ── Métodos de integración ──────────────────────────────────────────────

    def to_prompt_context(self) -> str:
        """
        Genera el contexto completo para inyectar en el system prompt
        de refine_prompt(). Versión v57: incluye zona, tipografía, color de tela
        y díptico narrativo.
        """
        _MODE_DESCRIPTIONS = {
            CompositionMode.CENTERED_ICON:   (
                "CENTERED_ICON — gráfico único centrado sobre fondo limpio. "
                "El sujeto ocupa 60-70% del espacio. Sin elementos que compitan."
            ),
            CompositionMode.TEXT_OVER_ART:   (
                "TEXT_OVER_ART — tipografía ENORME como capa dominante (ocupa 70% del canvas), "
                "el gráfico principal SE INTEGRA dentro o detrás del texto. "
                "Las letras y el arte se superponen — no son elementos separados."
            ),
            CompositionMode.ART_BLEEDS_TEXT: (
                "ART_BLEEDS_TEXT — el arte surge desde DENTRO del texto, rompe sus bordes, "
                "sangra sobre él. Las letras actúan como marco que el gráfico rompe."
            ),
            CompositionMode.FULL_BLEED:      (
                "FULL_BLEED — la ilustración cubre TODO el canvas sin márgenes ni fondo neutro. "
                "La textura de fondo ES parte del arte. Composición total."
            ),
            CompositionMode.SPLIT_DIPTYCH:   (
                "SPLIT_DIPTYCH — dos elementos en tensión visual fuerte, divididos espacialmente. "
                "Cada mitad tiene su propio peso. La línea de división es parte del diseño."
            ),
            CompositionMode.EDITORIAL_STAMP: (
                "EDITORIAL_STAMP — tipografía editorial dominante con letter-spacing amplio, "
                "el arte es secundario y discreto. Clean, limpio, sofisticado."
            ),
        }

        lines = [
            f"Bloque literario: {self.block_label}",
        ]
        if self.subgenre:
            lines.append(f"Subgénero: {self.subgenre}")
        if self.visual_tone:
            lines.append(f"Tono visual: {self.visual_tone.value}")

        # Modo de composición
        mode_desc = _MODE_DESCRIPTIONS.get(self.composition_mode, "")
        lines.append(f"\nMODO DE COMPOSICIÓN (OBLIGATORIO):")
        lines.append(f"{mode_desc}")

        # Zona de impresión
        lines.append(f"\nZONA DE IMPRESIÓN:")
        lines.append(self.print_zone.to_prompt_directive())

        # Tipografía
        lines.append(f"\nSISTEMA TIPOGRÁFICO:")
        lines.append(self.typography.to_prompt_directive())
        if self.typography.example_ref:
            lines.append(f"Referencia tipográfica: {self.typography.example_ref}")

        # Espacio negativo
        ns = self.negative_space
        lines.append(
            f"\nESPACIO NEGATIVO: ideal {int(ns.get('ideal', 0.3)*100)}% "
            f"(rango {int(ns.get('min', 0.1)*100)}–{int(ns.get('max', 0.6)*100)}%). "
            f"{ns.get('note', '')}"
        )

        # Color de tela
        lines.append(f"\nCOLOR DE TELA Y PALETA:")
        lines.append(self.garment_color_ctx.get_palette_rules())

        # Díptico narrativo
        diptych_directive = self.narrative_diptych.to_prompt_directive()
        if diptych_directive:
            lines.append(diptych_directive)

        # Referentes de marca
        if self.anchor_references:
            brands  = self.anchor_references.get("brands",  [])
            artists = self.anchor_references.get("artists", [])
            anchor  = self.anchor_references.get("prompt_anchor", "")
            if brands:
                lines.append(f"\nReferentes de marca: {', '.join(brands)}")
            if artists:
                lines.append(f"Referentes de artista: {', '.join(artists)}")
            if anchor:
                lines.append(f"Ancla de estilo: {anchor}")

        # Tags
        if self.style_tags:
            lines.append(f"\nEstilos de diseño: {', '.join(self.style_tags)}")
        if self.trend_tags:
            lines.append(f"Tendencias: {', '.join(self.trend_tags)}")
        if self.asset_tags:
            lines.append(f"Assets sugeridos: {', '.join(self.asset_tags)}")
        if self.prompt_prefix:
            lines.append(f"Prefijo de prompt: {self.prompt_prefix}")
        if self.prompt_suffix:
            lines.append(f"Sufijo de prompt: {self.prompt_suffix}")

        lines.append(
            "\n→ El prompt de Flux DEBE reflejar esta arquitectura espacial, "
            "la zona de impresión y las reglas de color sobre tela. "
            "No es opcional — es la diferencia entre un gráfico genérico y una pieza MADWAYS."
        )

        return "\n".join(lines)

    def to_dict(self) -> dict:
        return {
            "block":             self.block.value,
            "block_label":       self.block_label,
            "subgenre":          self.subgenre,
            "visual_tone":       self.visual_tone.value,
            "confidence":        self.confidence,
            "composition_mode":  self.composition_mode.value,
            "prompt_prefix":     self.prompt_prefix,
            "prompt_suffix":     self.prompt_suffix,
            "negative_additions": self.negative_additions,
            "filters":           self.filters.to_dict(),
            "data_block":        self.data_block.to_dict(),
            "include_data_block": self.include_data_block,
            "palette_hint":      self.palette_hint,
            "style_tags":        self.style_tags,
            "trend_tags":        self.trend_tags,
            "asset_tags":        self.asset_tags,
            # v57
            "print_zone":          self.print_zone.to_dict(),
            "narrative_diptych":   self.narrative_diptych.to_dict(),
            "garment_color_ctx":   self.garment_color_ctx.to_dict(),
            "typography":          self.typography.to_dict(),
            "negative_space":      self.negative_space,
            "anchor_references":   self.anchor_references,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "DesignBlueprint":
        try:
            block = LiteraryBlock(d.get("block", "C"))
        except ValueError:
            block = LiteraryBlock.C_FICTION
        try:
            visual_tone = VisualTone(d.get("visual_tone", "dark_heavy"))
        except ValueError:
            visual_tone = VisualTone.DARK_HEAVY
        try:
            composition_mode = CompositionMode(d.get("composition_mode", "centered_icon"))
        except ValueError:
            composition_mode = CompositionMode.CENTERED_ICON

        # print_zone
        pz_data = d.get("print_zone")
        if isinstance(pz_data, dict) and "zone_id" in pz_data:
            try:
                print_zone = PrintZone.from_dict(pz_data)
            except Exception:
                print_zone = PRINT_ZONES["chest_center"]
        else:
            print_zone = PRINT_ZONES["chest_center"]

        # typography
        typo_data = d.get("typography")
        if isinstance(typo_data, dict):
            try:
                typography = TypographyDirective.from_dict(typo_data)
            except Exception:
                typography = TYPOGRAPHY_BY_MODE[composition_mode]
        else:
            typography = TYPOGRAPHY_BY_MODE[composition_mode]

        # negative_space
        ns_data = d.get("negative_space")
        if isinstance(ns_data, dict):
            negative_space = ns_data
        else:
            negative_space = NEGATIVE_SPACE_BY_MODE[composition_mode]

        return cls(
            block            = block,
            block_label      = d.get("block_label", block.value),
            subgenre         = d.get("subgenre",    ""),
            visual_tone      = visual_tone,
            confidence       = float(d.get("confidence", 1.0)),
            composition_mode = composition_mode,
            prompt_prefix    = d.get("prompt_prefix",    ""),
            prompt_suffix    = d.get("prompt_suffix",    ""),
            negative_additions = d.get("negative_additions", []),
            filters          = ProductionFilters.from_dict(d.get("filters", {})),
            data_block       = DataBlock.from_dict(d.get("data_block", {})),
            include_data_block = d.get("include_data_block", True),
            palette_hint     = d.get("palette_hint", []),
            style_tags       = d.get("style_tags",  []),
            trend_tags       = d.get("trend_tags",  []),
            asset_tags       = d.get("asset_tags",  []),
            # v57
            print_zone         = print_zone,
            narrative_diptych  = NarrativeDiptych.from_dict(d.get("narrative_diptych", {})),
            garment_color_ctx  = GarmentColorContext.from_dict(d.get("garment_color_ctx", {})),
            typography         = typography,
            negative_space     = negative_space,
            anchor_references  = d.get("anchor_references", {}),
        )
