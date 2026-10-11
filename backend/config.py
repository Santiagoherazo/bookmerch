"""
Configuración centralizada — lee variables de entorno.
"""
from __future__ import annotations
from typing import Literal
from pydantic_settings import BaseSettings

# MED-2 FIX: versión centralizada — antes estaba hard-codeada como "42.0.0"
# en múltiples archivos (main.py x3, gateway/main.py x2) y nunca se actualizó a v48.
APP_VERSION = "48.0.0"


class Settings(BaseSettings):
    # Redis — solo cola y estado de GPU
    redis_url: str = "redis://redis:6379"

    # PostgreSQL — persistencia permanente
    postgres_url: str = "postgresql://bookmerch:bookmerch@postgres:5432/bookmerch"

    # Ollama
    ollama_local_url:    str = "http://ollama:11434"
    ollama_local_token:  str = ""
    ollama_remote_url:   str = ""
    ollama_remote_token: str = ""
    ollama_model:        str = "llama3.1:8b"
    ollama_proposer_model: str = "llama3.2:3b"  # FASE 2: modelo del paso proposer (OLLAMA_PROPOSER_MODEL); vacío = usar ollama_model
    ollama_vision_model: str = "llava:7b"
    # FIX v38-BAJO: validar contra Literal para detectar valores inválidos en .env
    # (ej: LLM_DEFAULT_MODE=LOCAL con mayúsculas causaría error en runtime)
    llm_default_mode: Literal["local", "remote"] = "local"

    # ComfyUI / Flux
    comfyui_url: str = "http://comfyui:18188"
    orchestrator_url: str = "http://orchestrator:8500"
    flux_model:  str = "flux1-schnell-Q4_K_S.gguf"
    flux_clip_t5: str = "t5xxl_fp8_e4m3fn.safetensors"
    flux_clip_l:  str = "clip_l.safetensors"
    print_size:  int = 1024
    flux_steps:  int = 4

    # Storage
    outputs_dir:   str = "/app/outputs"
    uploads_dir:   str = "/app/uploads"
    max_pdf_pages: int = 50

    # MinIO
    minio_endpoint:   str = "minio:9000"
    minio_access_key: str = "bookmerch"
    minio_secret_key: str = "bookmerch123"
    minio_bucket:     str = "bookmerch"
    # B5: minio_public_url se eliminó (v62) — nunca tuvo callers; las imágenes
    # se sirven vía backend con autorización, no por URL pública de MinIO.

    # ── Deadlines de generación (compartido por SSE, worker y gateway) ────
    # FIX: antes este número vivía triplicado y desincronizado (SSE cortaba
    # a los 600s, el worker/ComfyUI esperaba hasta 1200s) — el usuario veía
    # "timeout" en el SSE mientras el job seguía vivo en el backend.
    generate_deadline_secs: int = 1200   # 20 min — debe ser >= al timeout real de ComfyUI

    # F2: cuántas pasadas de agente afinan la composición EN VIVO tras el
    # render. 0 = apagado (comportamiento previo a F2). Cada pasada es una
    # llamada al LLM (con swap de VRAM), así que por defecto 1: el agente mira
    # la composición una vez y propone hasta 3 ajustes. Subirlo agrega tiempo
    # de generación; la persona igual puede seguir moviendo capas a mano.
    agent_refine_passes: int = 1

    # Misc
    log_dir:  str = "/logs"
    gpu_mode: str = "auto"
    garment_templates_dir: str = "/app/assets/garments"  # v48 MADWAYS

    # B1 seguridad: clave administrativa para acciones sensibles (clear-queue,
    # switch de modo LLM, cancelar job, backup/restore de conocimiento, logs).
    # Vacía ⇒ acceso con la clave compartida (X-Api-Key del gateway, postura
    # actual de clave única); configurada ⇒ se exige X-Admin-Key (constant-time)
    # en las rutas de administrador (modo estricto).
    admin_key: str = ""

    # FASE 0 brain/diseño: gate del brief estructurado. En OFF (default si no
    # está en .env) AnalyzeRequest.brief se IGNORA por completo → comportamiento
    # idéntico al contrato desplegado. En ON se aplica de forma mínima (ver F0).
    v2_brief: bool = False

    # FASE 1 brain/diseño: gate del motor de criterio offline (/api/v2). En OFF
    # los endpoints /api/v2/ideas/criterio y /api/v2/ideas/feedback responden 404
    # (retrocompatible). En ON se habilitan (ver V2_IDEA_SCORE en compose).
    v2_idea_score: bool = False

    # FASE 3 brain/diseño: gate de posiciones de estampado (6) + espejo en
    # /api/designs/{id}/mockup. En OFF position y mirror se IGNORAN →
    # comportamiento previo (back_center, sin espejo). Flag de función, no cambia
    # contrato (el query param sigue aceptándose).
    v2_positions: bool = False

    # FASE 4 brain/diseño: gate del teacher angular (Capa C). En OFF (default)
    # el teacher sigue fail-open sin pedagogía de ángulo — no se activa en prod
    # sin el reporte A/B. En ON: evalúa/persiste `angulo` en los ejemplos,
    # captura losers→winners desde la aprobación humana y rutea 429/timeout al
    # self-teacher local (origen marcado).
    v2_teacher_angular: bool = False

    # FASE 4 brain/diseño: gate de única-fuente del corpus. En ON (default) el
    # orchestrator comparte el MISMO /app/uploads/gemini_examples.json que
    # backend y gpu-worker (volumen ./uploads) → 1 md5, 0 divergencia. En OFF
    # el read simplemente no se garantiza (estructural, por volumen).
    v2_unica_fuente: bool = True

    class Config:
        env_file = ".env"


settings = Settings()
