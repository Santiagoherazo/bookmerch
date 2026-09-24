"""v73.3 — sonda de rutas API reales (solo GET, sin tocar GPU/cola)."""
from __future__ import annotations

import asyncio

import httpx

BASE = "http://localhost:8000"


async def main() -> None:
    async with httpx.AsyncClient(base_url=BASE, timeout=20.0) as c:
        for url in ("/api/v1/books", "/books", "/api/books", "/designs",
                    "/healthz", "/api/v1/designs"):
            try:
                r = await c.get(url)
                tail = r.text.replace("\n", " ")[:70]
                print(f"GET {url:24} → {r.status_code:3d}  {tail}")
            except Exception as e:
                print(f"GET {url:24} → EXC {str(e)[:60]}")


asyncio.run(main())
