#!/bin/bash
# ─────────────────────────────────────────────────────────────────────────
#  BookMerch — Auto-detección GPU/CPU
#  Uso: source ./detect_gpu.sh && docker compose up
#  O directamente: ./detect_gpu.sh up
# ─────────────────────────────────────────────────────────────────────────

set -e

GPU_DETECTED=false
GPU_INFO=""

echo "🔍 Detectando hardware de aceleración..."

# 1. Verificar nvidia-smi
if command -v nvidia-smi &>/dev/null 2>&1; then
    if nvidia-smi --query-gpu=name --format=csv,noheader 2>/dev/null | head -1 | grep -q .; then
        GPU_INFO=$(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader 2>/dev/null | head -1)
        GPU_DETECTED=true
        echo "✅ GPU NVIDIA detectada: $GPU_INFO"
    fi
fi

# 2. Verificar driver CUDA en Docker
if [ "$GPU_DETECTED" = "false" ]; then
    if docker info 2>/dev/null | grep -q "nvidia"; then
        GPU_DETECTED=true
        echo "✅ Runtime NVIDIA detectado en Docker"
    fi
fi

# 3. Verificar /dev/nvidia0
if [ "$GPU_DETECTED" = "false" ]; then
    if [ -e /dev/nvidia0 ]; then
        GPU_DETECTED=true
        echo "✅ Dispositivo /dev/nvidia0 encontrado"
    fi
fi

# Aplicar configuración
if [ "$GPU_DETECTED" = "true" ]; then
    export GPU_MODE=gpu
    export OLLAMA_NUM_GPU=99
    export COMFYUI_CPU_FLAG=""
    echo ""
    echo "🚀 Modo: GPU"
    echo "   - Ollama: GPU habilitado (OLLAMA_NUM_GPU=99)"
    echo "   - ComfyUI: CUDA habilitado"
    echo "   - Tiempo estimado por imagen: 15-60s"
else
    export GPU_MODE=cpu
    export OLLAMA_NUM_GPU=0
    export COMFYUI_CPU_FLAG="--cpu"
    echo ""
    echo "⚙️  Modo: CPU (sin GPU NVIDIA detectada)"
    echo "   - Ollama: CPU only (OLLAMA_NUM_GPU=0)"
    echo "   - ComfyUI: --cpu flag activado"
    echo "   - Tiempo estimado por imagen: 5-20 min"
    echo "   ⚠️  Recomendado: modelo Flux schnell Q4 (más rápido en CPU)"
fi

echo ""

# Si se pasó argumento (ej: up, down, ps), ejecutar docker compose
if [ $# -gt 0 ]; then
    echo "▶ Ejecutando: docker compose $@"
    echo "   GPU_MODE=$GPU_MODE OLLAMA_NUM_GPU=$OLLAMA_NUM_GPU"
    echo ""
    GPU_MODE=$GPU_MODE OLLAMA_NUM_GPU=$OLLAMA_NUM_GPU COMFYUI_CPU_FLAG=$COMFYUI_CPU_FLAG \
        docker compose "$@"
fi
