# BookMerch — AI Merch Design Studio

Estudio de diseño de merch literario impulsado por IA. Sube un libro (PDF),
genera ideas, arte y artefactos de impresión listos para producción con
Flux/ComfyUI, Ollama y PostgreSQL.

## Stack

- **Backend**: Python 3.11, FastAPI, arquitectura hexagonal (puertos/adaptadores)
- **Frontend**: Flutter (web/mobile) servido por nginx
- **IA**: Ollama (LLM + visión) · Flux `1-schnell GGUF` vía ComfyUI
- **Datos**: PostgreSQL 16 · Redis 7 · MinIO (object storage)
- **Orquestación**: Docker Compose (11 servicios), orquestador de VRAM
  dedicado, GPU worker

## Inicio rápido

```bash
cp .env.example .env          # completar secretos (ver docs/DEPLOYMENT.md)
./detect_gpu.sh up            # auto-detectar GPU
# GPU_MODE=cpu ./detect_gpu.sh up   # forzar CPU
```

| Servicio | URL |
|---|---|
| Frontend | http://localhost:3000 |
| API docs (Swagger) | http://localhost:8000/docs |
| ComfyUI | http://localhost:8188 |
| MinIO consola | http://localhost:9003 |

## Documentación

| Documento | Contenido |
|---|---|
| [`docs/ARQUITECTURA.md`](docs/ARQUITECTURA.md) | Arquitectura hexagonal, capas, comunicación entre servicios, persistencia, flujo de jobs |
| [`docs/API.md`](docs/API.md) | Referencia completa de endpoints |
| [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) | Despliegue, seguridad, backups, troubleshooting |
| [`CHANGELOG.md`](CHANGELOG.md) | Historial consolidado de cambios (v10 → v62) |
| [`docs/historial/`](docs/historial/) | Notas originales de iteraciones v36–v58 |
| [`docs/auditoria_tecnica.pdf`](docs/auditoria_tecnica.pdf) | Informe de auditoría técnica v62 |

## Pipeline (resumen)

```
PDF ──► Ollama (análisis multi-chunk + web research)
     ──► DesignBlueprint (género → bloques A–E → zonas/patrón/tipo)
     ──► Flux/ComfyUI (arte + rembg + estilo aprendido)
     ──► LayerCompositor + ColorProfile (Pantone) + NarrativeCopy
     ──► Mockups frente/reverso · SVG print · print-ready aprobado
```

## Estructura del repo

```
backend/            API FastAPI + dominio hexagonal + worker GPU + migraciones
frontend_flutter/   App Flutter + nginx
gateway/            Proxy/CORS/rate-limit
orchestrator/       Scheduler de modelos + gestión de VRAM
scripts/            Descargador de modelos (HuggingFace + Ollama)
comfyui/            Provisioning del nodo GGUF + extra_model_paths
docs/               Arquitectura, API, despliegue, historial, auditoría
```

## Notas de producción

- **Obligatorio** rotar `OLLAMA_REMOTE_TOKEN`, `MINIO_SECRET_KEY` y
  `POSTGRES_PASSWORD` antes del primer deploy — ver `docs/DEPLOYMENT.md §5`.
- Los directorios `models/` (~15 GB), `outputs/`, `uploads/`, `logs/` y el
  `.env` están **excluidos del repositorio** (`.gitignore`). El conocimiento
  aprendido se respalda con `knowledge_sync.py`.