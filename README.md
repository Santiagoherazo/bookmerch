# BookMerch — AI Merch Design Studio

![FastAPI](https://img.shields.io/badge/FastAPI-Python%203.11-009688?logo=fastapi&logoColor=white)
![Vue](https://img.shields.io/badge/Vue-3.4-42b883?logo=vue.js&logoColor=white)
![Ollama](https://img.shields.io/badge/Ollama-LLM%20local-000000)
![ComfyUI](https://img.shields.io/badge/ComfyUI-Flux-6b46c1)
![Docker](https://img.shields.io/badge/Docker-Compose-2496ed?logo=docker&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-green)

Estudio de diseño de merch literario impulsado por IA. Sube un libro (PDF),
genera ideas, arte y artefactos de impresión listos para producción con
Flux/ComfyUI, Ollama y PostgreSQL.

## Stack

- **Backend**: Python 3.11, FastAPI, arquitectura hexagonal (puertos/adaptadores)
- **Frontend**: Vue 3 (nueva interfaz MAD WAYS Studio) + Flutter (legacy) servido por nginx
- **IA**: Ollama (LLM + visión) · Flux `1-schnell GGUF` vía ComfyUI
- **Datos**: PostgreSQL 16 · Redis 7 · MinIO (object storage)
- **Orquestación**: Docker Compose (11 servicios), orquestador de VRAM
  dedicado, GPU worker

## Inicio rápido

```bash
cp .env.example .env          # completar secretos (ver docs/guia/despliegue.md)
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

La documentación profesional vive en un **sitio VitePress** (`docs/`):

```bash
cd docs && npm install && npm run dev   # desarrollo (http://localhost:5173)
cd docs && npm run build                # estático → docs/.vitepress/dist
```

Páginas principales:

| Página | Contenido |
|---|---|
| [Portada](docs/index.md) | Resumen del sistema y tarjetas de acceso |
| [Arquitectura](docs/arquitectura/vision.md) | Capas, comunicación entre servicios, persistencia, flujo de jobs |
| [Referencia de API](docs/arquitectura/api.md) | Referencia completa de endpoints |
| [Frontend Vue](docs/frontend/vue.md) | La interfaz MAD WAYS Studio: stack, store, cliente API, despliegue |
| [Despliegue](docs/guia/despliegue.md) | Seguridad, migraciones, backups, troubleshooting |
| [Operación diaria](docs/guia/operacion.md) | Docker-WSL2, Redis, health checks, logs |
| [Bugs y deuda](docs/cambios/conocidos.md) | Bugs B1–B9 y decisiones abiertas |
| [Historial de versiones](docs/cambios/historial.md) | Notas originales v36–v62 |

Además: [`CHANGELOG.md`](CHANGELOG.md) (cambios consolidados v10 → v62 +
sesiones) y [`docs/public/auditoria_tecnica.pdf`](docs/public/auditoria_tecnica.pdf)
(auditoría técnica v62).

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
frontend_vue/       Interfaz Vue 3 (Vite + Pinia) + nginx — desplegada en :3000
gateway/            Proxy/CORS/rate-limit
orchestrator/       Scheduler de modelos + gestión de VRAM
scripts/            Descargador de modelos (HuggingFace + Ollama)
comfyui/            Provisioning del nodo GGUF + extra_model_paths
docs/               Sitio VitePress: guía, arquitectura, API, frontend, estructura, cambios
```

## Notas de producción

- **Obligatorio** rotar `OLLAMA_REMOTE_TOKEN`, `MINIO_SECRET_KEY` y
  `POSTGRES_PASSWORD` antes del primer deploy — ver `docs/guia/despliegue.md §5`.
- Los directorios `models/` (~15 GB), `outputs/`, `uploads/`, `logs/` y el
  `.env` están **excluidos del repositorio** (`.gitignore`). El conocimiento
  aprendido se respalda con `knowledge_sync.py`.