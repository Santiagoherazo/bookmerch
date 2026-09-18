#!/usr/bin/env bash
# ══════════════════════════════════════════════════════════════════════════
#  BookMerch — Script de inicio optimizado
#  RTX 4050 6 GB + Ryzen 5 8645HS + 16 GB RAM
# ══════════════════════════════════════════════════════════════════════════
set -e

# ── Verificar NVIDIA Container Toolkit ───────────────────────────────────
GPU_DETECT_OUTPUT=$(docker run --rm --gpus all nvidia/cuda:12.1.0-base-ubuntu22.04 nvidia-smi 2>&1)
GPU_DETECT_EXIT=$?
if [ $GPU_DETECT_EXIT -ne 0 ]; then
  echo "⚠️  GPU no detectada en Docker. Iniciando en modo CPU (más lento)..."
  export GPU_MODE=cpu
  export OLLAMA_NUM_GPU=0
else
  echo "✅ RTX 4050 detectada — iniciando en modo GPU"
  export GPU_MODE=gpu
fi

# ── Verificar memoria disponible ──────────────────────────────────────────
FREE_RAM_GB=$(free -g | awk '/^Mem:/{print $7}')
if [ "$FREE_RAM_GB" -lt 8 ]; then
  echo "⚠️  RAM disponible baja (${FREE_RAM_GB} GB). Cerrando apps antes de continuar..."
fi

# ── [KNOWLEDGE] Backup automático del estado actual ───────────────────────
# Se ejecuta ANTES de levantar el stack para capturar el estado pre-arranque.
# Si es instalación nueva (sin uploads/learned_styles), el backup es vacío
# y el auto-restore ocurrirá después de que MinIO esté listo.
echo ""
echo "🧠 [Knowledge] Verificando conocimiento aprendido..."
mkdir -p ./uploads/learned_styles ./uploads/knowledge_backups

if python3 -c "import sys; sys.path.insert(0,'./backend'); import knowledge_sync" 2>/dev/null; then
  python3 -c "
import sys, os
sys.path.insert(0, './backend')
os.environ.setdefault('DATA_DIR', './uploads')
os.environ.setdefault('BM_BACKUP_DIR', './uploads/knowledge_backups')
os.environ.setdefault('MINIO_ENDPOINT', 'localhost:9002')
import knowledge_sync, logging
logging.basicConfig(level=logging.INFO, format='  [knowledge] %(message)s')
from pathlib import Path
idx_path = Path('./uploads/learned_styles/index.json')
if idx_path.exists():
    import json
    idx = json.loads(idx_path.read_text())
    if idx:
        print(f'  ✓ {len(idx)} estilos encontrados — creando backup...')
        r = knowledge_sync.create_backup('auto')
        print(f'  ✓ Backup creado: {r[\"filename\"]} ({r[\"size_bytes\"]//1024} KB)')
    else:
        print('  ℹ Sin estilos locales — backup omitido')
else:
    # Instalación nueva: buscar backup para restaurar después
    backups = knowledge_sync.list_backups()
    if backups:
        print(f'  ℹ Instalación nueva detectada. {len(backups)} backup(s) disponibles.')
        print(f'  ℹ El más reciente se restaurará automáticamente una vez MinIO arranque.')
    else:
        print('  ℹ Instalación limpia sin backups previos.')
" 2>&1 || echo "  ⚠ knowledge_sync no disponible desde host (normal si minio no corre aún)"
else
  echo "  ⚠ knowledge_sync.py no encontrado en ./backend/"
fi
echo ""

# ── Iniciar stack ─────────────────────────────────────────────────────────
echo "🚀 Iniciando BookMerch..."
docker compose up -d

echo ""
echo "╔══════════════════════════════════════════╗"
echo "║  BookMerch iniciando...                  ║"
echo "║                                          ║"
echo "║  Frontend:  http://localhost:3000        ║"
echo "║  API Docs:  http://localhost:9000/docs   ║"
echo "║  ComfyUI:   http://localhost:8188        ║"
echo "║  MinIO:     http://localhost:9003        ║"
echo "╚══════════════════════════════════════════╝"
echo ""
echo "Logs en tiempo real: docker compose logs -f gpu-worker backend"
echo ""

# ── [KNOWLEDGE] Auto-restore post-arranque ────────────────────────────────
# Se lanza en background después de 25s para dar tiempo a MinIO.
# Si MinIO ya tiene imágenes (arranque normal): no hace nada.
# Si MinIO está vacío (nueva instalación o volumen perdido): restaura.
(
  sleep 25
  echo "[knowledge] Verificando integridad de conocimiento en MinIO..."
  docker exec bookmerch-backend python3 /app/knowledge_sync.py auto 2>&1 \
    | sed 's/^/[knowledge] /' \
    || echo "[knowledge] Auto-sync omitido (backend aún no listo)"
) &
disown $!

echo "✅ Stack iniciado. El conocimiento se sincronizará en ~25s en background."
