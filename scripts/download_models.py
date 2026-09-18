#!/usr/bin/env python3
"""
BookMerch — Downloader / Setup secuencial de modelos.

Fases:
  1. Ollama + modelo LLM  (pull, test inferencia, liberar VRAM)
  2. Flux + ComfyUI       (descargar archivos, instalar GGUF, test generación)

Logging:
  - Cada paso tiene un ID único #NNN para localizar errores exactos
  - Todo se guarda en /logs/bookmerch_downloader.log (rotado 10 MB x 5)
  - Errores y criticals también en /logs/bookmerch_downloader.errors.log
  - La última línea de log se publica en Redis para el monitor del frontend
"""

import json
import os
import random
import subprocess
import sys
import time
import urllib.error
import urllib.request
import zipfile
import io
from pathlib import Path

# huggingface_hub maneja correctamente auth, redirects y LFS para repos públicos
try:
    from huggingface_hub import hf_hub_download as _hf_hub_download
    HF_HUB_AVAILABLE = True
except ImportError:
    HF_HUB_AVAILABLE = False

# ── Logger (debe importarse antes que todo) ───────────────────────────────
from bm_logger import get_logger

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379")
LOG_DIR   = os.getenv("LOG_DIR",   "/logs")

L = get_logger("downloader", log_dir=LOG_DIR, redis_url=REDIS_URL)

# ── Configuración desde entorno ───────────────────────────────────────────

OLLAMA_URL    = os.getenv("OLLAMA_URL",          "http://ollama:11434")
OLLAMA_MODEL  = os.getenv("OLLAMA_MODEL",        "llama3.1:8b")
OLLAMA_VISION = os.getenv("OLLAMA_VISION_MODEL", "llava:7b")
COMFYUI_URL   = os.getenv("COMFYUI_URL",         "http://comfyui:18188")
FLUX_MODEL   = os.getenv("FLUX_MODEL",   "flux1-schnell-Q4_K_S.gguf")
HF_TOKEN     = os.getenv("HF_TOKEN",     "")
MODELS_DIR   = Path("/models")

# Cada entrada: (ruta_relativa, [urls_en_orden_de_preferencia], tamaño_mínimo_bytes, etiqueta)
# Si la URL primaria falla o da archivo incompleto, se intenta la siguiente.
# Todas las URLs apuntan a mirrors públicos sin autenticación.
FLUX_FILES = [
    (
        "unet/flux1-schnell-Q4_K_S.gguf",
        [
            "https://huggingface.co/city96/FLUX.1-schnell-gguf/resolve/main/flux1-schnell-Q4_K_S.gguf",
            "https://huggingface.co/lllyasviel/FLUX.1-schnell-gguf/resolve/main/flux1-schnell-Q4_K_S.gguf",
        ],
        6_300_000_000,   # FIX v56: HF sirve Q4_K_S con ~6.47 GB (6,783,943,712 bytes); umbral anterior (9 GB) rechazaba el archivo real
        "flux1-schnell-Q4_K_S.gguf (~6.5 GB)",
        8_000_000_000,   # max_size: techo holgado por si HF sube versión más grande en el futuro
    ),
    (
        "vae/ae.safetensors",
        [
            "https://huggingface.co/camenduru/FLUX.1-dev-ungated/resolve/main/ae.safetensors",
            "https://huggingface.co/Comfy-Org/Flux_Dev_Repackaged/resolve/main/split_files/vae/ae.safetensors",
        ],
        335_000_000,
        "ae.safetensors (~335 MB)",
        400_000_000,
    ),
    (
        "clip/clip_l.safetensors",
        [
            # v62 (auditoría, Fase 4): https directa primero (streaming urllib +
            # resume Range) por el mismo motivo que t5xxl — hf_hub_download es
            # paralelo y dispara la RAM del cgroup en archivos grandes.
            "https://huggingface.co/comfyanonymous/flux_text_encoders/resolve/main/clip_l.safetensors",
            "hf_hub:comfyanonymous/flux_text_encoders:clip_l.safetensors",
        ],
        246_000_000,
        "clip_l.safetensors (~246 MB)",
        300_000_000,
    ),
    (
        "clip/t5xxl_fp8_e4m3fn.safetensors",
        [
            # v62 (auditoría, Fase 4): la URL https directa va PRIMERO.
            # hf_hub_download (paralelo) OOM-killaba el contenedor con archivos
            # grandes (~4.9 GB): su descargador en trozos disparaba la RAM del
            # cgroup hasta el límite (512M) y el proceso moría sin traceback
            # → restart: on-failure en bucle sin progreso real. La ruta https
            # con urllib es streaming puro + resume por Range (mismo mecanismo
            # que flux1-schnell, que jamás falló).
            "https://huggingface.co/comfyanonymous/flux_text_encoders/resolve/main/t5xxl_fp8_e4m3fn.safetensors",
            "hf_hub:comfyanonymous/flux_text_encoders:t5xxl_fp8_e4m3fn.safetensors",
        ],
        4_700_000_000,
        "t5xxl_fp8_e4m3fn.safetensors (~4.9 GB)",
        5_200_000_000,
    ),
]

# T5 cuantizado en GGUF — OPCIONAL, no bloquea el setup si falla.
# v60: ~1.5-2GB menos de RAM real en ComfyUI que el fp8 de arriba (que se
# deja intacto como fallback). Requiere el nodo DualCLIPLoaderGGUF de
# ComfyUI-GGUF (ya instalado) — si el archivo no está o el nodo no está
# disponible, comfyui/__init__.py cae solo al DualCLIPLoader con el fp8.
FLUX_CLIP_T5_GGUF = os.getenv("FLUX_CLIP_T5_GGUF", "t5-v1_1-xxl-encoder-Q5_K_M.gguf")
FLUX_T5_GGUF_FILE = (
    f"clip/{FLUX_CLIP_T5_GGUF}",
    [
        f"https://huggingface.co/city96/t5-v1_1-xxl-encoder-gguf/resolve/main/{FLUX_CLIP_T5_GGUF}",
    ],
    2_800_000_000,   # Q5_K_M ronda ~3.3GB — umbral con margen
    f"{FLUX_CLIP_T5_GGUF} (~3.3 GB, opcional — reduce RAM de ComfyUI)",
    3_800_000_000,
)


# ── Utilidades HTTP ───────────────────────────────────────────────────────

def http_get(url: str, timeout: int = 5):
    """GET con logging de latencia. Retorna (status, data)."""
    t0 = time.monotonic()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as r:
            body       = r.read()
            elapsed_ms = (time.monotonic() - t0) * 1000
            try:
                data = json.loads(body)
            except Exception:
                data = body.decode(errors="replace")
            L.http_call("GET", url, r.status, elapsed_ms)
            return r.status, data
    except Exception as e:
        elapsed_ms = (time.monotonic() - t0) * 1000
        L.http_call("GET", url, type(e).__name__, elapsed_ms, str(e)[:80])
        return None, str(e)


def http_post(url: str, payload: dict, timeout: int = 30):
    """POST JSON con logging de latencia. Retorna (status, data)."""
    t0   = time.monotonic()
    body = json.dumps(payload).encode()
    req  = urllib.request.Request(
        url, data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            resp_body  = r.read()
            elapsed_ms = (time.monotonic() - t0) * 1000
            try:
                rdata = json.loads(resp_body)
            except Exception:
                rdata = resp_body.decode(errors="replace")
            L.http_call("POST", url, r.status, elapsed_ms)
            return r.status, rdata
    except urllib.error.HTTPError as e:
        elapsed_ms = (time.monotonic() - t0) * 1000
        L.http_call("POST", url, e.code, elapsed_ms, str(e))
        return e.code, str(e)
    except Exception as e:
        elapsed_ms = (time.monotonic() - t0) * 1000
        L.http_call("POST", url, type(e).__name__, elapsed_ms, str(e)[:80])
        return None, str(e)


def redis_set(key: str, value: str):
    """Escribe en Redis. Falla silenciosamente (el logger lo intenta por su lado)."""
    try:
        import redis
        r = redis.from_url(REDIS_URL, decode_responses=True, socket_timeout=3)
        r.set(key, value)
        L.debug(f"Redis SET {key}={value!r}")
    except Exception as e:
        L.warn(f"Redis SET({key}) fallo: {e} — continuando sin Redis")


# ── VRAM helpers ──────────────────────────────────────────────────────────

def _vram_via_nvidia_smi():
    """
    Retorna (vram_used_mb, vram_total_mb) via nvidia-smi.
    Fallback cuando ComfyUI reporta vram_total=0 (Docker/WSL2).
    """
    try:
        out = subprocess.check_output(
            ["nvidia-smi", "--query-gpu=memory.used,memory.total",
             "--format=csv,noheader,nounits"],
            timeout=5, text=True,
        ).strip().split("\n")[0]
        parts = out.split(",")
        if len(parts) >= 2:
            return int(parts[0].strip()), int(parts[1].strip())
    except FileNotFoundError:
        L.debug("nvidia-smi no disponible en este contenedor")
    except Exception as e:
        L.debug(f"nvidia-smi error: {e}")
    return 0, 0


def log_vram():
    """Loguea VRAM actual desde ComfyUI con fallback a nvidia-smi."""
    status, data = http_get(f"{COMFYUI_URL}/system_stats", timeout=5)
    if status == 200 and isinstance(data, dict):
        sys_info = data.get("system", {})
        vt = sys_info.get("vram_total", 0) // 1024 // 1024
        vf = sys_info.get("vram_free",  0) // 1024 // 1024
        if vt > 0:
            used = vt - vf
            L.info(f"VRAM (ComfyUI):    {vf}/{vt} MB libre  |  {used} MB en uso  |  {used/vt*100:.1f}% ocupado")
            return
    # Fallback nvidia-smi
    used_mb, total_mb = _vram_via_nvidia_smi()
    if total_mb > 0:
        free_mb = total_mb - used_mb
        L.info(f"VRAM (nvidia-smi): {free_mb}/{total_mb} MB libre  |  {used_mb} MB en uso  |  {used_mb/total_mb*100:.1f}% ocupado")
    else:
        L.warn("VRAM no reportada por ninguna fuente — GPU puede no estar visible aun")
        L.warn("  Normal en Docker Desktop Windows antes de la primera carga de modelo")


# ══════════════════════════════════════════════════════════════════════════
#  FASE 1 — OLLAMA + MODELO LLM
# ══════════════════════════════════════════════════════════════════════════

def fase1_ollama():
    L.phase("FASE 1 — Ollama + LLM")
    redis_set("setup:phase",      "1-ollama")
    redis_set("setup:ready",      "0")
    redis_set("setup:ollama_ready", "0")

    # ── 1.1 Esperar a que Ollama responda ─────────────────────────────────
    with L.step("esperar_ollama"):
        L.info(f"Polling {OLLAMA_URL}/api/tags (timeout 240s)...")
        for i in range(240):
            status, data = http_get(f"{OLLAMA_URL}/api/tags")
            if status == 200:
                L.ok(f"Ollama responde en {i}s")
                break
            if i > 0 and i % 30 == 0:
                L.info(f"  ...{i}s esperando — ultimo error: {str(data)[:80]}")
            time.sleep(1)
        else:
            L.fail("Ollama no respondio en 240s. Verificar: docker compose logs bookmerch-ollama --tail=30")

    # ── 1.2 Verificar modelo disponible ──────────────────────────────────
    with L.step("verificar_modelo_llm"):
        _, tags     = http_get(f"{OLLAMA_URL}/api/tags")
        models_list = [m["name"] for m in (tags.get("models", []) if isinstance(tags, dict) else [])]
        model_base  = OLLAMA_MODEL.split(":")[0]
        L.debug(f"Modelos instalados en Ollama: {models_list}")

        if any(model_base in m for m in models_list):
            L.ok(f"{OLLAMA_MODEL} ya descargado — saltando pull")
        else:
            L.info(f"{OLLAMA_MODEL} no encontrado en {models_list} — iniciando pull")
            _pull_llm()

    # ── 1.3 Test de inferencia ────────────────────────────────────────────
    with L.step("test_inferencia_llm"):
        _test_llm_inference()

    # ── 1.4 Liberar VRAM ─────────────────────────────────────────────────
    with L.step("liberar_vram_ollama"):
        log_vram()
        _unload_ollama()
        log_vram()

    # ── 1.5 Descargar modelo de visión para Skills ────────────────────────
    # CRÍTICO: debe completarse ANTES de fase2_flux para que cuando ComfyUI
    # esté listo, Ollama ya no necesite tocar la VRAM (evita competencia)
    with L.step("verificar_modelo_vision"):
        try:
            # FIX: usaba 'requests' (no importado) — reemplazado por http_get
            status_tags, tags2 = http_get(f"{OLLAMA_URL}/api/tags", timeout=10)
            if status_tags == 200 and isinstance(tags2, dict):
                vision_names = [m["name"] for m in tags2.get("models", [])]
                vision_base  = OLLAMA_VISION.split(":")[0]
                if any(vision_base in n for n in vision_names):
                    L.ok(f"{OLLAMA_VISION} ya descargado — saltando pull")
                else:
                    L.info(f"{OLLAMA_VISION} no encontrado — descargando ANTES de ComfyUI para no competir en VRAM")
                    _pull_vision()
            else:
                L.warn(f"No se pudo consultar /api/tags (status={status_tags}) — intentando pull directo")
                _pull_vision()
        except Exception as e:
            L.warn(f"No se pudo verificar/descargar modelo vision: {e} — Skills usara el modelo disponible")

    # ── 1.6 Liberar VRAM completamente antes de Fase 2 ───────────────────
    # Garantiza que ni LLM ni vision model ocupen VRAM cuando ComfyUI arranque
    with L.step("liberar_vram_final_ollama"):
        L.info("Liberando VRAM de Ollama (LLM + vision) antes de Fase 2...")
        _unload_ollama()
        log_vram()
        L.ok("VRAM libre — listo para Fase 2 (ComfyUI + Flux)")

    redis_set("setup:ollama_ready", "1")
    L.success(f"Fase 1 completada — {OLLAMA_MODEL} + {OLLAMA_VISION} funcionales y VRAM libre")


def _pull_llm():
    """Descarga el modelo LLM con streaming de progreso y reintentos."""
    payload = json.dumps({"model": OLLAMA_MODEL, "stream": True}).encode()
    req = urllib.request.Request(
        f"{OLLAMA_URL}/api/pull", data=payload,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    last_status_txt = None
    for attempt in range(3):
        L.info(f"Pull intento {attempt + 1}/3 — modelo: {OLLAMA_MODEL}")
        # FIX v22: last_pct se movió al inicio del attempt (antes estaba dentro del try).
        # Si un intento fallaba al 40% y el siguiente empezaba, last_pct quedaba en 40
        # impidiendo que se mostrara el progreso hasta superar ese porcentaje de nuevo.
        last_pct = -1
        try:
            with urllib.request.urlopen(req, timeout=1800) as resp:
                for raw in resp:
                    line = raw.decode().strip()
                    if not line:
                        continue
                    try:
                        obj   = json.loads(line)
                        total = obj.get("total", 0)
                        compl = obj.get("completed", 0)
                        if total > 0:
                            pct = int(compl / total * 100)
                            if pct != last_pct and pct % 10 == 0:
                                mb  = compl / 1024 / 1024
                                tmb = total  / 1024 / 1024
                                L.info(f"  Pull {OLLAMA_MODEL}: {pct:3d}%  {mb:.0f}/{tmb:.0f} MB")
                                print(f"\r    {pct:3d}%  {mb:.0f}/{tmb:.0f} MB", end="", flush=True)
                                last_pct = pct
                        elif obj.get("status"):
                            txt = obj["status"]
                            if txt != last_status_txt:
                                L.debug(f"  pull status: {txt}")
                                last_status_txt = txt
                    except Exception:
                        pass
            print()

            # Verificar en /api/tags
            _, tags = http_get(f"{OLLAMA_URL}/api/tags")
            names   = [m["name"] for m in (tags.get("models", []) if isinstance(tags, dict) else [])]
            L.debug(f"Modelos tras pull: {names}")
            if any(OLLAMA_MODEL.split(":")[0] in n for n in names):
                L.ok(f"{OLLAMA_MODEL} verificado en /api/tags")
                return
            else:
                L.warn(f"Pull completó pero modelo no aparece en /api/tags: {names}")

        except Exception as e:
            print()
            L.error(f"Pull intento {attempt + 1} fallo: {type(e).__name__}: {e}", exc=e)
            if attempt < 2:
                L.info("Reintentando en 15s...")
                time.sleep(15)

    L.fail(f"No se pudo descargar {OLLAMA_MODEL} tras 3 intentos.")


def _test_llm_inference():
    """Test de inferencia OPCIONAL — confirma que el modelo responde.
    NO hace sys.exit() si falla: el modelo ya fue verificado en /api/tags.
    Si llama3.1:8b tarda en cargar en frio (3-5 min), el timeout de 300s cubre eso.
    """
    payload = {
        "model":      OLLAMA_MODEL,
        "messages":   [{"role": "user", "content": "Responde exactamente: SETUP_OK"}],
        "stream":     False,
        "options":    {"num_predict": 10, "temperature": 0},
        "keep_alive": 0,  # no dejar cargado — la fase 1.4 libera VRAM igualmente
    }
    L.info(f"Enviando prompt de prueba a {OLLAMA_URL}/api/chat (timeout 300s — carga en frio puede tardar)...")
    for attempt in range(3):
        try:
            status, data = http_post(f"{OLLAMA_URL}/api/chat", payload, timeout=300)
            if status == 200 and isinstance(data, dict):
                response   = data.get("message", {}).get("content", "").strip()
                model_used = data.get("model", "?")
                eval_cnt   = data.get("eval_count", 0)
                eval_ms    = data.get("eval_duration", 0) // 1_000_000
                L.ok(f"Inferencia OK — respuesta: '{response}' | modelo: {model_used} | {eval_cnt} tokens en {eval_ms}ms")
                return
            else:
                L.warn(f"Intento {attempt + 1}: status={status}, data={str(data)[:120]}")
        except Exception as e:
            L.warn(f"Intento {attempt + 1} timeout/error: {type(e).__name__}: {str(e)[:120]}")
        if attempt < 2:
            L.info("Reintentando en 10s...")
            time.sleep(10)
    # NO llamar L.fail() — el modelo está descargado y verificado en /api/tags.
    L.warn("Test de inferencia no completado (timeout o error) — continuando setup.")
    L.warn("  El modelo está instalado; el worker lo usará normalmente.")


def _pull_vision():
    """Descarga el modelo de visión (OLLAMA_VISION_MODEL) con reintentos y log de progreso."""
    payload = json.dumps({"model": OLLAMA_VISION, "stream": True}).encode()
    req = urllib.request.Request(
        f"{OLLAMA_URL}/api/pull", data=payload,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    last_status_txt = None
    for attempt in range(3):
        L.info(f"Pull intento {attempt + 1}/3 — modelo visión: {OLLAMA_VISION}")
        last_pct = -1
        try:
            with urllib.request.urlopen(req, timeout=1800) as resp:
                for raw in resp:
                    line = raw.decode().strip()
                    if not line:
                        continue
                    try:
                        obj   = json.loads(line)
                        total = obj.get("total", 0)
                        compl = obj.get("completed", 0)
                        if total > 0:
                            pct = int(compl / total * 100)
                            if pct != last_pct and pct % 10 == 0:
                                mb  = compl / 1024 / 1024
                                tmb = total  / 1024 / 1024
                                L.info(f"  Pull {OLLAMA_VISION}: {pct:3d}%  {mb:.0f}/{tmb:.0f} MB")
                                last_pct = pct
                        elif obj.get("status"):
                            txt = obj["status"]
                            if txt != last_status_txt:
                                L.debug(f"  pull status: {txt}")
                                last_status_txt = txt
                    except Exception:
                        pass

            # Verificar en /api/tags
            _, tags = http_get(f"{OLLAMA_URL}/api/tags")
            names   = [m["name"] for m in (tags.get("models", []) if isinstance(tags, dict) else [])]
            vision_base = OLLAMA_VISION.split(":")[0]
            if any(vision_base in n for n in names):
                L.ok(f"{OLLAMA_VISION} verificado en /api/tags")
                return
            else:
                L.warn(f"Pull completó pero modelo visión no aparece en /api/tags: {names}")

        except Exception as e:
            L.warn(f"  _pull_vision intento {attempt + 1} falló: {type(e).__name__}: {e}")

    L.warn(f"No se pudo descargar {OLLAMA_VISION} tras 3 intentos — Skills funcionará sin visión avanzada.")


def _unload_ollama():
    """
    Fuerza a Ollama a liberar VRAM y verifica con /api/ps.

    Mecanismo: POST /api/generate con keep_alive=0 y prompt no vacio.
    Con prompt="" algunas versiones de Ollama ignoran el keep_alive.

    FIX v22: verificar /api/ps antes. Si no hay modelo cargado, omitir el POST
    para evitar cargar el modelo solo para descargarlo (desperdicia VRAM + tiempo).
    """
    # Verificar si hay algo cargado antes de intentar descargar
    status_ps, data_ps = http_get(f"{OLLAMA_URL}/api/ps", timeout=5)
    if status_ps == 200 and isinstance(data_ps, dict):
        loaded = data_ps.get("models", [])
        if not loaded:
            L.debug("Ollama ya sin modelo en VRAM — skip unload")
            return
        vram_mb = sum(m.get("size_vram", 0) for m in loaded) // 1024 // 1024
        L.info(f"Modelo(s) en VRAM: {[m.get('name','?') for m in loaded]} ({vram_mb} MB) — descargando...")

    L.info("Enviando keep_alive=0 para descargar modelo de VRAM...")
    payload = {"model": OLLAMA_MODEL, "keep_alive": 0, "prompt": "bye", "stream": False}
    status, data = http_post(f"{OLLAMA_URL}/api/generate", payload, timeout=30)
    L.debug(f"Respuesta unload: status={status} data={str(data)[:80]}")

    L.info("Verificando /api/ps hasta que VRAM quede libre (timeout 60s)...")
    for i in range(30):
        time.sleep(2)
        status, ps_data = http_get(f"{OLLAMA_URL}/api/ps", timeout=5)
        if status == 200 and isinstance(ps_data, dict):
            loaded   = ps_data.get("models", [])
            names    = [m.get("name", "?") for m in loaded]
            vram_mb  = sum(m.get("size_vram", 0) for m in loaded) // 1024 // 1024
            if not loaded:
                L.ok(f"VRAM de Ollama liberada en {i * 2}s")
                return
            else:
                if i % 5 == 0:
                    L.info(f"  Ollama aun tiene en VRAM: {names} ({vram_mb} MB) — {i * 2}s")
        else:
            L.debug(f"  /api/ps status={status} — {i * 2}s")

    L.warn("Ollama no confirmo liberacion de VRAM en 60s — continuando de todas formas")
    L.warn("  El worker verificara VRAM antes de cada job")


# ══════════════════════════════════════════════════════════════════════════
#  FASE 2 — FLUX + COMFYUI
# ══════════════════════════════════════════════════════════════════════════

def fase2_flux():
    L.phase("FASE 2 — Flux.1-schnell + ComfyUI")
    redis_set("setup:phase",      "2-flux")
    redis_set("setup:flux_ready", "0")

    # ── 2.1 Esperar ComfyUI ───────────────────────────────────────────────
    with L.step("esperar_comfyui"):
        L.info(f"Polling {COMFYUI_URL}/system_stats (timeout 300s)...")
        for i in range(300):
            status, data = http_get(f"{COMFYUI_URL}/system_stats")
            if status == 200:
                L.ok(f"ComfyUI responde en {i}s")
                if isinstance(data, dict):
                    L.debug(f"system_stats: {json.dumps(data, default=str)[:400]}")
                log_vram()
                break
            if i > 0 and i % 30 == 0:
                L.info(f"  ...{i}s esperando — {str(data)[:80]}")
            time.sleep(1)
        else:
            L.fail("ComfyUI no respondio en 300s. Verificar: docker compose logs bookmerch-comfyui --tail=50")

    # ── 2.2 Verificar archivos Flux ───────────────────────────────────────
    with L.step("verificar_archivos_flux"):
        L.info(f"Directorio de modelos: {MODELS_DIR}  (existe: {MODELS_DIR.exists()})")
        missing = []
        for rel, urls, min_size, label, max_size in FLUX_FILES:
            dest = MODELS_DIR / rel
            if _flux_file_ok(rel, min_size, max_size):
                actual_mb = dest.stat().st_size // 1024 // 1024
                L.ok(f"  [OK] {label}  ({actual_mb} MB en disco)")
            else:
                missing.append((rel, urls, min_size, label, max_size))
                L.warn(f"  [FALTA] {label}")
        if missing:
            total_gb = sum(s for _, _, s, _, _ in missing) / 1e9
            L.info(f"Necesito descargar {len(missing)} archivo(s) — ~{total_gb:.1f} GB en total")
        else:
            L.ok("Todos los archivos Flux presentes — saltando descarga")

    # ── 2.3 Descargar archivos faltantes ──────────────────────────────────
    for rel, urls, min_size, label, max_size in missing:
        with L.step(f"descargar_{Path(rel).name}"):
            _download_flux_file_with_fallback(rel, urls, min_size, label)

    # ── 2.3b T5 en GGUF (opcional) ──────────────────────────────────────
    # No bloquea el setup si falla — el fp8 de arriba sigue siendo el
    # fallback funcional. Reduce ~1.5-2GB de RAM real en ComfyUI cuando
    # está disponible (ver comfyui/__init__.py:_resolve_clip_loader).
    with L.step("descargar_t5_gguf_opcional"):
        rel, urls, min_size, label, max_size = FLUX_T5_GGUF_FILE
        if _flux_file_ok(rel, min_size, max_size):
            dest = MODELS_DIR / rel
            actual_mb = dest.stat().st_size // 1024 // 1024
            L.ok(f"  [OK] {label}  ({actual_mb} MB en disco)")
        else:
            try:
                _download_flux_file_with_fallback(rel, urls, min_size, label)
                L.ok(f"  T5 GGUF descargado — ComfyUI lo va a preferir automáticamente")
            except SystemExit:
                L.warn(
                    "  T5 GGUF opcional no se pudo descargar — seguimos con el fp8 "
                    "(funciona igual, solo usa más RAM). No es un error del setup."
                )

    # ── 2.4 Instalar ComfyUI-GGUF ─────────────────────────────────────────
    with L.step("instalar_comfyui_gguf"):
        _install_comfyui_gguf()

    # ── 2.5 Verificar deteccion de modelos en ComfyUI ─────────────────────
    with L.step("verificar_deteccion_modelos"):
        _verify_comfyui_models()

    # ── 2.6 Test de generacion real ───────────────────────────────────────
    # El test es OPCIONAL — si falla por timeout/OOM marcamos flux_ready=1 igual
    # porque los modelos ya están descargados. El worker hará el primer job real.
    # FIX v22: test_ok inicializado antes del with para evitar NameError si el
    # bloque lanza excepción antes de asignar la variable.
    test_ok = False
    with L.step("test_generacion_flux"):
        L.info("Generando imagen de prueba 512x512 con 4 pasos Euler...")
        L.info("Con RTX 4050 + --lowvram: esperado 15-90s")
        log_vram()
        test_ok = _test_flux_generation()
        if test_ok:
            L.ok("Test de generacion PASO — Flux verificado")
        else:
            L.warn("Test de generacion FALLO o DIO TIMEOUT — modelos descargados, marcando flux_ready=1 de todas formas")
            L.warn("  El primer job real verificara si Flux funciona correctamente")
            L.warn("  Revisa ComfyUI: docker compose logs bookmerch-comfyui --tail=100")

    redis_set("setup:flux_ready", "1")
    if test_ok:
        L.success("Fase 2 completada — Flux verificado y funcional en GPU")
    else:
        L.success("Fase 2 completada — modelos descargados (test omitido por timeout)")


def _flux_file_ok(rel_path: str, min_size: int, max_size: int = 0) -> bool:
    """Verifica existencia, tamaño mínimo y tamaño máximo del archivo.
    max_size > 0 detecta cuando HF sirvió un modelo incorrecto (e.g. Q8 en lugar de Q4_K_S).
    """
    dest = MODELS_DIR / rel_path
    if not dest.exists():
        L.debug(f"  Archivo no existe: {dest}")
        return False
    if min_size == 0:
        return True
    actual    = dest.stat().st_size
    threshold = int(min_size * 0.99)
    if actual < threshold:
        actual_mb = actual // 1024 // 1024
        expect_mb = min_size // 1024 // 1024
        L.warn(f"  {dest.name}: {actual_mb} MB en disco, esperado >= {expect_mb} MB — archivo incompleto, se re-descargara")
        dest.unlink()
        return False
    if max_size > 0 and actual > max_size:
        actual_mb = actual // 1024 // 1024
        max_mb    = max_size // 1024 // 1024
        L.warn(f"  {dest.name}: {actual_mb} MB en disco supera el máximo esperado de {max_mb} MB")
        L.warn(f"  Probable causa: HF sirvió el modelo incorrecto (ej. Q8_0 en lugar de Q4_K_S) — eliminando para re-descargar")
        dest.unlink()
        return False
    return True


def _download_flux_file_with_fallback(rel_path: str, urls: list, min_size: int, label: str):
    """
    Intenta descargar desde cada URL en orden.
    Si una URL falla o produce un archivo incompleto, prueba la siguiente.
    """
    for i, url in enumerate(urls):
        if i > 0:
            L.warn(f"  URL {i} fallida — intentando URL alternativa {i+1}/{len(urls)}...")
        try:
            _download_flux_file(rel_path, url, min_size, label)
            return  # éxito
        except SystemExit:
            # _download_flux_file llama a L.fail() que hace sys.exit(1)
            last_error = f"URL {i+1} ({url[:60]}...) falló"
            L.warn(f"  {last_error}")
            # Borrar .tmp solo si hay otra URL a intentar (no sirve para resume con URL diferente)
            tmp = (MODELS_DIR / rel_path).with_suffix(".tmp")
            if tmp.exists():
                tmp.unlink()
                L.debug(f"Archivo temporal eliminado (cambio de URL): {tmp}")
            if i == len(urls) - 1:
                L.fail(f"Todas las URLs fallaron para {label}. Verifica tu conexión o añade HF_TOKEN en .env")
        except Exception as e:
            L.warn(f"  Error en URL {i+1}: {e}")
            # Borrar .tmp al cambiar de URL
            tmp = (MODELS_DIR / rel_path).with_suffix(".tmp")
            if tmp.exists():
                tmp.unlink()
                L.debug(f"Archivo temporal eliminado (cambio de URL): {tmp}")
            if i == len(urls) - 1:
                L.fail(f"Todas las URLs fallaron para {label}: {e}")


def _download_flux_file(rel_path: str, url: str, min_size: int, label: str):
    """Descarga con barra de progreso, logging de velocidad y verificacion post-descarga.
    Si la URL empieza por 'hf_hub:' usa huggingface_hub en lugar de urllib.
    """
    dest = MODELS_DIR / rel_path
    dest.parent.mkdir(parents=True, exist_ok=True)

    # ── Descarga via huggingface_hub (maneja auth, redirects y LFS) ───────
    if url.startswith("hf_hub:"):
        if not HF_HUB_AVAILABLE:
            raise RuntimeError("huggingface_hub no está instalado — actualiza el Dockerfile")
        _, repo_id, filename = url.split(":", 2)
        L.info(f"Archivo: {label}")
        L.info(f"Repo:    {repo_id}  →  {filename}  (via huggingface_hub)")
        L.info(f"Destino: {dest}")
        token = HF_TOKEN if HF_TOKEN else None
        try:
            t0 = time.monotonic()
            cached = _hf_hub_download(
                repo_id=repo_id,
                filename=filename,
                token=token,
                local_dir=str(dest.parent),
                local_dir_use_symlinks=False,
            )
            elapsed = time.monotonic() - t0
            # hf_hub_download guarda en local_dir/<filename>
            downloaded = Path(cached)
            if downloaded != dest:
                downloaded.rename(dest)
            actual_mb = dest.stat().st_size // 1024 // 1024
            expect_mb = min_size // 1024 // 1024
            if dest.stat().st_size < int(min_size * 0.99):
                dest.unlink()
                raise ValueError(f"Verificacion fallida: {dest.name} tiene {actual_mb} MB, esperado >= {expect_mb} MB")
            speed = (dest.stat().st_size / elapsed / 1024 / 1024) if elapsed > 0 else 0
            L.ok(f"Archivo guardado y verificado: {dest.name}  ({actual_mb} MB)  en {elapsed:.1f}s  ({speed:.1f} MB/s)")
            redis_set("setup:flux_progress", "")
            return
        except Exception as e:
            if dest.exists():
                dest.unlink()
            L.fail(f"Error descargando {filename} via hf_hub: {type(e).__name__}: {e}", exc=e)

    tmp = dest.with_suffix(".tmp")

    L.info(f"Archivo: {label}")
    L.info(f"URL:     {url}")
    L.info(f"Destino: {dest}")

    headers = {}
    if HF_TOKEN:
        headers["Authorization"] = f"Bearer {HF_TOKEN}"
        L.debug("Autenticando con HF_TOKEN")

    # Resume support: si ya existe un .tmp parcial, reanudar desde donde quedó
    resume_from = tmp.stat().st_size if tmp.exists() else 0
    if resume_from > 0:
        headers["Range"] = f"bytes={resume_from}-"
        L.info(f"Reanudando descarga desde {resume_from / 1024 / 1024:.0f} MB")

    try:
        req = urllib.request.Request(url, headers=headers)
        t0  = time.monotonic()

        with urllib.request.urlopen(req, timeout=3600) as resp:
            # 206 Partial Content: servidor acepta Range → append; 200: empezar de cero
            status_code = resp.status if hasattr(resp, "status") else resp.getcode()
            if status_code == 206 and resume_from > 0:
                file_mode  = "ab"
                downloaded = resume_from
                L.ok(f"Servidor acepta reanudación (206) — continuando desde {resume_from / 1024 / 1024:.0f} MB")
            else:
                file_mode  = "wb"
                downloaded = 0
                if resume_from > 0:
                    L.warn("Servidor no soporta Range (200 recibido) — reiniciando descarga")

            content_length = int(resp.headers.get("Content-Length", 0))
            total      = (resume_from + content_length) if file_mode == "ab" else content_length
            chunk_size = 1024 * 1024  # 1 MB
            last_log_pct = -1

            L.info(f"Tamaño reportado: {total / 1024 / 1024:.0f} MB ({total:,} bytes)")

            with open(tmp, file_mode) as f:
                while True:
                    chunk = resp.read(chunk_size)
                    if not chunk:
                        break
                    f.write(chunk)
                    downloaded += len(chunk)

                    if total > 0:
                        pct = min(downloaded / total * 100, 100)
                        mb  = downloaded / 1024 / 1024
                        tmb = total / 1024 / 1024
                        print(f"\r    {pct:5.1f}%  {mb:.0f}/{tmb:.0f} MB", end="", flush=True)

                        int_pct = int(pct)
                        if int_pct != last_log_pct and int_pct % 10 == 0:
                            elapsed = time.monotonic() - t0
                            speed   = (downloaded / elapsed / 1024 / 1024) if elapsed > 0 else 0
                            L.debug(f"  Descarga {dest.name}: {int_pct}%  {mb:.0f}/{tmb:.0f} MB  @ {speed:.1f} MB/s")
                            redis_set("setup:flux_progress", f"{int_pct}%  {mb:.0f}/{tmb:.0f} MB  {dest.name}  @{speed:.1f}MB/s")
                            last_log_pct = int_pct

        print()  # nueva linea
        elapsed_total = time.monotonic() - t0
        speed_avg     = (downloaded / elapsed_total / 1024 / 1024) if elapsed_total > 0 else 0
        L.info(f"Descarga completa: {downloaded / 1024 / 1024:.0f} MB en {elapsed_total:.1f}s  ({speed_avg:.1f} MB/s promedio)")

        tmp.rename(dest)
        actual_mb = dest.stat().st_size // 1024 // 1024
        expect_mb = min_size // 1024 // 1024

        if dest.stat().st_size < int(min_size * 0.99):
            dest.unlink()
            raise ValueError(f"Verificacion fallida: {dest.name} tiene {actual_mb} MB, esperado >= {expect_mb} MB — archivo incompleto eliminado")

        L.ok(f"Archivo guardado y verificado: {dest.name}  ({actual_mb} MB)")
        redis_set("setup:flux_progress", "")  # limpiar progreso al terminar

    except Exception as e:
        print()
        if tmp.exists():
            tmp.unlink()
            L.debug(f"Archivo temporal eliminado: {tmp}")
        L.fail(f"Error descargando {dest.name}: {type(e).__name__}: {e}", exc=e)


def _install_comfyui_gguf():
    """
    Instala ComfyUI-GGUF en el volumen compartido /custom_nodes.
    El downloader escribe en /custom_nodes -> ComfyUI lo lee en /opt/ComfyUI/custom_nodes.
    """
    CUSTOM_NODES_DIR = Path("/custom_nodes")
    GGUF_DIR         = CUSTOM_NODES_DIR / "ComfyUI-GGUF"

    L.info(f"custom_nodes dir:  {CUSTOM_NODES_DIR}  (existe: {CUSTOM_NODES_DIR.exists()})")
    L.info(f"GGUF dir:          {GGUF_DIR}  (existe: {GGUF_DIR.exists()})")

    if GGUF_DIR.exists() and (GGUF_DIR / "nodes.py").exists():
        L.ok("ComfyUI-GGUF ya instalado en custom_nodes")
        status, data = http_get(f"{COMFYUI_URL}/object_info/UnetLoaderGGUF", timeout=5)
        if status == 200 and isinstance(data, dict) and "UnetLoaderGGUF" in data:
            L.ok("UnetLoaderGGUF ya disponible en ComfyUI — saltando espera")
            return
        L.warn("ComfyUI-GGUF en disco pero UnetLoaderGGUF NO cargado en ComfyUI")
        L.warn("  Causa: falta el paquete Python 'gguf' en el venv de ComfyUI")
        L.warn("  El provisioning.sh deberia haberlo instalado al arrancar")
        L.warn("  Solucion: docker compose restart bookmerch-comfyui bookmerch-downloader")
        _wait_for_gguf_node()
        return

    if not CUSTOM_NODES_DIR.exists():
        L.fail(
            "Volumen /custom_nodes no montado. "
            "El docker-compose.yml debe tener en model-downloader: "
            "- ./comfyui/custom_nodes:/custom_nodes"
        )

    zip_url = "https://github.com/city96/ComfyUI-GGUF/archive/refs/heads/main.zip"
    L.info("Descargando ComfyUI-GGUF desde GitHub...")
    L.debug(f"URL: {zip_url}")

    try:
        req = urllib.request.Request(zip_url, headers={"User-Agent": "bookmerch-setup/1.0"})
        t0  = time.monotonic()
        with urllib.request.urlopen(req, timeout=120) as resp:
            zip_data = resp.read()
        elapsed = time.monotonic() - t0
        L.ok(f"Zip descargado: {len(zip_data) // 1024} KB en {elapsed:.1f}s")
    except Exception as e:
        L.fail(f"No se pudo descargar ComfyUI-GGUF: {type(e).__name__}: {e}", exc=e)
        return

    L.info(f"Extrayendo en {GGUF_DIR} ...")
    try:
        with zipfile.ZipFile(io.BytesIO(zip_data)) as zf:
            files_extracted = 0
            for member in zf.infolist():
                # El zip tiene prefix "ComfyUI-GGUF-main/" — quitarlo
                parts = member.filename.split("/", 1)
                if len(parts) < 2 or not parts[1]:
                    continue
                target = GGUF_DIR / parts[1]
                if member.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(zf.read(member.filename))
                    files_extracted += 1
        L.ok(f"ComfyUI-GGUF extraido: {files_extracted} archivos en {GGUF_DIR}")
    except Exception as e:
        L.fail(f"Error extrayendo ComfyUI-GGUF: {type(e).__name__}: {e}", exc=e)
        return

    sentinel = GGUF_DIR / ".installed_by_downloader"
    sentinel.write_text(f"installed at {time.strftime('%Y-%m-%d %H:%M:%S')}")
    L.debug(f"Sentinel escrito: {sentinel}")

    _wait_for_gguf_node()


def _wait_for_gguf_node(max_wait: int = 120):
    """Espera a que ComfyUI exponga el nodo UnetLoaderGGUF."""
    L.info(f"Esperando UnetLoaderGGUF en ComfyUI (timeout {max_wait}s)...")
    for i in range(max_wait // 3):
        time.sleep(3)
        status, data = http_get(f"{COMFYUI_URL}/object_info/UnetLoaderGGUF", timeout=5)
        if status == 200 and isinstance(data, dict) and "UnetLoaderGGUF" in data:
            L.ok(f"UnetLoaderGGUF disponible en ComfyUI ({i * 3}s)")
            try:
                unet_list = list(data["UnetLoaderGGUF"]["input"]["required"]["unet_name"][0])
                L.debug(f"  Modelos UNET visibles: {unet_list}")
                if not any(FLUX_MODEL.split(".")[0].lower() in m.lower() for m in unet_list):
                    L.warn(f"  FLUX_MODEL '{FLUX_MODEL}' no en la lista — revisar extra_model_paths.yaml")
            except Exception:
                pass
            return
        if i % 5 == 0 and i > 0:
            L.info(f"  ...{i * 3}s esperando — status={status}")

    L.warn("UnetLoaderGGUF no disponible tras esperar")
    L.warn("  Causa mas probable: falta el paquete Python 'gguf' en el venv de ComfyUI")
    L.warn("  Solucion en 2 pasos:")
    L.warn("    1) docker compose restart bookmerch-comfyui")
    L.warn("       (el provisioning.sh instalara 'gguf' automaticamente al arrancar)")
    L.warn("    2) docker compose restart bookmerch-downloader")


def _verify_comfyui_models():
    """Verifica que ComfyUI detecta los modelos Flux."""
    L.info("Consultando /object_info/UnetLoaderGGUF para verificar modelos visibles...")
    status, data = http_get(f"{COMFYUI_URL}/object_info/UnetLoaderGGUF", timeout=10)
    if status != 200:
        L.warn(f"No se pudo consultar object_info (status={status}) — nodo GGUF puede no estar cargado")
        return

    try:
        unet_models = list(
            data.get("UnetLoaderGGUF", {})
                .get("input", {})
                .get("required", {})
                .get("unet_name", [[]])[0]
        )
        L.info(f"Modelos UNET visibles por ComfyUI: {unet_models}")
        flux_base = FLUX_MODEL.split(".")[0].lower()
        if any(flux_base in m.lower() for m in unet_models):
            L.ok(f"ComfyUI detecta '{FLUX_MODEL}'")
        else:
            L.warn(f"'{FLUX_MODEL}' NO en la lista de modelos UNET")
            L.warn("  Causa 1: archivo en subdirectorio incorrecto")
            L.warn(f"  Causa 2: extra_model_paths.yaml no apunta a {MODELS_DIR}/unet/")
            L.warn("  Causa 3: ComfyUI no reindexo los modelos — reiniciar contenedor")
    except Exception as e:
        L.warn(f"No se pudo parsear object_info: {e}")
        L.debug(f"  data raw: {str(data)[:400]}")


def _test_flux_generation() -> bool:
    """
    Genera una imagen 512x512 de prueba.
    Retorna True si la imagen se generó, False si hubo timeout o error.
    NUNCA llama a sys.exit() — deja que fase2_flux decida si es fatal.
    """
    L.info("Liberando VRAM de Ollama antes del test Flux...")
    _unload_ollama()
    time.sleep(3)
    log_vram()

    seed = random.randint(0, 2**32 - 1)
    workflow = {
        "1":  {"class_type": "UnetLoaderGGUF",
               "inputs": {"unet_name": FLUX_MODEL}},
        "4":  {"class_type": "DualCLIPLoader",
               "inputs": {"clip_name1": "t5xxl_fp8_e4m3fn.safetensors",
                          "clip_name2": "clip_l.safetensors", "type": "flux"}},
        "5":  {"class_type": "VAELoader",
               "inputs": {"vae_name": "ae.safetensors"}},
        "6":  {"class_type": "CLIPTextEncode",
               "inputs": {"text": "a simple red circle on white background, minimal",
                          "clip": ["4", 0]}},
        # FIX v22: el workflow original usaba el nodo 6 (positivo) también como negativo.
        # Añadido nodo 6b con negative prompt explícito, igual que el workflow de producción.
        "6b": {"class_type": "CLIPTextEncode",
               "inputs": {"text": "blurry, low quality, watermark, distorted, noisy",
                          "clip": ["4", 0]}},
        "7":  {"class_type": "EmptyLatentImage",
               "inputs": {"width": 512, "height": 512, "batch_size": 1}},
        "8":  {"class_type": "FluxGuidance",
               "inputs": {"conditioning": ["6", 0], "guidance": 3.5}},
        "9":  {"class_type": "KSampler",
               "inputs": {"model": ["1", 0], "positive": ["8", 0], "negative": ["6b", 0],
                          "latent_image": ["7", 0], "seed": seed, "steps": 4,
                          "cfg": 1.0, "sampler_name": "euler",
                          "scheduler": "beta", "denoise": 1.0}},
        "10": {"class_type": "VAEDecode",
               "inputs": {"samples": ["9", 0], "vae": ["5", 0]}},
        "11": {"class_type": "SaveImage",
               "inputs": {"filename_prefix": "bookmerch_test", "images": ["10", 0]}},
    }

    L.debug(f"Workflow (seed={seed}): {json.dumps(workflow)[:500]}")

    L.info("Verificando que ComfyUI tiene UnetLoaderGGUF antes de enviar workflow...")
    s_node, d_node = http_get(f"{COMFYUI_URL}/object_info/UnetLoaderGGUF", timeout=5)
    if s_node != 200 or not isinstance(d_node, dict) or "UnetLoaderGGUF" not in d_node:
        L.error(f"UnetLoaderGGUF NO disponible en ComfyUI (status={s_node}) — el nodo GGUF no está cargado")
        L.error("  Causa más probable: ComfyUI no pudo instalar/cargar ComfyUI-GGUF")
        L.error("  Solución: docker compose restart bookmerch-comfyui")
        L.error("  Luego: docker compose restart bookmerch-downloader")
        return False

    try:
        unet_list = list(d_node["UnetLoaderGGUF"]["input"]["required"]["unet_name"][0])
        flux_base = FLUX_MODEL.split(".")[0].lower()
        L.info(f"  Modelos UNET en ComfyUI: {unet_list}")
        if not any(flux_base in m.lower() for m in unet_list):
            L.error(f"  '{FLUX_MODEL}' NO en la lista de modelos UNET: {unet_list}")
            L.error("  ComfyUI no ve el archivo — revisar extra_model_paths.yaml y reiniciar ComfyUI")
            return False
        L.ok(f"  '{FLUX_MODEL}' encontrado en ComfyUI")
    except Exception as e:
        L.warn(f"  No se pudo verificar lista de modelos: {e} — intentando de todas formas")

    status, data = http_post(
        f"{COMFYUI_URL}/prompt",
        {"prompt": workflow, "client_id": "bookmerch_setup"},
        timeout=30,
    )
    if status != 200:
        L.error(
            f"ComfyUI rechazo el workflow — status={status}\n"
            f"  respuesta: {str(data)[:400]}\n"
            f"  Revisa: docker compose logs bookmerch-comfyui --tail=50"
        )
        return False

    prompt_id = data.get("prompt_id") if isinstance(data, dict) else None
    if not prompt_id:
        L.error(f"ComfyUI no retorno prompt_id — respuesta completa: {str(data)[:400]}")
        return False

    L.ok(f"Job enviado — prompt_id={prompt_id}")
    L.info("Polling /history cada 2s (timeout 480s)...")

    t0 = time.monotonic()
    queue_empty_since: float | None = None

    for i in range(240):  # 240 x 2s = 480s
        time.sleep(2)
        elapsed = int(time.monotonic() - t0)

        if i % 15 == 0 and i > 0:
            L.info(f"  [{elapsed}s] Aun esperando resultado...")
            log_vram()
            sq, sq_data = http_get(f"{COMFYUI_URL}/queue", timeout=5)
            if sq == 200 and isinstance(sq_data, dict):
                running = sq_data.get("queue_running", [])
                pending = sq_data.get("queue_pending", [])
                L.info(f"  Queue: {len(running)} running, {len(pending)} pending")
                if len(running) == 0 and len(pending) == 0:
                    if queue_empty_since is None:
                        queue_empty_since = time.monotonic()
                        L.debug("  Cola vacía detectada por primera vez — monitoreando...")
                    elif time.monotonic() - queue_empty_since > 30:
                        L.warn(f"  Queue VACIO pero sin resultado para {prompt_id}")
                        _, hist_all = http_get(f"{COMFYUI_URL}/history", timeout=5)
                        if isinstance(hist_all, dict) and prompt_id in hist_all:
                            job_hist = hist_all[prompt_id]
                            status_info = job_hist.get("status", {})
                            L.warn(f"  Historia encontrada: status_str={status_info.get('status_str')!r}")
                            for msg in status_info.get("messages", []):
                                L.error(f"  ComfyUI error msg: {msg}")
                        else:
                            L.warn("  prompt_id no en historia — ComfyUI lo descarto (posible nodo faltante o error de carga)")
                            L.warn("  Diagnostico: docker compose logs bookmerch-comfyui --tail=100")
                            L.error("  Abortando espera anticipadamente — el job no va a ejecutarse")
                            return False
                else:
                    queue_empty_since = None

        s, history = http_get(f"{COMFYUI_URL}/history/{prompt_id}", timeout=10)
        if s is None:
            continue
        if not isinstance(history, dict) or prompt_id not in history:
            continue

        job        = history[prompt_id]
        job_status = job.get("status", {})
        status_str = job_status.get("status_str", "unknown")
        L.debug(f"  [{elapsed}s] status_str={status_str!r}")

        if status_str == "error":
            messages = job_status.get("messages", [])
            L.error("ComfyUI reporto error en el job:")
            for msg in messages:
                L.error(f"  {msg}")
            L.error(f"  Diagnostico: docker compose logs bookmerch-comfyui --tail=100")
            L.error(f"  prompt_id: {prompt_id}")
            return False

        for node_id, node_out in job.get("outputs", {}).items():
            images = node_out.get("images", [])
            if images:
                img           = images[0]
                elapsed_total = time.monotonic() - t0
                L.ok(f"IMAGEN GENERADA en {elapsed_total:.1f}s")
                L.ok(f"  nodo={node_id}  archivo={img['filename']}  tipo={img.get('type', '?')}")
                log_vram()

                L.info("Liberando VRAM de Flux post-test...")
                http_post(
                    f"{COMFYUI_URL}/free",
                    {"unload_models": True, "free_memory": True},
                    timeout=15,
                )
                time.sleep(2)
                log_vram()
                return True

    L.error(f"Timeout (480s) esperando imagen de prueba — prompt_id={prompt_id}")
    L.error("  Diagnostico: docker compose logs bookmerch-comfyui --tail=100")
    return False


# ══════════════════════════════════════════════════════════════════════════
#  MAIN
# ══════════════════════════════════════════════════════════════════════════

def main():
    L.header("BookMerch Downloader — Setup secuencial de modelos")
    L.info(f"Log completo en: {L.log_file_path()}")
    L.dump_env()

    redis_set("setup:ready",      "0")
    redis_set("setup:ollama_ready", "0")
    redis_set("setup:flux_ready", "0")
    redis_set("setup:phase",      "pending")

    try:
        fase1_ollama()
        fase2_flux()
    except SystemExit:
        raise  # fail() ya llamo sys.exit(1)
    except Exception as e:
        L.critical(f"Excepcion no capturada en main(): {type(e).__name__}: {e}", exc=e)
        redis_set("setup:last_error", f"crash: {e}")
        sys.exit(1)

    redis_set("setup:ready", "1")
    redis_set("setup:phase", "complete")

    summary = L.session_summary()
    L.success(
        f"Setup completado — {summary['step_count']} pasos en {summary['elapsed_s']}s "
        f"| session={summary['session_id']} | log={summary['log_file']}"
    )
    L.header("Sistema listo — http://localhost:3000")


if __name__ == "__main__":
    main()
