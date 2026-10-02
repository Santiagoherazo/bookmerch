"""
ComplementPlan — la decisión creativa que toma la IA DESPUÉS de ver el render
central ya generado por Flux.

Flujo (ver conversación de diseño):
    1. generate_image_flux         → ya existe, genera el render central
    2. plan_complements (ESTE)     → llava describe el render, el LLM decide
                                      qué complementos van (wordmark, sello,
                                      copy, estrategia de frente) y dónde
    3. generate_complements        → ejecuta la decisión (recorte o Flux nuevo)
    4. assemble_layers             → LayerCompositor renderiza texto + compone
    5. madways_compositor          → mockup final frente+reverso

Este archivo solo define el QUÉ se decidió (el "plan") — no ejecuta nada.
Es deliberadamente texto real (no directivas para que Flux "imagine"
tipografía) porque el wordmark/sello se renderizan con fuentes reales via
LayerCompositor, no generados como píxeles por el modelo de imagen.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional


class FrontStrategy(str, Enum):
    """Cómo se obtiene el diseño del frente a partir del render central."""
    CROP     = "crop"       # recorte/zoom de la misma imagen ya generada
    GENERATE = "generate"   # nuevo llamado a Flux, motivo relacionado
    NONE     = "none"       # sin diseño de frente — solo reverso


class ElementSide(str, Enum):
    FRONT = "front"
    BACK  = "back"
    BOTH  = "both"


@dataclass
class WordmarkSpec:
    """El wordmark grande (ej: 'JAPAN' + subtítulo)."""
    text:            str              # línea principal, ej: "JAPAN"
    subtext:         str = ""         # línea secundaria opcional
    style_treatment: str = "clean"    # "clean" | "graffiti_drip" | "embroidery" | "brush"
    side:            ElementSide = ElementSide.BACK
    include_on_front_mini: bool = True   # versión chica también en el frente


@dataclass
class SealSpec:
    """El sello/marca chico — firma consistente en ambas caras."""
    text:  str             # ej: "オリンカ" o "THIS IS MY LUCKY DAY."
    style: str = "stamp"   # "stamp" (recuadro con borde) | "label" (texto plano)
    side:  ElementSide = ElementSide.BOTH


@dataclass
class FrontDesignSpec:
    """Cómo se resuelve el motivo del frente."""
    strategy:      FrontStrategy
    # Si strategy == CROP: qué región de la imagen original encuadrar.
    crop_hint:      Optional[str] = None   # ej: "cabeza y hombros del ángel, sin las alas completas"
    # Si strategy == GENERATE: prompt fragment para el nuevo Flux call.
    generate_hint:  Optional[str] = None   # ej: "solo el pino, sin la grulla, mismo estilo y paleta"


class ElementRole(str, Enum):
    """Rol compositivo de un elemento gráfico de la composición.

    El rol ya NO es una esquina fija: cada elemento pide una plaza en la
    rejilla del print zone y el compositor se las reparte sin superponerlas
    (ver LayerCompositor.slot_anchors). El LLM decide QUÉ y para qué lado; la
    geometría la resuelve el allocator.

    Antes sólo había cuatro roles —badge, motif, border, corner— y el worker
    cortaba el plan a los tres primeros. Ese es el techo real por el que una
    camiseta salía con un solo elemento: no era el modelo, era que no había
    dónde poner quince cosas.
    """
    BADGE      = "badge"      # emblema/insignia compacta
    MOTIF      = "motif"      # motivo secundario
    BORDER     = "border"     # filete/marco — rodea el conjunto
    CORNER     = "corner"     # ornamento de esquina
    APPLIQUE   = "applique"   # parche bordado (mariposa, estrella, escudo)
    HARDWARE   = "hardware"   # cadena, anilla, remache — el metal de la prenda
    LABEL      = "label"      # etiqueta tejida / marca de garantía
    NUMBER     = "number"     # numeral grande de season
    RIBBON     = "ribbon"     # cinta diagonal con el lema
    SPLATTER   = "splatter"   # salpicadura de tinta / textura de fondo


#: Una camiseta real no se compone de 2 cosas. La referencia que se midió
#: (ficha de producto Y2K, 1254x1254) trae wordmark dominante, lema,
#: subtítulo, número de season, sello, copy, arte central, apliques de
#: mariposa, cadenas en manga, strass, detalles metálicos y etiqueta de
#: cuello: quince cosas, todas visibles a la vez.
MIN_COMPOSITION_ELEMENTS = 15

#: Techo de extras que se generan por build. El determinista dibuja cada uno en
#: ~0,3 s, así que el límite real es el del print zone, no el del tiempo.
MAX_EXTRA_ELEMENTS = 14


#: Inventario por defecto para completar una composición corta.
#:
#: No es decoración arbitraria: es la taxonomía de la referencia medida, con el
#: tamaño relativo que ocupa cada familia ahí. El orden es de lectura (esquinas
#: y centro primero) para que el allocator los reparta sin amontonarse.
#:
#: (role, descripción, texto a estampar dentro, escala)
DEFAULT_ELEMENT_INVENTORY: tuple[tuple[str, str, str, float], ...] = (
    ("applique", "Aplique de mariposa bordado en relieve",      "",          0.17),
    ("badge",    "Insignia circular con corona de laurel",      "",          0.15),
    ("hardware", "Cadena metálica fina de eslabones",            "",          0.13),
    ("motif",    "Ramas botánicas entrelazadas en relieve",     "",          0.14),
    ("ribbon",   "Cinta diagonal con el lema",                  "BOLDER MOVES", 0.17),
    ("corner",   "Escuadra ornamental con voluta",              "",          0.13),
    ("label",    "Etiqueta tejida con el nombre de la marca",   "ATELIER",  0.12),
    ("number",   "Numeral grande de la season",                 "24",        0.16),
    ("hardware", "Remaches y anillas metálicas de la manga",    "",          0.10),
    ("applique", "Aplique de estrella con strass",              "",          0.11),
    ("motif",    "Laureles cruzadas bajo el conjunto",          "",          0.11),
    ("splatter", "Salpicadura de tinta alrededor del conjunto", "",          0.10),
    ("label",    "Sello de garantía en recuadro",               "LTD",       0.10),
    ("hardware", "Eslabones sueltos de cadena fina",            "",          0.09),
)


@dataclass
class GraphicElementSpec:
    """Un elemento gráfico ADICIONAL que se genera con su propio Flux call.

    El render central es el diseño general de la prenda (Fase 1/2A). Estos
    elementos son los "extra" que el director de arte decide añadir — el
    "que cree imágenes adicionales y las ponga en la camiseta".

    - prompt      : qué generar. Se le inyecta la directiva de color del estilo
                    y la técnica, para que salga en la misma paleta.
    - role        : posición/escala dentro del print zone (ver ElementRole).
    - side        : front | back | both
    - scale       : 0 < scale <= 1, fracción del ancho del print zone.
    """
    prompt: str
    role:      ElementRole = ElementRole.BADGE
    side:      ElementSide = ElementSide.BACK
    scale:     float       = 0.22
    caption:   str = ""
    #: Texto a estampar DENTRO del elemento (numeral, lema, nombre de marca).
    #: Los roles number/ribbon/label lo necesitan para no ser un adorno mudo:
    #: una cinta sin lema es un rectángulo, y el usuario pidió letras y textos,
    #: no formas.
    text:      str = ""

    def to_dict(self) -> dict:
        return {
            "prompt":    self.prompt,
            "role":      self.role.value,
            "side":      self.side.value,
            "scale":     self.scale,
            "caption":   self.caption,
            "text":      self.text,
        }

    @classmethod
    def from_dict(cls, d: dict) -> "GraphicElementSpec":
        def _safe_role(raw) -> ElementRole:
            try:
                return ElementRole(raw)
            except (ValueError, TypeError):
                return ElementRole.BADGE

        def _safe_side(raw) -> ElementSide:
            try:
                return ElementSide(raw)
            except (ValueError, TypeError):
                return ElementSide.BACK

        try:
            scale = float(d.get("scale", 0.22))
        except (TypeError, ValueError):
            scale = 0.22
        scale = min(max(scale, 0.05), 0.60)

        return cls(
            prompt  = str(d.get("prompt", "") or "").strip(),
            role    = _safe_role(d.get("role", "badge")),
            side    = _safe_side(d.get("side", "back")),
            scale   = scale,
            caption = str(d.get("caption", "") or "").strip(),
            text    = str(d.get("text", "") or "").strip(),
        )


@dataclass
class ComplementPlan:
    """
    El plan completo devuelto por plan_complements(). Todo lo que necesitan
    los pasos 3 y 4 para ejecutar y componer.
    """
    render_description: str              # lo que describió llava del render central
    dominant_palette:    list[str] = field(default_factory=list)   # colores hex aprox.

    wordmark:     Optional[WordmarkSpec]    = None
    seal:         Optional[SealSpec]        = None
    body_copy:    Optional[str]             = None   # 2-3 frases editoriales, opcional
    front_design: Optional[FrontDesignSpec] = None
    # Fase 2B: elementos gráficos extra que se generan con su propio Flux call
    # y se componen sobre la prenda.
    graphic_elements: list[GraphicElementSpec] = field(default_factory=list)

    def elements_for_side(self, side: str) -> list[GraphicElementSpec]:
        """Elementos que van en un lado concreto ('front' | 'back')."""
        out: list[GraphicElementSpec] = []
        for el in self.graphic_elements:
            if not el.prompt:
                continue
            if el.side.value in (side, "both"):
                out.append(el)
        return out

    def text_layers(self) -> list[tuple[str, str, str]]:
        """Capas de texto declaradas: (id, nombre, texto).

        Una sola fuente de verdad para el plan y el SceneGraph. Sólo entra lo
        que `_draw_text_block` pinta de verdad (wordmark, su subtext, el body
        copy y el sello): declarar una capa que nadie pintó es exactamente la
        divergencia entre grafo y PNG que el SceneGraph vino a eliminar.
        """
        out: list[tuple[str, str, str]] = []
        wm = self.wordmark
        if wm and str(wm.text or "").strip():
            out.append(("wordmark", "titular", str(wm.text).strip()))
            sub = str(wm.subtext or "").strip()
            if sub:
                out.append(("subtext", "subtítulo", sub))
        if self.body_copy and str(self.body_copy).strip():
            out.append(("body_copy", "copy", str(self.body_copy).strip()))
        if self.seal and str(self.seal.text or "").strip():
            out.append(("seal", "sello", str(self.seal.text).strip()))
        return out

    def count_layers(self, side: Optional[str] = None, hero: bool = True) -> int:
        """Cuántas capas pintadas reales tiene la composición.

        `side` filtra a una cara ('front' | 'back'); con None cuenta la prenda
        entera, que es lo que el usuario cuenta cuando mira la camiseta.

        Cuenta el hero, las capas de texto que existen y los extras de ese lado.
        Es el número que tiene que llegar a MIN_COMPOSITION_ELEMENTS.
        """
        def _on(st) -> bool:
            return side is None or st in (side, "both")

        n = 1 if hero else 0
        wm = self.wordmark
        if wm and str(wm.text or "").strip() and _on(wm.side.value):
            n += 2 if str(wm.subtext or "").strip() else 1
        for _key, _name, _txt in self.text_layers():
            # wordmark y subtext ya se contaron arriba como un bloque: si no se
            # saltan, el subtítulo suma dos y el plan se declara más completo de
            # lo que la composición realmente tiene.
            if _key in ("wordmark", "subtext"):
                continue
            src = self.seal if _key == "seal" else None
            st = src.side.value if src is not None else "back"
            if _on(st):
                n += 1
        n += (len(self.graphic_elements) if side is None
              else len(self.elements_for_side(side)))
        return n

    def to_dict(self) -> dict:
        return {
            "render_description": self.render_description,
            "dominant_palette":   self.dominant_palette,
            "wordmark": None if not self.wordmark else {
                "text": self.wordmark.text, "subtext": self.wordmark.subtext,
                "style_treatment": self.wordmark.style_treatment,
                "side": self.wordmark.side.value,
                "include_on_front_mini": self.wordmark.include_on_front_mini,
            },
            "seal": None if not self.seal else {
                "text": self.seal.text, "style": self.seal.style, "side": self.seal.side.value,
            },
            "body_copy": self.body_copy,
            "front_design": None if not self.front_design else {
                "strategy": self.front_design.strategy.value,
                "crop_hint": self.front_design.crop_hint,
                "generate_hint": self.front_design.generate_hint,
            },
            "graphic_elements": [el.to_dict() for el in self.graphic_elements],
        }

    @classmethod
    def from_dict(cls, d: dict) -> "ComplementPlan":
        """
        Construye el plan desde el JSON crudo del LLM. Cada campo enum se
        valida de forma independiente — si el LLM manda un valor inválido
        en, por ejemplo, wordmark.side, eso NO tira abajo seal/front_design
        (cada uno degrada a su default por separado, en vez de que un solo
        campo malo tumbe todo el from_dict y con eso el plan entero).
        """
        L = _get_logger_safe()
        wm = d.get("wordmark")
        sl = d.get("seal")
        fd = d.get("front_design")
        ges = d.get("graphic_elements") or []

        def _safe_side(raw, default: ElementSide) -> ElementSide:
            try:
                return ElementSide(raw)
            except (ValueError, TypeError):
                if raw:
                    L(f"ComplementPlan: side inválido {raw!r} — usando {default.value}")
                return default

        def _safe_strategy(raw, default: FrontStrategy) -> FrontStrategy:
            try:
                return FrontStrategy(raw)
            except (ValueError, TypeError):
                if raw:
                    L(f"ComplementPlan: front_design.strategy inválido {raw!r} — usando {default.value}")
                return default

        return cls(
            render_description = d.get("render_description", ""),
            dominant_palette    = d.get("dominant_palette", []),
            wordmark = None if not wm else WordmarkSpec(
                text=wm.get("text", ""), subtext=wm.get("subtext", ""),
                style_treatment=wm.get("style_treatment", "clean"),
                side=_safe_side(wm.get("side", "back"), ElementSide.BACK),
                include_on_front_mini=wm.get("include_on_front_mini", True),
            ),
            seal = None if not sl else SealSpec(
                text=sl.get("text", ""), style=sl.get("style", "stamp"),
                side=_safe_side(sl.get("side", "both"), ElementSide.BOTH),
            ),
            body_copy = d.get("body_copy"),
            front_design = None if not fd else FrontDesignSpec(
                strategy=_safe_strategy(fd.get("strategy", "none"), FrontStrategy.NONE),
                crop_hint=fd.get("crop_hint"),
                generate_hint=fd.get("generate_hint"),
            ),
            graphic_elements = [
                GraphicElementSpec.from_dict(g) for g in ges if isinstance(g, dict)
            ][:MAX_EXTRA_ELEMENTS],
        )


def ensure_minimum_elements(
    plan: Optional["ComplementPlan"],
    side: ElementSide = ElementSide.BOTH,
    minimum: int = MIN_COMPOSITION_ELEMENTS,
    per_side: bool = False,
) -> int:
    """Completa la composición hasta `minimum` capas pintadas. Devuelve cuántos
    elementos añadió.

    Por qué esto existe
    ------------------
    El LLM devolvía 1–3 elementos gráficos y el worker los pintaba tal cual:
    el resultado era una camiseta con un sello suelto. El recorte no era del
    modelo sino del contrato — un `[:3]` en el parseo y otro en el worker, más
    cuatro roles que sólo sabían colocarse en tres esquinas fijas. Con eso el
    techo duro de la composición era de ocho capas, por más que se le pidieran
    quince.

    Ahora el mínimo es una invariante del dominio y no una confianza en que el
    modelo se comporte bien. Lo que se agrega sale de DEFAULT_ELEMENT_INVENTORY
    — la taxonomía medida en la referencia, no relleno aleatorio — y cada
    elemento entra con descripción y escala propias, así que se dibuja de verdad
    y es regenerable desde el panel de componentes.

    Idempotente: llamarla dos veces no duplica nada, porque sólo rellena el
    hueco que falta.

    `side` es la cara a la que se le agregan los elementos que falten, y por
    defecto es BOTH a propósito: un elemento de "both" cuenta para el frente y
    para el reverso, así que el relleno levanta las dos caras a la vez en lugar
    de recargar una sola.

    OJO con lo que esto NO garantiza por defecto: el relleno se detiene en
    cuanto el TOTAL de la prenda llega al mínimo, no cuando llega cada cara.
    Medido en un build real: 18 capas de las cuales 13 en el reverso, porque el
    LLM mandó 5 elementos al frente. La prenda cumple —que es lo que se le
    prometió a quien la mira—, pero una cara puede quedar por debajo. Por eso
    `build_scene` publica `element_count` y `element_count_side` por separado:
    para que el número corto sea visible en vez de esconderse detrás del total.

    `per_side=True` sube la garantía: no para hasta que el reverso Y el frente
    lleguen al mínimo. Cuesta entre 2 y 4 capas más según cómo el LLM reparta,
    y todas son pintadas de verdad, así que no se rompe la promesa de "nada
    invisible". El worker lo activa porque una camiseta con 13 capas de un lado
    se ve rala por más que la otra suma 18.
    """
    if plan is None:
        return 0

    # `side` llega como ElementSide desde el worker y como string desde los
    # tests y el endpoint. Se normaliza una vez acá: si se guarda un string en
    # el dataclass, `el.side.value` explota más tarde en elements_for_side y el
    # fallo aparece lejos de su causa.
    if isinstance(side, ElementSide):
        side_enum = side
    else:
        try:
            side_enum = ElementSide(str(side))
        except (ValueError, TypeError):
            side_enum = ElementSide.BOTH
    want_side = side_enum.value

    # `per_side` sólo tiene el sentido previsto cuando el relleno es BOTH: cada
    # elemento que se agrega sube las dos caras a la vez, así que hay que mirar
    # la que va más atrasada. Con una sola cara de relleno no hay nada que
    # repartir y el mínimo es el de esa cara.
    if per_side and want_side == ElementSide.BOTH.value:
        _mas_atrasada = min(
            plan.count_layers(ElementSide.BACK.value),
            plan.count_layers(ElementSide.FRONT.value),
        )
        missing = max(0, int(minimum) - _mas_atrasada)

        # Con el tope de MAX_EXTRA_ELEMENTS=14 no siempre hay margen para
        # agregar: si el LLM repartió 5 al frente y 9 al reverso, harían falta
        # 8 ornamentos nuevos y sólo caben 0. La salida no es agregar más, es
        # promover a "both" los que ya existen: un adorno de una sola cara es
        # el que deja a la otra sin servir, y moverlo no crea nada nuevo ni
        # gasta presupuesto. Se promueve desde la cara más cargada, que es la
        # única cuyo excedente sobra.
        # Se recalcula en cada vuelta en vez de decrementar un contador: una
        # promoción levanta la cara más chica, pero no siempre en uno —cuando
        # ya casi empatan, una promoción de un lado deja al otro igual. Un
        # contador fijo se quedaba corto y paraba con las dos caras en 13.
        while min(
            plan.count_layers(ElementSide.BACK.value),
            plan.count_layers(ElementSide.FRONT.value),
        ) < int(minimum):
            _back  = plan.count_layers(ElementSide.BACK.value)
            _front = plan.count_layers(ElementSide.FRONT.value)
            _origen = (
                ElementSide.BACK.value if _back >= _front
                else ElementSide.FRONT.value
            )
            _movido = False
            for _el in plan.graphic_elements:
                # `is ElementSide(...)` y no str(): sobre un Enum, str()
                # devuelve "ElementSide.BACK", que nunca iguala a "back", y la
                # promoción se quedaba sin hacer nada en silencio.
                if _el.side is ElementSide(_origen):
                    _el.side = ElementSide.BOTH
                    _movido = True
                    break
            if not _movido:
                # No queda ningún adorno de una sola cara que promover: se
                # agrega lo que falte más abajo, hasta el tope.
                break
    else:
        missing = max(0, int(minimum) - plan.count_layers(want_side))
    if missing == 0:
        return 0
    # Lo que el LLM ya propuso manda: no se descarta ni se reordena su trabajo.
    # El inventario sólo aporta lo que falta, en orden de lectura.
    existing_prompts = {
        (el.role.value, (el.prompt or "").strip().lower())
        for el in plan.graphic_elements
    }
    added = 0
    for role, desc, text, scale in DEFAULT_ELEMENT_INVENTORY:
        if missing <= 0:
            break
        # El tope se respeta AQUÍ y no sólo en el worker: si el relleno se
        # pasara, el worker trunca a los primeros 14 y se pierde justo lo que
        # se agregó para levantar la cara que estaba corta.
        if len(plan.graphic_elements) >= MAX_EXTRA_ELEMENTS:
            break
        key = (str(role), desc.strip().lower())
        if key in existing_prompts:
            continue
        plan.graphic_elements.append(
            GraphicElementSpec(
                prompt = desc,
                role   = ElementRole(role),
                side   = side_enum,
                scale  = scale,
                caption= desc.split(" ")[0].capitalize(),
                text   = text,
            )
        )
        existing_prompts.add(key)
        added += 1
        missing -= 1

    # Si el inventario se queda corto (no debería: son 14 contra un mínimo de
    # 15 con hero y textos), se completa variando la descripción de un motivo
    # antes que dejar la composición por debajo del mínimo en silencio.
    i = 0
    while (missing > 0 and i < len(DEFAULT_ELEMENT_INVENTORY)
           and len(plan.graphic_elements) < MAX_EXTRA_ELEMENTS):
        role, desc, text, scale = DEFAULT_ELEMENT_INVENTORY[i]
        i += 1
        variant = f"{desc} (variante {added + 1})"
        plan.graphic_elements.append(
            GraphicElementSpec(
                prompt = variant,
                role   = ElementRole(role),
                side   = side_enum,
                scale  = scale,
                caption= role.capitalize(),
                text   = text,
            )
        )
        added += 1
        missing -= 1

    return added


def _get_logger_safe():
    """Logger best-effort — este módulo es dominio puro y no debería depender
    de infraestructura, así que degrada a un no-op si bm_logger no está
    disponible en el proceso que lo importa (no debería pasar en este
    proyecto, pero mejor no romper por un logging opcional)."""
    try:
        from bm_logger import get_logger
        L = get_logger("orchestrator")
        return lambda msg: L.warn(msg)
    except Exception:
        return lambda msg: None
