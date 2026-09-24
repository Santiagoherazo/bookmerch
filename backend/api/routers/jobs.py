"""Router de sistema — GPU, setup, LLM config."""

from fastapi import APIRouter, HTTPException, Depends
from pydantic import BaseModel
from container import get_container, WebContainer as Container
from api.dependencies import admin_required

router = APIRouter(prefix="/api/jobs", tags=["system"])


class SwitchModeRequest(BaseModel):
    mode: str  # "local" | "remote"


@router.get("/ping-ollama")
async def ping_ollama(c: Container = Depends(get_container)):
    return await c.llm.ping()


@router.get("/ping-flux")
async def ping_flux(c: Container = Depends(get_container)):
    return await c.flux.ping()


@router.get("/vram")
async def vram_status(c: Container = Depends(get_container)):
    return await c.get_gpu_status.execute()


@router.post("/vram/clear-queue", dependencies=[Depends(admin_required)])
async def clear_queue(c: Container = Depends(get_container)):
    """FIX-AUDITORÍA: vacía la cola de GPU completa (de todos los usuarios) —
    antes cualquiera sin autenticarse podía hacer esto. Ahora exige admin."""
    removed = await c.clear_gpu_queue.execute()
    return {"jobs_removed": removed}


@router.get("/setup/status")
async def setup_status(c: Container = Depends(get_container)):
    """
    Retorna el estado del setup.
    Nunca devuelve 500 — si Redis no responde devuelve valores seguros
    para que el frontend pueda mostrarlo sin bloquearse.
    Ollama y Flux son servicios independientes: ollama_ready puede ser True
    antes de que flux_ready lo sea.
    """
    try:
        state = await c.get_setup.execute()
        # Leer progreso de descarga de Flux (publicado por download_models.py)
        flux_progress = ""
        try:
            # v59.4: cliente Redis async — antes era un cliente sync ad-hoc
            # creado en cada request, bloqueando el event loop hasta 2s.
            import redis.asyncio as redis_async_lib
            import os
            r = redis_async_lib.from_url(
                os.getenv("REDIS_URL", "redis://redis:6379"),
                decode_responses=True, socket_timeout=2
            )
            flux_progress = await r.get("setup:flux_progress") or ""
        except Exception:
            pass
        return {
            "ready":         state.ready,
            "phase":         state.phase,
            "ollama_ready":    state.ollama_ready,
            "flux_ready":    state.flux_ready,
            "flux_progress": flux_progress,
        }
    except Exception:
        # Redis no disponible aun — devolver estado seguro en lugar de 500
        return {
            "ready":         False,
            "phase":         "pending",
            "ollama_ready":    False,
            "flux_ready":    False,
            "flux_progress": "",
        }


@router.get("/flux/status")
async def flux_status(c: Container = Depends(get_container)):
    """Ping ComfyUI y retorna estado."""
    return await c.flux.ping()


@router.get("/llm/status")
async def llm_status(c: Container = Depends(get_container)):
    """Estado de ambos modos Ollama para el monitor."""
    return await c.get_llm_mode.execute()


@router.get("/llm/mode")
async def llm_mode_get(c: Container = Depends(get_container)):
    """Alias de /llm/status — usado por el config modal."""
    return await c.get_llm_mode.execute()


@router.post("/llm/mode", dependencies=[Depends(admin_required)])
async def switch_llm_mode(req: SwitchModeRequest,
                           c: Container = Depends(get_container)):
    """FIX-AUDITORÍA: cambia el modo LLM (local/remoto) para TODA la app —
    antes cualquiera sin autenticarse podía cambiarlo. Ahora exige admin."""
    if req.mode not in ("local", "remote"):
        raise HTTPException(status_code=400, detail="mode debe ser 'local' o 'remote'")
    return await c.switch_llm_mode.execute(req.mode)


@router.get("/{job_id}")
async def get_job(job_id: str, c: Container = Depends(get_container)):
    """v62 (auditoría, P1): estado de un job de GPU por id (backing del
    getJobStatus del frontend). Devuelve 404 si el job no existe o expiró."""
    job = await c.job_repo.find_by_id_async(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job '{job_id}' no encontrado")
    return {
        "id":            job.id,
        "type":          job.type.value,
        "status":        job.status,
        "book_id":       job.book_id,
        "design_id":     job.design_id,
        "prompt":        job.prompt,
        "negative":      job.negative,
        "width":         job.width,
        "height":        job.height,
        "client_brief":  job.client_brief,
        "trend_key":     job.trend_key,
        "garment_color": job.garment_color,
    }
