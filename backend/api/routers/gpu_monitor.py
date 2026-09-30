"""
GPU Monitor — estado en tiempo real de Ollama y ComfyUI.
Incluye qué modelo está cargado en VRAM y uso de memoria.
"""
from fastapi import APIRouter, Depends
import httpx
from config import settings
from container import get_container, WebContainer as Container
# B1: cierra la fuga real — la cola (GET) quedaba pública frente al gateway
# (solo gata mutantes) y el comentario "exige admin" no existía como dependency.
from api.dependencies import admin_required

router = APIRouter(prefix="/api/gpu", tags=["gpu-monitor"])


@router.get("/status")
async def gpu_status():
    """
    Estado combinado GPU: qué modelo tiene Ollama en VRAM y el estado de ComfyUI.
    Pensado para polling cada 5s desde el frontend.
    """
    result = {
        "ollama": {"running": False, "loaded_model": None, "vram_used_mb": 0, "models_available": []},
        "comfyui": {"running": False, "queue_pending": 0, "queue_running": 0, "current_task": None},
        "gpu": {"vram_total_mb": 0, "vram_used_mb": 0, "vram_free_mb": 0},
    }

    # ── Ollama ─────────────────────────────────────────────────────────────
    try:
        async with httpx.AsyncClient(timeout=4.0) as c:
            # Modelos disponibles
            tags_r = await c.get(f"{settings.ollama_local_url}/api/tags")
            if tags_r.status_code == 200:
                result["ollama"]["running"] = True
                result["ollama"]["models_available"] = [
                    m["name"] for m in tags_r.json().get("models", [])
                ]

            # Modelo activo en VRAM
            ps_r = await c.get(f"{settings.ollama_local_url}/api/ps")
            if ps_r.status_code == 200:
                loaded = ps_r.json().get("models", [])
                if loaded:
                    m = loaded[0]
                    result["ollama"]["loaded_model"]  = m.get("name")
                    vram = m.get("size_vram", 0)
                    result["ollama"]["vram_used_mb"]  = round(vram / 1024 / 1024)
                    result["gpu"]["vram_used_mb"]     = round(vram / 1024 / 1024)
    except Exception:
        pass

    # ── ComfyUI ────────────────────────────────────────────────────────────
    try:
        async with httpx.AsyncClient(timeout=5.0) as c:
            # Cola de trabajos
            q_r = await c.get(f"{settings.comfyui_url}/queue")
            if q_r.status_code == 200:
                data = q_r.json()
                result["comfyui"]["running"]        = True
                result["comfyui"]["queue_pending"]  = len(data.get("queue_pending", []))
                result["comfyui"]["queue_running"]  = len(data.get("queue_running", []))

            # System stats — VRAM reportada por ComfyUI
            ss_r = await c.get(f"{settings.comfyui_url}/system_stats")
            if ss_r.status_code == 200:
                result["comfyui"]["running"] = True
                ss = ss_r.json()
                devices = ss.get("devices", [])
                if devices:
                    d = devices[0]
                    total = d.get("vram_total", 0)
                    free  = d.get("vram_free",  0)
                    used  = total - free
                    if total > 0:
                        result["gpu"]["vram_total_mb"] = round(total / 1024 / 1024)
                        result["gpu"]["vram_free_mb"]  = round(free  / 1024 / 1024)
                        result["gpu"]["vram_used_mb"]  = round(used  / 1024 / 1024)
                        # También completar Ollama si usó GPU
                        if result["ollama"]["vram_used_mb"] == 0 and used > 0:
                            result["comfyui"]["current_task"] = "Flux cargado en VRAM"

            # Si hay algo en la cola de running, obtener el prompt
            if result["comfyui"]["queue_running"] > 0:
                result["comfyui"]["current_task"] = "Generando imagen con Flux…"
    except Exception:
        pass

    # ── Estado GPU resumido ────────────────────────────────────────────────
    # Si Ollama tiene modelo cargado y ComfyUI no reporta VRAM, estimar
    if result["gpu"]["vram_total_mb"] == 0 and result["ollama"]["vram_used_mb"] > 0:
        # Intentar obtener VRAM total desde nvidia-smi antes de hardcodear
        try:
            import subprocess
            out = subprocess.check_output(
                ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
                timeout=3, text=True,
            ).strip().split("\n")[0]
            vram_total_dynamic = int(out.strip())
        except Exception:
            vram_total_dynamic = 6144  # fallback conservador (6 GB)
        result["gpu"]["vram_used_mb"]  = result["ollama"]["vram_used_mb"]
        result["gpu"]["vram_total_mb"] = vram_total_dynamic
        result["gpu"]["vram_free_mb"]  = max(0, vram_total_dynamic - result["ollama"]["vram_used_mb"])

    return result


@router.get("/ideas/stats")
async def idea_stats():
    """Estadísticas de ideas: cuáles se generan más, cuáles se seleccionan más."""
    import redis.asyncio as redis_async_lib
    try:
        r = redis_async_lib.from_url(settings.redis_url, decode_responses=True,
                               socket_connect_timeout=3, socket_timeout=5)
        # Top ideas generadas
        generated = await r.zrevrange("stats:ideas:generated", 0, 9, withscores=True)
        # Top ideas seleccionadas (favoritas)
        selected  = await r.zrevrange("stats:ideas:selected",  0, 9, withscores=True)
        # Tipos más usados
        types_gen = await r.hgetall("stats:ideas:types:generated")
        types_sel = await r.hgetall("stats:ideas:types:selected")
        # Total global
        total_generated = int(await r.get("stats:ideas:total_generated") or 0)
        total_selected  = int(await r.get("stats:ideas:total_selected")  or 0)

        return {
            "total_generated": total_generated,
            "total_selected":  total_selected,
            "top_generated": [{"name": k, "count": int(v)} for k, v in generated],
            "top_selected":  [{"name": k, "count": int(v)} for k, v in selected],
            "types_generated": {k: int(v) for k, v in types_gen.items()},
            "types_selected":  {k: int(v) for k, v in types_sel.items()},
        }
    except Exception as e:
        return {"error": str(e), "total_generated": 0, "total_selected": 0}


@router.post("/ideas/{idea_name}/select")
async def record_idea_selected(idea_name: str, idea_type: str = ""):
    """Registra que el usuario seleccionó (generó imagen de) una idea."""
    import redis.asyncio as redis_async_lib
    try:
        r = redis_async_lib.from_url(settings.redis_url, decode_responses=True,
                               socket_connect_timeout=3, socket_timeout=5)
        await r.zincrby("stats:ideas:selected", 1, idea_name)
        await r.incr("stats:ideas:total_selected")
        if idea_type:
            await r.hincrby("stats:ideas:types:selected", idea_type, 1)
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)}


# ── v46: Cola global de jobs ──────────────────────────────────────────────

@router.get("/queue", dependencies=[Depends(admin_required)])
async def get_queue_status(c: Container = Depends(get_container)):
    """
    Estado completo de la cola de jobs en tiempo real.
    Devuelve: job activo (processing), jobs pendientes, y stats de GPU.
    Pensado para polling cada 3s desde el frontend.

    FIX-AUDITORÍA: antes era público y exponía design_name (el nombre de la
    idea) de TODOS los usuarios sin autenticación — el GpuJob en Redis no
    guarda user_id (es una cola compartida por diseño, una sola GPU), así
    que la forma más simple y segura de cerrar la fuga es restringir todo
    el endpoint a admin, en vez de intentar anonimizar entradas de otros
    usuarios. Si más adelante se quiere que cada usuario vea "voy en la
    posición 2", hace falta agregar user_id al GpuJob primero.
    """
    import redis.asyncio as redis_async_lib

    try:
        r = redis_async_lib.from_url(settings.redis_url, decode_responses=True,
                               socket_connect_timeout=3, socket_timeout=5)

        # ── Job actualmente procesando (status=processing) ────────────────
        active_job = None
        # NOTA: KEYS es O(N) y bloquea al propio Redis mientras escanea —
        # aceptable al volumen actual de esta app, pero si la cola de jobs
        # crece mucho valdría la pena mantener un índice separado (ej. un
        # set "gpu:jobs:active") en vez de escanear con KEYS.
        all_job_keys = await r.keys("bookmerch:job:*")
        for key in all_job_keys:
            raw = await r.get(key)
            if not raw:
                continue
            import json as _json
            d = _json.loads(raw)
            if d.get("status") == "processing":
                active_job = {
                    "id":        d.get("id"),
                    "type":      d.get("type"),
                    "design_id": d.get("design_id"),
                    "book_id":   d.get("book_id"),
                    "status":    "processing",
                    # v76: inicio real del job (lo marca dequeue). El frontend
                    # arma la cuenta regresiva con started_at + deadline del tipo.
                    "started_at": d.get("started_at") or "",
                }
                # Enriquecer con el progreso del design si existe
                if d.get("design_id"):
                    design_raw = await r.get(f"bookmerch:design:{d['design_id']}")
                    if design_raw:
                        dd = _json.loads(design_raw)
                        active_job["progress"]      = dd.get("progress", 0)
                        active_job["progress_label"] = dd.get("progress_label", "")
                        active_job["design_name"]    = dd.get("nombre", "")
                break

        # ── Jobs pendientes en la cola ────────────────────────────────────
        pending_ids  = await r.lrange("gpu:queue", 0, -1)
        pending_jobs = []
        for jid in pending_ids:
            raw = await r.get(f"bookmerch:job:{jid}")
            if not raw:
                continue
            d = _json.loads(raw)
            job_info = {
                "id":        d.get("id"),
                "type":      d.get("type"),
                "design_id": d.get("design_id"),
                "book_id":   d.get("book_id"),
                "status":    "queued",
            }
            # Enriquecer con nombre del design si existe
            if d.get("design_id"):
                design_raw = await r.get(f"bookmerch:design:{d['design_id']}")
                if design_raw:
                    dd = _json.loads(design_raw)
                    job_info["design_name"] = dd.get("nombre", "")
            pending_jobs.append(job_info)

        # ── GPU state ─────────────────────────────────────────────────────
        gpu_owner  = await r.get("gpu:owner")  or "libre"
        gpu_status = await r.get("gpu:status") or "idle"

        return {
            "active":        active_job,
            "pending":       pending_jobs,
            "pending_count": len(pending_jobs),
            "total_jobs":    (1 if active_job else 0) + len(pending_jobs),
            "gpu_owner":     gpu_owner,
            "gpu_status":    gpu_status,
        }

    except Exception as e:
        return {
            "active": None, "pending": [], "pending_count": 0,
            "total_jobs": 0, "gpu_owner": "unknown", "gpu_status": "unknown",
            "error": str(e),
        }


@router.delete("/queue/{job_id}", dependencies=[Depends(admin_required)])
async def cancel_job(job_id: str):
    """Elimina un job pendiente de la cola (no puede cancelar el job activo).
    FIX-AUDITORÍA: antes cualquiera sin autenticarse podía cancelar el job
    de cualquier otro usuario — ahora exige admin."""
    import redis.asyncio as redis_async_lib
    import json as _json
    try:
        r = redis_async_lib.from_url(settings.redis_url, decode_responses=True,
                               socket_connect_timeout=3, socket_timeout=5)
        # Solo se puede cancelar si está en la lista de pendientes
        pending_ids = await r.lrange("gpu:queue", 0, -1)
        if job_id not in (pid.decode() if isinstance(pid, bytes) else pid for pid in pending_ids):
            return {"ok": False, "reason": "Job no encontrado en cola pendiente — puede estar procesando o ya terminó"}
        await r.lrem("gpu:queue", 0, job_id)
        await r.delete(f"bookmerch:job:{job_id}")
        return {"ok": True, "job_id": job_id}
    except Exception as e:
        return {"ok": False, "error": str(e)}
