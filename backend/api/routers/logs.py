"""
Router de logs — permite ver los archivos .log desde la app o la API.
v19: Añade ollama, comfyui y redis como servicios con logger dedicado.
     Nuevo endpoint /api/logs/{service}/stream para tail -f en tiempo real (SSE).
     Nuevo endpoint /api/logs/live para ver la última línea de cada servicio.

Endpoints:
  GET /api/logs/                        → lista archivos disponibles
  GET /api/logs/live                    → última línea de cada servicio en tiempo real
  GET /api/logs/{service}               → últimas N líneas del log principal
  GET /api/logs/{service}/errors        → últimas N líneas del log de errores
  GET /api/logs/{service}/stream        → streaming SSE (tail -f) del log
"""

from fastapi import APIRouter, HTTPException, Query, Depends
from fastapi.responses import PlainTextResponse, StreamingResponse
from pathlib import Path
import os, asyncio, time


# FIX-AUDITORÍA: logs del sistema pueden incluir tracebacks con paths,
# datos internos e incluso fragmentos de contenido de libros/diseños de
# cualquier usuario — antes este router no tenía ninguna autenticación.
# B1: el gateway deja públicos los GET (solo exige X-Api-Key a mutantes), así
# que la dependency admin va aquí, a nivel de router, en el backend.
from api.dependencies import admin_required
router = APIRouter(
    prefix="/api/logs", tags=["logs"],
    dependencies=[Depends(admin_required)],
)

LOG_DIR = Path(os.getenv("LOG_DIR", "/logs"))

# v19: todos los servicios con logger dedicado
_SERVICES = ("downloader", "worker", "backend", "ollama", "comfyui", "redis")

_SERVICE_LABELS = {
    "downloader": "📥 Downloader   — descarga de modelos",
    "worker":     "⚙️  GPU Worker   — procesamiento de jobs",
    "backend":    "⚡ Backend API  — FastAPI lógica principal",
    "ollama":     "🧠 Ollama LLM  — análisis de libros y prompts",
    "comfyui":    "🎨 ComfyUI     — generación de imágenes Flux",
    "redis":      "🗄️  Redis        — cola de trabajos y caché",
}


def _read_tail(path: Path, lines: int) -> str:
    if not path.exists():
        return f"(archivo no encontrado todavía: {path})\n(el servicio genera el log al primera ejecución)\n"
    try:
        content  = path.read_text(encoding="utf-8", errors="replace")
        all_lines = content.splitlines()
        tail = all_lines[-lines:] if len(all_lines) > lines else all_lines
        return "\n".join(tail) + "\n"
    except Exception as e:
        return f"(error leyendo {path}: {e})\n"


def _file_size_kb(path: Path) -> str:
    if not path.exists():
        return "—"
    kb = path.stat().st_size // 1024
    if kb < 1024:
        return f"{kb} KB"
    return f"{kb/1024:.1f} MB"


@router.get("/", response_class=PlainTextResponse)
async def list_logs():
    """Lista todos los archivos .log disponibles con su tamaño y descripción."""
    lines = [
        "╔══════════════════════════════════════════════════════════╗",
        "║            BookMerch — Sistema de Logs v19              ║",
        "╚══════════════════════════════════════════════════════════╝",
        f"\nDirectorio: {LOG_DIR}\n",
        "Servicios disponibles:",
    ]
    for svc in _SERVICES:
        label  = _SERVICE_LABELS.get(svc, svc)
        main   = LOG_DIR / f"bookmerch_{svc}.log"
        errors = LOG_DIR / f"bookmerch_{svc}.errors.log"
        size_m = _file_size_kb(main)
        size_e = _file_size_kb(errors)
        lines.append(f"\n  {label}")
        lines.append(f"    log:    /api/logs/{svc}         [{size_m}]")
        lines.append(f"    errors: /api/logs/{svc}/errors  [{size_e}]")
        lines.append(f"    stream: /api/logs/{svc}/stream  (SSE tail -f)")

    lines += [
        "\nEndpoints especiales:",
        "  GET /api/logs/live           → última línea de todos los servicios",
        "  GET /api/logs/{svc}?lines=N  → últimas N líneas (10–2000)",
        "\nEjemplos útiles (curl):",
        "  curl http://localhost:8000/api/logs/comfyui?lines=50",
        "  curl http://localhost:8000/api/logs/ollama/errors",
        "  curl -N http://localhost:8000/api/logs/worker/stream",
    ]
    return "\n".join(lines) + "\n"


@router.get("/live", response_class=PlainTextResponse)
async def live_logs():
    """
    Retorna la última línea de cada servicio — útil para ver actividad en tiempo real.
    Polling cada pocos segundos desde el frontend o con watch(1).
    """
    lines = [
        f"BookMerch — Live Log Snapshot — {time.strftime('%Y-%m-%d %H:%M:%S')}",
        "═" * 70,
    ]
    for svc in _SERVICES:
        label = _SERVICE_LABELS.get(svc, svc)
        path  = LOG_DIR / f"bookmerch_{svc}.log"
        if not path.exists():
            lines.append(f"  {svc:<12} │ (sin log todavía)")
            continue
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
            all_lines = [l for l in content.splitlines() if l.strip()]
            last = all_lines[-1] if all_lines else "(vacío)"
            # Recortar para que quepa en pantalla
            last = last[-160:] if len(last) > 160 else last
            lines.append(f"  {svc:<12} │ {last}")
        except Exception as e:
            lines.append(f"  {svc:<12} │ (error: {e})")
    lines.append("═" * 70)
    return "\n".join(lines) + "\n"


@router.get("/{service}", response_class=PlainTextResponse)
async def get_log(
    service: str,
    lines: int = Query(default=200, ge=10, le=2000, description="Cantidad de líneas"),
):
    """Retorna las últimas N líneas del log principal del servicio."""
    if service not in _SERVICES:
        raise HTTPException(
            status_code=404,
            detail=f"Servicio desconocido: {service!r}. Disponibles: {list(_SERVICES)}",
        )
    path   = LOG_DIR / f"bookmerch_{service}.log"
    label  = _SERVICE_LABELS.get(service, service)
    size   = _file_size_kb(path)
    header = (
        f"{'═'*70}\n"
        f"  {label}\n"
        f"  Archivo: {path}  [{size}]\n"
        f"  Últimas {lines} líneas\n"
        f"{'═'*70}\n\n"
    )
    return header + _read_tail(path, lines)


@router.get("/{service}/errors", response_class=PlainTextResponse)
async def get_error_log(
    service: str,
    lines: int = Query(default=100, ge=10, le=500),
):
    """Retorna las últimas N líneas del log de errores del servicio."""
    if service not in _SERVICES:
        raise HTTPException(status_code=404, detail=f"Servicio desconocido: {service!r}")
    path   = LOG_DIR / f"bookmerch_{service}.errors.log"
    label  = _SERVICE_LABELS.get(service, service)
    size   = _file_size_kb(path)
    header = (
        f"{'═'*70}\n"
        f"  {label} — SOLO ERRORES\n"
        f"  Archivo: {path}  [{size}]\n"
        f"  Últimas {lines} líneas\n"
        f"{'═'*70}\n\n"
    )
    return header + _read_tail(path, lines)


@router.get("/{service}/stream")
async def stream_log(
    service: str,
    lines: int = Query(default=50, ge=5, le=500, description="Líneas históricas al conectar"),
):
    """
    Streaming SSE (Server-Sent Events) del log — equivalente a `tail -f`.
    El cliente recibe nuevas líneas en tiempo real conforme se escriben.

    Uso con curl:
        curl -N http://localhost:8000/api/logs/comfyui/stream
    Uso desde JS/Flutter:
        new EventSource('/api/logs/comfyui/stream')
    """
    if service not in _SERVICES:
        raise HTTPException(status_code=404, detail=f"Servicio desconocido: {service!r}")

    path = LOG_DIR / f"bookmerch_{service}.log"

    async def _generate():
        # Enviar las últimas N líneas históricas primero
        if path.exists():
            content   = path.read_text(encoding="utf-8", errors="replace")
            all_lines = content.splitlines()
            hist      = all_lines[-lines:] if len(all_lines) > lines else all_lines
            for line in hist:
                yield f"data: {line}\n\n"

        yield f"data: {'─'*60}\n\n"
        yield f"data: [STREAM] Siguiendo {path} — nueva actividad abajo\n\n"
        yield f"data: {'─'*60}\n\n"

        # Tail -f: leer el offset actual y enviar líneas nuevas cada 1s
        offset = path.stat().st_size if path.exists() else 0
        while True:
            await asyncio.sleep(1)
            try:
                if not path.exists():
                    continue
                current_size = path.stat().st_size
                if current_size < offset:
                    # Rotación de log — resetear offset
                    offset = 0
                if current_size > offset:
                    with open(path, "r", encoding="utf-8", errors="replace") as f:
                        f.seek(offset)
                        new_content = f.read()
                    offset = current_size
                    for line in new_content.splitlines():
                        if line.strip():
                            yield f"data: {line}\n\n"
            except Exception as e:
                yield f"data: [ERROR en stream: {e}]\n\n"

    return StreamingResponse(
        _generate(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        },
    )
