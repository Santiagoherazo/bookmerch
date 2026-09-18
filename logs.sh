#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────
# BookMerch — Ver logs en tiempo real
#
# Uso:
#   ./logs.sh                   → logs del downloader (setup) en vivo
#   ./logs.sh worker            → logs del GPU worker en vivo
#   ./logs.sh worker errors     → solo errores del worker
#   ./logs.sh all               → downloader + worker juntos (tail -f multi)
#   ./logs.sh docker            → docker compose logs en vivo (todos los servicios)
#   ./logs.sh docker downloader → docker compose logs del downloader
#   ./logs.sh docker worker     → docker compose logs del worker
# ──────────────────────────────────────────────────────────────────────────

set -euo pipefail

SERVICE="${1:-downloader}"
MODE="${2:-main}"

# ── Colores ───────────────────────────────────────────────────────────────
RED='\033[31m'; YELLOW='\033[33m'; GREEN='\033[32m'
CYAN='\033[36m'; RESET='\033[0m'; BOLD='\033[1m'

header() { echo -e "\n${BOLD}${CYAN}══ $1 ══${RESET}\n"; }

# ── Obtener logs del volumen Docker ───────────────────────────────────────
logs_file() {
    local svc="$1" mode="$2"
    local fname
    if [[ "$mode" == "errors" ]]; then
        fname="bookmerch_${svc}.errors.log"
    else
        fname="bookmerch_${svc}.log"
    fi
    # Leer desde el contenedor que tenga el volumen montado
    # El worker y el backend ambos tienen /logs montado
    local container="bookmerch-gpu-worker"
    if ! docker compose ps --quiet "$container" 2>/dev/null | grep -q .; then
        container="bookmerch-backend"
    fi
    echo "$container:/logs/$fname"
}

# ── Manejo de comandos ────────────────────────────────────────────────────

case "$SERVICE" in

  docker)
    # Delegación directa a docker compose logs
    shift
    if [[ $# -gt 0 ]]; then
        local_service="${1:-}"
        # Mapear nombre corto a nombre de contenedor
        case "$local_service" in
          downloader) DC_SVC="model-downloader" ;;
          worker)     DC_SVC="gpu-worker" ;;
          backend)    DC_SVC="backend" ;;
          comfyui)    DC_SVC="comfyui" ;;
          ollama)     DC_SVC="ollama" ;;
          *)          DC_SVC="$local_service" ;;
        esac
        header "docker compose logs — $DC_SVC"
        docker compose logs -f --tail=100 "$DC_SVC"
    else
        header "docker compose logs — todos los servicios"
        docker compose logs -f --tail=50
    fi
    ;;

  all)
    header "Logs en vivo — downloader + worker"
    # Usar docker exec para hacer tail -f en ambos archivos
    CONTAINER="bookmerch-gpu-worker"
    docker exec -it "$CONTAINER" bash -c \
      "tail -f /logs/bookmerch_downloader.log /logs/bookmerch_worker.log 2>/dev/null || \
       echo 'Archivos de log no encontrados aun — el downloader puede no haber iniciado'"
    ;;

  downloader|worker|backend)
    if [[ "$MODE" == "errors" ]]; then
        header "Errores — bookmerch_${SERVICE}.errors.log"
        FILE="bookmerch_${SERVICE}.errors.log"
    else
        header "Log principal — bookmerch_${SERVICE}.log"
        FILE="bookmerch_${SERVICE}.log"
    fi

    # Intentar con el worker primero, luego con el backend
    CONTAINER=""
    for cname in bookmerch-gpu-worker bookmerch-backend; do
        if docker compose ps --quiet 2>/dev/null | grep -q . 2>/dev/null; then
            RUNNING=$(docker ps --filter "name=$cname" --format "{{.Names}}" 2>/dev/null || true)
            if [[ -n "$RUNNING" ]]; then
                CONTAINER="$cname"
                break
            fi
        fi
    done

    if [[ -z "$CONTAINER" ]]; then
        echo -e "${YELLOW}Ningun contenedor corriendo. Usando docker compose run...${RESET}"
        docker compose run --rm gpu-worker bash -c "tail -n 100 /logs/$FILE 2>/dev/null || echo 'Log no encontrado aun'"
    else
        echo -e "${GREEN}Contenedor: $CONTAINER${RESET}"
        echo -e "${GREEN}Archivo:    /logs/$FILE${RESET}\n"
        docker exec "$CONTAINER" bash -c "tail -f -n 100 /logs/$FILE 2>/dev/null || echo 'Log no encontrado aun (el servicio puede no haber iniciado)'"
    fi
    ;;

  help|-h|--help)
    echo ""
    echo "  Uso: ./logs.sh [servicio] [modo]"
    echo ""
    echo "  Servicios:  downloader (default) | worker | backend | all | docker"
    echo "  Modos:      main (default) | errors"
    echo ""
    echo "  Ejemplos:"
    echo "    ./logs.sh                         → downloader en vivo"
    echo "    ./logs.sh worker                  → worker en vivo"
    echo "    ./logs.sh worker errors           → solo errores del worker"
    echo "    ./logs.sh all                     → downloader + worker juntos"
    echo "    ./logs.sh docker                  → todos los servicios Docker"
    echo "    ./logs.sh docker downloader       → Docker logs del downloader"
    echo ""
    echo "  Desde el browser:"
    echo "    http://localhost:8000/api/logs/"
    echo "    http://localhost:8000/api/logs/downloader"
    echo "    http://localhost:8000/api/logs/worker"
    echo "    http://localhost:8000/api/logs/worker/errors"
    echo ""
    ;;

  *)
    echo -e "${RED}Servicio desconocido: '$SERVICE'${RESET}"
    echo "Usa: ./logs.sh help"
    exit 1
    ;;

esac
