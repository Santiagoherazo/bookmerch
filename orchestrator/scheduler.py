"""
ModelScheduler — el único ejecutor secuencial contra la GPU compartida.

Reemplaza la lógica que antes vivía repetida en cada handler de gpu_worker.py
(prepare_for_ollama/prepare_for_flux llamados job por job, sin visibilidad de
lo que había en cola). Acá:

  1. Cada llamada a Ollama o Flux entra a una de dos "carriles" (lanes).
  2. Antes de ejecutar, el scheduler espera un margen corto (BATCH_WINDOW_S)
     por si llegan más llamadas del mismo carril — así agrupa varios ANALYZE/
     MORE_IDEAS/VARIATIONS seguidos en un solo swap de VRAM, en vez de
     swapear en cada uno aunque no haga falta.
  3. Al llegar el turno de un carril, hace UN solo swap (ensure_ollama /
     ensure_flux) y despues drena TODO lo que se haya acumulado ahí — no
     vuelve a swapear hasta que el otro carril tenga trabajo pendiente.

No hay paralelismo real acá (sigue siendo una sola GPU, un trabajo a la vez)
— lo que se gana es evitar swaps innecesarios cuando jobs de distinto tipo
se intercalan en la cola de negocio.
"""

from __future__ import annotations
import asyncio
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from bm_logger import get_logger

L = get_logger("orchestrator")

LANE_OLLAMA = "ollama"
LANE_FLUX   = "flux"


@dataclass
class _PendingCall:
    lane:   str
    fn:     Callable[[], Awaitable[Any]]
    future: asyncio.Future
    label:  str
    enqueued_at: float


class ModelScheduler:
    def __init__(
        self,
        ensure_ollama: Callable[[str], Awaitable[None]],
        ensure_flux:   Callable[[str], Awaitable[None]],
        batch_window_s: float = 0.75,
    ):
        self._ensure_ollama = ensure_ollama
        self._ensure_flux   = ensure_flux
        self._batch_window_s = batch_window_s

        self._queue: list[_PendingCall] = []
        self._lock  = asyncio.Lock()
        self._wake  = asyncio.Event()
        self._current_lane: str | None = None
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        if self._task is None:
            self._task = asyncio.create_task(self._run_forever())
            L.ok("ModelScheduler arrancado")

    async def submit(self, lane: str, fn: Callable[[], Awaitable[Any]], label: str = "") -> Any:
        """
        Encola una llamada en el carril indicado y espera su resultado.
        `fn` es un callable sin argumentos (usar functools.partial/closure)
        que ejecuta la llamada real contra el adapter real.
        """
        loop = asyncio.get_event_loop()
        fut: asyncio.Future = loop.create_future()
        call = _PendingCall(lane=lane, fn=fn, future=fut, label=label, enqueued_at=time.time())

        async with self._lock:
            self._queue.append(call)
            queue_len = len(self._queue)
        self._wake.set()

        L.debug(f"[{lane}] encolado ({label or 'sin label'}) — {queue_len} pendientes")
        return await fut

    def queue_depth(self) -> dict:
        return {
            "total": len(self._queue),
            "ollama": sum(1 for c in self._queue if c.lane == LANE_OLLAMA),
            "flux":   sum(1 for c in self._queue if c.lane == LANE_FLUX),
            "current_lane": self._current_lane,
        }

    async def _run_forever(self) -> None:
        while True:
            await self._wake.wait()
            self._wake.clear()

            async with self._lock:
                if not self._queue:
                    continue
                first_lane = self._queue[0].lane

            # Debounce: si el próximo lote ya sería del mismo modelo que
            # está cargado ahora mismo, no hace falta esperar — no hay
            # swap que ahorrar. Si es un cambio de carril, sí esperamos
            # el margen corto por si se suman más del mismo tipo.
            if first_lane != self._current_lane:
                await asyncio.sleep(self._batch_window_s)

            async with self._lock:
                batch = [c for c in self._queue if c.lane == first_lane]
                self._queue = [c for c in self._queue if c.lane != first_lane]

            if not batch:
                continue

            ctx = f"lote de {len(batch)} — " + ", ".join(c.label for c in batch if c.label)[:120]
            try:
                if first_lane == LANE_OLLAMA:
                    await self._ensure_ollama(ctx)
                else:
                    await self._ensure_flux(ctx)
                self._current_lane = first_lane
            except Exception as e:
                L.error(f"Fallo preparando GPU para carril {first_lane}: {e}")
                for call in batch:
                    if not call.future.done():
                        call.future.set_exception(e)
                # seguimos: no queremos que un fallo de swap trabe el loop entero
                if self._queue:
                    self._wake.set()
                continue

            L.info(f"[{first_lane}] ejecutando lote de {len(batch)} llamada(s)")
            for call in batch:
                wait_s = time.time() - call.enqueued_at
                try:
                    result = await call.fn()
                    if not call.future.done():
                        call.future.set_result(result)
                except Exception as e:
                    L.error(f"[{first_lane}] error en '{call.label}': {e}")
                    if not call.future.done():
                        call.future.set_exception(e)
                if wait_s > 5:
                    L.warn(f"[{first_lane}] '{call.label}' esperó {wait_s:.1f}s en cola")

            async with self._lock:
                if self._queue:
                    self._wake.set()
