#!/usr/bin/env bash
# bookmerch-comfyui-ram-watchdog
#
# Reinicia ComfyUI cuando retiene RAM excesiva y NO hay nada generándose.
#
# INSTALACIÓN (requiere root):
#   install -m 0755 ops/bookmerch-comfyui-ram-watchdog.sh \
#           /usr/local/bin/bookmerch-comfyui-ram-watchdog.sh
#   install -m 0644 ops/systemd/bookmerch-comfyui-ram-watchdog.{service,timer} \
#           /etc/systemd/system/
#   systemctl daemon-reload && systemctl enable --now \
#           bookmerch-comfyui-ram-watchdog.timer
#
# POR QUÉ EXISTE (medido, no teórico):
#   ComfyUI corre con --lowvram porque la GPU tiene 6 GB y Flux Q4 + T5 no entran.
#   Eso le hace descargar ~7.7 GB de pesos a la RAM del host y no los suelta nunca:
#   POST /free devuelve 200 y no libera nada (medido: 8.387 -> 8.386 GiB en 20 s).
#   El guard del worker no puede verificarlo porque /system_stats de ComfyUI no
#   expone ram_*/ram_total (sólo vram_*), y con --lowvram la VRAM libre no es un
#   proxy válido. Así que el worker reportaba "OK liberado" sin haber liberado.
#   Esta es la verificación real: corre en el host, donde docker es legítimo, y
#   por eso NO hay que volver a montar docker.sock en el contenedor (que equivalía
#   a root sobre el host).
#
# SALIDA SEGURA: si hay jobs encolados o ejecutándose no hace nada; reiniciar a
# mitad de una generación la perdería. Es mejor perder una generación ociosa de
# 8 GB que congelar el escritorio por thrashing de swap.

set -euo pipefail

CONTAINER="${BOOKMERCH_COMFYUI_CONTAINER:-bookmerch-comfyui}"
COMFYUI_URL="${BOOKMERCH_COMFYUI_URL:-http://127.0.0.1:8188}"
PROJECT_DIR="${BOOKMERCH_PROJECT_DIR:-/home/santiago/Proyectos/bookmerch}"
# ComfyUI ocioso ~694 MiB, con modelos cargados ~8.4 GiB. 6 GiB los separa limpio.
MAX_RSS_BYTES="${BOOKMERCH_COMFYUI_MAX_RSS_BYTES:-6442450944}"

log() { logger -t bookmerch-comfyui-ram-watchdog -- "$*" || true; }

command -v docker >/dev/null 2>&1 || { log "docker no encontrado; nada que hacer"; exit 0; }

# 1) ¿Hay trabajo? No tocar si está ocupado.
if queue="$(curl -fsS --max-time 10 "$COMFYUI_URL/queue" 2>/dev/null)"; then
  n="$(printf '%s' "$queue" | python3 -c \
      'import json,sys; d=json.load(sys.stdin); print(len(d.get("queue_running",[]))+len(d.get("queue_pending",[])))' \
      2>/dev/null || echo 1)"
  if [ "$n" != "0" ]; then
    log "ComfyUI ocupado ($n job(s)) — no se toca"
    exit 0
  fi
fi

# 2) RSS actual del contenedor.
# OJO: `docker stats` cambia de unidad según el tamaño (944.8MiB, 8.387GiB).
# Asumir GiB convierte 944 MiB en ~945 GiB y dispara reinicios falsos.
rss_raw="$(docker stats --no-stream --format '{{.MemUsage}}' "$CONTAINER" 2>/dev/null \
           | cut -d/ -f1 | tr -d '[:space:]' || true)"

rss_bytes="$(printf '%s' "$rss_raw" | python3 -c '
import re, sys
m = re.match(r"^([0-9]+(?:\.[0-9]+)?)([KMGT]?i?B)$", sys.stdin.read(), re.I)
if not m:
    sys.exit(1)
mult = {"": 1, "B": 1,
        "KB": 10**3, "KIB": 2**10, "MB": 10**6, "MIB": 2**20,
        "GB": 10**9, "GIB": 2**30, "TB": 10**12, "TIB": 2**40}
print(int(float(m.group(1)) * mult[m.group(2).upper()]))
' 2>/dev/null || true)"

[ -n "$rss_bytes" ] || { log "no se pudo leer el RSS de $CONTAINER (leído: '${rss_raw:-nada}'); nada que hacer"; exit 0; }
[ "$rss_bytes" -gt "$MAX_RSS_BYTES" ] || exit 0

# 3) Liberar. A PARTIR DE AHÍ queda registrado en el journal.
max_gib="$(python3 -c "print(f'{$MAX_RSS_BYTES / 2**30:.1f}')")"
log "RSS ${rss_raw} > umbral ${max_gib}GiB y ocioso -> reiniciando $CONTAINER"
if docker compose -f "$PROJECT_DIR/docker-compose.yml" restart comfyui >/dev/null 2>&1; then
  log "ComfyUI reiniciado; RAM liberada"
else
  log "FALLO al reiniciar ComfyUI (revisar $PROJECT_DIR)"
fi
