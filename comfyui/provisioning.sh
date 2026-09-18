#!/bin/bash
# BookMerch — provisioning de ComfyUI
# ai-dock ejecuta este script al arrancar el contenedor.
# Se encarga de instalar ComfyUI-GGUF y su dependencia Python 'gguf'.
#
# IMPORTANTE: /opt/ NO es un volumen persistente en ai-dock.
# Cada vez que el contenedor arranca hay que re-instalar el paquete Python,
# aunque el código ya esté en el volumen ./comfyui/custom_nodes montado.

set -e

NODES_DIR="/opt/ComfyUI/custom_nodes"
GGUF_DIR="$NODES_DIR/ComfyUI-GGUF"
COMFYUI_PIP="/opt/environments/python/comfyui/bin/pip"

echo "[BookMerch] Verificando ComfyUI-GGUF..."

# ── Paso 1: instalar el código del nodo si falta ──────────────────────────
if [ ! -f "$GGUF_DIR/nodes.py" ]; then
    echo "[BookMerch] ComfyUI-GGUF no encontrado — instalando desde GitHub..."
    # FIX v22: función con fallback — primero git, luego zip si git falla o no está disponible
    _install_gguf_via_git() {
        git clone --depth 1 https://github.com/city96/ComfyUI-GGUF.git "$GGUF_DIR"             && echo "[BookMerch] ComfyUI-GGUF clonado OK"
    }
    _install_gguf_via_zip() {
        echo "[BookMerch] Descargando ComfyUI-GGUF via zip..."
        python3 - << 'PYEOF'
import urllib.request, zipfile, io, sys
from pathlib import Path

GGUF_DIR = Path("/opt/ComfyUI/custom_nodes/ComfyUI-GGUF")
zip_url  = "https://github.com/city96/ComfyUI-GGUF/archive/refs/heads/main.zip"

try:
    req = urllib.request.Request(zip_url, headers={"User-Agent": "bookmerch"})
    with urllib.request.urlopen(req, timeout=120) as resp:
        zip_data = resp.read()
    with zipfile.ZipFile(io.BytesIO(zip_data)) as zf:
        for member in zf.infolist():
            parts = member.filename.split("/", 1)
            if len(parts) < 2 or not parts[1]:
                continue
            target = GGUF_DIR / parts[1]
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(zf.read(member.filename))
    print("ComfyUI-GGUF extraído OK")
except Exception as e:
    print(f"ERROR: no se pudo descargar ComfyUI-GGUF via zip: {e}", file=sys.stderr)
    sys.exit(1)
PYEOF
    }

    if command -v git &> /dev/null; then
        _install_gguf_via_git || {
            echo "[BookMerch] WARN: git clone falló — intentando fallback zip..."
            _install_gguf_via_zip
        }
    else
        echo "[BookMerch] git no disponible — usando zip..."
        _install_gguf_via_zip
    fi
else
    echo "[BookMerch] ComfyUI-GGUF ya en disco OK"
fi

# ── Paso 2: instalar dependencias Python SIEMPRE ──────────────────────────
# 'gguf' es la dependencia crítica — sin ella el nodo falla con
# ModuleNotFoundError: No module named 'gguf'
# Esto debe ejecutarse en cada arranque porque /opt/environments no persiste.
echo "[BookMerch] Instalando dependencias Python de ComfyUI-GGUF..."

# Instalar desde requirements.txt si existe
if [ -f "$GGUF_DIR/requirements.txt" ]; then
    "$COMFYUI_PIP" install -r "$GGUF_DIR/requirements.txt" --quiet \
        && echo "[BookMerch] requirements.txt instalado OK" \
        || echo "[BookMerch] WARN: requirements.txt falló — intentando instalar gguf directamente"
fi

# Instalar 'gguf' explícitamente como garantía (es idempotente)
"$COMFYUI_PIP" install gguf --quiet \
    && echo "[BookMerch] paquete 'gguf' instalado OK" \
    || echo "[BookMerch] ERROR: no se pudo instalar 'gguf'"

echo "[BookMerch] Provisioning completo"
