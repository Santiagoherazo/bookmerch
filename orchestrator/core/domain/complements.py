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
        )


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
