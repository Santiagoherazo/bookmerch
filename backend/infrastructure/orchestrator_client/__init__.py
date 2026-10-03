"""
Adapters cliente del Orquestador — implementan LlmPort / ImageGeneratorPort
hablando por HTTP con el servicio `orchestrator` en vez de tocar Ollama o
ComfyUI directo. Reemplazan a OllamaLlmAdapter/ComfyUIAdapter en el
WorkerContainer — el orquestador es el único proceso que instancia esas
clases reales y gestiona la VRAM.

Args/kwargs/resultados viajan serializados con pickle en base64. El servidor
exige `X-Orchestrator-Key` antes de deserializar y sólo acepta métodos de una
whitelist — ver la nota de seguridad en orchestrator/main.py.
"""

from __future__ import annotations
import asyncio
import base64
import json
import os
import pickle
import socket as _socket
from uuid import uuid4

import httpx
import redis.asyncio as redis_async

from core.domain.entities import BookAnalysis, DesignIdea
from core.domain.complements import ComplementPlan
from core.ports import LlmPort, ImageGeneratorPort

# analyze_book puede tardar varios minutos con libros largos; generate()
# también, sobre todo si hay cola en el orquestador. GENERATE_DEADLINE_SECS
# ya usa 1200s como techo en el resto del proyecto — mantenemos el mismo.
# v72: 1200s causaba falsos errores — el peor caso real medido fue UN
# generate_ideas de 1334s (Kamasutra 2026-09-22): el cliente cortaba con
# ReadTimeout aunque el orquestador seguía trabajando → libro marcado error
# falsamente. 1800s cubre el peor caso medido con margen.
# v75: 1800s se volvió insuficiente — un llm_more_ideas de Tempestades
# (2026-09-29, deriva del job adacd12c) tardó 1806s < 1800→ReadTimeout
# falso a 6s del cierre, y otro de Harry (03d7a761) llegó a 2250s antes de
# cortar. El proposer por slot y la barra 25 hacen lotes más largos, y el
# read timeout de httpx corta por inactividad, no por total. Techo a 3000s
# (+33% sobre el peor caso medido).
_RPC_TIMEOUT_S = 3000.0

# FIX EJ-5 (error DNS 6d474157): el worker habla con el orquestador vía DNS
# de Docker (127.0.0.11). Cuando ComfyUI/orchestrator se reinician ("restart"
# que dispara gpu_worker tras cada job), el DNS embedded sufre un blip de
# 1-2s y devolvía "Temporary failure in name resolution" ([Errno -3]) — el
# job se marcaba error PERMANENTE en el design sin reintento. Reintentar solo
# es seguro acá porque httpx.ConnectError ocurre ANTES de transmitir nada
# (DNS/TCP connect): el POST nunca llega, no hay doble generación. Errores
# posteriores al envío (ReadTimeout/RemoteProtocolError) NO se reintentan.
_RPC_RETRIES      = 4
_RPC_RETRY_BASE_S = 1.0   # backoff exponencial: 1s, 2s, 4s, 8s

# Secreto del salto interno hacia /rpc. Debe ser el MISMO valor que
# ORCHESTRATOR_INTERNAL_KEY del servicio orchestrator. Si falta, el servidor
# responde 503 y el cliente falla acá antes de enviar nada.
ORCHESTRATOR_INTERNAL_KEY = os.getenv("ORCHESTRATOR_INTERNAL_KEY", "")


def _b64_pickle(obj) -> str:
    return base64.b64encode(pickle.dumps(obj)).decode("ascii")


def _unb64_pickle(s: str):
    if not s:
        return None
    return pickle.loads(base64.b64decode(s))


async def _rpc(base_url: str, target: str, method: str, kwargs: dict,
               progress_channel: str | None = None, label: str = "") -> object:
    if not ORCHESTRATOR_INTERNAL_KEY:
        raise RuntimeError(
            "ORCHESTRATOR_INTERNAL_KEY no configurada en el cliente: /rpc la "
            "rechaza por diseño. Definirla en .env (el .example la lista) y "
            "reiniciar backend/gpu-worker/orchestrator."
        )
    payload = {
        "target": target,
        "method": method,
        "kwargs_b64": _b64_pickle(kwargs),
        "progress_channel": progress_channel,
        "label": label,
    }
    headers = {"X-Orchestrator-Key": ORCHESTRATOR_INTERNAL_KEY}
    last_err: Exception | None = None
    for attempt in range(_RPC_RETRIES):
        try:
            async with httpx.AsyncClient(timeout=_RPC_TIMEOUT_S) as c:
                resp = await c.post(f"{base_url}/rpc", json=payload, headers=headers)
                resp.raise_for_status()
                data = resp.json()
            break
        except (httpx.ConnectError, _socket.gaierror) as e:
            # Sólo DNS/TCP-connect transitorios (ver FIX EJ-5 arriba) se reintentan.
            last_err = e
            if attempt < _RPC_RETRIES - 1:
                await asyncio.sleep(_RPC_RETRY_BASE_S * (2 ** attempt))
    else:
        raise RuntimeError(
            f"orchestrator RPC {target}.{method} falló sin conexión tras "
            f"{_RPC_RETRIES} intentos (DNS/red transitoria): {last_err}"
        ) from last_err
    if not data.get("ok"):
        raise RuntimeError(f"orchestrator RPC {target}.{method} falló: {data.get('error')}")
    return _unb64_pickle(data.get("result_b64", ""))


class OrchestratorLlmAdapter(LlmPort):
    def __init__(self, orchestrator_url: str, redis_url: str):
        self._url = orchestrator_url.rstrip("/")
        self._redis_url = redis_url

    async def _listen_progress(self, channel: str, callback) -> None:
        r = redis_async.from_url(self._redis_url, decode_responses=True)
        pubsub = r.pubsub()
        await pubsub.subscribe(channel)
        try:
            async for msg in pubsub.listen():
                if msg["type"] != "message":
                    continue
                try:
                    data = json.loads(msg["data"])
                    callback(data["done"], data["total"])
                except Exception:
                    pass
        except asyncio.CancelledError:
            pass
        finally:
            await pubsub.unsubscribe(channel)
            await r.aclose()

    async def analyze_book(self, text: str, progress_callback=None) -> BookAnalysis:
        channel = None
        listener_task = None
        if progress_callback is not None:
            channel = f"progress:{uuid4()}"
            listener_task = asyncio.create_task(self._listen_progress(channel, progress_callback))
        try:
            return await _rpc(
                self._url, "llm", "analyze_book",
                kwargs={"text": text},
                progress_channel=channel,
                label="analyze_book",
            )
        finally:
            if listener_task:
                listener_task.cancel()

    async def generate_ideas(self, analysis: BookAnalysis, client_brief: str | None = None,
                              blueprint=None, narrative_seeds_section: str | None = None,
                              technical_section: str | None = None,
                              brief: dict | None = None) -> list[DesignIdea]:
        return await _rpc(
            self._url, "llm", "generate_ideas",
            kwargs={"analysis": analysis, "client_brief": client_brief,
                    "blueprint": blueprint, "narrative_seeds_section": narrative_seeds_section,
                    "technical_section": technical_section,
                    "brief": brief},  # FASE 0: brief estructurado viaja por RPC
            label="generate_ideas",
        )

    async def generate_variations(self, source_idea: DesignIdea, n: int = 3, genero: str = "",
                                   mood: str = "", tono_dominante: str = "") -> list[DesignIdea]:
        return await _rpc(
            self._url, "llm", "generate_variations",
            kwargs={"source_idea": source_idea, "n": n, "genero": genero,
                    "mood": mood, "tono_dominante": tono_dominante},
            label="generate_variations",
        )

    async def refine_prompt(self, idea: DesignIdea, garment: str, style: str, learned_style: dict | None = None,
                             blueprint_context: str | None = None, flux_tech_section: str | None = None,
                             tono_dominante: str = "", technical_section: str | None = None,
                             trend_key: str | None = None,
                             trend_section: str = "") -> dict:
        return await _rpc(
            self._url, "llm", "refine_prompt",
            kwargs={"idea": idea, "garment": garment, "style": style, "learned_style": learned_style,
                    "blueprint_context": blueprint_context, "flux_tech_section": flux_tech_section,
                    "tono_dominante": tono_dominante, "technical_section": technical_section,
                    "trend_key": trend_key, "trend_section": trend_section},
            label="refine_prompt",
        )

    async def ping(self) -> dict:
        return await _rpc(self._url, "llm", "ping", kwargs={}, label="ping")

    async def unload(self) -> None:
        await _rpc(self._url, "llm", "unload", kwargs={}, label="unload")

    async def refine_composition(
        self, scene: dict, idea: DesignIdea | None = None, garment: str = "tshirt",
        style: str = "lineart", visual_tone: str = "", notas_previas: list | None = None,
    ) -> list[dict]:
        # F2: un paso del agente. Devuelve deltas YA saneados por el
        # orchestrator (ids verificados, rangos acotados, máx. 3).
        return await _rpc(
            self._url, "llm", "refine_composition",
            kwargs={"scene": scene, "idea": idea, "garment": garment, "style": style,
                    "visual_tone": visual_tone, "notas_previas": notas_previas},
            label="refine_composition",
        )

    async def plan_complements(
        self, render_image: bytes, garment: str, style: str,
        analysis: BookAnalysis | None = None, idea: DesignIdea | None = None,
        diptych_hint: str = "", typography_hint: str = "",
    ) -> ComplementPlan:
        return await _rpc(
            self._url, "llm", "plan_complements",
            kwargs={"render_image": render_image, "garment": garment, "style": style,
                    "analysis": analysis, "idea": idea,
                    "diptych_hint": diptych_hint, "typography_hint": typography_hint},
            label="plan_complements",
        )


class OrchestratorImageAdapter(ImageGeneratorPort):
    def __init__(self, orchestrator_url: str):
        self._url = orchestrator_url.rstrip("/")

    async def generate(self, prompt: str, negative: str, width: int, height: int,
                       design_dir=None, name_hint=None, target_size=None) -> str:
        # name_hint: prefijo del archivo de salida dentro de design_dir. Lo usa
        # la Fase 2B para que cada elemento extra tenga SU propio archivo; sin
        # él, todas las llamadas de un mismo design escriben en
        # artwork_<design_id>.png, se pisan y el extra sale como copia del arte
        # central. El RPC lo reenvía por kwargs al ComfyUIAdapter del
        # orchestrator, que sí lo acepta.
        # target_size: lado mayor pedido en px, para los elementos pequeños del
        # forge (insignias, bordes). Tiene que viajar por el RPC igual que el
        # resto: si el adaptador de acá no lo acepta, el TypeError lo come el
        # except por-elemento del forge y TODOS los extras se pierden en
        # silencio — con la camiseta igual saliendo, como si nada.
        return await _rpc(
            self._url, "image", "generate",
            kwargs={"prompt": prompt, "negative": negative, "width": width,
                    "height": height, "design_dir": design_dir,
                    "name_hint": name_hint, "target_size": target_size},
            label="generate",
        )

    async def unload(self) -> None:
        await _rpc(self._url, "image", "unload", kwargs={}, label="unload")

    async def ping(self) -> dict:
        return await _rpc(self._url, "image", "ping", kwargs={}, label="ping")
