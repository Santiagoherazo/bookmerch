"""v73.3 — reinicio SEGURO de backend+gpu-worker SOLO cuando el lock está libre.

Regla v73 (crash real): NUNCA cortar un análisis/pipeline en curso. Sigue el
lock GLOBAL real (RedisPipelineLock). Si está OCUPADO → NO toca nada y sale
con código 2 (el usuario decide cuándo reintentar con GPU libre). Si está
LIBRE → `docker compose restart backend gpu-worker` es SEGURO y se ejecuta.

Sin GPU → nunca se enciende: basta el lock.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys

from infrastructure.redis import RedisPipelineLock

REDIS_URL = os.environ.get("REDIS_URL", "redis://redis:6379/0")


async def _lock_free() -> bool:
    lk = RedisPipelineLock(REDIS_URL)
    # Sonda mía/serie: libero SOLO si yo soy el owner (compare-and-del), nunca
    # force_clear (no pisar un análisis real aunque el suyo esté colgado).
    if await lk.owner() and not await lk.is_busy():
        pass
    return not await lk.is_busy()


async def main() -> int:
    lk = RedisPipelineLock(REDIS_URL)
    if await lk.is_busy():
        print(f"LOCK OCUPADO → owner={await lk.owner()} — NO reinicio "
              f"(regla v73: GPU/GPU2 intacta). Reintentar con cola vacía.")
        return 2

    # Lock libre → restart de Procesos (nivel DOCKER, no toca datos ni GPU).
    print("LOCK LIBRE → docker compose restart backend gpu-worker")
    cmd = ["docker", "compose", "restart", "backend", "gpu-worker"]
    r = subprocess.run(cmd, capture_output=True, text=True)
    print(f"  exit={r.returncode}  {r.stdout.strip()[:110]}")
    return r.returncode


sys.exit(asyncio.run(main()))
