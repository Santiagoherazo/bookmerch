"""
Adaptador ComfyUI — implementa ImageGeneratorPort.
Encapsula toda la lógica de workflows Flux, polling y descarga de imágenes.

v25 — Diagnóstico y logging detallado:
  - Detecta job "stuck in running" (lleva N segundos en cola sin avanzar steps)
  - Verifica /history/{pid} ante desaparición de cola para distinguir
    "terminó sin outputs" vs "error silencioso en ComfyUI" vs "OOM/crash"
  - Log de progreso de steps en ComfyUI via /history execution_time
  - Alerta explícita cuando VRAM cae a niveles de riesgo (< 1 GB libre)
  - Log de RAM/VRAM antes de cada phase crítica (VAEDecode es el cuello)
  - Captura completa del job ComfyUI al finalizar (status, messages, node errors)
  - Distingue correctamente: OOM / error de nodo / timeout real / crash de ComfyUI
  - Poll backoff no crece si el job está activo (evita perderse el finish)

v43 — Fix KSampler validation:
  - KSampler requiere campo "negative" aunque Flux Schnell lo ignore (cfg=1.0).
  - Se agrega nodo 6b (CLIPTextEncode vacío) y se referencia en KSampler.negative.
  - Sin este fix ComfyUI rechaza el workflow con error de validación de esquema.

v44 — Fix BUG-4 gpu_worker prompt sobreescritura:
  - El else del bloque blueprint sobreescribía prompt refinado con raw_prompt
    cuando no había blueprint pero sí refinamiento exitoso de Ollama.
  - Corregido: el prompt refinado se preserva; raw_prompt solo es fallback
    si el refinamiento falla (manejado en el except del bloque refine_prompt).
"""

from __future__ import annotations
import asyncio, random, uuid, datetime
import os as _os
import httpx
from pathlib import Path
from typing import Optional

from core.ports import ImageGeneratorPort

# ── Resolución de impresión — balance calidad/velocidad ───────────────────
PRINT_SIZE = int(_os.getenv("PRINT_SIZE", "1024"))
FLUX_STEPS = int(_os.getenv("FLUX_STEPS", "4"))

# FIX v38-BAJO: nombres de checkpoints CLIP como variables de entorno para
# facilitar el uso de variantes (fp16, fp32, etc.) sin tocar el código.
FLUX_CLIP_T5 = _os.getenv("FLUX_CLIP_T5", "t5xxl_fp8_e4m3fn.safetensors")
FLUX_CLIP_L  = _os.getenv("FLUX_CLIP_L",  "clip_l.safetensors")
# v60: T5 cuantizado en GGUF — opcional, ~1.5-2GB menos RAM. Se usa
# automáticamente si el archivo está descargado y el nodo DualCLIPLoaderGGUF
# está disponible (ver _resolve_clip_loader) — si no, cae al fp8 de arriba.
FLUX_CLIP_T5_GGUF = _os.getenv("FLUX_CLIP_T5_GGUF", "t5-v1_1-xxl-encoder-Q5_K_M.gguf")

# Umbral de VRAM libre bajo el cual se emite WARNING (MB)
VRAM_WARNING_MB = int(_os.getenv("VRAM_WARNING_MB", "1200"))

# Watchdog anti-cuelgue: tiempo máximo que un job puede quedarse en estado
# "running" sin producir outputs antes de abortarlo. En una RTX de 6 GB, Flux
# a 1024x1024 puede quedarse colgado en VAEDecode por OOM silencioso: ComfyUI
# sigue reportando "running" para siempre y el worker esperaba los 20min
# completos. Al pasarse este umbral se manda /interrupt (mata el prompt en
# ejecución) + /free (libera VRAM) y se falla rápido. Una generación normal
# tarda ~2min, así que 7min deja margen de sobra.
STUCK_ABORT_SECS = int(_os.getenv("COMFYUI_STUCK_ABORT_SECS", "420"))

STYLES = {
    "lineart":     "clean black line art, bold outlines, minimal shading, vector-style illustration, pure white background, no gradients, no textures",
    "vintage":     "vintage retro distressed screenprint, faded ink, 70s concert poster, halftone dots, white background, no complex gradients",
    "minimal":     "ultra minimalist, flat colors, single color graphic, geometric shapes, modern graphic design, clean white background",
    "gothic":      "dark gothic illustration, ornate filigree, heavy black ink, woodcut engraving, white background, high contrast black and white",
    "psychedelic": "psychedelic illustration, surreal art, 1960s counterculture poster, vibrant flat colors, white background",
    "botanical":   "detailed botanical scientific illustration, copper engraving style, intricate fine linework, white background, no gradients",
    "brutalist":   "brutalist graphic design, bold heavy typography, raw industrial aesthetic, stark black and white contrast, white background",
}

GARMENTS = {
    "tshirt":     "t-shirt graphic design, centered chest placement, DTG print-ready, isolated on pure white background, no drop shadow",
    "hoodie":     "hoodie front graphic, centered chest, DTG print ready, isolated on pure white background",
    "totebag":    "tote bag screen print design, square format, bold graphic, isolated on pure white background",
    "cap":        "embroidered cap patch design, simple bold icon, circular badge, flat colors, white background",
    "poster":     "art print poster, full bleed layout, high detail, limited color palette",
    "longsleeve": "long sleeve shirt graphic, chest placement, DTG print ready, white background",
}

# ── Phantom mannequin prompts (frente y reverso) ──────────────────────────
PHANTOM_FRONT = {
    "tshirt":     "flat lay t-shirt front view, phantom mannequin, white t-shirt, pure white background, product photography style, no person, floating garment",
    "hoodie":     "flat lay hoodie front view, phantom mannequin, white hoodie, pure white background, product photography style, no person",
    "totebag":    "flat lay tote bag front view, white canvas tote, pure white background, product photography style, no person",
    "cap":        "flat lay cap front view, white cap, pure white background, product photography style, no person",
    "poster":     "art print poster mounted flat, white wall, product photography style, clean background",
    "longsleeve": "flat lay long sleeve shirt front view, phantom mannequin, white shirt, pure white background, product photography style, no person",
}

PHANTOM_BACK = {
    "tshirt":     "flat lay t-shirt back view, phantom mannequin, white t-shirt, pure white background, product photography style, no person, floating garment rear",
    "hoodie":     "flat lay hoodie back view, phantom mannequin, white hoodie, pure white background, product photography style, no person",
    "totebag":    "flat lay tote bag back view, white canvas tote, pure white background, product photography style, no person",
    "cap":        "flat lay cap back view, white cap with strap, pure white background, product photography style, no person",
    "poster":     "art print poster mounted flat reverse, white wall, product photography style, clean background",
    "longsleeve": "flat lay long sleeve shirt back view, phantom mannequin, white shirt, pure white background, product photography style, no person",
}

DEFAULT_NEGATIVE = (
    "blurry, low quality, watermark, signature, distorted, deformed, ugly, "
    "jpeg artifacts, noise, photorealistic, photograph, 3d render, "
    "complex background, busy background, gradient background, textured background, "
    "colored background, dark background, scene background, environment, landscape, "
    "drop shadow, vignette, bokeh, depth of field, realistic skin, "
    "photo studio, clothing model, mannequin wearing, person wearing, "
    "person, human figure, model wearing shirt, t-shirt mockup with person, "
    "ambient scene, cinematic scene, dramatic lighting, foggy atmosphere, "
    "mist, clouds as background, night sky as background, outdoor scene"
)


def _raise_comfyui_error(resp: httpx.Response, context: str = "") -> None:
    """
    Extrae el cuerpo del error de ComfyUI antes de lanzar la excepción.
    ComfyUI devuelve JSON con 'error' y 'node_errors' cuando un workflow
    contiene nodos desconocidos (p.ej. UnetLoaderGGUF sin ComfyUI-GGUF instalado)
    o parámetros inválidos — esa información se perdía con raise_for_status().
    """
    L = _get_logger()
    try:
        body = resp.json()
        error_msg  = body.get("error", "")
        node_errs  = body.get("node_errors", {})
        extra      = body.get("message", "")
        detail_parts = []
        if error_msg:
            detail_parts.append(f"error={error_msg!r}")
        if extra:
            detail_parts.append(f"message={extra!r}")
        if node_errs:
            # node_errors: {node_id: {class_type, errors: [...]}}
            for nid, nerr in node_errs.items():
                ctype  = nerr.get("class_type", nid)
                errors = nerr.get("errors", [])
                for e in errors:
                    detail_parts.append(
                        f"nodo '{ctype}' → {e.get('message', e)}"
                    )
        detail = " | ".join(detail_parts) if detail_parts else resp.text[:500]
    except Exception:
        detail = resp.text[:500]

    ctx = f" [{context}]" if context else ""
    L.error(
        f"⛔ ComfyUI {resp.status_code}{ctx}: {detail}\n"
        f"  Causa más común: nodo no instalado (ComfyUI-GGUF faltante) o\n"
        f"  parámetro inválido en el workflow. Revisa los logs de ComfyUI:\n"
        f"  docker logs bookmerch-comfyui --tail 50"
    )
    raise RuntimeError(
        f"ComfyUI {resp.status_code}{ctx}: {detail}"
    )


def _nearest_64(n: int) -> int:
    # FIX v38-MED: añadir límite máximo de 4096 para evitar OOM si PRINT_SIZE
    # se configura con un valor erróneo (ej. 10240 enviaría eso a ComfyUI sin control).
    return min(4096, max(64, (n + 32) // 64 * 64))


# ── Logger dedicado para ComfyUI ──────────────────────────────────────────

_comfy_logger = None

def _get_logger():
    global _comfy_logger
    if _comfy_logger is None:
        try:
            import sys
            _backend_dir = _os.path.dirname(_os.path.dirname(_os.path.dirname(_os.path.abspath(__file__))))
            if _backend_dir not in sys.path:
                sys.path.insert(0, _backend_dir)
            from bm_logger import get_logger
            _comfy_logger = get_logger(
                "comfyui",
                log_dir=_os.getenv("LOG_DIR", "/logs"),
                redis_url=_os.getenv("REDIS_URL"),
            )
        except Exception:
            class _FallbackLogger:
                def __getattr__(self, name):
                    def _log(msg, **kw):
                        t = datetime.datetime.now().strftime("%H:%M:%S")
                        print(f"[ComfyUI {t}] [{name.upper()}] {msg}", flush=True)
                    return _log
                def step(self, name):
                    class _Ctx:
                        def __enter__(s): return s
                        def __exit__(s, *a): return False
                    return _Ctx()
                def phase(self, t): return self
            _comfy_logger = _FallbackLogger()
    return _comfy_logger


class ComfyUIAdapter(ImageGeneratorPort):
    def __init__(self, comfyui_url: str, flux_model: str, output_dir: Path):
        self._url        = comfyui_url
        self._flux_model = flux_model
        self._output_dir = output_dir
        self._output_dir.mkdir(parents=True, exist_ok=True)
        # v54-FIX: rastrear último crash para usar _wait_ready más tolerante post-crash
        self._last_crash_ts: float = 0.0
        # v60: caché de la resolución clip_loader (GGUF vs fp8) — se resuelve
        # una sola vez por proceso, no en cada generación (evita una consulta
        # HTTP extra por job). None = todavía no resuelto.
        self._clip_loader_cache: Optional[tuple[str, dict]] = None
        L = _get_logger()
        L.info(f"ComfyUI adapter inicializado — url={comfyui_url} modelo={flux_model}")
        L.info(f"Configuración: PRINT_SIZE={PRINT_SIZE}px  FLUX_STEPS={FLUX_STEPS} steps")

    async def _resolve_clip_loader(self) -> tuple[str, dict]:
        """
        Decide qué nodo/archivos usar para cargar CLIP+T5: DualCLIPLoaderGGUF
        (T5 cuantizado, ~1.5-2GB menos RAM) si el nodo está instalado Y el
        archivo GGUF está presente en ComfyUI — si no, cae a DualCLIPLoader
        con el fp8 de siempre. Se resuelve una vez y se cachea.
        """
        if self._clip_loader_cache is not None:
            return self._clip_loader_cache

        L = _get_logger()
        fallback = ("DualCLIPLoader", {"clip_name1": FLUX_CLIP_T5, "clip_name2": FLUX_CLIP_L, "type": "flux"})

        try:
            async with httpx.AsyncClient(timeout=10.0) as c:
                resp = await c.get(f"{self._url}/object_info/DualCLIPLoaderGGUF")
                if resp.status_code != 200:
                    L.debug("DualCLIPLoaderGGUF no disponible en ComfyUI — usando DualCLIPLoader (fp8)")
                    self._clip_loader_cache = fallback
                    return fallback
                info = resp.json()
                # object_info devuelve {"DualCLIPLoaderGGUF": {"input": {"required": {"clip_name1": [[...opciones...]], ...}}}}
                node_info = info.get("DualCLIPLoaderGGUF", {})
                choices = (
                    node_info.get("input", {}).get("required", {}).get("clip_name1", [[]])[0]
                )
                if FLUX_CLIP_T5_GGUF in choices:
                    L.ok(f"T5 GGUF detectado ({FLUX_CLIP_T5_GGUF}) — usando DualCLIPLoaderGGUF (menos RAM)")
                    result = ("DualCLIPLoaderGGUF",
                              {"clip_name1": FLUX_CLIP_T5_GGUF, "clip_name2": FLUX_CLIP_L, "type": "flux"})
                    self._clip_loader_cache = result
                    return result
                L.debug(f"T5 GGUF ({FLUX_CLIP_T5_GGUF}) no está entre los archivos visibles — usando fp8")
        except Exception as e:
            L.warn(f"No se pudo resolver clip_loader ({type(e).__name__}: {e}) — usando fp8 por defecto")

        self._clip_loader_cache = fallback
        return fallback

    # ── Node pre-flight validation ─────────────────────────────────────────

    REQUIRED_NODES = [
        "UnetLoaderGGUF",   # de ComfyUI-GGUF — carga modelos .gguf
        "DualCLIPLoader",
        "VAELoader",
        "CLIPTextEncode",
        "EmptyLatentImage",
        "FluxGuidance",     # integrado en ComfyUI ≥ 2024-09
        "KSampler",
        "VAEDecode",
        "SaveImage",
    ]

    async def validate_nodes(self) -> list[str]:
        """
        Consulta /object_info para verificar que todos los nodos del workflow
        están instalados. Retorna la lista de nodos faltantes (vacía = OK).
        Loguea diagnóstico claro si falta ComfyUI-GGUF o FluxGuidance.
        """
        L = _get_logger()
        missing: list[str] = []
        try:
            async with httpx.AsyncClient(timeout=15.0) as c:
                data = (await c.get(f"{self._url}/object_info")).json()
            available = set(data.keys())
            for node in self.REQUIRED_NODES:
                if node not in available:
                    missing.append(node)
            if missing:
                L.error(
                    f"⛔ NODOS FALTANTES en ComfyUI: {missing}\n"
                    f"  • 'UnetLoaderGGUF' faltante → ComfyUI-GGUF no instalado.\n"
                    f"    Revisa provisioning.sh y los logs de ComfyUI:\n"
                    f"    docker logs bookmerch-comfyui --tail 100\n"
                    f"  • 'FluxGuidance' faltante → versión de ComfyUI antigua.\n"
                    f"    Actualiza: docker pull ghcr.io/ai-dock/comfyui:latest-cuda"
                )
            else:
                L.ok(f"Validación de nodos OK — {len(self.REQUIRED_NODES)} nodos presentes")
        except Exception as e:
            L.warn(f"No se pudo validar nodos de ComfyUI: {type(e).__name__}: {e}")
        return missing

    @staticmethod
    def build_final_prompt(base: str, garment: str, style: str) -> tuple[str, str]:
        style_tag   = STYLES.get(style, "")
        garment_tag = GARMENTS.get(garment, "t-shirt graphic design, white background, DTG print ready")
        prompt = (
            f"{base}, {style_tag}, {garment_tag}, "
            "isolated graphic artwork on pure white background, "
            "high resolution print quality, professional illustration, "
            "print ready artwork, no background elements, no scene, "
            "no person wearing it, no environment"
        )
        negative = (
            DEFAULT_NEGATIVE +
            ", background scene, environment, landscape, person wearing shirt, "
            "model, person, human wearing clothing, ambient scene, setting"
        )
        return prompt, negative

    def _build_workflow(self, prompt: str, negative: str, width: int, height: int, seed: int,
                         clip_loader: Optional[tuple[str, dict]] = None) -> dict:
        w = _nearest_64(width)
        h = _nearest_64(height)
        L = _get_logger()
        clip_node, clip_inputs = clip_loader or ("DualCLIPLoader",
            {"clip_name1": FLUX_CLIP_T5, "clip_name2": FLUX_CLIP_L, "type": "flux"})
        L.debug(f"Workflow: {w}x{h}px  seed={seed}  steps={FLUX_STEPS}  guidance=1.0  "
                f"modelo={self._flux_model}  clip_loader={clip_node}")
        # FIX v38-ALTO-4: Flux Schnell usa cfg=1.0 (modo distilled), con lo que
        # KSampler ignora por completo el conditioning negativo. El nodo 6b
        # (CLIPTextEncode del negative) consumía VRAM y tiempo de CLIP sin efecto.
        # Se elimina 6b y la referencia "negative" en KSampler.
        return {
            "1":  {"class_type": "UnetLoaderGGUF",
                   "inputs": {"unet_name": self._flux_model}},
            "4":  {"class_type": clip_node,
                   "inputs": clip_inputs},
            "5":  {"class_type": "VAELoader",
                   "inputs": {"vae_name": "ae.safetensors"}},
            "6":  {"class_type": "CLIPTextEncode",
                   "inputs": {"text": prompt, "clip": ["4", 0]}},
            "7":  {"class_type": "EmptyLatentImage",
                   "inputs": {"width": w, "height": h, "batch_size": 1}},
            "8":  {"class_type": "FluxGuidance",
                   "inputs": {"conditioning": ["6", 0], "guidance": 1.0}},  # FIX v38-MED: Schnell usa guidance=1.0 (no 3.5 que es para Dev)
            "6b": {"class_type": "CLIPTextEncode",
                   "inputs": {"text": "", "clip": ["4", 0]}},  # FIX v43: negative vacío requerido por KSampler validation
            "9":  {"class_type": "KSampler",
                   "inputs": {
                       "model": ["1", 0], "positive": ["8", 0],
                       "negative": ["6b", 0],  # FIX v43: requerido por validación de ComfyUI
                       "latent_image": ["7", 0], "seed": seed,
                       "steps": FLUX_STEPS,
                       "cfg": 1.0, "sampler_name": "euler",
                       "scheduler": "simple", "denoise": 1.0,
                   }},
            "10": {"class_type": "VAEDecode",
                   "inputs": {"samples": ["9", 0], "vae": ["5", 0]}},
            "11": {"class_type": "SaveImage",
                   "inputs": {"filename_prefix": "bookmerch", "images": ["10", 0]}},
        }

    async def _wait_ready(self, max_wait: int = 120) -> None:
        L     = _get_logger()
        delay = 0.5
        total = 0.0
        while total < max_wait:
            try:
                async with httpx.AsyncClient(timeout=5.0) as c:
                    if (await c.get(f"{self._url}/system_stats")).status_code == 200:
                        if total > 0:
                            L.ok(f"ComfyUI respondió tras {total:.1f}s de espera")
                        return
            except Exception:
                pass
            if total > 0 and int(total) % 15 == 0:
                L.warn(f"Esperando ComfyUI... ({total:.0f}s / {max_wait}s)")
            await asyncio.sleep(delay)
            total += delay
            delay  = min(delay * 2, 4.0)
        raise TimeoutError(f"ComfyUI no respondió en {max_wait}s")

    async def _log_vram(self, context: str = "") -> dict:
        """Consulta VRAM desde ComfyUI y la loguea. Alerta si VRAM es baja."""
        L = _get_logger()
        ctx_str = f" [{context}]" if context else ""
        try:
            async with httpx.AsyncClient(timeout=5.0) as c:
                data = (await c.get(f"{self._url}/system_stats")).json()
            sys_info = data.get("system", {})
            devices  = data.get("devices", [])

            vt = sys_info.get("vram_total", 0) // 1024 // 1024
            vf = sys_info.get("vram_free",  0) // 1024 // 1024
            rt = sys_info.get("ram_total",  0) // 1024 // 1024
            rf = sys_info.get("ram_free",   0) // 1024 // 1024

            if devices:
                d  = devices[0]
                vt = d.get("vram_total", vt * 1024 * 1024) // 1024 // 1024 if isinstance(d.get("vram_total"), int) else vt
                vf = d.get("vram_free",  vf * 1024 * 1024) // 1024 // 1024 if isinstance(d.get("vram_free"),  int) else vf

            pct = f" ({(vt-vf)/vt*100:.0f}% usado)" if vt > 0 else ""
            msg = f"VRAM{ctx_str}: {vf}/{vt} MB libre | RAM: {rf}/{rt} MB libre{pct}"

            # ── v25: alerta si VRAM libre cae a nivel de riesgo ──────────
            if vt > 0 and vf < VRAM_WARNING_MB:
                L.warn(f"⚠ VRAM BAJA{ctx_str}: solo {vf} MB libres de {vt} MB "
                       f"— riesgo de OOM en VAEDecode/SaveImage ({(vt-vf)/vt*100:.0f}% ocupado)")
            else:
                L.info(msg)

            return {"vram_total_mb": vt, "vram_free_mb": vf, "vram_used_mb": vt - vf,
                    "ram_total_mb": rt, "ram_free_mb": rf}
        except Exception as e:
            L.warn(f"No se pudo leer system_stats{ctx_str}: {type(e).__name__}: {e}")
            return {}

    async def _interrupt(self, pid: str | None = None) -> bool:
        """Manda POST /interrupt a ComfyUI: corta la ejecución en curso.

        Se usa como parte del watchdog cuando un job lleva demasiado tiempo en
        "running" (OOM silencioso en VAEDecode). ComfyUI no permite cancelar un
        prompt puntual ya en ejecución — /interrupt frena el que esté corriendo,
        que en un worker de un solo job es justamente el nuestro. Devuelve True
        si ComfyUI aceptó el pedido.
        """
        L = _get_logger()
        try:
            async with httpx.AsyncClient(timeout=10.0) as c:
                r = await c.post(f"{self._url}/interrupt")
            if r.status_code == 200:
                L.warn(f"ComfyUI /interrupt enviado — job {pid[:8] if pid else '?'} interrumpido")
                return True
            L.warn(f"ComfyUI /interrupt devolvió HTTP {r.status_code}")
            return False
        except Exception as e:
            L.warn(f"No se pudo enviar /interrupt: {type(e).__name__}: {e}")
            return False

    async def _poll_queue(self, pid: str) -> dict:
        try:
            async with httpx.AsyncClient(timeout=5.0) as c:
                q = (await c.get(f"{self._url}/queue")).json()
            running = q.get("queue_running", [])
            pending = q.get("queue_pending", [])
            for item in running:
                if len(item) > 1 and item[1] == pid:
                    return {"state": "running", "position": 0,
                            "total_running": len(running), "total_pending": len(pending)}
            for i, item in enumerate(pending):
                if len(item) > 1 and item[1] == pid:
                    return {"state": "pending", "position": i + 1,
                            "total_running": len(running), "total_pending": len(pending)}
            return {"state": "not_in_queue",
                    "total_running": len(running), "total_pending": len(pending)}
        except Exception as e:
            return {"state": "error", "detail": str(e)}

    async def _fetch_job_history(self, pid: str) -> dict | None:
        """
        Consulta /history/{pid}. Retorna el objeto del job o None si no está.
        En v25 loguea el contenido completo para diagnóstico.
        """
        L = _get_logger()
        try:
            async with httpx.AsyncClient(timeout=10.0) as c:
                data = (await c.get(f"{self._url}/history/{pid}")).json()
            if pid not in data:
                return None
            job = data[pid]
            # Log completo del job para diagnóstico
            status     = job.get("status", {})
            status_str = status.get("status_str", "unknown")
            messages   = status.get("messages", [])
            node_errors = [
                m for m in messages
                if isinstance(m, (list, tuple)) and len(m) >= 2
                and str(m[0]).lower() in ("execution_error", "error")
            ]
            outputs    = job.get("outputs", {})
            exec_info  = job.get("execution_time", None)

            L.debug(
                f"Historia job {pid[:8]}: status={status_str!r}  "
                f"outputs_nodes={list(outputs.keys())}  "
                f"messages={len(messages)}  exec_time={exec_info}"
            )
            if node_errors:
                L.error(
                    f"⛔ ERROR DE NODO en ComfyUI job {pid[:8]}: {node_errors} — "
                    f"mensajes completos: {messages}"
                )
            elif status_str == "error":
                L.error(
                    f"⛔ ComfyUI reportó error en job {pid[:8]}: "
                    f"status={status_str!r}  messages={messages}"
                )
            return job
        except Exception as e:
            L.warn(f"No se pudo leer /history/{pid[:8]}: {type(e).__name__}: {e}")
            return None

    def _post_process_background(self, img_bytes: bytes, fname: str) -> bytes:
        """
        DEAD desde v60: la remoción de fondo ya no corre acá — pasaba
        automáticamente en cada generación, lo cual dejaba el render
        "crudo" (image_url, mostrado en AWAITING_APPROVAL) ya procesado,
        contradiciendo el flujo de aprobación. Ahora la remoción de fondo
        SOLO corre en POST /api/designs/{id}/approve, vía
        core.use_cases.background_removal.remove_background_ai directo.
        Se deja este método sin caller por si algo externo lo invoca
        todavía — delega al módulo compartido.
        """
        L = _get_logger()
        try:
            from core.use_cases.background_removal import remove_background_ai
            return remove_background_ai(img_bytes)
        except Exception as e:
            L.warn(f"Post-proceso falló ({type(e).__name__}: {e}) — usando imagen original")
            return img_bytes

    # ── ImageGeneratorPort implementation ──────────────────────────────────

    async def generate(self, prompt: str, negative: str, width: int, height: int,
                       design_dir: "Path | None" = None,
                       name_hint: "str | None" = None,
                       target_size: "int | None" = None) -> str:
        """
        Genera una imagen con Flux/ComfyUI.

        Args:
            design_dir: Si se provee, guarda la imagen en este directorio en lugar
                        de self._output_dir/images/. El worker pasa el directorio
                        del design ({outputs_dir}/{design_id}/) para que todo quede junto.
            name_hint:  Prefijo del archivo dentro de design_dir. Por defecto
                        "artwork". Hace falta cuando un mismo design genera VARIAS
                        imágenes (arte central + elementos extra): sin esto todas
                        las llamadas escribirían en artwork_<design_id>.png, se
                        pisarían entre sí y el worker acabaría componiendo una copia
                        del arte principal como si fuera el elemento extra.
            target_size: Lado mayor en px de la salida, en vez de PRINT_SIZE. Existe
                        para los elementos pequeños del forge (badges, sellos,
                        bordes): el coste de Flux crece con los píxeles, así que
                        pedir 512 para una insignia es ~4x más barato que 1024 y
                        baja el riesgo de OOM en VAEDecode con 6 GB de VRAM.
                        None = PRINT_SIZE, el comportamiento de siempre.
        """
        L = _get_logger()
        L.phase("GENERATE — ComfyUI/Flux")

        # Escalar al tamaño de impresión
        _target = int(target_size) if target_size else PRINT_SIZE
        if width >= height:
            w = _target
            h = int(height * _target / width)
        else:
            h = _target
            w = int(width * _target / height)

        with L.step("wait_comfyui_ready"):
            L.info(f"Iniciando generación {w}x{h}px  steps={FLUX_STEPS}  target={_target}px")
            L.debug(f"Prompt ({len(prompt)} chars): {prompt[:200]}...")
            L.debug(f"Negative ({len(negative)} chars): {negative[:100]}...")
            # v54-FIX: si ComfyUI crasheó recientemente (< 300s), dar más tiempo
            # para que Docker lo reinicie y cargue el modelo Flux (~60-120s)
            import time as _time
            _since_crash = _time.monotonic() - self._last_crash_ts
            _ready_timeout = 180 if _since_crash < 300 else 60
            if _ready_timeout == 180:
                L.warn(f"⚠ ComfyUI crasheó hace {_since_crash:.0f}s — usando _wait_ready tolerante (180s)")
            await self._wait_ready(_ready_timeout)

        await self._log_vram("pre-generate")

        seed = random.randint(0, 2**32 - 1)
        clip_loader = await self._resolve_clip_loader()
        wf   = self._build_workflow(prompt, negative, w, h, seed, clip_loader)

        with L.step("submit_workflow"):
            # v60-FIX: antes esto era un único POST sin reintento — si ComfyUI
            # crasheaba en la ventana entre _wait_ready (que sí reintenta) y
            # este submit, el error de red (ej: DNS "Temporary failure in name
            # resolution" durante el restart del contenedor) se propagaba crudo
            # hasta el usuario. Ahora reintenta unas pocas veces con backoff
            # corto antes de rendirse — cubre esa ventana de carrera sin
            # esperar el timeout completo de 20min si ComfyUI está realmente caído.
            last_err: Exception | None = None
            pid = None
            for attempt in range(3):
                try:
                    async with httpx.AsyncClient(timeout=30.0) as c:
                        resp = await c.post(f"{self._url}/prompt",
                                            json={"prompt": wf, "client_id": "bookmerch"})
                        if not resp.is_success:
                            _raise_comfyui_error(resp, "submit_workflow")
                        pid = resp.json()["prompt_id"]
                    break
                except (httpx.ConnectError, httpx.TimeoutException, OSError) as e:
                    last_err = e
                    if attempt < 2:
                        L.warn(f"submit_workflow intento {attempt + 1}/3 falló "
                               f"({type(e).__name__}: {e}) — reintentando en {(attempt + 1) * 3}s...")
                        await asyncio.sleep((attempt + 1) * 3)
            if pid is None:
                raise RuntimeError(
                    f"No se pudo enviar el job a ComfyUI tras 3 intentos "
                    f"(posible crash/reinicio en curso): {last_err}"
                ) from last_err
            L.ok(f"Job enviado a ComfyUI — prompt_id={pid}")

        loop         = asyncio.get_running_loop()
        t_submit     = loop.time()
        deadline     = t_submit + 1200   # 20 min máximo
        result_fname = None
        last_log_ts  = 0
        last_vram_ts = 0
        poll_count   = 0

        # Backoff: SOLO crece mientras el job no está en running
        # Una vez running, mantener poll_delay bajo para no perderse el finish
        poll_delay       = 3.0
        POLL_DELAY_MAX   = 10.0
        POLL_DELAY_ACTIVE = 5.0   # v25: mientras running, no más de 5s entre polls

        # v25: tracking de "stuck detection"
        first_running_ts   = None   # cuando el job entró a "running" por primera vez
        last_queue_state   = None
        stuck_warned_at    = {}     # {threshold_seconds: True} para no repetir warnings

        # v25: threshold de tiempo máximo en estado "running" antes de alertar
        STUCK_THRESHOLDS = [120, 300, 600]  # 2min, 5min, 10min
        stuck_abort_done = False            # v61: el watchdog ya abortó este job

        with L.step("poll_until_done"):
            L.info(f"Esperando resultado — timeout máx 20min — prompt_id={pid}")
            try:
                while loop.time() < deadline:
                    await asyncio.sleep(poll_delay)
                    poll_count += 1
                    now     = loop.time()
                    elapsed = int(now - t_submit)

                    # ── Log de cola cada 30s ──────────────────────────────
                    if now - last_log_ts > 30:
                        # v60-FIX: antes esto reseteaba el contador de fallos
                        # consecutivos a 0 ANTES de siquiera intentar _poll_queue,
                        # lo que anulaba cualquier conteo real de fallos sostenidos
                        # (se "olvidaba" del fallo anterior apenas 30s después,
                        # sin importar si esta llamada también fallaba). Ahora el
                        # reset pasa a estar condicionado al resultado real, más
                        # abajo (solo si state_val != "error").
                        q_state = await self._poll_queue(pid)
                        state_val = q_state.get("state")
                        if state_val != "error":
                            self._consecutive_connect_errors = 0  # conexión viva de verdad

                        # v25: detectar cambios de estado
                        if state_val != last_queue_state:
                            L.info(
                                f"Poll #{poll_count} — {elapsed}s — estado cambió: "
                                f"{last_queue_state!r} → {state_val!r}  "
                                f"running={q_state.get('total_running',0)} "
                                f"pending={q_state.get('total_pending',0)}"
                            )
                            if state_val == "running" and first_running_ts is None:
                                first_running_ts = now
                                L.info(f"Job entró a RUNNING — {elapsed}s desde submit")
                            last_queue_state = state_val
                        else:
                            L.info(
                                f"Poll #{poll_count} — {elapsed}s — "
                                f"cola={state_val} "
                                f"running={q_state.get('total_running',0)} "
                                f"pending={q_state.get('total_pending',0)}"
                            )

                        # v25: detectar job "stuck" en running
                        if state_val == "running" and first_running_ts is not None:
                            running_secs = int(now - first_running_ts)
                            for thr in STUCK_THRESHOLDS:
                                if running_secs >= thr and thr not in stuck_warned_at:
                                    stuck_warned_at[thr] = True
                                    vram = await self._log_vram(f"stuck-check-{thr}s")
                                    free_mb = vram.get("vram_free_mb", -1)
                                    L.warn(
                                        f"⚠ JOB STUCK: lleva {running_secs}s en estado 'running' "
                                        f"sin producir outputs — VRAM libre: {free_mb} MB — "
                                        f"posible OOM silencioso en VAEDecode, modelo colgado, "
                                        f"o ComfyUI sin respuesta GPU"
                                    )
                                    # Log del estado interno del job desde /history
                                    job_hist = await self._fetch_job_history(pid)
                                    if job_hist is None:
                                        L.warn(
                                            f"  Job {pid[:8]} NO está en /history aún — "
                                            f"ComfyUI sigue procesando o hubo crash interno"
                                        )
                                    else:
                                        L.warn(
                                            f"  Job {pid[:8]} SÍ está en /history pero sin outputs — "
                                            f"revisar errores de nodo arriba"
                                        )

                            # v61-WATCHDOG: abortar de verdad, no solo avisar. Un job
                            # colgado en VAEDecode por OOM nunca sale solo; sin esto el
                            # worker esperaba los 20min y dejaba la GPU agentada. Se
                            # manda /interrupt + /free y se falla rápido para que el
                            # diseño quede en 'error' y se pueda reintentar.
                            if running_secs >= STUCK_ABORT_SECS and not stuck_abort_done:
                                stuck_abort_done = True
                                L.error(
                                    f"⛔ WATCHDOG: job {pid[:8]} lleva {running_secs}s en 'running' "
                                    f"(límite {STUCK_ABORT_SECS}s) sin outputs — abortando "
                                    f"presunto OOM/cuelgue. Interrumpiendo ComfyUI y liberando VRAM..."
                                )
                                await self._interrupt(pid)
                                await self.unload()
                                import time as _time
                                self._last_crash_ts = _time.monotonic()
                                raise RuntimeError(
                                    f"ComfyUI job {pid[:8]} colgado {running_secs}s en estado "
                                    f"'running' sin outputs (límite {STUCK_ABORT_SECS}s) — "
                                    f"probable OOM en VAEDecode con {w}x{h}px en VRAM reducida. "
                                    f"Se interrumpió el job y se liberó VRAM. "
                                    f"Mitigá bajando PRINT_SIZE (actual={PRINT_SIZE}) o "
                                    f"FLUX_STEPS (actual={FLUX_STEPS})."
                                )

                        # v25: si el job ya no está en cola, verificar history inmediatamente
                        if state_val == "not_in_queue":
                            L.warn(
                                f"⚠ Job {pid[:8]} desapareció de la cola sin que detectáramos "
                                f"outputs ({elapsed}s) — consultando /history para diagnóstico..."
                            )
                            job_hist = await self._fetch_job_history(pid)
                            if job_hist is not None:
                                status_str = job_hist.get("status", {}).get("status_str", "unknown")
                                outputs    = job_hist.get("outputs", {})
                                messages   = job_hist.get("status", {}).get("messages", [])
                                if outputs:
                                    L.ok("Job encontrado en historia con outputs — procesando")
                                    # Caer al bloque de procesamiento de outputs más abajo
                                elif status_str == "error":
                                    err_msgs = [
                                        m for m in messages
                                        if isinstance(m, (list, tuple)) and len(m) >= 2
                                        and str(m[0]).lower() in ("execution_error", "error")
                                    ]
                                    detail = str(err_msgs) if err_msgs else str(messages)
                                    raise RuntimeError(
                                        f"ComfyUI job falló silenciosamente (status=error): {detail}"
                                    )
                                else:
                                    raise RuntimeError(
                                        f"ComfyUI job terminó sin outputs — status={status_str!r}  "
                                        f"messages={messages}  "
                                        f"— posible OOM en VAEDecode (VRAM insuficiente para {w}x{h}px)"
                                    )
                            else:
                                # v54-FIX: registrar el crash para que el siguiente job
                                # use _wait_ready tolerante (180s en lugar de 60s)
                                import time as _time
                                self._last_crash_ts = _time.monotonic()
                                raise RuntimeError(
                                    f"ComfyUI job {pid[:8]} desapareció de la cola Y de /history "
                                    f"({elapsed}s) — probable crash o reinicio de ComfyUI. "
                                    f"Verifica los logs de ComfyUI en el contenedor."
                                )

                        # v54-FIX: abortar si la COLA reporta error de forma sostenida
                        # (evita esperar los 20min completos cuando ComfyUI falla el job)
                        # v60-FIX: antes abortaba al PRIMER fallo de /queue — pero
                        # _poll_queue devuelve state="error" tanto para errores de
                        # ComfyUI como para blips de red transitorios (ej: DNS caído
                        # mientras ComfyUI se reinicia tras un OOM, ~10-30s típico).
                        # El poll principal de /history (unas líneas abajo, en el
                        # except de la función) SÍ tolera esto con reintentos — acá
                        # abortaba de una sin darle esa misma chance. Ahora reusa el
                        # mismo contador de fallos consecutivos: solo aborta si el
                        # problema persiste (~2.5min sostenidos), no ante un blip.
                        if state_val == "error":
                            conn_errors = getattr(self, "_consecutive_connect_errors", 0) + 1
                            self._consecutive_connect_errors = conn_errors
                            network_detail = q_state.get("detail", "")
                            if conn_errors < 5:
                                L.warn(
                                    f"⚠ /queue no responde (intento {conn_errors}/5, {elapsed}s): "
                                    f"{network_detail} — probable reinicio de ComfyUI en curso, tolerando..."
                                )
                            else:
                                import time as _time
                                self._last_crash_ts = _time.monotonic()
                                # Un último intento de sacar detalle real vía /history antes
                                # de rendirnos — puede fallar también, en cuyo caso usamos
                                # el detail de red que ya teníamos de _poll_queue.
                                detail = network_detail or "(sin detalle)"
                                try:
                                    job_hist = await self._fetch_job_history(pid)
                                    if job_hist is not None:
                                        messages = job_hist.get("status", {}).get("messages", [])
                                        err_msgs = [
                                            m for m in messages
                                            if isinstance(m, (list, tuple)) and len(m) >= 2
                                            and str(m[0]).lower() in ("execution_error", "error")
                                        ]
                                        if err_msgs:
                                            detail = str(err_msgs)
                                except Exception:
                                    pass  # nos quedamos con network_detail
                                raise RuntimeError(
                                    f"ComfyUI/red no responde de forma sostenida para job {pid[:8]} "
                                    f"({elapsed}s, {conn_errors} fallos consecutivos de /queue) — "
                                    f"abortando sin esperar timeout de 20min. Detalle: {detail}"
                                )
                        # v25: ajustar poll_delay según estado
                        if state_val == "running":
                            poll_delay = POLL_DELAY_ACTIVE
                        elif state_val == "pending":
                            poll_delay = min(poll_delay * 1.2, POLL_DELAY_MAX)

                        last_log_ts = now

                    # ── Log de VRAM cada 60s ──────────────────────────────
                    if now - last_vram_ts > 60:
                        await self._log_vram("durante-generación")
                        last_vram_ts = now

                    # ── Consultar /history para ver si terminó ────────────
                    try:
                        async with httpx.AsyncClient(timeout=10.0) as c:
                            data = (await c.get(f"{self._url}/history/{pid}")).json()
                        if pid not in data:
                            continue

                        job        = data[pid]
                        status     = job.get("status", {})
                        status_str = status.get("status_str", "unknown")

                        # v25: log detallado cada 5 polls
                        if poll_count % 5 == 0:
                            outputs    = list(job.get("outputs", {}).keys())
                            messages   = status.get("messages", [])
                            exec_time  = job.get("execution_time")
                            L.debug(
                                f"Historia poll #{poll_count}: status={status_str!r}  "
                                f"outputs={outputs}  messages={len(messages)}  exec_time={exec_time}"
                            )

                        if status_str == "error":
                            messages = status.get("messages", [])
                            node_errors = [
                                m for m in messages
                                if isinstance(m, (list, tuple)) and len(m) >= 2
                                and str(m[0]).lower() in ("execution_error", "error")
                            ]
                            detail = str(node_errors) if node_errors else str(messages)
                            L.error(f"⛔ ERROR en ComfyUI job {pid[:8]}: {detail}")
                            raise RuntimeError(f"ComfyUI error en job: {detail}")

                        for node_id, node_out in job.get("outputs", {}).items():
                            images = node_out.get("images", [])
                            if images:
                                img_info = images[0]
                                L.ok(
                                    f"Imagen lista en nodo {node_id}: "
                                    f"{img_info.get('filename')} — {elapsed}s total"
                                )

                                with L.step("download_image"):
                                    buf = bytearray()
                                    async with httpx.AsyncClient(timeout=120.0) as c:
                                        async with c.stream("GET", f"{self._url}/view", params=img_info) as r:
                                            async for chunk in r.aiter_bytes(65536):
                                                buf.extend(chunk)
                                    img_bytes = bytes(buf)
                                    L.ok(f"Imagen descargada: {len(img_bytes)//1024} KB")

                                with L.step("save_image"):
                                    if design_dir is not None:
                                        design_dir.mkdir(parents=True, exist_ok=True)
                                        # v58.8: nombre incluye el design_id para que el
                                        # archivo sea identificable fuera de su directorio
                                        # y no colisione en caché del browser cuando el
                                        # frontend sirve múltiples generaciones.
                                        # El directorio ya es {outputs_dir}/{design_id}/
                                        # así que el nombre completo queda:
                                        # {design_id}/artwork_{design_id[:12]}.png
                                        # name_hint permite que un design genere varias
                                        # imágenes sin que se pisen entre sí.
                                        _dir_name = design_dir.name  # == design_id
                                        _prefix   = name_hint or "artwork"
                                        img_name  = f"{_prefix}_{_dir_name[:12]}.png"
                                        (design_dir / img_name).write_bytes(img_bytes)
                                        try:
                                            fname = str((design_dir / img_name).relative_to(self._output_dir))
                                        except ValueError:
                                            fname = str(design_dir / img_name)
                                    else:
                                        images_subdir = self._output_dir / "images"
                                        images_subdir.mkdir(parents=True, exist_ok=True)
                                        fname = f"images/{uuid.uuid4().hex}.png"
                                        (self._output_dir / fname).write_bytes(img_bytes)
                                    L.ok(f"Guardada: {fname}  {len(img_bytes)//1024}KB  {w}x{h}px")

                                result_fname = fname
                                break

                        if result_fname:
                            break

                    except RuntimeError:
                        raise
                    except (httpx.ConnectError, httpx.RemoteProtocolError,
                            httpx.ReadError, httpx.NetworkError) as e:
                        # ComfyUI caído (OOM/crash) — esperar reconexión automática de Docker
                        conn_errors = getattr(self, '_consecutive_connect_errors', 0) + 1
                        self._consecutive_connect_errors = conn_errors
                        if conn_errors == 1:
                            # v54-FIX: registrar crash al primer error de conexión
                            # (indica OOM/crash) para que el siguiente job espere más
                            import time as _time
                            self._last_crash_ts = _time.monotonic()
                            L.warn(
                                f"\u26a0 ComfyUI no responde (poll #{poll_count}, {elapsed}s): "
                                f"{type(e).__name__} — posible crash por OOM. "
                                f"Esperando reconexion (Docker restart unless-stopped)..."
                            )
                        elif conn_errors % 6 == 0:
                            L.warn(
                                f"\u26a0 ComfyUI sigue sin responder — {conn_errors} intentos "
                                f"fallidos ({elapsed}s total). Revisa: docker logs bookmerch-comfyui"
                            )
                        await asyncio.sleep(5.0)
                    except Exception as e:
                        self._consecutive_connect_errors = 0
                        L.warn(f"Error en poll #{poll_count} (continuando): {type(e).__name__}: {e}")

            finally:
                with L.step("release_vram"):
                    L.info("Liberando VRAM de ComfyUI...")
                    try:
                        async with httpx.AsyncClient(timeout=10.0) as c:
                            await c.post(f"{self._url}/free",
                                         json={"unload_models": True, "free_memory": True})
                        L.ok("VRAM liberada ✓")
                    except Exception as e:
                        L.warn(f"No se pudo liberar VRAM: {type(e).__name__}: {e}")
                    await self._log_vram("post-generate")

        if result_fname:
            L.ok(f"Generación completada: {result_fname}")
            return result_fname

        elapsed_total = int(loop.time() - t_submit)
        # v25: dar más contexto en el error de timeout real
        raise TimeoutError(
            f"Timeout esperando ComfyUI tras {elapsed_total}s (máx 20min). "
            f"El job {pid[:8]} estado final: {last_queue_state!r}. "
            f"Revisa /logs/bookmerch_comfyui.log para warnings de VRAM o errores de nodo. "
            f"Si ves '⚠ JOB STUCK' o '⚠ VRAM BAJA', el problema es OOM en resolución {w}x{h}px — "
            f"reduce PRINT_SIZE (actual={PRINT_SIZE}) o FLUX_STEPS (actual={FLUX_STEPS})."
        )

    async def unload(self) -> None:
        L = _get_logger()
        try:
            async with httpx.AsyncClient(timeout=10.0) as c:
                await c.post(f"{self._url}/free",
                             json={"unload_models": True, "free_memory": True})
            L.info("ComfyUI: modelos descargados de VRAM")
        except Exception as e:
            L.warn(f"ComfyUI unload falló: {e}")

    async def ping(self) -> dict:
        L = _get_logger()
        try:
            async with httpx.AsyncClient(timeout=5.0) as c:
                data = (await c.get(f"{self._url}/system_stats")).json()
            sys_info = data.get("system", {})
            devices  = data.get("devices", [])
            vt = sys_info.get("vram_total", 0)
            vf = sys_info.get("vram_free",  0)
            rt = sys_info.get("ram_total",  0)
            rf = sys_info.get("ram_free",   0)
            if devices:
                d  = devices[0]
                vt = d.get("vram_total", vt)
                vf = d.get("vram_free",  vf)
            result = {
                "ok": True,
                "vram_total_mb": vt // 1024 // 1024,
                "vram_free_mb":  vf // 1024 // 1024,
                "ram_total_mb":  rt // 1024 // 1024,
                "ram_free_mb":   rf // 1024 // 1024,
            }
            L.debug(f"Ping OK — VRAM {result['vram_free_mb']}/{result['vram_total_mb']} MB libre")
            return result
        except Exception as e:
            L.warn(f"Ping falló: {type(e).__name__}: {e}")
            return {"ok": False, "error": str(e)}

    async def generate_mockup(
        self,
        artwork_prompt: str,
        garment: str,
        side: str = "front",   # "front" | "back"
        design_id: str = "",   # v58.8: si se provee, se incluye en el nombre del archivo
        width: int = 1024,
        height: int = 1024,
        design_dir: "Path | None" = None,
    ) -> str:
        """
        Genera un phantom mannequin mockup (frente o reverso) con el arte
        del diseño aplicado sobre la prenda flotante en fondo blanco.

        Args:
            design_dir: si se provee, guarda el mockup dentro de ese directorio
                        con nombre fijo (mockup_front.png / mockup_back.png).
        """
        L = _get_logger()
        phantom_map = PHANTOM_FRONT if side == "front" else PHANTOM_BACK
        phantom_tag = phantom_map.get(garment, phantom_map.get("tshirt", ""))

        prompt = (
            f"{phantom_tag}, with the following graphic printed on it: {artwork_prompt}, "
            "clean product shot, white background, high quality commercial photography style, "
            "garment mockup, no model, no person, studio lighting, sharp details"
        )
        negative = (
            DEFAULT_NEGATIVE +
            ", person, human, model, mannequin head, face, hands, "
            "colored background, shadow, crumpled fabric, wrinkles"
        )

        w = _nearest_64(width)
        h = _nearest_64(height)
        seed = random.randint(0, 2**32 - 1)

        L.info(f"generate_mockup: side={side} garment={garment} {w}x{h}")
        clip_loader = await self._resolve_clip_loader()
        wf = self._build_workflow(prompt, negative, w, h, seed, clip_loader)

        async with httpx.AsyncClient(timeout=30.0) as c:
            resp = await c.post(
                f"{self._url}/prompt",
                json={"prompt": wf, "client_id": "bookmerch_mockup"},
            )
            if not resp.is_success:
                _raise_comfyui_error(resp, "submit_mockup")
            pid = resp.json()["prompt_id"]

        L.ok(f"Mockup {side} enviado a ComfyUI — prompt_id={pid}")

        fname = await self._poll_and_save(
            pid,
            suffix=f"_mockup_{side}",
            design_dir=design_dir,
            # v58.8: incluir design_id[:12] en el nombre si está disponible
            fixed_name=(f"mockup_{side}_{design_id[:12]}.png" if design_id else f"mockup_{side}.png") if design_dir else None,
        )
        return fname

    async def _poll_and_save(self, pid: str, suffix: str = "",
                              design_dir: "Path | None" = None,
                              fixed_name: "str | None" = None) -> str:
        """
        Poll /history/{pid} hasta que termine y descarga la imagen.

        Args:
            design_dir:  si se provee, guarda en ese directorio con `fixed_name`.
            fixed_name:  nombre de archivo dentro de design_dir (ej: "mockup_front.png").
                         Si es None y design_dir está seteado, usa uuid.
        """
        L = _get_logger()
        for attempt in range(300):   # max ~5 min (1s x 300)
            await asyncio.sleep(1)
            async with httpx.AsyncClient(timeout=10.0) as c:
                hist = (await c.get(f"{self._url}/history/{pid}")).json()
            job = hist.get(pid)
            if not job:
                continue
            status_str = job.get("status", {}).get("status_str", "unknown")
            if status_str == "error":
                messages = job.get("status", {}).get("messages", [])
                raise RuntimeError(
                    f"ComfyUI job {pid[:8]} terminó con error — "
                    f"status={status_str!r}  messages={messages}"
                )
            outputs = job.get("outputs", {})
            for node_out in outputs.values():
                for img in node_out.get("images", []):
                    fn   = img["filename"]
                    sub  = img.get("subfolder", "")
                    url  = f"{self._url}/view?filename={fn}&subfolder={sub}&type=output"
                    async with httpx.AsyncClient(timeout=60.0) as c:
                        r = await c.get(url)
                    r.raise_for_status()
                    # FIX-DESIGNDIR: guardar en directorio del design si se proveyó
                    if design_dir is not None:
                        design_dir.mkdir(parents=True, exist_ok=True)
                        name = fixed_name or f"{uuid.uuid4().hex}{suffix}.png"
                        (design_dir / name).write_bytes(r.content)
                        try:
                            out_name = str((design_dir / name).relative_to(self._output_dir))
                        except ValueError:
                            out_name = str(design_dir / name)
                    else:
                        out_name = f"images/{uuid.uuid4().hex}{suffix}.png"
                        images_subdir = self._output_dir / "images"
                        images_subdir.mkdir(parents=True, exist_ok=True)
                        (self._output_dir / out_name).write_bytes(r.content)
                    L.ok(f"Mockup descargado: {out_name}")
                    return out_name
        raise TimeoutError(f"Mockup {pid} no terminó en tiempo")
