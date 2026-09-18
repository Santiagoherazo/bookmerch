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
    # FIX v38-BAJO: declarar minio_public_url en Settings para validación centralizada
    minio_public_url: str = "http://localhost:9002"

    # ── Deadlines de generación (compartido por SSE, worker y gateway) ────
    # FIX: antes este número vivía triplicado y desincronizado (SSE cortaba
    # a los 600s, el worker/ComfyUI esperaba hasta 1200s) — el usuario veía
    # "timeout" en el SSE mientras el job seguía vivo en el backend.
    generate_deadline_secs: int = 1200   # 20 min — debe ser >= al timeout real de ComfyUI

    # Misc
    log_dir:  str = "/logs"
    gpu_mode: str = "auto"
    garment_templates_dir: str = "/app/assets/garments"  # v48 MADWAYS

    class Config:
        env_file = ".env"


settings = Settings()
