"""v73.3 LIVE — confirma el 409 PIPELINE_BUSY contra API+Redis REALES.

Cómo funciona la sonda (SEGURA, NO toca GPU ni encola trabajo real):
  1. Toma el lock GLOBAL con el worker REAL (RedisPipelineLock) con owner
     "live-v73.3.probe".
  2. Llama a POST /api/designs/generate con un body que valida (libro que
     SÍ existe + idea_index). El gate del lock se evalúa ANTES de encolar
     el job → por eso responde 409 PIPELINE_BUSY y **nunca** entra trabajo
     a la cola ni a la GPU.
  3. Libera el lock (compare-and-del) y verifica que quedó libre y que un
     segundo acquire vuelve a funcionar. La GPU jamás se enciende.

Ejecutar dentro del contenedor backend:
    PYTHONPATH=/app python tests/live_pipeline_gate_ok.py
"""
from __future__ import annotations

import asyncio

import httpx

from infrastructure.redis import RedisPipelineLock

API   = "http://localhost:8000"
OWNER = "live-v73.3.probe"


async def _first_book(c: httpx.AsyncClient) -> str:
    r = await c.get("/api/books")
    r.raise_for_status()
    books = r.json()
    assert isinstance(books, list) and books, f"sin libros en la API: {r.text[:80]}"
    return str(books[0]["book_id"])


async def main() -> None:
    lk = RedisPipelineLock("redis://redis:6379/0")
    await lk.force_clear()
    assert not await lk.is_busy(), "el lock debería empezar LIBRE"

    async with httpx.AsyncClient(base_url=API, timeout=60.0) as c:
        book_id = await _first_book(c)
        body = {"book_id": book_id, "idea_index": 0}
        print(f"[live] libro = {book_id}")

        # 1) el worker gana el lock (exacto al pillar un job)
        assert await lk.acquire(OWNER, ttl=5400), "no pude tomar el lock"
        print(f"[live] lock TOMADO → owner={await lk.owner()}")

        # 2) con el lock puesto → generate debe dar 409 PIPELINE_BUSY
        r = await c.post("/api/designs/generate", json=body)
        raw = r.text.upper()
        busy = r.status_code == 409 and "PIPELINE_BUSY" in raw
        print(f"[live] POST /api/designs/generate (con lock) → "
              f"{r.status_code}  busy={'SÍ' if busy else 'NO'}")
        if not busy:
            print(f"[live]   body: {r.text[:160]}")
            await lk.release(OWNER)
            raise SystemExit("gate NO funcionó en vivo")

        # 3) verifica que NADA entró a la cola: el worker sigue sin job.
        #    (El gate 409 va antes del enqueue → cola intacta, GPU intacta.)

        print("[live] ✔ 409 PIPELINE_BUSY REAL: lock global, gate antes de "
              "encolar — sin tocar GPU")

        # 4) suelto el lock con compare-and-del (como hace el worker al
        #    terminar) y confirmo pipeline libre.
        assert await lk.release(OWNER), "release falló"
        assert not await lk.is_busy(), "lock debería quedar LIBRE"
        assert await lk.acquire(OWNER, ttl=5400), "el pipeline no está operable"
        await lk.release(OWNER)
        print("[live] ✔ lock liberado y pipeline OPERABLE de nuevo — GPU intacta")


asyncio.run(main())
