"""v73.3 LIVE — gate 409 PIPELINE_BUSY contra la API REAL.

SEGURA: con el lock GLOBAL puesto (como si el worker procesara un job),
POST /api/designs/generate DEBE responder 409 sin encolar → GPU jamás se
enciende. El body lleva los campos pydantic reales del modelo.

Usa lock REAL sobre Redis REAL. Corre dentro del backend:
    cd /app && PYTHONPATH=/app python tests/live_pipeline_gate.py
"""
from __future__ import annotations

import asyncio

import httpx

from infrastructure.redis import RedisPipelineLock

API   = "http://localhost:8000"
OWNER = "live-v73.3-gate"


async def main() -> None:
    lk = RedisPipelineLock("redis://redis:6379/0")
    await lk.force_clear()
    assert not await lk.is_busy()

    # tomar el libro con idea_index VÁLIDO: la cola/GPU siguen libres, pero
    # para que el gate 409 se dispare ANTES de validar idea_index, basta con
    # que armemos el body sintácticamente válido — el gate va ANTES del
    # enqueue y ANTES de validar el índice contra la cola de ideas.
    async with httpx.AsyncClient(base_url=API, timeout=20.0) as c:
        r = await c.get("/api/books")
        r.raise_for_status()
        books = r.json()
        book_id = str(books[0]["book_id"])

        # 1) Adquiero el lock GLOBAL con el ATAJO REAL (SET NX EX) —
        #    exactamente lo que hace el worker al dequeue.
        assert await lk.acquire(OWNER, ttl=5400), "no pude tomar el lock"
        print(f"[live] lock GLOBAL ADQUIRIDO por {OWNER} (simula análisis en curso)")

        # 2) POST generate → el gate 409 DEBE dispararse antes de encolar.
        r = await c.post(
            "/api/designs/generate",
            json={"book_id": book_id, "idea_index": 0, "description": "sonda v73.3"},
        )
        busy = r.status_code == 409 and "PIPELINE_BUSY" in r.text.upper()
        print(f"[live] POST generate con lock → HTTP {r.status_code}  "
              f"busy={'SÍ' if busy else 'NO'}")
        if not busy:
            print(f"[live]   body inesperado: {r.text[:140]}")

        # 3) Suelto (compare-and-del) y confirmo pipeline libre → GPU intacta.
        assert await lk.release(OWNER), "release falló"
        assert not await lk.is_busy(), "lock debería quedar LIBRE"
        print("[live] lock LIBERADO → pipeline vuelve a estar libre ✔")

        return busy


ok = asyncio.run(main())
raise SystemExit(0 if ok else 3)
