"""
Adapters cliente del Orquestador — implementan LlmPort / ImageGeneratorPort
hablando por HTTP con el servicio `orchestrator` en vez de tocar Ollama o
ComfyUI directo. Reemplazan a OllamaLlmAdapter/ComfyUIAdapter en el
WorkerContainer — el orquestador es el único proceso que instancia esas
clases reales y gestiona la VRAM.

Args/kwargs/resultados viajan serializados con pickle en base64 — ver la
nota de seguridad en orchestrator/main.py (tráfico interno, mismo código
en ambos lados, no expuesto fuera de la red de docker-compose).
"""

from __future__ import annotations
import asyncio
import base64
import json
import pickle
from uuid import uuid4

import httpx
import redis.asyncio as redis_async

from core.domain.entities import BookAnalysis, DesignIdea
from core.domain.complements import ComplementPlan
from core.ports import LlmPort, ImageGeneratorPort

# analyze_book puede tardar varios minutos con libros largos; generate()
# también, sobre todo si hay cola en el orquestador. GENERATE_DEADLINE_SECS
# ya usa 1200s como techo en el resto del proyecto — mantenemos el mismo.
_RPC_TIMEOUT_S = 1200.0


def _b64_pickle(obj) -> str:
    return base64.b64encode(pickle.dumps(obj)).decode("ascii")


def _unb64_pickle(s: str):
    if not s:
        return None
    return pickle.loads(base64.b64decode(s))


async def _rpc(base_url: str, target: str, method: str, kwargs: dict,
               progress_channel: str | None = None, label: str = "") -> object:
    payload = {
        "target": target,
        "method": method,
        "kwargs_b64": _b64_pickle(kwargs),
        "progress_channel": progress_channel,
        "label": label,
    }
    async with httpx.AsyncClient(timeout=_RPC_TIMEOUT_S) as c:
        resp = await c.post(f"{base_url}/rpc", json=payload)
        resp.raise_for_status()
        data = resp.json()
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
                              blueprint=None, narrative_seeds_section: str | None = None) -> list[DesignIdea]:
        return await _rpc(
            self._url, "llm", "generate_ideas",
            kwargs={"analysis": analysis, "client_brief": client_brief,
                    "blueprint": blueprint, "narrative_seeds_section": narrative_seeds_section},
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
                             tono_dominante: str = "") -> dict:
        return await _rpc(
            self._url, "llm", "refine_prompt",
            kwargs={"idea": idea, "garment": garment, "style": style, "learned_style": learned_style,
                    "blueprint_context": blueprint_context, "flux_tech_section": flux_tech_section,
                    "tono_dominante": tono_dominante},
            label="refine_prompt",
        )

    async def ping(self) -> dict:
        return await _rpc(self._url, "llm", "ping", kwargs={}, label="ping")

    async def unload(self) -> None:
        await _rpc(self._url, "llm", "unload", kwargs={}, label="unload")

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
                        design_dir=None) -> str:
        return await _rpc(
            self._url, "image", "generate",
            kwargs={"prompt": prompt, "negative": negative, "width": width,
                    "height": height, "design_dir": design_dir},
            label="generate",
        )

    async def unload(self) -> None:
        await _rpc(self._url, "image", "unload", kwargs={}, label="unload")

    async def ping(self) -> dict:
        return await _rpc(self._url, "image", "ping", kwargs={}, label="ping")
