"""e2e v73.3 — verifica el 409 PIPELINE_BUSY en la API REAL, SIN tocar GPU.

Estrategia segura: tomamos el lock manualmente (SET NX EX, como haría el
worker al dequeue), y llamamos a POST /designs/generate con cualquier body.
El gate 409 se dispara ANTES de encolar → la GPU/job queue NO se tocan en
nada. Después liberamos con release (Lua compare-and-del).

Run (backend container):  python tests/e2e_pipeline_409.py
"""
from __future__ import annotations

import asyncio
import os

import httpx

from core.ports import PipelineLockPort
from infrastructure.redis import RedisPipelineLock as _RealLock

OWNER = "e2e-409-v73.3"
API = os.environ.get("INTERNAL_API", "http://api:8000")


async def main() -> None:
    lk: PipelineLockPort = _RealLock(os.environ.get("REDIS_URL", "redis://redis:6379/0"))

    # Limpio por si quedó un lock huérfano (sanity del worker también lo hace).
    await lk.force_clear()
    assert not await lk.is_busy()

    # Tomo el lock COMO LO HARÍA EL WORKER al arrancar un job.
    assert await lk.acquire(OWNER, ttl=60)
    print(f"[e2e] lock real ADQUIRIDO por {OWNER}")

    async with httpx.AsyncClient(base_url=API, timeout=15.0) as c:
        for path, payload in [
            ("/designs/generate", {"book_id": "no-book", "description": "x"}),
            ("/books/{probe-id}/analyze", {}),
            ("/books/{probe-id}/more-ideas", {}),
            ("/books/{probe-id}/variations", {}),
        ]:
            r = await c.post(path.format(probe_id="e2e"), json=payload)
            busy = r.status_code == 409 and "PIPELINE_BUSY" in r.text.upper()
            print(f"[e2e] {path:38} → HTTP {r.status_code}  busy={'SÍ' if busy else 'NO'}")
            if not busy:
                raise SystemExit(
                    f"✗ {path} NO dio 409 mientras el lock estaba puesto — gate roto"
                )

    # Libero — unlock compare-and-del.
    assert await lk.release(OWNER)
    assert not await lk.is_busy()
    print("[e2e] lock real LIBERADO — pipeline vuelve a estar libre ✔")
    print("[e2e] ✔ 409 PIPELINE_BUSY CONFIRMADO en API real (4 gates), sin GPU")


asyncio.run(main())
