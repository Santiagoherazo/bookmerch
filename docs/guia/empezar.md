---
title: Empezar
description: Requisitos, puesta en marcha y primeros pasos con BookMerch
---

# Empezar

**BookMerch** es un estudio de diseño de merch literario impulsado por IA.
Subí un libro en PDF y el sistema analiza la obra, genera ideas de diseño y
produce arte y artefactos de impresión listos para serigrafía/DTG.

## Stack

| Capa | Tecnología |
|---|---|
| Backend | Python 3.11, FastAPI, arquitectura hexagonal (ports & adapters) |
| Frontend | Vue 3 (MAD WAYS Studio) servido por nginx |
| IA | Ollama (LLM + visión) · Flux `1-schnell GGUF` vía ComfyUI |
| Datos | PostgreSQL 16 · Redis 7 · MinIO (object storage) |
| Orquestación | Docker Compose (11 servicios), orquestador de VRAM, GPU worker |

## Requisitos

- **Hardware mínimo**: GPU NVIDIA con 6 GB VRAM (validado en RTX 4050),
  16 GB RAM, ~15 GB de disco para modelos.
- **Software**: Docker con Docker Compose v2 y NVIDIA Container Toolkit.
- **CPU-only**: se puede forzar con `GPU_MODE=cpu` (más lento).

## Inicio rápido

```bash
cp .env.example .env          # completar secretos (ver Despliegue)
./detect_gpu.sh up            # auto-detectar GPU
# GPU_MODE=cpu ./detect_gpu.sh up   # forzar CPU
```

Ciclo de vida:

```bash
./build.sh                # build completo + up -d
./detect_gpu.sh up/down   # levantar/bajar el stack
./logs.sh                 # visor de logs por servicio
docker compose logs -f <servicio>
```

### Pública / servicios

| Servicio | URL |
|---|---|
| Frontend (Vue) | http://localhost:3000 |
| API via gateway | http://localhost:9000 |
| API docs (Swagger) | http://localhost:8000/docs |
| ComfyUI | http://localhost:8188 |
| MinIO consola | http://localhost:9003 |

## Pipeline (resumen)

```
PDF ──► Ollama (análisis multi-chunk + web research)
     ──► DesignBlueprint (género → bloques A–E → zonas/patrón/tipo)
     ──► Flux/ComfyUI (arte + rembg + estilo aprendido)
     ──► LayerCompositor + ColorProfile (Pantone) + NarrativeCopy
     ──► Mockups frente/reverso · SVG print · print-ready aprobado
```

## Primeros pasos

1. Levantar el stack (`./detect_gpu.sh up`) y esperar a que `model-downloader`
   termine y el setup reporte `ready:true`:
   `curl -s http://localhost:9000/api/jobs/setup/status`.
2. Subir un PDF desde `/generate` o `POST /api/books/upload`.
3. Esperar el análisis y revisar las ideas en la galería.
4. Generar una pieza con Flux y aprobarla para obtener el `print_asset` final.

Documentación relacionada: [Despliegue](/guia/despliegue),
[Operación diaria](/guia/operacion), [API](/arquitectura/api).