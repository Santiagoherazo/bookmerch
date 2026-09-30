"""
F2 — Mutaciones del SceneGraph en vivo.

El grafo ya existe (F0) y ya se ve mientras se compone (F1). Falta la pieza que
lo convierte en un copiloto: poder **cambiar** una capa sin reejecutar el
render. Este caso de uso es el único lugar por donde se muta el diseño, y lo
usan los dos actores por igual:

    - la IA, que propone deltas (mover, escalar, rotar, cambiar texto/color);
    - la persona, que arrastra una capa en el canvas.

Que sea uno solo importa: si el usuario y la IA mutaran por caminos distintos,
volveríamos a tener dos verdades y el mismo tipo de deriva que ya nos costó
corregir en los duplicados de imagen y en el árbol orchestrator/backend.

Regla de oro: el delta se aplica al grafo, se persiste, y recién entonces se
publica en el canal en vivo. Si la persistencia falla, no se publica nada —
así el canvas nunca muestra un cambio que el servidor no guardó.
"""

from __future__ import annotations

import asyncio
import logging
import os
import random
import time
from typing import Any, Optional

from core.domain.scene import Delta, SceneGraph

log = logging.getLogger("bookmerch.scene")

# Reintentos y espera al tomar el lock de un diseño. La sección crítica incluye
# una escritura a Postgres, así que con varias mutaciones a la vez hay que
# esperar de verdad: medido, 4 concurrentes necesitan ~1 s para drainar. El
# jitter evita que los que esperan encolen en el mismo instante y se pisen entre
# ellos al reintentar.
_LOCK_ATTEMPTS = 8
_LOCK_BACKOFF  = 0.04
_LOCK_MAX_WAIT = 1.5


class ConflictError(Exception):
    """Mutación en curso: otro actor tiene el lock de esta escena."""


def _json_safe(obj: Any) -> Any:
    """Reemplaza floats no finitos por None, en profundidad.

    Hace falta porque `applied` hace eco del delta tal como lo mandó el
    cliente, y la respuesta se serializa con `allow_nan=False`: un NaN que
    sobrevivió a la validación del dominio (porque no se aplicó, pero sí se
    cuánt) convertía un cambio inocuo en un 500. El grafo guardado nunca
    contiene NaN; este es sólo el camino de informational.
    """
    import math as _math
    if isinstance(obj, float):
        return obj if _math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    return obj


class MutateSceneUseCase:
    def __init__(self, design_repo, live_scene_port):
        self._designs = design_repo
        self._live = live_scene_port

    async def _load_design(self, design_id: str):
        """Lee el diseño por la vía async cuando el repo la expone. El backend
        corre en el loop de uvicorn; los wrappers sync (que usan el loop del
        worker) no sirven acá."""
        fn = getattr(self._designs, "find_by_id_async", None)
        if callable(fn):
            return await fn(design_id)
        return self._designs.find_by_id(design_id)

    async def _save_scene(self, design_id: str, scene: dict) -> None:
        fn = getattr(self._designs, "update_scene_async", None)
        if callable(fn):
            await fn(design_id, scene)
        else:
            self._designs.update_scene(design_id, scene)

    async def load_scene_async(self, design_id: str) -> Optional[dict]:
        """Devuelve el grafo vigente (canal en vivo si hay, si no el persistido).

        Es lo que lee el agente antes de decidir: si la persona movió algo hace
        un segundo, la IA tiene que razonar sobre ese estado, no sobre el que
        había cuando terminó el render.
        """
        design = await self._load_design(design_id)
        if not design:
            return None
        try:
            live = await self._live.read_async(design_id)
            if live and live.get("scene"):
                return live["scene"]
        except Exception:
            pass
        meta = getattr(design, "compositor_meta", None) or {}
        return meta.get("scene")

    async def execute_async(self, design_id: str,
                            deltas: list[dict],
                            source: str = "manual") -> dict:
        """Aplica `deltas` (dict con op/payload/reason) al grafo del diseño.

        `source` dice quién decidió ("agente" o "manual") y viaja al canal en
        vivo para que la persona pueda distinguir de quién es cada cambio.

        Devuelve el grafo resultante. Lanza ValueError si el diseño no existe o
        no tiene grafo todavía.
        """
    async def _current_scene(self, design_id: str, design) -> dict:
        """Lee el grafo vigente. La fuente más reciente es el canal en vivo si
        el worker (o una mutación previa) acaba de publicar; si no, el
        persistido."""
        try:
            live = await self._live.read_async(design_id)
            if live and live.get("scene"):
                return live["scene"]
        except Exception:
            pass
        meta = getattr(design, "compositor_meta", None) or {}
        scene_dict = meta.get("scene")
        if not scene_dict:
            raise ValueError("El diseño todavía no tiene una escena que mutar")
        return scene_dict

    async def _mutate_locked(self, design_id: str, design, deltas: list[dict],
                             source: str) -> dict:
        """El read-modify-write completo. Se ejecuta con el lock tomado."""
        scene_dict = await self._current_scene(design_id, design)

        graph = SceneGraph.from_dict(scene_dict)
        applied = []
        for d in deltas or []:
            try:
                delta = Delta.from_dict(d)
            except Exception as e:
                log.warning("delta inválido ignorado (%s): %s", e, d)
                continue
            graph.apply(delta)
            applied.append(_json_safe(delta.to_dict()))

        out = graph.to_dict()

        # Persistir ANTES de publicar: el canvas nunca debe ver un estado que el
        # servidor no haya guardado.
        await self._save_scene(design_id, out)

        # Cada delta lleva su motivo al canal, para que el creator vea qué hizo
        # cada actor y por qué. Sin esto la IA sería una caja negra editable.
        # El payload se revalida acá porque `applied` guarda lo que el delta
        # traía, y un cliente puede mandar cualquier cosa.
        notes = []
        for d in applied:
            p = d.get("payload")
            notes.append({
                "source": source,
                "op": d.get("op"),
                "layer": p.get("id") if isinstance(p, dict) else None,
                "reason": str(d.get("reason") or "").strip()[:180],
            })
        try:
            self._live.publish(design_id, out, status="live", done=False, notes=notes)
        except TypeError:
            # Puerto viejo sin `notes`: el copiloto degrada, no rompe.
            self._live.publish(design_id, out, status="live", done=False)
        except Exception as e:
            log.warning("no se pudo publicar la escena mutada: %s", e)

        return {"scene": out, "applied": applied, "notes": notes}

    async def execute_async(self, design_id: str,
                            deltas: list[dict],
                            source: str = "manual") -> dict:
        """Aplica `deltas` (dict con op/payload/reason) al grafo del diseño.

        `source` dice quién decidió ("agente" o "manual") y viaja al canal en
        vivo para que la persona pueda distinguir de quién es cada cambio.

        Devuelve el grafo resultante. Lanza ValueError si el diseño no existe o
        no tiene grafo todavía.
        """
        design = await self._load_design(design_id)
        if not design:
            raise ValueError(f"Diseño no encontrado: {design_id}")

        acquire = getattr(self._live, "acquire_mutation_async", None)
        release = getattr(self._live, "release_mutation_async", None)

        if not (callable(acquire) and callable(release)):
            # Puerto sin lock: se aplica igual. Es peor que serializar, pero
            # bloquear todas las mutaciones por una dependencia que falta
            # sería peor todavía.
            return await self._mutate_locked(design_id, design, deltas, source)

        # Read-modify-write serializado. Sin esto, dos mutaciones concurrentes
        # (la persona arrastrando y el agente moviendo otra capa) leen el mismo
        # grafo y la segunda escritura pisa a la primera: un cambio desaparece
        # sin aviso. Medido: 4 mutaciones simultáneas perdían hasta 2.
        owner = f"{source}:{os.getpid()}:{time.time_ns()}"
        deadline = time.monotonic() + _LOCK_MAX_WAIT
        for attempt in range(_LOCK_ATTEMPTS):
            if await acquire(design_id, owner):
                try:
                    # El diseño se relee DENTRO del lock: si otro actor mutó
                    # mientras esperábamos, hay que partir de su versión.
                    design = await self._load_design(design_id) or design
                    return await self._mutate_locked(design_id, design, deltas, source)
                finally:
                    await release(design_id, owner)
            if time.monotonic() >= deadline:
                break
            await asyncio.sleep(_LOCK_BACKOFF * (attempt + 1) * random.uniform(0.7, 1.3))

        # Lock tomado por otro actor y no se liberó a tiempo. Se prefiere
        # devolver un error explícito antes que pisar su cambio en silencio.
        raise ConflictError(
            f"La escena de {design_id} está siendo modificada ahora mismo; "
            "reintentá en un momento."
        )
