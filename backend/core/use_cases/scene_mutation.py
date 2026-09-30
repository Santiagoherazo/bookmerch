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

import logging
from typing import Any, Optional

from core.domain.scene import Delta, SceneGraph

log = logging.getLogger("bookmerch.scene")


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
        design = await self._load_design(design_id)
        if not design:
            raise ValueError(f"Diseño no encontrado: {design_id}")

        # La fuente más reciente es el canal en vivo si el worker (o una
        # mutación previa) acaba de publicar; si no, el grafo persistido.
        scene_dict = None
        try:
            live = await self._live.read_async(design_id)
            if live and live.get("scene"):
                scene_dict = live["scene"]
        except Exception:
            live = None
        if not scene_dict:
            meta = getattr(design, "compositor_meta", None) or {}
            scene_dict = meta.get("scene")
        if not scene_dict:
            raise ValueError("El diseño todavía no tiene una escena que mutar")

        graph = SceneGraph.from_dict(scene_dict)
        applied = []
        for d in deltas or []:
            try:
                delta = Delta.from_dict(d)
            except Exception as e:
                log.warning("delta inválido ignorado (%s): %s", e, d)
                continue
            graph.apply(delta)
            applied.append(delta.to_dict())

        out = graph.to_dict()

        # Persistir ANTES de publicar: el canvas nunca debe ver un estado que el
        # servidor no haya guardado.
        await self._save_scene(design_id, out)

        # Cada delta lleva su motivo al canal, para que el creator vea qué hizo
        # cada actor y por qué. Sin esto la IA sería una caja negra editable.
        notes = [
            {
                "source": source,
                "op": d.get("op"),
                "layer": (d.get("payload") or {}).get("id"),
                "reason": (d.get("reason") or "").strip()[:180],
            }
            for d in applied
        ]
        try:
            self._live.publish(design_id, out, status="live", done=False, notes=notes)
        except TypeError:
            # Puerto viejo sin `notes`: el copiloto degrada, no rompe.
            self._live.publish(design_id, out, status="live", done=False)
        except Exception as e:
            log.warning("no se pudo publicar la escena mutada: %s", e)

        return {"scene": out, "applied": applied, "notes": notes}
