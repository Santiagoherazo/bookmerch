"""
Gestión de VRAM — ÚNICO lugar del sistema que descarga/carga modelos.

Portado tal cual desde backend/worker/gpu_worker.py (funciones unload_ollama,
unload_flux, prepare_for_ollama, prepare_for_flux, _vram_status, _log_vram,
_ollama_vram_mb). La lógica de reintentos/verificación de VRAM es la misma
que ya estaba probada en producción — lo único que cambia es DÓNDE vive:
antes estaba duplicada/dispersa en cada handler del worker, ahora es el
único punto de entrada, y todo lo demás en el sistema (worker, y a futuro
narrative_copy/gemini) llama al scheduler en vez de tocar esto directo.
"""

from __future__ import annotations
import asyncio
import httpx

from bm_logger import get_logger
from core.domain.entities import GpuOwner

L = get_logger("orchestrator")


class VramManager:
    def __init__(self, ollama_url: str, comfyui_url: str, ollama_model: str, gpu_state):
        self._ollama_url  = ollama_url
        self._comfyui_url = comfyui_url
        self._ollama_model = ollama_model
        self._gpu_state = gpu_state  # RedisGpuStatePort — para que /api/jobs/status del backend siga andando

    async def _vram_status(self) -> dict:
        try:
            async with httpx.AsyncClient(timeout=5.0) as c:
                resp = await c.get(f"{self._comfyui_url}/system_stats")
                data = resp.json()
            sys_info = data.get("system", {})
            vt = sys_info.get("vram_total", 0) // 1024 // 1024
            vf = sys_info.get("vram_free",  0) // 1024 // 1024
            if vt > 0:
                return {"free_mb": vf, "total_mb": vt, "used_mb": vt - vf, "source": "comfyui"}
        except Exception:
            pass

        try:
            import subprocess
            out = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=memory.used,memory.total",
                 "--format=csv,noheader,nounits"],
                timeout=5, text=True,
            ).strip().split("\n")[0]
            parts = out.split(",")
            if len(parts) >= 2:
                used_mb  = int(parts[0].strip())
                total_mb = int(parts[1].strip())
                return {"free_mb": total_mb - used_mb, "total_mb": total_mb,
                        "used_mb": used_mb, "source": "nvidia-smi"}
        except Exception:
            pass

        return {"free_mb": -1, "total_mb": 0, "used_mb": 0, "source": "unavailable"}

    async def _log_vram(self, context: str = ""):
        v = await self._vram_status()
        if v["source"] == "unavailable":
            L.warn(f"VRAM no disponible{' — ' + context if context else ''}")
            return
        pct_str = f" ({v['used_mb']/v['total_mb']*100:.1f}% ocupado)" if v["total_mb"] > 0 else ""
        msg = f"VRAM [{v['source']}]: {v['free_mb']}/{v['total_mb']} MB libre | {v['used_mb']} MB en uso{pct_str}"
        if context:
            msg += f"  [{context}]"
        L.info(msg)

    async def _ollama_vram_mb(self) -> int:
        try:
            async with httpx.AsyncClient(timeout=5.0) as c:
                data = (await c.get(f"{self._ollama_url}/api/ps")).json()
            total = sum(m.get("size_vram", 0) for m in data.get("models", []))
            return total // 1024 // 1024
        except Exception:
            return 0

    async def unload_ollama(self, ctx: str = "") -> None:
        label = f"unload_ollama{' — ' + ctx if ctx else ''}"

        vram_already_free = await self._ollama_vram_mb()
        if vram_already_free == 0:
            L.debug(f"Ollama ya sin modelo en VRAM — skip unload ({label})")
            return

        L.info(f"Descargando Ollama de VRAM... ({label})")

        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=20.0) as c:
                    await c.post(
                        f"{self._ollama_url}/api/generate",
                        json={"model": self._ollama_model, "keep_alive": 0, "prompt": "", "stream": False},
                    )
                L.debug(f"  keep_alive=0 enviado (intento {attempt + 1})")
            except Exception as e:
                L.warn(f"  unload_ollama intento {attempt + 1}: {type(e).__name__}: {e}")

            await asyncio.sleep(1)
            vram_mb = await self._ollama_vram_mb()
            if vram_mb == 0:
                L.ok(f"Ollama descargado de VRAM (intento {attempt + 1})")
                return
            L.info(f"  Ollama aun usa {vram_mb} MB VRAM — reintentando...")

        L.warn("Ollama no confirmo liberacion de VRAM tras 3 intentos — continuando")

    async def unload_flux(self, ctx: str = "") -> None:
        label = f"unload_flux{' — ' + ctx if ctx else ''}"
        L.info(f"Descargando Flux de VRAM... ({label})")

        for attempt in range(3):
            try:
                async with httpx.AsyncClient(timeout=15.0) as c:
                    resp = await c.post(
                        f"{self._comfyui_url}/free",
                        json={"unload_models": True, "free_memory": True},
                    )
                    L.debug(f"  /free status={resp.status_code} (intento {attempt + 1})")
            except Exception as e:
                L.warn(f"  unload_flux intento {attempt + 1}: {type(e).__name__}: {e}")

            await asyncio.sleep(1)
            v = await self._vram_status()
            if v["source"] == "unavailable":
                L.warn("  ComfyUI no responde — asumiendo VRAM libre")
                return
            if v["free_mb"] > 4000:
                L.ok(f"Flux descargado de VRAM (intento {attempt + 1}) — {v['free_mb']} MB libres")
                return
            L.info(f"  VRAM aun baja: {v['free_mb']} MB libres — reintentando descarga...")

        v = await self._vram_status()
        L.warn(f"Flux puede seguir en VRAM — {v['free_mb']} MB libres — procediendo con precaucion")

    async def ensure_ollama(self, ctx: str = "") -> None:
        """Libera Flux (si hace falta) y deja la GPU lista para Ollama."""
        L.info(f"Preparando GPU para Ollama {('— ' + ctx) if ctx else ''}...")
        await self.unload_flux(ctx)
        await self._log_vram("pre-Ollama")
        await self._gpu_state.set_owner(GpuOwner.OLLAMA)

    async def ensure_flux(self, ctx: str = "") -> None:
        """Libera Ollama (si hace falta) y deja la GPU lista para Flux."""
        L.info(f"Preparando GPU para Flux {('— ' + ctx) if ctx else ''}...")
        await self.unload_ollama(ctx)
        await self._log_vram("pre-Flux")
        await self._gpu_state.set_owner(GpuOwner.FLUX)
