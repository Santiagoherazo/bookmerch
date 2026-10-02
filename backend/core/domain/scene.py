"""
F0 — SceneGraph: la representación intermedia del diseño.

Por qué existe esto
-------------------
Hoy el diseño es un PNG plano "horneado" por el compositor. Mover o agrandar
un elemento implica reejecutar todo el render (~8 min). Eso hace imposible
cualquier experiencia en vivo: no es un problema de streaming, es que no hay
una capa que se pueda mover en O(1).

El SceneGraph es esa capa que faltaba. Pasa a ser la fuente de verdad y el
PNG deja de ser el diseño para ser apenas un export. Tres consumidores
comparten el mismo modelo:

  1. El agente de diseño, que emite mutaciones (mover/escalar/rotar/
     cambiar texto/cambiar color/añadir o quitar capa).
  2. El canvas del creador, que las aplica a 60 fps.
  3. El exportador Pillow, que rasteriza el grafo a PNG/mockup/print.

Invariante de paridad
---------------------
`render()` debe producir un PNG idéntico al que produce hoy el compositor
por la vía vieja. Si no hay paridad, el resto de las fases es fiction: habría
dos verdades. Por eso el renderer se valida contra el compositor existente
antes de tocar nada del pipeline en producción.

Unidades
--------
Todas las coordenadas y tamaños son NORMALIZADOS (0..1) respecto al lienzo,
independientemente de los píxeles que se exporten. Así el mismo grafo se
renderiza igual en un canvas de 400 px, en un PNG de 1024 px y en la textura
del visor 3D, sin reescalar coordenadas a mano en cada consumidor.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict
from enum import Enum
from typing import Any, Optional


class LayerKind(str, Enum):
    IMAGE = "image"   # artwork, front_art, graphic_* — siempre RGBA
    TEXT  = "text"    # wordmark, sello, body copy — fuente real, nunca Flux


class BlendMode(str, Enum):
    NORMAL = "normal"
    MULTIPLY = "multiply"
    SCREEN  = "screen"
    OVERLAY = "overlay"


class TextAlign(str, Enum):
    LEFT   = "left"
    CENTER = "center"
    RIGHT  = "right"


@dataclass
class Transform:
    """Transformación 2D de una capa, en unidades normalizadas.

    x, y      centro de la capa, 0..1 respecto al lienzo.
    scale     factor relativo al tamaño natural de la capa (1 = natural).
    rotation  grados, sentido antihorario, alrededor del centro.
    opacity   0..1.
    """
    x:        float = 0.5
    y:        float = 0.5
    scale:    float = 1.0
    rotation: float = 0.0
    opacity:  float = 1.0

    def __post_init__(self) -> None:
        """Sustituye valores no finitos al construir el transform.

        Va en el constructor y no en `clamped()` a propósito: así también queda
        protegido el camino de LECTURA. Un NaN que alguna vez se coló en un
        grafo guardado vuelve como NaN al abrirlo, viaja hasta la persistencia
        (jsonb lo rechaza) y el cambio termina en un 500 en vez de aplicarse.
        """
        for name, default in (("x", 0.5), ("y", 0.5), ("scale", 1.0),
                              ("rotation", 0.0), ("opacity", 1.0)):
            v = getattr(self, name)
            try:
                f = float(v)
            except (TypeError, ValueError):
                f = default
            setattr(self, name, f if math.isfinite(f) else default)

    def clamped(self) -> "Transform":
        """Acota los valores a un rango utilizable."""
        return Transform(
            x       = min(1.5, max(-0.5, self.x)),
            y       = min(1.5, max(-0.5, self.y)),
            scale   = min(4.0, max(0.02, self.scale)),
            rotation= self.rotation % 360.0,
            opacity = min(1.0, max(0.0, self.opacity)),
        )


@dataclass
class Layer:
    """Un nodo del grafo. Es autocontenido: lleva su propia geometría.

    Guardar la geometría DENTRO de la capa (en vez de un diccionario
    paralelo) es lo que hace que un delta sea una operación trivial: el
    agente mueve una capa sin tocar ninguna otra.
    """
    id:    str
    kind:  LayerKind
    name:  str = ""

    # IMAGE
    asset_url: Optional[str] = None      # ruta relativa bajo outputs/
    natural_size: Optional[tuple[int, int]] = None

    # TEXT
    text:       str = ""
    font_path:  Optional[str] = None
    font_size:  float = 0.08              # altura en fracción del lienzo
    tracking:   float = 0.0               # espaciado extra entre letras
    line_height:float = 1.15
    align:      TextAlign = TextAlign.CENTER
    fill:       tuple[int, int, int, int] = (20, 20, 20, 255)

    transform:  Transform = field(default_factory=Transform)
    z:          int = 0                   # orden de pintado, mayor = encima
    blend:      BlendMode = BlendMode.NORMAL
    visible:    bool = True
    locked:     bool = False
    side:       str = "back"              # front | back | both
    meta:       dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        d = asdict(self)
        d["kind"]  = self.kind.value
        d["blend"] = self.blend.value
        d["align"] = self.align.value
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "Layer":
        d = dict(d)
        d.pop("natural_size", None) if d.get("natural_size") is None else None
        t = d.pop("transform", None) or {}
        kind = LayerKind(d.pop("kind", "image"))
        blend = BlendMode(d.pop("blend", "normal"))
        align = TextAlign(d.pop("align", "center"))
        fill = tuple(d.pop("fill", (20, 20, 20, 255)))
        # Se descartan las claves que no conocemos. Un grafo guardado por una
        # versión más nueva tiene que seguir siendo legible acá: si no, un
        # campo experimental de la versión siguiente deja sin poder abrir el
        # diseño un browser o un worker viejo.
        known = {f for f in cls.__dataclass_fields__}
        d = {k: v for k, v in d.items() if k in known}
        t = t if isinstance(t, dict) else {}
        t = {k: v for k, v in t.items() if k in Transform.__dataclass_fields__}
        return cls(
            kind=kind, blend=blend, align=align, fill=fill,  # type: ignore[arg-type]
            transform=Transform(**t),
            **d,
        )

    # ── Geometría derivada ────────────────────────────────────────────
    def size_at(self, canvas: int) -> tuple[int, int]:
        """Tamaño en píxeles de la capa para un lienzo de `canvas` px.

        El `scale` se aplica UNA vez, al final, para imagen y texto por igual.
        Multiplicarlo dentro del cálculo del texto lo aplicaba al cuadrado:
        `size_at` es la base de `bbox()` y `overlaps()`, así que el agente
        terminaba razonando sobre cajas de texto infladas y veía solapamientos
        que no existían.
        """
        if self.kind is LayerKind.IMAGE:
            w, h = self.natural_size or (canvas, canvas)
        else:
            # El texto se mide por su alto; el ancho sale del texto real.
            h = max(1, int(self.font_size * canvas))
            w = max(1, int(h * 0.6 * max(1, len(self.text.strip() or "M"))))
        s = self.transform.scale
        return (max(1, int(w * s)), max(1, int(h * s)))

    def center_px(self, canvas: int) -> tuple[float, float]:
        return (self.transform.x * canvas, self.transform.y * canvas)


# ── Deltas: lo que el agente emite ─────────────────────────────────────

class DeltaOp(str, Enum):
    ADD_LAYER    = "add_layer"
    UPDATE_LAYER = "update_layer"
    REMOVE_LAYER = "remove_layer"
    REORDER      = "reorder"
    NOTE         = "note"      # narración: lo que la IA dice mientras trabaja


@dataclass
class Delta:
    """Una mutación del grafo. Es la unidad que viaja por el stream.

    Deliberadamente pequeña y plana: el cliente la aplica sin interpretarla,
    y el exportador la aplica igual. Así lo que se ve en pantalla y lo que se
    exporta no pueden divergir.
    """
    op:   DeltaOp
    payload: dict[str, Any] = field(default_factory=dict)
    reason: str = ""      # por qué lo hizo — se muestra en el creador

    def to_dict(self) -> dict:
        return {"op": self.op.value, "payload": self.payload, "reason": self.reason}

    @classmethod
    def from_dict(cls, d: dict) -> "Delta":
        return cls(op=DeltaOp(d["op"]), payload=d.get("payload") or {},
                   reason=d.get("reason", ""))


@dataclass
class SceneGraph:
    layers: list[Layer] = field(default_factory=list)
    canvas: int = 1024
    #: Datos de la composición que no son capas. Se usa para `element_count`,
    #: el número de capas pintadas de verdad — el que tiene que llegar al
    #: mínimo pedido, y que antes nadie podía auditar desde el grafo.
    meta: dict = field(default_factory=dict)

    # ── Consultas ─────────────────────────────────────────────────────
    def by_id(self, layer_id: str) -> Optional[Layer]:
        for l in self.layers:
            if l.id == layer_id:
                return l
        return None

    def ordered(self) -> list[Layer]:
        """Capas en orden de pintado (estable dentro del mismo z)."""
        return sorted(self.layers, key=lambda l: l.z)

    def visible(self, side: str | None = None) -> list[Layer]:
        out = [l for l in self.ordered() if l.visible]
        if side:
            out = [l for l in out if l.side in (side, "both")]
        return out

    def bbox(self) -> tuple[float, float, float, float]:
        """Caja envolvente normalizada de las capas visibles."""
        if not self.layers:
            return (0.0, 0.0, 1.0, 1.0)
        xs, ys, xe, ye = [], [], [], []
        for l in self.visible():
            w, h = l.size_at(self.canvas)
            cx, cy = l.center_px(self.canvas)
            hw, hh = w / 2, h / 2
            if l.transform.rotation:
                rad = math.radians(l.transform.rotation)
                hw, hh = abs(hw * math.cos(rad)) + abs(hh * math.sin(rad)), \
                         abs(hw * math.sin(rad)) + abs(hh * math.cos(rad))
            xs.append(cx - hw); xe.append(cx + hw)
            ys.append(cy - hh); ye.append(cy + hh)
        c = self.canvas
        return (min(xs) / c, min(ys) / c, max(xe) / c, max(ye) / c)

    def overlaps(self, a: str, b: str) -> bool:
        """¿Las dos capas se solapan? Base del control de composición del agente."""
        la, lb = self.by_id(a), self.by_id(b)
        if not la or not lb:
            return False
        ax0, ay0, ax1, ay1 = self._layer_box(la)
        bx0, by0, bx1, by1 = self._layer_box(lb)
        return not (ax1 <= bx0 or bx1 <= ax0 or ay1 <= by0 or by1 <= ay0)

    def _layer_box(self, l: Layer) -> tuple[float, float, float, float]:
        w, h = l.size_at(self.canvas)
        cx, cy = l.center_px(self.canvas)
        return (cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2)

    # ── Mutaciones ────────────────────────────────────────────────────
    def _coerce_set(self, layer: "Layer", k: str, v: Any) -> bool:
        """Valida un par (campo, valor) antes de escribirlo en la capa.

        Devuelve False si el valor no es del tipo que el campo espera, y en ese
        caso no se escribe nada. El motivo: estos deltas llegan de un LLM y de
        un cliente HTTP. Un `z` que llega como texto rompe el `sorted()` de
        `_renumber` y tumba el lote entero de mutaciones; un `kind` inválido
        deja la capa con un tipo mentiroso y el compositor la trata como texto
        sin avisar. Descartar el cambio es mejor que romper el diseño.
        """
        if k == "transform":
            if not isinstance(v, dict):
                return False
            base = layer.transform.__dict__
            known = {}
            for k2 in Transform.__dataclass_fields__:
                if k2 not in v:
                    continue
                try:
                    fv = float(v[k2])
                except (TypeError, ValueError):
                    return False
                # NaN/Infinity no son JSON válido: si entran al grafo, la
                # persistencia en jsonb los rechaza y el cambio termina en un
                # 500. Una posición no finita no es una posición.
                if not math.isfinite(fv):
                    return False
                known[k2] = fv
            try:
                layer.transform = Transform(**{**base, **known}).clamped()
            except (TypeError, ValueError):
                return False
            return True
        if k == "kind":
            try:
                layer.kind = LayerKind(v)
            except ValueError:
                return False
            return True
        if k in ("blend", "align"):
            try:
                setattr(layer, k, type(getattr(layer, k))(v))
            except ValueError:
                return False
            return True
        if k in ("z",):
            if isinstance(v, bool) or not isinstance(v, (int, float)):
                return False
            layer.z = int(v)
            return True
        if k in ("visible", "locked"):
            if not isinstance(v, bool):
                return False
            setattr(layer, k, v)
            return True
        if k in ("fill",):
            if not isinstance(v, (list, tuple)) or not 3 <= len(v) <= 4:
                return False
            try:
                layer.fill = tuple(int(c) for c in v)
            except (TypeError, ValueError):
                return False
            return True
        if k in ("natural_size",):
            if isinstance(v, (list, tuple)) and len(v) == 2:
                try:
                    layer.natural_size = (int(v[0]), int(v[1]))
                except (TypeError, ValueError):
                    return False
                return True
            return False
        if k in ("transform", "id"):
            return False
        if not hasattr(layer, k):
            return False
        setattr(layer, k, v)
        return True

    def apply(self, delta: Delta) -> bool:
        """Aplica un delta in-place. Devuelve SI lo cambió de verdad.

        Nunca lanza por un delta mal formado: un lote de mutaciones puede venir
        con una capa medio inventada por el modelo, y perder el resto de los
        ajustes por eso sería peor que ignorar el que no se entiende.

        El bool importa porque "ignorado" y "aplicado" no es lo mismo: si un
        delta con una capa que no existe se cuela en el Applied y en la
        bitácora, la persona ve que la IA movió algo que no existe. El que
        llama decide qué hacer con los ignorados (informar, no publicar nota).
        """
        applied = False
        p = delta.payload if isinstance(delta.payload, dict) else {}
        try:
            if delta.op is DeltaOp.ADD_LAYER:
                raw = p.get("layer")
                if isinstance(raw, dict) and raw.get("id"):
                    self.layers.append(Layer.from_dict(raw))
                    applied = True
            elif delta.op is DeltaOp.UPDATE_LAYER:
                l = self.by_id(p.get("id"))
                if l:
                    sets = p.get("set")
                    if isinstance(sets, dict) and sets:
                        for k, v in sets.items():
                            self._coerce_set(l, k, v)
                        applied = True
            elif delta.op is DeltaOp.REMOVE_LAYER:
                lid = p.get("id")
                if lid is not None:
                    antes = len(self.layers)
                    self.layers = [l for l in self.layers if l.id != lid]
                    applied = len(self.layers) != antes
            elif delta.op is DeltaOp.REORDER:
                order = p.get("order")
                if isinstance(order, list):
                    rank = {lid: i for i, lid in enumerate(order)}
                    for l in self.layers:
                        nuevo = rank.get(l.id, l.z)
                        applied = applied or nuevo != l.z
                        l.z = nuevo
        except Exception:
            # Última red de seguridad: preferimos un delta perdido a un
            # grafo a medio mutar.
            pass

        self._renumber()
        # OJO: acá no puede quedar un `return self`. Es truthy, y como el
        # que llama decide con este bool si el delta entró en Applied y en la
        # bitácora, todo parecería aplicado.
        return applied

    def apply_all(self, deltas: list[Delta]) -> "SceneGraph":
        for d in deltas:
            self.apply(d)
        return self

    def _renumber(self) -> None:
        """Reasigna z a 0..n-1 según el orden actual, para que z nunca colisione."""
        for i, l in enumerate(self.ordered()):
            l.z = i

    def to_dict(self) -> dict:
        d = {"canvas": self.canvas, "layers": [l.to_dict() for l in self.ordered()]}
        if self.meta:
            d["meta"] = dict(self.meta)
        return d

    @classmethod
    def from_dict(cls, d: dict) -> "SceneGraph":
        """Construye el grafo desde lo persistido, tolerando basura.

        `d` viene de `compositor_meta->scene`, o sea de la base: un jsonb
        puede tener `scene` como lista, `layers` como dict, o una capa que es
        una string. Antes `d.get(...)` reventaba con AttributeError y el
        /mutate devolvía 500 — es decir, con la escena corrupta NO SE PODÍA
        ARRASTRAR para arreglarlo, que es justo lo que hay que poder hacer.
        Acá se normaliza: lo que no es un grafo se trata como grafo vacío, y
        el llamador decide si eso es un error (no hay nada que mutar) o no.
        """
        if not isinstance(d, dict):
            return cls()
        try:
            canvas = int(d.get("canvas", 1024))
        except (TypeError, ValueError):
            canvas = 1024
        layers_raw = d.get("layers")
        capas = []
        if isinstance(layers_raw, list):
            for x in layers_raw:
                if not isinstance(x, dict):
                    continue          # una capa basura no puede impedir abrir el resto
                try:
                    capas.append(Layer.from_dict(x))
                except (TypeError, ValueError, KeyError):
                    continue
        return cls(canvas=canvas, layers=capas)
