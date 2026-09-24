"""v73.3 — decide safe-restart: SOLO reinicia si NO hay análisis (lock libre).
Método: from infrastructure.redis import RedisPipelineLock.
Requisito v73: nunca cortar un análisis en curso."""
from __future__ import annotations

import asyncio

from infrastructure.redis import RedisPipelineLock


async def main() -> None:
    lk = RedisPipelineLock("redis://redis:6379/0")
    busy = await lk.is_busy()
    owner = await lk.owner()
    if busy:
        print(f"LIVE busy=SÍ owner={owner}  →  NO reiniciar (job en curso)")
    else:
        print("LIVE busy=NO           →  SAFE-RESTART PERMITIDO")


asyncio.run(main())
