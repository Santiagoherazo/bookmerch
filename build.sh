#!/usr/bin/env bash
# ══════════════════════════════════════════════════════════════════════════
#  BookMerch — Build estable para Docker Desktop Windows / WSL2
#  Soluciona: "unexpected EOF" al descargar imágenes de ghcr.io
# ══════════════════════════════════════════════════════════════════════════
set -e

echo "🔧 Configurando Docker BuildKit..."

# BuildKit es obligatorio para builds multi-stage eficientes
export DOCKER_BUILDKIT=1
export COMPOSE_DOCKER_CLI_BUILD=1

# Aumentar timeout de BuildKit (default 2min — insuficiente para descargar Flutter SDK ~700 MB)
export BUILDKIT_STEP_LOG_MAX_SIZE=10000000

echo "🧹 Limpiando cache de build anterior (evita estados corruptos)..."
docker builder prune -f --filter "until=24h" 2>/dev/null || true

echo "📦 Construyendo imágenes..."
echo "   El frontend tarda ~5-10 min la primera vez (descarga Flutter SDK)"
echo "   Las siguientes veces usa cache — ~30 segundos"
echo ""

# --no-cache solo en frontend si hay problemas; normalmente usar cache
docker compose build --parallel 2>&1 | tee build.log

echo ""
echo "✅ Build completado. Iniciando servicios..."
docker compose up -d

echo ""
echo "╔══════════════════════════════════════════╗"
echo "║  Frontend:  http://localhost:3000        ║"
echo "║  API:       http://localhost:9000        ║"
echo "║  ComfyUI:   http://localhost:8188        ║"
echo "║  MinIO:     http://localhost:9003        ║"
echo "╚══════════════════════════════════════════╝"
