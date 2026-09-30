"""
Orquestador — único punto de entrada a Ollama y ComfyUI/Flux.

Expone un RPC genérico (`POST /rpc`) que dos adapters livianos del lado del
backend/worker usan para implementar LlmPort/ImageGeneratorPort sin tocar
Ollama/ComfyUI directo. Internamente, cada llamada se encola en el
ModelScheduler (dos carriles: ollama/flux) que agrupa llamadas del mismo
carril antes de pagar el costo de un swap de VRAM.

Args/kwargs/resultados viajan serializados con pickle en base64.

⚠ SEGURIDAD — por qué esto tiene DOS compuertas y no una:

1) `pickle.loads()` ejecuta `__reduce__` sobre los datos que recibe: es RCE por
   diseño para quien pueda POSTear a /rpc. El puerto 8500 NO está publicado al
   host, pero eso NO lo protege: cualquier contenedor de la red bookmerch puede
   alcanzarlo, y ComfyUI corre custom_nodes de terceros (supply chain). Por eso
   /rpc exige `X-Orchestrator-Key` (secreto compartido, comparación en tiempo
   constante) ANTES de deserializar — ver `_require_internal_key`.

2) Aunque el pickle fuera inocuo, `getattr(adapter, req.method, None)` dejaba
   invocar CUALQUIER método del adapter, incluidos los privados: `llm._get_cfg`
   devolvía la config con tokens de Ollama. Por eso los métodos están en una
   whitelist explícita (`_RPC_ALLOWED`) y el `getattr` sólo puede alcanzar eso.

El pickle sigue porque ambos lados comparten el mismo código Python y los payloads
son entidades del dominio; la alternativa (JSON a mano por método) se puede hacer
después. La protección real hoy es la clave + whitelist, no el formato.

progress_callback (usado por analyze_book) es la única excepción: no se
puede picklear una función y ejecutarla en otro proceso con sentido, así que
viaja como un `progress_channel` de Redis — ver _wrap_progress().
"""

from __future__ import annotations
import base64
import os
import pickle
import secrets
import json as _json
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException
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

# Secreto compartido del salto interno backend|gpu-worker → orchestrator.
# Vacío = /rpc cerrado (fail-closed), nunca abierto: un despliegue con el env
# incompleto debe fallar visible, no quedar con RCE expuesto en la red interna.
ORCHESTRATOR_INTERNAL_KEY = os.getenv("ORCHESTRATOR_INTERNAL_KEY", "")

# Whitelist explícita de métodos RPC por target (SEGURIDAD: cierra el getattr
# arbitrario). Los métodos privados (_get_cfg, _chat, _poll_queue, _wait_ready,
# ...) quedan FUERA a propósito — _get_cfg en particular devolvía la config del
# adapter con los tokens de Ollama. `image.generate_mockup` y
# `image.validate_nodes` tampoco entran: ningún cliente RPC los invoca.
_RPC_ALLOWED = {
    "llm": {
        "analyze_book", "generate_ideas", "generate_variations",
        "refine_prompt", "plan_complements", "refine_composition", "ping", "unload",
    },
    "image": {"generate", "ping", "unload"},
}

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


def _require_internal_key(x_orchestrator_key: str | None = Header(default=None)) -> None:
    """Compuerta de /rpc: valida el secreto del salto interno ANTES de deserializar.

    Se ejecuta como dependency de FastAPI, o sea antes de que el handler corra —
    es decir, antes de tocar `pickle.loads`. Es la única defensa real contra RCE
    aquí, porque `pickle.loads` ejecuta `__reduce__` sobre lo que le pasen.

    Fail-closed a propósito: sin ORCHESTRATOR_INTERNAL_KEY configurada el endpoint
    devuelve 503 y no acepta nada. Un despliegue con el env incompleto tiene que
    notarse, no quedar abierto en silencio.
    """
    if not ORCHESTRATOR_INTERNAL_KEY:
        L.error("ORCHESTRATOR_INTERNAL_KEY no configurada — /rpc cerrado (fail-closed)")
        raise HTTPException(status_code=503, detail="orchestrator RPC no configurado")
    if not x_orchestrator_key or not secrets.compare_digest(
        x_orchestrator_key, ORCHESTRATOR_INTERNAL_KEY
    ):
        raise HTTPException(status_code=401, detail="internal key inválida")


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


@app.post("/rpc", dependencies=[Depends(_require_internal_key)])
async def rpc(req: RpcRequest):
    # Whitelist primero: si el método no está permitido, ni siquiera se busca el
    # atributo. Cierra `req.method = "_get_cfg"` y cualquier otro no previsto.
    if req.target not in _RPC_ALLOWED:
        return {"ok": False, "error": f"target desconocido: {req.target}", "error_type": "ValueError"}
    if req.method not in _RPC_ALLOWED[req.target]:
        L.warn(f"RPC método NO permitido: {req.target}.{req.method}")
        return {"ok": False, "error": f"método no permitido: {req.target}.{req.method}", "error_type": "AttributeError"}

    args   = _unb64_pickle(req.args_b64) or ()
    kwargs = _unb64_pickle(req.kwargs_b64) or {}

    if req.target == "llm":
        adapter = llm_adapter
        lane = LANE_OLLAMA
    else:
        adapter = image_adapter
        lane = LANE_FLUX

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
