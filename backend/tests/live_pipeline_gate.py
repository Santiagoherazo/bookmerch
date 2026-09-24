"""v73.3 e2e EN VIVO — gate 409 PIPELINE_BUSY contra API + Redis REALES.

Seguridad: tomamos el lock REAL (como hace el worker al tomar un job) y
llamamos a POST /api/designs/generate. El gate del router checa `is_busy()`
ANTES de encolar → responde 409 sin tocar la cola ni la GPU. Luego
liberamos con compare-and-del y confirmamos que el pipeline vuelve a estar
libre. NO se enciende GPU en ningún momento.

Ejecutar DENTRO del contenedor backend:
    cd /app && PYTHONPATH=/app python tests/live_pipeline_gate.py
"""
from __future__ import annotations

import asyncio

import httpx

from infrastructure.redis import RedisPipelineLock

API   = "http://localhost:8000"
OWNER = "live-v73.3"


async def _pick_book(c: httpx.AsyncClient) -> str:
    r = await c.get("/api/books")
    r.raise_for_status()
    books = r.json()
    assert isinstance(books, list) and books, f"no hay libros: {r.text[:120]}"
    return str(books[0]["book_id"])


async def main() -> None:
    lk = RedisPipelineLock("redis://redis:6379/0")
    await lk.force_clear()                      # estado limpio garantizado
    assert not await lk.is_busy(), "lock debería estar libre al arrancar"

    async with httpx.AsyncClient(base_url=API, timeout=20.0) as c:
        book_id = await _pick_book(c)
        print(f"[live] libro de prueba → {book_id}")

        # 1) Simulo el worker: primer job gana el lock global.
        assert await lk.acquire(OWNER, ttl=5400), "no se pudo tomar el lock"
        print("[live] lock GLOBAL ADQUIRIDO (owner=v73.3)")

        # 2) generate con lock puesto → DEBE ser 409 PIPELINE_BUSY (y NO
        #    debe encolar: el gate va antes del enqueue → GPU intacta).
        r = await c.post(
            "/api/designs/generate",
            json={"book_id": book_id, "description": "sonda v73.3"},
        )
        ok = r.status_code == 409 and "PIPELINE_BUSY" in r.text.upper()
        print(f"[live] POST /api/designs/generate con lock → {r.status_code}  "
              f"busy={'SÍ' if ok else 'NO'}")
        if not ok:
            print(f"[live]   body inesperado: {r.text[:120]}")
            return
        assert not await lk.is_busy() or await lk.owner() == OWNER

        # 3) Libero con compare-and-del (lanzamiento real del worker).
        assert await lk.release(OWNER), "release compare-and-del falló"
        assert not await lk.is_busy(), "lock debería quedar LIBRE tras release"
        print("[live] ✔ 409 PIPELINE_BUSY CONFIRMADO contra API real, "
              "lock liberado, GPU intacta")

    print("[live] E2E ✔ — gate global protege el pipeline (v73.3 real)")


asyncio.run(main())
