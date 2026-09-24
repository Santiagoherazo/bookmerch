"""Brief estructurado — FASE 0 brain/diseño (plan FRENTE 1, opción A).

Contrato de ENTRADA formal de ideas. Módulo hermético (solo Pydantic) para
poder testearse sin levantar el container ni el wiring de FastAPI.

Gate de comportamiento: si V2_BRIEF=off (settings.v2_brief=False, default),
AnalyzeRequest.brief se IGNORA por completo → el contrato desplegado queda
idéntico. En ON se aplica de forma mínima dentro de generate_ideas:
n_ideas (capa), mood (override de tono en systems), tecnicas+vetos
(whitelist / prohibiciones). angulos/positions/paleta solo viajan y se
persisten, logueando "pendiente de F2/F3" (sin fallar).
"""

from __future__ import annotations

from typing import Optional as Opt
from pydantic import BaseModel, field_validator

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

N_IDEAS_MIN  = 4
N_IDEAS_MAX  = 12
PALETA_MAX   = 4
TECNICAS_MAX = 5
VETOS_MAX    = 12
POSITIONS_MAX = 6


class BriefSpec(BaseModel):
    """Brief estructurado que viaja en AnalyzeRequest.brief y en el GpuJob.

    Validación Pydantic estricta: campos fuera de los límites o etiquetas de
    ángulo fuera de la lista cerrada → HTTP 422 con detail claro. Sin embargo,
    nada de esto cambia el contrato desplegado mientras V2_BRIEF esté en OFF.
    """
    model_config = {"extra": "forbid"}

    n_ideas:   Opt[int]        = None   # override del conteo default (15), caps 4..12
    mood:      Opt[str]        = None   # tono objetivo — override de tono_dominante en sistemas
    paleta:    Opt[list[str]]  = None   # 2-4 hex forzados (pendiente de aplicar: F2)
    tecnicas:  Opt[list[str]]  = None   # whitelist de técnicas de ilustración (máx 5)
    angulos:   Opt[list[str]]  = None   # subset de ANGULOS_BRAIN_V2 — solo viaja (rotación F2)
    vetos:     Opt[list[str]]  = None   # objetos/frases a evitar (máx 12) — prohibiciones
    positions: Opt[list[str]]  = None   # posiciones de prenda objetivo (uso visual F3)

    @field_validator("n_ideas")
    @classmethod
    def _check_n_ideas(cls, v: Opt[int]) -> Opt[int]:
        if v is None:
            return v
        if v < N_IDEAS_MIN or v > N_IDEAS_MAX:
            raise ValueError(
                f"n_ideas debe estar entre {N_IDEAS_MIN} y {N_IDEAS_MAX} (recibido {v})"
            )
        return v

    @field_validator("paleta")
    @classmethod
    def _check_paleta(cls, v: Opt[list[str]]) -> Opt[list[str]]:
        if v is None:
            return v
        if not v:
            raise ValueError("paleta no puede ser una lista vacía")
        if len(v) > PALETA_MAX:
            raise ValueError(f"paleta admite máximo {PALETA_MAX} colores (recibidos {len(v)})")
        for c in v:
            if not (isinstance(c, str) and len(c) in (4, 7) and c.startswith("#")):
                raise ValueError(f"paleta debe contener hex (#RRGGBB o #RGB): '{c}' inválido")
        return v

    @field_validator("tecnicas")
    @classmethod
    def _check_tecnicas(cls, v: Opt[list[str]]) -> Opt[list[str]]:
        if v is None:
            return v
        if not v:
            raise ValueError("tecnicas no puede ser una lista vacía")
        if len(v) > TECNICAS_MAX:
            raise ValueError(f"tecnicas admite máximo {TECNICAS_MAX} (recibidas {len(v)})")
        return v

    @field_validator("angulos")
    @classmethod
    def _check_angulos(cls, v: Opt[list[str]]) -> Opt[list[str]]:
        if v is None:
            return v
        if not v:
            raise ValueError("angulos no puede ser una lista vacía")
        _valid = set(ANGULOS_BRAIN_V2)
        for a in v:
            if a not in _valid:
                raise ValueError(f"angulo '{a}' no es una de las 8 etiquetas de brain-v2")
        return v

    @field_validator("vetos")
    @classmethod
    def _check_vetos(cls, v: Opt[list[str]]) -> Opt[list[str]]:
        if v is None:
            return v
        if len(v) > VETOS_MAX:
            raise ValueError(f"vetos admite máximo {VETOS_MAX} (recibidos {len(v)})")
        return v

    @field_validator("positions")
    @classmethod
    def _check_positions(cls, v: Opt[list[str]]) -> Opt[list[str]]:
        if v is None:
            return v
        if len(v) > POSITIONS_MAX:
            raise ValueError(f"positions admite máximo {POSITIONS_MAX} (recibidas {len(v)})")
        return v


def resolve_analyze_brief(body_brief: Opt[dict], flag_on: bool) -> Opt[dict]:
    """Devuelve el brief a encolar según el gate V2_BRIEF.

    flag_on == False → el brief estructurado se descarta por completo y el
    comportamiento del pipeline queda idéntico al contrato desplegado.
    """
    if body_brief is None:
        return None
    if not flag_on:
        return None
    return body_brief