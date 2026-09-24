"""
Orquestador — único punto de entrada a Ollama y ComfyUI/Flux.

Expone un RPC genérico (`POST /rpc`) que dos adapters livianos del lado del
backend/worker usan para implementar LlmPort/ImageGeneratorPort sin tocar
Ollama/ComfyUI directo. Internamente, cada llamada se encola en el
ModelScheduler (dos carriles: ollama/flux) que agrupa llamadas del mismo
carril antes de pagar el costo de un swap de VRAM.

Args/kwargs/resultados viajan serializados con pickle en base64 — es tráfico
interno entre contenedores de la misma red de docker-compose, con el mismo
código Python de los dos lados (core/domain/entities.py está copiado 1:1),
así que pickle es seguro y evita escribir un serializador JSON a mano para
cada método del puerto.

progress_callback (usado por analyze_book) es la única excepción: no se
puede picklear una función y ejecutarla en otro proceso con sentido, así que
viaja como un `progress_channel` de Redis — ver _wrap_progress().
"""

from __future__ import annotations
import base64
import os
import pickle
import json as _json
from pathlib import Path

from fastapi import FastAPI
from pydantic import BaseModel
import redis.asyncio as redis_async

from bm_logger import get_logger
from core.domain.entities import LlmMode, OllamaConfig
from core.ports import LlmPort, ImageGeneratorPort
from infrastructure.ollama import OllamaLlmAdapter
from infrastructure.comfyui import ComfyUIAdapter
from infrastructure.redis import RedisLlmConfigPort, RedisGpuStatePort

from scheduler import ModelScheduler, LANE_OLLAMA, LANE_FLUX
from vram import VramManager

L = get_logger("orchestrator")

# ── Config (mismas env vars que ya usaba gpu_worker.py) ────────────────────
OLLAMA_URL          = os.getenv("OLLAMA_LOCAL_URL",   "http://ollama:11434")
OLLAMA_LOCAL_TOKEN  = os.getenv("OLLAMA_LOCAL_TOKEN", "")
OLLAMA_REMOTE_URL   = os.getenv("OLLAMA_REMOTE_URL",  "")
OLLAMA_REMOTE_TOKEN = os.getenv("OLLAMA_REMOTE_TOKEN", "")
COMFYUI_URL  = os.getenv("COMFYUI_URL",      "http://comfyui:18188")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL",     "llama3.1:8b")
OLLAMA_PROPOSER_MODEL = os.getenv("OLLAMA_PROPOSER_MODEL", "")  # FASE 2: modelo del paso proposer
FLUX_MODEL   = os.getenv("FLUX_MODEL",       "flux1-schnell-Q4_K_S.gguf")
REDIS_URL    = os.getenv("REDIS_URL",        "redis://redis:6379")
OUTPUTS_DIR  = os.getenv("OUTPUTS_DIR",      "/app/outputs")
LLM_DEFAULT_MODE = os.getenv("LLM_DEFAULT_MODE", "local")
BATCH_WINDOW_S = float(os.getenv("ORCH_BATCH_WINDOW_S", "0.75"))

app = FastAPI(title="BookMerch Orchestrator")

# ── Instancias reales (las mismas clases que usaba el worker antes) ────────
gpu_state   = RedisGpuStatePort(REDIS_URL)
vram        = VramManager(OLLAMA_URL, COMFYUI_URL, OLLAMA_MODEL, gpu_state)
scheduler   = ModelScheduler(vram.ensure_ollama, vram.ensure_flux, batch_window_s=BATCH_WINDOW_S)

llm_config = RedisLlmConfigPort(
    redis_url=REDIS_URL,
    default_config=OllamaConfig(
        url=OLLAMA_URL, token=OLLAMA_LOCAL_TOKEN,
        model=OLLAMA_MODEL, mode=LlmMode(LLM_DEFAULT_MODE),
        proposer_model=OLLAMA_PROPOSER_MODEL,
    ),
    remote_url=OLLAMA_REMOTE_URL,
    remote_token=OLLAMA_REMOTE_TOKEN,
)
llm_adapter: LlmPort = OllamaLlmAdapter(llm_config)
image_adapter: ImageGeneratorPort = ComfyUIAdapter(
    comfyui_url=COMFYUI_URL,
    flux_model=FLUX_MODEL,
    output_dir=Path(OUTPUTS_DIR),
)

_redis_pub: redis_async.Redis | None = None


async def _wrap_progress(progress_channel: str | None):
    """Si el caller pidió progreso, devuelve un callback que lo publica a Redis.
    Si no, devuelve None (analyze_book funciona igual sin progreso)."""
    if not progress_channel or _redis_pub is None:
        return None

    def _cb(done: int, total: int) -> None:
        try:
            import asyncio
            asyncio.create_task(
                _redis_pub.publish(progress_channel, _json.dumps({"done": done, "total": total}))
            )
        except Exception as e:
            L.warn(f"progress publish falló ({progress_channel}): {e}")

    return _cb


class RpcRequest(BaseModel):
    target: str            # "llm" | "image"
    method: str
    args_b64: str = ""     # pickle(args tuple), base64
    kwargs_b64: str = ""   # pickle(kwargs dict SIN callables), base64
    progress_channel: str | None = None
    label: str = ""


def _b64_pickle(obj) -> str:
    return base64.b64encode(pickle.dumps(obj)).decode("ascii")


def _unb64_pickle(s: str):
    if not s:
        return None
    return pickle.loads(base64.b64decode(s))


@app.on_event("startup")
async def _startup():
    global _redis_pub
    _redis_pub = redis_async.from_url(REDIS_URL, decode_responses=True)
    scheduler.start()
    L.ok("Orquestador listo — RPC en /rpc")


@app.get("/health")
async def health():
    return {"status": "ok", "queue": scheduler.queue_depth()}


@app.post("/rpc")
async def rpc(req: RpcRequest):
    args   = _unb64_pickle(req.args_b64) or ()
    kwargs = _unb64_pickle(req.kwargs_b64) or {}

    if req.target == "llm":
        adapter = llm_adapter
        lane = LANE_OLLAMA
    elif req.target == "image":
        adapter = image_adapter
        lane = LANE_FLUX
    else:
        return {"ok": False, "error": f"target desconocido: {req.target}", "error_type": "ValueError"}

    method = getattr(adapter, req.method, None)
    if method is None:
        return {"ok": False, "error": f"método desconocido: {req.target}.{req.method}", "error_type": "AttributeError"}

    # ping() es de solo lectura (no carga/descarga nada) — no tiene sentido
    # hacerlo esperar en el scheduler ni que dispare un swap de VRAM.
    if req.method == "ping":
        try:
            result = await method()
            return {"ok": True, "result_b64": _b64_pickle(result)}
        except Exception as e:
            return {"ok": False, "error": str(e), "error_type": type(e).__name__}

    if req.method == "analyze_book":
        kwargs["progress_callback"] = await _wrap_progress(req.progress_channel)

    async def _call():
        return await method(*args, **kwargs)

    try:
        result = await scheduler.submit(lane, _call, label=req.label or f"{req.target}.{req.method}")
        return {"ok": True, "result_b64": _b64_pickle(result)}
    except Exception as e:
        L.error(f"RPC {req.target}.{req.method} falló: {type(e).__name__}: {e}")
        return {"ok": False, "error": str(e), "error_type": type(e).__name__}
